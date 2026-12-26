"""Explicit, local-only maintenance of bridge-owned session history."""
from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time

from . import discovery, scheduler, sessions

STATES = ("active", "archived", "trashed", "purging")
TRANSITIONS = {"archive": ({0}, 1), "restore": ({1}, 0), "trash": ({0, 1}, 2),
               "recover": ({2}, 1), "purge": ({2, 3}, 3)}
_SECRET = secrets.token_bytes(32)


def reference(store, row, view, stamp=None):
    """Bind the UI selection to the original record, not its truncated display name."""
    when = str(int(time.time()) // 300 if stamp is None else stamp)
    fields = [row[k] for k in ("cwd", "task_id", "session_id", "updated", "archived", "session_root", "turns")]
    raw = json.dumps([str(store), view, when, fields]).encode()
    return when + "." + hmac.digest(_SECRET, raw, "sha256").hex()


def _digest(value):
    return hashlib.sha256(value.casefold().encode()).hexdigest()


def blocked(db, cwd, task, sid):
    if db.execute("SELECT 1 FROM tasks WHERE archived>=2 AND "
                  "((cwd=? AND task_id=?) OR session_id=? COLLATE NOCASE)", (cwd, task, sid)).fetchone():
        return True
    return bool(sid and removed(db, "session", sid))


def removed(db, kind, value):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_removed'").fetchone()
                and db.execute("SELECT 1 FROM history_removed WHERE kind=? AND digest=?",
                               (kind, _digest(value))).fetchone())


def _segment(value):
    # DSH escapes individual UTF-16 code units and collapses drive/path separators.
    data = value.encode("utf-16-le")
    units = (int.from_bytes(data[i:i+2], "little") for i in range(0, len(data), 2))
    return "".join(chr(n) if re.fullmatch(r"[A-Za-z0-9._-]", chr(n)) else f"~{n:04X}" for n in units)


def _project(cwd):
    readable = _segment(re.sub(r"[\\/:]+", "-", cwd)).lstrip("-") or "root"
    return "--" + readable[:251] + "--"


def _safe(path):
    if not discovery.local(path) or path.resolve() != path.absolute():
        raise ValueError("unsafe_path")
    return path


def files(store, row):
    """Never remove a root, project directory, arbitrary child or external session."""
    base = store / "sessions"
    root = Path(row["session_root"] or base)
    sid = row["session_id"]
    if (root != base and (root.parent != base or not re.fullmatch("[a-f0-9]{32}", root.name))):
        raise ValueError("unsafe_path")
    if not sid or sid in (".", "..") or sid.endswith((".", " ")):
        raise ValueError("unsafe_path")
    segment = _segment(sid)
    if re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", segment):
        raise ValueError("unsafe_path")
    project = _safe(root / _project(row["cwd"]))
    target = _safe(project / segment)
    result = []
    if target.exists():
        for path in target.iterdir():
            if not re.fullmatch(r"session\.v\d+\.jsonl(?:\.zstd)?", path.name):
                raise ValueError("unknown_file")
            result.append(path)
    for suffix in (".jsonl", ".jsonl.zstd"):
        legacy = _safe(project / (segment + suffix))
        if legacy.exists():
            result.append(legacy)
    for path in result:
        if not _safe(path).is_file() or path.stat().st_nlink != 1:
            raise ValueError("unsafe_path")
    return result


def expire_jobs(queue, cutoff):
    """Keep only the ownership link needed to remove events after queue retention."""
    where = "ts<? AND state NOT IN ('running','queued','cancelling','draining')"
    expired = queue.execute("SELECT id,data FROM jobs WHERE " + where, (cutoff,)).fetchall()
    if not expired:
        return
    queue.execute("CREATE TABLE IF NOT EXISTS history_owner(jid TEXT PRIMARY KEY, owner TEXT, protected INTEGER)")
    for jid, raw in expired:
        job = json.loads(raw)
        if job.get("session_id") and job.get("managed") and not job.get("temporary"):
            owner = _digest(job["cwd"] + "\0" + job["session_id"])
            protected = bool(job.get("worktree") or job.get("status") == "interrupted"
                             or any(root != job["cwd"] for root in job.get("roots", ())))
            queue.execute("INSERT OR REPLACE INTO history_owner VALUES(?,?,?)", (jid, owner, protected))
    queue.execute("DELETE FROM jobs WHERE " + where, (cutoff,))


