"""Persistent approval and question round-trip state machine.

Adapted from the MIT design in google-q-dot/dsh-mcp-bridge commit
427a3e6a09a44d45fa2dc050119d4a79240129d7.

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

Local semantics (scope/cwd isolation, single-use approvals, expiration and
event linkage) are implemented here; the SQLite table lives in tasks.sqlite and
is migrated by sessions.py."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3
import time
import uuid

from . import events, policy, sessions

KINDS = ("approval", "question")
STATUSES = ("pending", "approved", "denied", "answered", "expired", "cancelled")
APPROVAL_DECISIONS = ("approve", "deny")
QUESTION_DECISIONS = ("answer", "cancel")
MAX_PROMPT = 2000
MAX_ANSWER = 2000

_COLUMNS = (
    "interaction_id", "kind", "status", "scope_id", "cwd", "job_id",
    "task_id", "run_id", "prompt", "options_json", "response_json",
    "decision", "consumed", "created_at", "expires_at", "resolved_at", "reason",
)
_SELECT = "SELECT " + ", ".join(_COLUMNS) + " FROM interactions "

_EVENT_KIND = {
    "pending": "interaction_pending",
    "approved": "interaction_approved",
    "denied": "interaction_denied",
    "answered": "interaction_answered",
    "expired": "interaction_expired",
    "cancelled": "interaction_cancelled",
}

_RETRY_DELAYS = (0.05, 0.15, 0.3)


def _finite(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _busy_error(exc):
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def _retry_store(call, fallback):
    """Retry transient SQLite lock contention and never raise to the caller."""
    error = None
    for attempt in range(len(_RETRY_DELAYS) + 1):
        if attempt:
            time.sleep(_RETRY_DELAYS[attempt - 1])
        try:
            return call()
        except sqlite3.OperationalError as exc:
            error = exc
            if not _busy_error(exc) or attempt >= len(_RETRY_DELAYS):
                break
        except sqlite3.Error as exc:
            error = exc
            break
    reason = "store_busy" if error is not None and _busy_error(error) else "store_error"
    return fallback(reason, error)


def _norm_cwd(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("cwd must be a non-empty path string")
    return os.path.normcase(os.path.abspath(value))


def _scrub(text, limit=MAX_PROMPT):
    value = policy.scrub(str(text if text is not None else ""))
    if len(value) > limit:
        value = value[:limit]
    return value


def _clean_json(value):
    if value is None:
        return None
    cleaned = policy.clean(value)
    try:
        text = json.dumps(cleaned, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = json.dumps(policy.scrub(str(cleaned)), ensure_ascii=False)
    return policy.scrub(text)


def _load_json(text, default=None):
    if text is None or text == "":
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _row(record):
    if record is None:
        return None
    data = dict(zip(_COLUMNS, tuple(record)))
    view = {k: v for k, v in data.items() if k not in ("options_json", "response_json")}
    view["options"] = _load_json(data["options_json"], None)
    view["response"] = _load_json(data["response_json"], None)
    view["consumed"] = bool(data["consumed"])
    return view


def _select(db, interaction_id):
    record = db.execute(_SELECT + "WHERE interaction_id=?", (interaction_id,)).fetchone()
    return _row(record)


def _emit(db, interaction, status, payload=None, created_at=None):
    stamp = _finite(created_at if created_at is not None else time.time(), "created_at")
    body = dict(interaction_id=interaction["interaction_id"],
                kind=interaction["kind"], status=status,
                cwd=interaction["cwd"], job_id=interaction["job_id"],
                task_id=interaction["task_id"])
    if payload:
        body.update(payload)
    event_id = f"{interaction['interaction_id']}:{status}"
    try:
        return events.append_event(
            db, event_id=event_id, kind=_EVENT_KIND[status],
            scope_id=interaction["scope_id"], run_id=interaction["run_id"] or "",
            job_id=interaction["job_id"], task_id=interaction["task_id"],
            payload=body, created_at=stamp)
    except Exception:
        # Event linkage is diagnostic; it must never block the state transition.
        return dict(ok=False, event_id=event_id, ignored=False, reason="write_failed")


@contextmanager
def _store(target, immediate=True):
    """Yield a connection inside a transaction; sessions.index already holds one."""
    if isinstance(target, sqlite3.Connection):
        db = target
        started = False
        if immediate and not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
            started = True
        try:
            yield db
        except BaseException:
            if started:
                db.rollback()
            raise
        else:
            if started:
                db.commit()
        return
    with sessions.index(Path(target)) as db:
        started = False
        if immediate and not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
            started = True
        try:
            yield db
        except BaseException:
            if started and db.in_transaction:
                db.rollback()
            raise
        else:
            if started and db.in_transaction:
                db.commit()


def _fail(reason, interaction_id="", **extra):
    result = dict(ok=False, reason=reason, interaction_id=interaction_id)
    result.update(extra)
    return result


def create_interaction(target, kind, scope_id, cwd, job_id, task_id, prompt,
                       ttl_sec=300, options=None, run_id="", interaction_id="", now=None):
    """Persist a pending approval or question and emit interaction_pending."""
    name = str(kind or "").strip().lower()
    if name not in KINDS:
        return _fail("invalid_kind", kind=name)
    try:
        ttl = float(ttl_sec)
    except (TypeError, ValueError):
        return _fail("invalid_ttl")
    if not math.isfinite(ttl):
        raise ValueError("ttl_sec must be a finite number")
    if not ttl > 0:
        return _fail("invalid_ttl")
    stamp = _finite(now if now is not None else time.time(), "now")
    iid = str(interaction_id or "").strip() or "int_" + uuid.uuid4().hex
    scope = str(scope_id or "")
    job = str(job_id or "")
    task = str(task_id or "")
    run = str(run_id or "")
    normalized_cwd = _norm_cwd(cwd)
    safe_prompt = _scrub(prompt)
    options_json = _clean_json(options) if options is not None else None
    expires_at = stamp + ttl

    def action(db):
        from .history import removed
        if job and removed(db, "job", job):
            return _fail("session_removed", iid)
        existing = db.execute("SELECT 1 FROM interactions WHERE interaction_id=?", (iid,)).fetchone()
        if existing:
            return _fail("duplicate", iid, status="pending")
        db.execute(
            "INSERT INTO interactions(interaction_id,kind,status,scope_id,cwd,job_id,"
            "task_id,run_id,prompt,options_json,consumed,created_at,expires_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,0,?,?)",
            (iid, name, "pending", scope, normalized_cwd, job, task, run,
             safe_prompt, options_json, stamp, expires_at))
        record = dict(interaction_id=iid, kind=name, status="pending", scope_id=scope,
                      cwd=normalized_cwd, job_id=job, task_id=task, run_id=run,
                      prompt=safe_prompt, options=options)
        event = _emit(db, record, "pending",
                      payload=dict(prompt=safe_prompt, options=options, expires_at=expires_at),
                      created_at=stamp)
        saved = _select(db, iid)
        result = dict(ok=True, status="pending", expires_at=expires_at, created_at=stamp,
                      event=event)
        if saved:
            result.update(saved)
        return result

    def execute():
        try:
            with _store(target) as db:
                return action(db)
        except sqlite3.IntegrityError as exc:
            return _fail("duplicate", iid, error=type(exc).__name__)

    def fallback(reason, error):
        return _fail(reason, iid, error=type(error).__name__ if error is not None else "")

    return _retry_store(execute, fallback)


def list_pending(target, scope_id, cwd="", job_id="", now=None):
    """Expire stale pending rows atomically and list still-pending interactions."""
    stamp = _finite(now if now is not None else time.time(), "now")
    scope = str(scope_id or "")
    job = str(job_id or "")
    normalized_cwd = _norm_cwd(cwd) if cwd not in (None, "") else ""
    clauses = ["scope_id=?", "status='pending'", "expires_at <= ?"]
    args = [scope, stamp]
    if normalized_cwd:
        clauses.append("cwd=?")
        args.append(normalized_cwd)
    if job:
        clauses.append("job_id=?")
        args.append(job)
    stale_rows = []

    def action(db):
        rows = db.execute(
            _SELECT + "WHERE " + " AND ".join(clauses) + " ORDER BY created_at, interaction_id",
            tuple(args)).fetchall()
        expired_ids = []
        for raw in rows:
            record = _row(raw)
            cursor = db.execute(
                "UPDATE interactions SET status='expired', resolved_at=?, reason='expired' "
                "WHERE interaction_id=? AND status='pending' AND expires_at <= ?",
                (stamp, record["interaction_id"], stamp))
            if cursor.rowcount == 1:
                expired_ids.append(record["interaction_id"])
                _emit(db, record, "expired",
                      payload=dict(reason="expired", expires_at=record["expires_at"]),
                      created_at=stamp)
        stale_rows.extend(expired_ids)

        pending_clauses = ["scope_id=?", "status='pending'", "expires_at > ?"]
        pending_args = [scope, stamp]
        if normalized_cwd:
            pending_clauses.append("cwd=?")
            pending_args.append(normalized_cwd)
        if job:
            pending_clauses.append("job_id=?")
            pending_args.append(job)
        pending = db.execute(
            _SELECT + "WHERE " + " AND ".join(pending_clauses) +
            " ORDER BY created_at, interaction_id", tuple(pending_args)).fetchall()
        items = [_row(r) for r in pending]
        return dict(ok=True, interactions=items, expired=list(expired_ids), count=len(items))

    def execute():
        with _store(target) as db:
            return action(db)

    def fallback(reason, error):
        return dict(ok=False, interactions=[], expired=[], count=0, reason=reason,
                    error=type(error).__name__ if error is not None else "")

    return _retry_store(execute, fallback)


def respond_interaction(target, interaction_id, scope_id, cwd, decision,
                        answer=None, now=None, job_id=""):
    """Atomically record an approval/question response with strict scope/job checks.

    Scope or cwd mismatches answer not_found without leaking target state; an
    empty job_id is invalid_input and a mismatched job_id is job_mismatch.
    """
    stamp = _finite(now if now is not None else time.time(), "now")
    iid = str(interaction_id or "")
    scope = str(scope_id or "")
    normalized_cwd = _norm_cwd(cwd)
    job = str(job_id or "")
    choice = str(decision or "").strip().lower()

    def action(db):
        record = _select(db, iid)
        if record is None:
            return _fail("not_found", iid)
        if record["scope_id"] != scope or record["cwd"] != normalized_cwd:
            return _fail("not_found", iid)
        if not job:
            return _fail("invalid_input", iid, error="job_id is required")
        if record["job_id"] != job:
            return _fail("job_mismatch", iid)
        if record["status"] != "pending":
            return _fail("already_resolved", iid, status=record["status"],
                         decision=record["decision"], response=record["response"])
        if stamp >= record["expires_at"]:
            cursor = db.execute(
                "UPDATE interactions SET status='expired', resolved_at=?, reason='expired' "
                "WHERE interaction_id=? AND status='pending'", (stamp, iid))
            if cursor.rowcount == 1:
                _emit(db, record, "expired",
                      payload=dict(reason="expired", expires_at=record["expires_at"]),
                      created_at=stamp)
            return _fail("expired", iid, status="expired")

        if record["kind"] == "approval":
            if choice not in APPROVAL_DECISIONS:
                return _fail("invalid_decision", iid, status="pending")
            new_status = "approved" if choice == "approve" else "denied"
            response_json = None
            decision = choice
            reason = "approved" if new_status == "approved" else "denied"
        else:
            if choice not in QUESTION_DECISIONS:
                return _fail("invalid_decision", iid, status="pending")
            if choice == "answer":
                if answer is None or not str(answer).strip():
                    return _fail("invalid_answer", iid, status="pending")
                safe_answer = _scrub(answer, MAX_ANSWER)
                new_status = "answered"
                decision = "answer"
                response_json = json.dumps(dict(answer=safe_answer), ensure_ascii=False,
                                           sort_keys=True)
                reason = "answered"
            else:
                new_status = "cancelled"
                decision = "cancel"
                response_json = None
                reason = "cancelled"

        cursor = db.execute(
            "UPDATE interactions SET status=?, decision=?, response_json=?, "
            "resolved_at=?, reason=? WHERE interaction_id=? AND status='pending'",
            (new_status, decision, response_json, stamp, reason, iid))
        if cursor.rowcount != 1:
            current = _select(db, iid)
            return _fail("already_resolved", iid,
                         status=current["status"] if current else "")
        response = _load_json(response_json, None)
        event = _emit(db, record, new_status,
                      payload=dict(decision=decision, response=response, reason=reason),
                      created_at=stamp)
        return dict(ok=True, interaction_id=iid, status=new_status, decision=decision,
                    response=response, resolved_at=stamp, reason=reason, event=event,
                    kind=record["kind"], scope_id=record["scope_id"], cwd=record["cwd"],
                    job_id=record["job_id"], task_id=record["task_id"])

    def execute():
        with _store(target) as db:
            return action(db)

    def fallback(reason, error):
        return _fail(reason, iid, error=type(error).__name__ if error is not None else "")

    return _retry_store(execute, fallback)


def cancel_interactions(target, job_id="", scope_id="", reason="job_cancelled", now=None,
                        allow_all_scopes=False, cancel_all=False):
    """Cancel every pending interaction belonging to a job inside one scope.

    An empty scope_id is rejected unless allow_all_scopes=True is passed explicitly.
    An empty job_id is rejected unless cancel_all=True is passed explicitly, so a
    scope's pending records cannot be wiped by an omitted job_id by accident.
    """
    scope = str(scope_id or "")
    if not scope and not allow_all_scopes:
        raise ValueError("scope_id is required to cancel interactions")
    job = str(job_id or "")
    if not job and not cancel_all:
        raise ValueError("job_id is required unless cancel_all=True")
    stamp = _finite(now if now is not None else time.time(), "now")
    label = policy.scrub(str(reason or "job_cancelled"))
    clauses = ["status='pending'"] if cancel_all else ["job_id=?", "status='pending'"]
    args = [] if cancel_all else [job]
    if scope:
        clauses.append("scope_id=?")
        args.append(scope)

    def action(db):
        rows = db.execute(
            _SELECT + "WHERE " + " AND ".join(clauses) + " ORDER BY created_at, interaction_id",
            tuple(args)).fetchall()
        cancelled = []
        for raw in rows:
            record = _row(raw)
            cursor = db.execute(
                "UPDATE interactions SET status='cancelled', resolved_at=?, decision=?, reason=? "
                "WHERE interaction_id=? AND status='pending'",
                (stamp, "cancel", label, record["interaction_id"]))
            if cursor.rowcount == 1:
                cancelled.append(record["interaction_id"])
                _emit(db, record, "cancelled",
                      payload=dict(decision="cancel", reason=label), created_at=stamp)
        return dict(ok=True, cancelled=cancelled, count=len(cancelled))

    def execute():
        with _store(target) as db:
            return action(db)

    def fallback(reason, error):
        return dict(ok=False, cancelled=[], count=0, reason=reason,
                    error=type(error).__name__ if error is not None else "")

    return _retry_store(execute, fallback)


def consume_approval(target, interaction_id, scope_id, cwd, job_id, now=None):
    """Consume an approval once for the matching scope, cwd and job before expiry."""
    iid = str(interaction_id or "")
    scope = str(scope_id or "")
    normalized_cwd = _norm_cwd(cwd)
    job = str(job_id or "")
    stamp = _finite(now if now is not None else time.time(), "now")

    def action(db):
        record = _select(db, iid)
        if record is None:
            return _fail("not_found", iid, consumed=False)
        if record["scope_id"] != scope or record["cwd"] != normalized_cwd:
            return _fail("not_found", iid, consumed=False)
        if not job or record["job_id"] != job:
            return _fail("job_mismatch", iid, consumed=False)
        if record["status"] == "approved" and not record["consumed"] and stamp >= record["expires_at"]:
            cursor = db.execute(
                "UPDATE interactions SET status='expired', resolved_at=?, reason='expired' "
                "WHERE interaction_id=? AND status='approved' AND consumed=0",
                (stamp, iid))
            if cursor.rowcount == 1:
                _emit(db, record, "expired",
                      payload=dict(reason="expired", expires_at=record["expires_at"]),
                      created_at=stamp)
            return _fail("expired", iid, status="expired", consumed=False)
        if record["status"] != "approved":
            return _fail("not_approved", iid, status=record["status"], consumed=False)
        if record["consumed"]:
            return _fail("already_consumed", iid, status=record["status"], consumed=True)
        cursor = db.execute(
            "UPDATE interactions SET consumed=1 WHERE interaction_id=? AND scope_id=? "
            "AND cwd=? AND job_id=? AND kind='approval' AND status='approved' AND consumed=0",
            (iid, scope, normalized_cwd, job))
        if cursor.rowcount != 1:
            return _fail("consume_failed", iid, status=record["status"], consumed=False)
        audit_payload = dict(interaction_id=iid, kind="approval", status="approved",
                             decision=record["decision"], consumed=True,
                             job_id=job, cwd=normalized_cwd)
        try:
            event = events.append_event(
                db, event_id=f"{iid}:consumed", kind="interaction_consumed",
                scope_id=scope, run_id=record["run_id"] or "", job_id=job,
                task_id=record["task_id"], payload=audit_payload, created_at=stamp)
        except Exception:
            event = dict(ok=False, reason="write_failed")
        return dict(ok=True, interaction_id=iid, consumed=True, status="approved",
                    consumed_at=stamp, event=event)

    def execute():
        with _store(target) as db:
            return action(db)

    def fallback(reason, error):
        return _fail(reason, iid, consumed=False,
                     error=type(error).__name__ if error is not None else "")

    return _retry_store(execute, fallback)
