"""Per-environment session index and Windows task locks."""
from contextlib import closing, contextmanager
import hashlib
import msvcrt
import sqlite3
import time

@contextmanager
def index(store):
    store.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(store / "tasks.sqlite", timeout=5)) as db, db:
        # Serialize first-open migration across simultaneous DSH workers.
        db.execute("BEGIN IMMEDIATE")
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS tasks (
            cwd TEXT, task_id TEXT, session_id TEXT, managed INTEGER,
            updated REAL, turns INTEGER, archived INTEGER, PRIMARY KEY(cwd,task_id))""")
        columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
        if "session_root" not in columns:
            db.execute("ALTER TABLE tasks ADD COLUMN session_root TEXT NOT NULL DEFAULT ''")
        db.execute("""CREATE TABLE IF NOT EXISTS task_context (
            cwd TEXT, task_id TEXT, context_tokens INTEGER, peak_tokens INTEGER,
            status TEXT, step INTEGER, turn INTEGER, updated REAL,
            PRIMARY KEY(cwd,task_id))""")
        db.execute("CREATE TABLE IF NOT EXISTS bindings(session_id TEXT PRIMARY KEY, revision TEXT)")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS session_unique ON tasks(session_id)")
        db.execute("UPDATE tasks SET archived=1 WHERE archived=0 AND updated < ?", (time.time()-30*86400,))
        yield db


def read_context(db, cwd, task_id):
    row = db.execute("""SELECT context_tokens,peak_tokens,status,step,turn,updated
        FROM task_context WHERE cwd=? AND task_id=?""", (cwd, task_id)).fetchone()
    if not row:
        return None
    return dict(tokens=row[0], peak_tokens=row[1], status=row[2], step=row[3], turn=row[4], updated=row[5])


def write_context(db, cwd, task_id, state, updated=None):
    if not isinstance(state, dict):
        return
    db.execute("""INSERT INTO task_context
        (cwd,task_id,context_tokens,peak_tokens,status,step,turn,updated)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(cwd,task_id) DO UPDATE SET context_tokens=excluded.context_tokens,
        peak_tokens=excluded.peak_tokens,status=excluded.status,step=excluded.step,
        turn=excluded.turn,updated=excluded.updated""",
        (cwd, task_id, state.get("tokens"), state.get("peak_tokens"),
         state.get("status") or "unknown", state.get("step") or 0,
         state.get("turn") or 0, float(updated if updated is not None else time.time())))


def read_session_root(db, cwd, task_id):
    row = db.execute("SELECT session_root FROM tasks WHERE cwd=? AND task_id=?", (cwd, task_id)).fetchone()
    return (row[0] or "") if row else ""


def write_session_root(db, cwd, task_id, root):
    db.execute("UPDATE tasks SET session_root=? WHERE cwd=? AND task_id=?",
               (str(root or ""), cwd, task_id))


get_context = read_context
save_context = write_context
get_session_root = read_session_root
set_session_root = write_session_root


@contextmanager
def exclusive(store, namespace):
    locks = store / 'locks'
    locks.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(namespace.encode()).hexdigest()
    with (locks / name).open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise BlockingIOError("Task or session is already running") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
