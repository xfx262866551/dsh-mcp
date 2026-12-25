"""Per-environment session index and Windows task locks."""
from contextlib import closing, contextmanager
import hashlib
import msvcrt
import sqlite3
import time

SCHEMA_VERSION = 3
CONNECT_TIMEOUT = 15.0
BUSY_TIMEOUT_MS = 15000


def _configure(db):
    """Apply connection pragmas; ignore engines/filesystems without WAL support."""
    try:
        db.execute(f"PRAGMA busy_timeout = {int(BUSY_TIMEOUT_MS)}")
    except sqlite3.Error:
        pass
    if not db.in_transaction:
        try:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
        except (sqlite3.Error, OSError):
            pass


def _ensure_unique_sessions(db):
    """Create the session id index only when no duplicate session ids exist."""
    counts = db.execute(
        "SELECT COUNT(*), COUNT(DISTINCT session_id) FROM tasks "
        "WHERE session_id IS NOT NULL AND session_id <> ''").fetchone()
    rows, distinct = counts[0], counts[1]
    if rows > distinct:
        repeated = db.execute(
            "SELECT COUNT(*) FROM (SELECT session_id FROM tasks "
            "WHERE session_id IS NOT NULL AND session_id <> '' "
            "GROUP BY session_id HAVING COUNT(*) > 1)").fetchone()[0]
        raise RuntimeError(
            f"Duplicate session_id values block the session index: {rows - distinct} extra row(s) "
            f"reuse {repeated} session_id value(s). One session may bind only one task, so remove "
            "the duplicate rows from tasks.sqlite and retry.")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS session_unique ON tasks(session_id)")


def _migrate_schema(db):
    """Create or upgrade the session schema and record PRAGMA user_version."""
    _configure(db)
    version = db.execute("PRAGMA user_version").fetchone()[0]
    # Older databases have no user_version row; the column check migrates them losslessly.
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
    db.execute("""CREATE TABLE IF NOT EXISTS events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id TEXT UNIQUE NOT NULL,
        scope_id TEXT NOT NULL DEFAULT '',
        run_id TEXT NOT NULL DEFAULT '',
        job_id TEXT NOT NULL DEFAULT '',
        task_id TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL,
        payload TEXT NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS events_run_seq ON events(run_id, seq)")
    db.execute("CREATE INDEX IF NOT EXISTS events_job_seq ON events(job_id, seq)")
    db.execute("CREATE INDEX IF NOT EXISTS events_scope_seq ON events(scope_id, seq)")
    db.execute("""CREATE TABLE IF NOT EXISTS interactions (
        interaction_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        status TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        cwd TEXT NOT NULL,
        job_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        run_id TEXT,
        prompt TEXT,
        options_json TEXT,
        response_json TEXT,
        decision TEXT,
        consumed INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        resolved_at REAL,
        reason TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS interactions_scope_status "
               "ON interactions(scope_id, status, expires_at)")
    db.execute("CREATE INDEX IF NOT EXISTS interactions_job "
               "ON interactions(job_id, status)")
    _ensure_unique_sessions(db)
    if version < SCHEMA_VERSION:
        db.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
    return version


@contextmanager
def index(store):
    store.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(store / "tasks.sqlite", timeout=CONNECT_TIMEOUT)) as db, db:
        db.row_factory = sqlite3.Row
        _configure(db)
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION:
            # Serialize first-open migration across simultaneous DSH workers.
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version < SCHEMA_VERSION:
                _migrate_schema(db)
        cutoff = time.time()-30*86400
        stale = db.execute("SELECT 1 FROM tasks WHERE archived=0 AND updated < ? LIMIT 1", (cutoff,)).fetchone()
        if stale:
            db.execute("UPDATE tasks SET archived=1 WHERE archived=0 AND updated < ?", (cutoff,))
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
