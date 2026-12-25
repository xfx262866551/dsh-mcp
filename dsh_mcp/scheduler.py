"""SQLite job queue, dependency claims and process liveness."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
import time

import psutil

_LIMIT = 3
_ACTIVE = ("queued", "running", "cancelling", "draining")
_OWNER = [os.getpid(), psutil.Process().create_time()]


def _alive(pair):
    if not pair:
        return False
    try:
        return psutil.Process(pair[0]).create_time() == pair[1]
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


@contextmanager
def journal(store):
    store.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(store / "jobs.sqlite", timeout=8)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, state TEXT, ts REAL, data TEXT)")
        for jid, raw in db.execute("SELECT id,data FROM jobs WHERE state IN ('queued','running','cancelling','draining')").fetchall():
            row = json.loads(raw)
            if not _alive(row["owner"]):
                if _alive(row.get("child")):
                    row["status"] = "draining"
                else:
                    row.update(status="interrupted", finished_at=time.time())
                _save(db,row)
        yield db


def _save(db,row):
    db.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?,?)",
               (row["job_id"],row["status"],row.get("finished_at",row["started_at"]),json.dumps(row)))


def _read(db,jid):
    data = db.execute("SELECT data FROM jobs WHERE id=?",(jid,)).fetchone()
    return json.loads(data[0]) if data else None


def _overlap(a,b):
    if a["desktop"] and b["desktop"]:
        return True
    if (a["task_id"] and a["task_id"]==b["task_id"] and a["cwd"]==b["cwd"]) or (
            a.get("session_id") and a["session_id"]==b.get("session_id")):
        return True
    if a.get("worktree") and b.get("worktree"):
        return Path(a["worktree"]["path"]) == Path(b["worktree"]["path"])
    if a["readonly"] and b["readonly"]:
        return False
    return any(x==y or x in y.parents or y in x.parents
               for x in map(Path,a["roots"]) for y in map(Path,b["roots"]))


def claim(store, jid):
    with journal(store) as db:
        row = _read(db,jid)
        if row["status"]=="cancelling":
            return "cancelled"
        for dependency in row["depends_on"]:
            dep = _read(db,dependency)
            if not dep or dep["status"] not in ("completed",*_ACTIVE):
                return "dependency_failed"
            if dep["status"]!="completed":
                return "queued"
        running = [json.loads(v) for v, in db.execute(
            "SELECT data FROM jobs WHERE state IN ('running','cancelling','draining')")]
        if len(running)>=_LIMIT or any(_overlap(row,other) for other in running):
            return "queued"
        row.update(status="running",run_at=time.time())
        _save(db,row)
        return "running"
