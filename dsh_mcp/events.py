"""Persistent, deduplicated event stream for delegated runs.

Adapted from the MIT-licensed event pagination design in
google-q-dot/dsh-mcp-bridge commit 427a3e6a09a44d45fa2dc050119d4a79240129d7.

MIT License

Copyright (c) 2026 MCP bridge contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

Local semantics (dedup, terminal lock, scope isolation) are implemented here;
the SQLite table lives in tasks.sqlite and is migrated by sessions.py."""
from pathlib import Path
import json
import re
import sqlite3
import threading
import time
import uuid

from . import policy, sessions

TERMINAL_KINDS = frozenset(("completed", "failed", "cancelled"))
DEFAULT_KIND = "progress"
MAX_PAYLOAD = 4000
_KIND = re.compile(r"[a-z][a-z0-9_]{0,31}$")
_LAST_ERROR = threading.local()
_RETRY_DELAYS = (0.05, 0.15, 0.3)


def _busy_error(exc):
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def last_error():
    """Return the most recent event persistence diagnostic for this thread."""
    return getattr(_LAST_ERROR, "value", "")


def clear_error():
    _LAST_ERROR.value = ""


def _note(error):
    _LAST_ERROR.value = str(error)[:300]


def ensure_schema(store):
    """Open tasks.sqlite and guarantee the v3 events schema exists."""
    return sessions.index(Path(store))


def _with_db(target, action):
    if isinstance(target, sqlite3.Connection):
        return action(target)
    with sessions.index(Path(target)) as db:
        return action(db)


def _clean_payload(payload):
    value = policy.clean(payload if payload is not None else {})
    if isinstance(value, dict):
        value = {str(k): v for k, v in value.items()}
    elif not isinstance(value, (list, str, int, float, bool)) and value is not None:
        value = policy.scrub(str(value))
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = json.dumps(policy.scrub(str(value)), ensure_ascii=False)
    text = policy.scrub(text)
    if len(text) <= MAX_PAYLOAD:
        return text
    # Keep worst-case JSON escaping (including control characters) inside the size cap.
    source = text[:MAX_PAYLOAD]
    low, high, best = 0, len(source), None
    while low <= high:
        mid = (low + high) // 2
        candidate = json.dumps(dict(truncated=True, preview=policy.scrub(source[:mid])),
                               ensure_ascii=False, sort_keys=True)
        if len(candidate) <= MAX_PAYLOAD:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    if best is not None:
        return best
    minimal = json.dumps(dict(truncated=True, preview=""), ensure_ascii=False, sort_keys=True)
    return minimal if len(minimal) <= MAX_PAYLOAD else "{}"[:MAX_PAYLOAD]


def _row_dict(row):
    raw = row[7]
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        payload = raw
    return dict(seq=row[0], event_id=row[1], scope_id=row[2], run_id=row[3],
                job_id=row[4], task_id=row[5], kind=row[6], payload=payload,
                created_at=row[8])