def _related(queue, db, row, rules):
    sid, cwd, task = row["session_id"], row["cwd"], row["task_id"]
    ids = set()
    if queue.execute("SELECT 1 FROM sqlite_master WHERE name='history_owner'").fetchone():
        for jid, protected in queue.execute("SELECT jid,protected FROM history_owner WHERE owner=?",
                                            (_digest(cwd + "\0" + sid),)):
            if protected:
                raise ValueError("protected")
            ids.add(jid)
    for jid, state, raw in queue.execute("""SELECT id,state,data FROM jobs
            WHERE json_extract(data,'$.session_id')=? OR
            (json_extract(data,'$.task_id')=? AND json_extract(data,'$.cwd')=?)""", (sid, task, cwd)):
        job = json.loads(raw)
        same = job.get("cwd") == cwd and job.get("task_id") == task
        matches = job.get("session_id") == sid
        if not same and not matches:
            continue
        if state in scheduler._ACTIVE or (state == "interrupted" and not job.get("recovered_by")):
            raise ValueError("busy")
        if not matches:
            continue
        if (job.get("cwd") != cwd or not rules.accepts_row(job) or job.get("worktree")
                or job.get("temporary") or job.get("job_id") != jid):
            raise ValueError("protected")
        expected_scope = task.split(":", 2)[1] if task.startswith("ag1:") else ""
        if expected_scope != (job.get("scope_id") or ""):
            raise ValueError("protected")
        ids.add(jid)
    for item in db.execute("SELECT job_id,cwd,task_id FROM interactions WHERE "
                           "status='pending' OR (status='approved' AND consumed=0)"):
        if item[0] in ids or (Path(item[1]) == Path(cwd) and item[2] == task):
            raise ValueError("busy")
    for (raw,) in queue.execute("SELECT data FROM jobs WHERE state IN ('running','queued','cancelling','draining')"):
        if set(json.loads(raw).get("depends_on", ())).intersection(ids):
            raise ValueError("busy")
    return ids


def _purge(store, row, db, queue, ids):
    sid = row["session_id"]
    scope_id = row["task_id"].split(":", 2)[1] if row["task_id"].startswith("ag1:") else ""
    for jid in ids:
        if db.execute("SELECT 1 FROM events WHERE job_id=? AND scope_id<>?", (jid, scope_id)).fetchone():
            raise ValueError("protected")
        for tag, cwd in db.execute("SELECT scope_id,cwd FROM interactions WHERE job_id=?", (jid,)):
            if tag != scope_id or Path(cwd) != Path(row["cwd"]):
                raise ValueError("protected")
    paths = files(store, row)
    size = sum(p.stat().st_size for p in paths)
    # Durable intent precedes unlink. Keep job IDs for recovery across the two DB commits.
    db.execute("CREATE TABLE IF NOT EXISTS history_pending(sid TEXT, jid TEXT, PRIMARY KEY(sid,jid))")
    db.execute("CREATE TABLE IF NOT EXISTS history_removed(kind TEXT, digest TEXT, PRIMARY KEY(kind,digest))")
    db.executemany("INSERT OR IGNORE INTO history_pending VALUES(?,?)", [(sid, j) for j in ids])
    db.execute("UPDATE tasks SET archived=3 WHERE session_id=?", (sid,))
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    for path in paths:
        _safe(path).unlink()
    for (jid,) in db.execute("SELECT jid FROM history_pending WHERE sid=?", (sid,)).fetchall():
        queue.execute("DELETE FROM jobs WHERE id=? AND json_extract(data,'$.session_id')=?", (jid, sid))
        db.execute("DELETE FROM interactions WHERE job_id=?", (jid,))
        db.execute("DELETE FROM events WHERE job_id=?", (jid,))
        db.execute("INSERT OR IGNORE INTO history_removed VALUES('job',?)", (_digest(jid),))
    if queue.execute("SELECT 1 FROM sqlite_master WHERE name='history_owner'").fetchone():
        queue.execute("DELETE FROM history_owner WHERE owner=?", (_digest(row["cwd"] + "\0" + sid),))
    queue.commit()
    db.execute("DELETE FROM history_pending WHERE sid=?", (sid,))
    db.execute("DELETE FROM bindings WHERE session_id=?", (sid,))
    db.execute("DELETE FROM task_context WHERE cwd=? AND task_id=?", (row["cwd"], row["task_id"]))
    db.execute("DELETE FROM tasks WHERE session_id=?", (sid,))
    db.execute("INSERT OR IGNORE INTO history_removed VALUES('session',?)", (_digest(sid),))
    return size