def append_event(target, event_id="", kind=DEFAULT_KIND, scope_id="", run_id="",
                 job_id="", task_id="", payload=None, created_at=None):
    """Append one event idempotently; never overwrite a recorded terminal job state."""
    eid = str(event_id or "").strip() or "evt_" + uuid.uuid4().hex
    if policy.scrub(eid) != eid:
        eid = "evt_" + uuid.uuid4().hex
    name = str(kind or DEFAULT_KIND).strip().lower()
    if not _KIND.fullmatch(name):
        name = DEFAULT_KIND
    scope = str(scope_id or "")
    run = str(run_id or "")
    job = str(job_id or "")
    task = str(task_id or "")
    body = _clean_payload(payload)
    stamp = float(created_at if created_at is not None else time.time())

    def action(db):
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if job:
            from .history import removed
            if removed(db, "job", job):
                return dict(ok=False, ignored=True, reason="session_removed", seq=None)
        existing = db.execute("SELECT seq, scope_id FROM events WHERE event_id=?", (eid,)).fetchone()
        if existing:
            if (existing[1] or "") == scope:
                return dict(ok=True, event_id=eid, seq=existing[0], duplicate=True, ignored=False)
            # event_id is globally unique: another scope's row is never this scope's duplicate,
            # so refuse the write instead of leaking its seq and dropping our own event.
            return dict(ok=False, event_id=eid, seq=None, duplicate=False, ignored=True,
                        reason="scope_conflict")
        if job and not name.startswith("interaction_"):
            terminal = db.execute(
                "SELECT seq, kind FROM events WHERE job_id=? AND scope_id=? "
                "AND kind IN ('completed','failed','cancelled') ORDER BY seq LIMIT 1",
                (job, scope)).fetchone()
            if terminal:
                return dict(ok=True, event_id=eid, seq=None, duplicate=False, ignored=True,
                            reason="terminal_locked", terminal_kind=terminal[1])
        cursor = db.execute(
            "INSERT INTO events(event_id,scope_id,run_id,job_id,task_id,kind,payload,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (eid, scope, run, job, task, name, body, stamp))
        return dict(ok=True, event_id=eid, seq=cursor.lastrowid, duplicate=False, ignored=False)

    for attempt in range(len(_RETRY_DELAYS) + 1):
        if attempt:
            time.sleep(_RETRY_DELAYS[attempt - 1])
        try:
            return _with_db(target, action)
        except sqlite3.OperationalError as exc:
            if _busy_error(exc) and attempt < len(_RETRY_DELAYS):
                continue
            _note(f"{type(exc).__name__}: {exc}")
            return dict(ok=False, event_id=eid, seq=None, duplicate=False, ignored=False,
                        reason="write_failed", error=type(exc).__name__)
        except Exception as exc:
            _note(f"{type(exc).__name__}: {exc}")
            return dict(ok=False, event_id=eid, seq=None, duplicate=False, ignored=False,
                        reason="write_failed", error=type(exc).__name__)
    return dict(ok=False, event_id=eid, seq=None, duplicate=False, ignored=False,
                reason="write_failed", error="OperationalError")


def read_events(target, after_seq=0, limit=50, run_id="", job_id="", scope_id=""):
    """Read events with seq > after_seq in ascending order, strictly scoped."""
    try:
        after = max(0, int(after_seq or 0))
    except (TypeError, ValueError):
        after = 0
    try:
        size = max(1, min(200, int(limit or 50)))
    except (TypeError, ValueError):
        size = 50
    run = str(run_id or "")
    job = str(job_id or "")
    scope = str(scope_id or "")

    def action(db):
        clauses = ["seq > ?", "scope_id = ?"]
        args = [after, scope]
        if run:
            clauses.append("run_id = ?")
            args.append(run)
        if job:
            clauses.append("job_id = ?")
            args.append(job)
        where = " AND ".join(clauses)
        rows = db.execute(
            "SELECT seq,event_id,scope_id,run_id,job_id,task_id,kind,payload,created_at "
            f"FROM events WHERE {where} ORDER BY seq ASC LIMIT ?",
            (*args, size + 1)).fetchall()
        more = len(rows) > size
        rows = rows[:size]
        items = [_row_dict(r) for r in rows]
        next_seq = items[-1]["seq"] if items else after
        last = db.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE " + where,
                          tuple(args)).fetchone()[0]
        return dict(events=items, next_seq=next_seq, has_more=bool(more),
                    last_seq=max(int(last or 0), next_seq))

    try:
        return _with_db(target, action)
    except Exception as exc:
        _note(f"{type(exc).__name__}: {exc}")
        return dict(events=[], next_seq=after, has_more=False, last_seq=after,
                    error=type(exc).__name__)


def terminal_kinds(kinds):
    return {k for k in kinds if k in TERMINAL_KINDS}