def _change(store, rules, row, action, view, ref):
    cwd, task, sid = row["cwd"], row["task_id"], row["session_id"]
    allowed, target = TRANSITIONS[action]
    if not row["managed"] or not sid or row["archived"] not in allowed:
        raise ValueError("protected")
    _safe(store / "jobs.sqlite")
    _safe(store / "locks")
    path = _safe(store / "tasks.sqlite")
    with (sessions.exclusive(store, "task:" + cwd + "\0" + task),
          sessions.exclusive(store, "sid:" + sid),
          scheduler.journal(store) as queue,
          closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db):
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE")
        fresh = db.execute("SELECT * FROM tasks WHERE cwd=? AND task_id=?", (cwd, task)).fetchone()
        if (not fresh or not fresh["managed"] or not rules.accepts_row(dict(fresh))
                or reference(store, fresh, view, ref.split(".")[0]) != ref):
            raise ValueError("stale")
        if db.execute("SELECT count(*) FROM tasks WHERE session_id=? COLLATE NOCASE", (sid,)).fetchone()[0] != 1:
            raise ValueError("protected")
        ids = _related(queue, db, fresh, rules)
        if action == "purge":
            return _purge(store, fresh, db, queue, ids)
        db.execute("UPDATE tasks SET archived=?,updated=? WHERE session_id=?", (target, time.time(), sid))
        return 0


def apply(store, rules, body, *, task="", folder=None, tag="", plugin=False, view=""):
    from .dashboard import records, selection
    wanted = selection(rules, task, folder, tag, plugin)
    action, refs = body.get("action"), body.get("refs")
    if (not isinstance(action, str) or action not in TRANSITIONS or body.get("confirmed") is not True
            or (action == "purge" and body.get("phrase") != "永久删除")
            or not isinstance(refs, list) or not 1 <= len(refs) <= 500
            or not all(isinstance(r, str) for r in refs) or len(set(refs)) != len(refs)):
        raise ValueError("confirmation")
    now = int(time.time()) // 300
    stamps = {str(now), str(now - 1)}
    selected = set(refs)
    targets = {}
    for row, _ in records(store, "tasks", wanted, tag):
        if ((folder and (plugin or task) and Path(row["cwd"]).resolve() != folder)
                or not rules.accepts_row(row) or not row["managed"]):
            continue
        for stamp in stamps:
            ref = reference(store, row, view, stamp)
            if ref in selected:
                targets[ref] = row
    errors, count, size = [], 0, 0
    for ref in refs:
        if ref not in targets:
            errors.append("stale")
            continue
        try:
            size += _change(store, rules, targets[ref], action, view, ref)
            count += 1
        except BlockingIOError:
            errors.append("busy")
        except ValueError as exc:
            errors.append(str(exc) if str(exc) in ("busy", "protected", "stale", "unknown_file", "unsafe_path") else "invalid")
        except (OSError, sqlite3.Error):
            errors.append("unavailable")
    return dict(ok=not errors, changed=count, deleted_bytes=size, errors=errors)
