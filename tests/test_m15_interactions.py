"""M15.4 persistent approval and question round-trip state machine tests."""
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from dsh_mcp import events, interactions, scope, sessions

SECRET = "sk-" + "q" * 28


def bump(counter):
    with open(counter, "ab") as handle:
        handle.write(b"x")


def writes(counter):
    path = Path(counter)
    return path.stat().st_size if path.exists() else 0


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.store.mkdir()

    def legacy_db(self, version):
        db = sqlite3.connect(self.store / "tasks.sqlite")
        db.execute("""CREATE TABLE tasks (cwd TEXT, task_id TEXT, session_id TEXT, managed INTEGER,
            updated REAL, turns INTEGER, archived INTEGER, PRIMARY KEY(cwd,task_id))""")
        if version >= 1:
            db.execute("ALTER TABLE tasks ADD COLUMN session_root TEXT NOT NULL DEFAULT ''")
        db.execute("INSERT INTO tasks (cwd,task_id,session_id,managed,updated,turns,archived) "
                   "VALUES(?,?,?,?,?,?,?)", ("E:\\proj", "old", "sid-old", 1, 10.0, 2, 0))
        db.execute("CREATE TABLE bindings(session_id TEXT PRIMARY KEY, revision TEXT)")
        if version >= 2:
            db.execute("""CREATE TABLE task_context (
                cwd TEXT, task_id TEXT, context_tokens INTEGER, peak_tokens INTEGER,
                status TEXT, step INTEGER, turn INTEGER, updated REAL,
                PRIMARY KEY(cwd,task_id))""")
            db.execute("INSERT INTO task_context VALUES(?,?,?,?,?,?,?,?)",
                       ("E:\\proj", "old", 120, 300, "reported", 4, 2, 11.0))
            db.execute("""CREATE TABLE events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                scope_id TEXT NOT NULL DEFAULT '',
                run_id TEXT NOT NULL DEFAULT '',
                job_id TEXT NOT NULL DEFAULT '',
                task_id TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL,
                payload TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL)""")
            db.execute("INSERT INTO events(event_id,scope_id,run_id,job_id,task_id,kind,payload,created_at) "
                       "VALUES(?,?,?,?,?,?,?,?)",
                       ("legacy-evt", "scope-old", "run-old", "job-old", "old", "progress",
                        json.dumps(dict(n=1)), 12.0))
        if version:
            db.execute(f"PRAGMA user_version = {int(version)}")
        db.commit()
        db.close()

    def check_upgraded(self, version):
        for _ in range(2):
            with sessions.index(self.store) as db:
                self.assertEqual(sessions.SCHEMA_VERSION, 3)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertTrue({"tasks", "task_context", "bindings", "events", "interactions"} <= tables)
                cols = {r[1] for r in db.execute("PRAGMA table_info(interactions)")}
                expected = {"interaction_id", "kind", "status", "scope_id", "cwd", "job_id",
                            "task_id", "run_id", "prompt", "options_json", "response_json",
                            "decision", "consumed", "created_at", "expires_at", "resolved_at", "reason"}
                self.assertEqual(cols, expected)
                indexes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
                self.assertTrue({"interactions_scope_status", "interactions_job"} <= indexes, indexes)
                row = db.execute("SELECT session_id,turns FROM tasks WHERE task_id='old'").fetchone()
                self.assertEqual(tuple(row), ("sid-old", 2))
                if version >= 2:
                    ctx = db.execute("SELECT context_tokens FROM task_context WHERE task_id='old'").fetchone()
                    self.assertEqual(ctx[0], 120)
                    old = db.execute("SELECT kind,payload FROM events WHERE event_id='legacy-evt'").fetchone()
                    self.assertEqual(old[0], "progress")
                    self.assertEqual(json.loads(old[1]), dict(n=1))
        tag = scope.scope_id("chat", str(self.root))
        result = interactions.create_interaction(
            self.store, "approval", tag, str(self.root), "job-mig", "task-old",
            "migration smoke", now=1000.0)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "pending")
        with sessions.index(self.store) as db:
            count = db.execute("SELECT COUNT(*) FROM interactions").fetchone()[0]
            self.assertEqual(count, 1)
            if version >= 2:
                events_count = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
                self.assertGreaterEqual(events_count, 2)

    def test_v0_database_upgrades_losslessly(self):
        self.legacy_db(0)
        self.check_upgraded(0)

    def test_v1_database_upgrades_losslessly(self):
        self.legacy_db(1)
        self.check_upgraded(1)

    def test_v2_database_upgrades_losslessly(self):
        self.legacy_db(2)
        self.check_upgraded(2)

    def test_schema_uses_wal_and_busy_timeout(self):
        self.legacy_db(2)
        with sessions.index(self.store) as db:
            self.assertEqual(str(db.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "wal")
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 15000)


class InteractionTestCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.project = self.root / "project-a"
        self.other_project = self.root / "project-b"
        self.project.mkdir()
        self.other_project.mkdir()
        self.tag = scope.scope_id("chat", str(self.project))
        self.other_tag = scope.scope_id("chat", str(self.other_project))
        self.counter = self.root / "writes.bin"

    def create(self, kind="approval", job="job-1", scope_id=None, cwd=None,
               prompt="deploy release", ttl=300, now=1000.0, options=None):
        return interactions.create_interaction(
            self.store, kind, scope_id or self.tag, cwd or str(self.project),
            job, "task-1", prompt, ttl_sec=ttl, options=options, run_id="run-1", now=now)

    def respond(self, iid, decision, scope_id=None, cwd=None, answer=None, now=1005.0,
                job_id=None):
        if job_id is None:
            row = self.raw_row(iid)
            job_id = row["job_id"] if row else "job-missing"
        return interactions.respond_interaction(
            self.store, iid, scope_id or self.tag, cwd or str(self.project),
            decision, answer=answer, now=now, job_id=job_id)

    def attempt_write(self, iid, scope_id=None, cwd=None, job="job-1", now=1006.0):
        result = interactions.consume_approval(
            self.store, iid, scope_id or self.tag, cwd or str(self.project), job, now=now)
        if result.get("ok"):
            bump(self.counter)
        return result

    def event_kinds(self, scope_id=None):
        page = events.read_events(self.store, scope_id=scope_id or self.tag, limit=200)
        return [e["kind"] for e in page["events"]]

    def raw_row(self, iid):
        with sessions.index(self.store) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM interactions WHERE interaction_id=?", (iid,)).fetchone()
        return dict(row) if row else None


class ApprovalFlowTests(InteractionTestCase):
    def test_approve_single_use_writes_once(self):
        created = self.create()
        self.assertTrue(created["ok"], created)
        iid = created["interaction_id"]
        listed = interactions.list_pending(self.store, self.tag, now=1001.0)
        self.assertTrue(listed["ok"], listed)
        self.assertEqual([x["interaction_id"] for x in listed["interactions"]], [iid])
        self.assertIn("interaction_pending", self.event_kinds())

        approved = self.respond(iid, "approve", now=1002.0)
        self.assertTrue(approved["ok"], approved)
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["decision"], "approve")
        self.assertIn("interaction_approved", self.event_kinds())
        listed = interactions.list_pending(self.store, self.tag, now=1003.0)
        self.assertEqual(listed["interactions"], [])

        duplicate = self.respond(iid, "deny", now=1004.0)
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["reason"], "already_resolved")
        self.assertEqual(duplicate["status"], "approved")
        row = self.raw_row(iid)
        self.assertEqual((row["status"], row["decision"]), ("approved", "approve"))

        first = self.attempt_write(iid)
        second = self.attempt_write(iid)
        self.assertTrue(first["ok"], first)
        self.assertFalse(second["ok"], second)
        self.assertEqual(second["reason"], "already_consumed")
        self.assertEqual(writes(self.counter), 1)
        self.assertEqual(self.raw_row(iid)["consumed"], 1)

    def test_concurrent_consume_writes_once(self):
        iid = self.create(job="job-concurrent")["interaction_id"]
        self.assertTrue(self.respond(iid, "approve", now=1002.0)["ok"])
        barrier = threading.Barrier(2)
        results = []
        errors = []
        lock = threading.Lock()

        def worker():
            try:
                barrier.wait(timeout=5)
                result = self.attempt_write(iid, job="job-concurrent")
                with lock:
                    results.append(result)
            except Exception as exc:  # pragma: no cover - surfaced by assertion below
                with lock:
                    errors.append(repr(exc))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(sum(1 for r in results if r.get("ok")), 1, results)
        self.assertEqual(writes(self.counter), 1)

    def test_deny_and_invalid_decision_block_write(self):
        iid = self.create(job="job-deny")["interaction_id"]
        invalid = self.respond(iid, "skip", now=1002.0)
        self.assertFalse(invalid["ok"])
        self.assertEqual(invalid["reason"], "invalid_decision")
        self.assertEqual(self.raw_row(iid)["status"], "pending")

        denied = self.respond(iid, "deny", now=1003.0)
        self.assertTrue(denied["ok"], denied)
        self.assertEqual(denied["status"], "denied")
        self.assertIn("interaction_denied", self.event_kinds())
        write = self.attempt_write(iid, job="job-deny")
        self.assertFalse(write["ok"])
        self.assertEqual(write["reason"], "not_approved")
        self.assertEqual(writes(self.counter), 0)
        duplicate = self.respond(iid, "approve", now=1004.0)
        self.assertEqual(duplicate["reason"], "already_resolved")
        self.assertEqual(duplicate["status"], "denied")
        self.assertEqual(self.raw_row(iid)["decision"], "deny")
        self.assertEqual(writes(self.counter), 0)

    def test_expiration_blocks_write_and_list_pending_auto_expires(self):
        expired_id = self.create(job="job-exp", ttl=10, now=1000.0)["interaction_id"]
        late = self.respond(expired_id, "approve", now=1010.0)
        self.assertFalse(late["ok"])
        self.assertEqual(late["reason"], "expired")
        self.assertEqual(late["status"], "expired")
        self.assertIn("interaction_expired", self.event_kinds())
        row = self.raw_row(expired_id)
        self.assertEqual(row["status"], "expired")
        self.assertEqual(row["resolved_at"], 1010.0)
        again = self.respond(expired_id, "approve", now=1011.0)
        self.assertEqual(again["reason"], "already_resolved")
        self.assertEqual(again["status"], "expired")
        write = self.attempt_write(expired_id, job="job-exp")
        self.assertFalse(write["ok"])
        self.assertEqual(writes(self.counter), 0)

        stale_id = self.create(kind="question", job="job-stale", ttl=5, now=1000.0)["interaction_id"]
        fresh_id = self.create(job="job-fresh", ttl=100, now=1000.0)["interaction_id"]
        listed = interactions.list_pending(self.store, self.tag, now=1006.0)
        self.assertTrue(listed["ok"], listed)
        self.assertEqual([x["interaction_id"] for x in listed["interactions"]], [fresh_id])
        self.assertIn(stale_id, listed["expired"])
        self.assertEqual(self.raw_row(stale_id)["status"], "expired")
        expired_events = self.event_kinds().count("interaction_expired")
        second = interactions.list_pending(self.store, self.tag, now=1007.0)
        self.assertEqual(second["expired"], [])
        self.assertEqual(self.event_kinds().count("interaction_expired"), expired_events)
        other = interactions.list_pending(self.store, self.other_tag, now=1007.0)
        self.assertEqual(other["interactions"], [])

    def test_cancel_interactions_blocks_write(self):
        job_id = "job-cancel"
        first = self.create(job=job_id)["interaction_id"]
        second = self.create(kind="question", job=job_id)["interaction_id"]
        untouched = self.create(job="job-keep")["interaction_id"]
        result = interactions.cancel_interactions(
            self.store, job_id, scope_id=self.tag, reason="job_cancelled", now=1050.0)
        self.assertTrue(result["ok"], result)
        self.assertEqual(set(result["cancelled"]), {first, second})
        self.assertEqual(result["count"], 2)
        self.assertEqual(self.event_kinds().count("interaction_cancelled"), 2)
        self.assertEqual(self.raw_row(first)["status"], "cancelled")
        self.assertEqual(self.raw_row(first)["reason"], "job_cancelled")
        self.assertEqual(self.raw_row(untouched)["status"], "pending")
        response = self.respond(first, "approve", now=1051.0)
        self.assertEqual(response["reason"], "already_resolved")
        self.assertEqual(response["status"], "cancelled")
        write = self.attempt_write(first, job=job_id)
        self.assertFalse(write["ok"])
        self.assertEqual(writes(self.counter), 0)

    def test_cross_project_rejection_preserves_record_and_blocks_write(self):
        iid = self.create(job="job-cross")["interaction_id"]
        wrong_scope = self.respond(iid, "approve", scope_id=self.other_tag, now=1002.0)
        self.assertFalse(wrong_scope["ok"])
        self.assertEqual(wrong_scope["reason"], "not_found")
        self.assertNotIn("status", wrong_scope)
        self.assertNotIn("consumed", wrong_scope)
        wrong_cwd = self.respond(iid, "approve", cwd=str(self.other_project), now=1003.0)
        self.assertFalse(wrong_cwd["ok"])
        self.assertEqual(wrong_cwd["reason"], "not_found")
        self.assertNotIn("status", wrong_cwd)
        wrong_job = self.respond(iid, "approve", job_id="job-other", now=1003.5)
        self.assertFalse(wrong_job["ok"])
        self.assertEqual(wrong_job["reason"], "job_mismatch")
        self.assertNotIn("status", wrong_job)
        self.assertNotIn("consumed", wrong_job)
        empty_job = self.respond(iid, "approve", job_id="", now=1003.6)
        self.assertFalse(empty_job["ok"])
        self.assertEqual(empty_job["reason"], "invalid_input")
        self.assertNotIn("status", wrong_job)
        row = self.raw_row(iid)
        self.assertEqual(row["status"], "pending")
        self.assertIsNone(row["decision"])
        self.assertIsNone(row["resolved_at"])
        self.assertEqual(self.event_kinds().count("interaction_approved"), 0)
        self.assertEqual(interactions.list_pending(self.store, self.other_tag, now=1004.0)["interactions"], [])
        self.assertEqual(writes(self.counter), 0)

        approved = self.respond(iid, "approve", now=1005.0)
        self.assertTrue(approved["ok"], approved)
        bad_scope = self.attempt_write(iid, scope_id=self.other_tag, job="job-cross")
        self.assertEqual(bad_scope["reason"], "not_found")
        self.assertNotIn("status", bad_scope)
        self.assertFalse(bad_scope["consumed"])
        bad_cwd = self.attempt_write(iid, cwd=str(self.other_project), job="job-cross")
        self.assertEqual(bad_cwd["reason"], "not_found")
        self.assertNotIn("status", bad_cwd)
        self.assertFalse(bad_cwd["consumed"])
        bad_job = self.attempt_write(iid, job="job-other")
        self.assertEqual(bad_job["reason"], "job_mismatch")
        self.assertNotIn("status", bad_job)
        self.assertFalse(bad_job["consumed"])
        self.assertEqual(writes(self.counter), 0)
        good = self.attempt_write(iid, job="job-cross")
        self.assertTrue(good["ok"], good)
        again = self.attempt_write(iid, job="job-cross")
        self.assertEqual(again["reason"], "already_consumed")
        self.assertEqual(writes(self.counter), 1)

    def test_question_roundtrip_redacts_and_handles_cancel(self):
        prompt = f"Use {SECRET} to continue? " + "x" * 4000
        created = self.create(kind="question", job="job-q", prompt=prompt,
                              options=[{"label": "yes", "detail": SECRET}])
        self.assertTrue(created["ok"], created)
        iid = created["interaction_id"]
        row = self.raw_row(iid)
        self.assertLessEqual(len(row["prompt"]), interactions.MAX_PROMPT)
        self.assertNotIn(SECRET, row["prompt"])
        self.assertNotIn(SECRET, row["options_json"])
        self.assertIn("[REDACTED]", row["prompt"])

        listed = interactions.list_pending(self.store, self.tag, job_id="job-q", now=1001.0)
        self.assertEqual([x["interaction_id"] for x in listed["interactions"]], [iid])
        answered = self.respond(iid, "answer", answer=f"token is {SECRET}", now=1010.0)
        self.assertTrue(answered["ok"], answered)
        self.assertEqual(answered["status"], "answered")
        self.assertNotIn(SECRET, json.dumps(answered))
        self.assertIn("interaction_answered", self.event_kinds())
        row = self.raw_row(iid)
        self.assertEqual(row["status"], "answered")
        self.assertNotIn(SECRET, row["response_json"])
        self.assertNotIn(SECRET, row["options_json"])
        duplicate = self.respond(iid, "answer", answer="second", now=1011.0)
        self.assertEqual(duplicate["reason"], "already_resolved")
        self.assertEqual(duplicate["status"], "answered")
        self.assertEqual(json.loads(self.raw_row(iid)["response_json"]), json.loads(row["response_json"]))

        cancel_id = self.create(kind="question", job="job-q2")["interaction_id"]
        empty = self.respond(cancel_id, "answer", answer="", now=1012.0)
        self.assertEqual(empty["reason"], "invalid_answer")
        self.assertEqual(self.raw_row(cancel_id)["status"], "pending")
        cancelled = self.respond(cancel_id, "cancel", now=1013.0)
        self.assertTrue(cancelled["ok"], cancelled)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIn("interaction_cancelled", self.event_kinds())
        self.assertEqual(self.respond(cancel_id, "answer", answer="late", now=1014.0)["reason"],
                         "already_resolved")

    def test_validation_and_all_event_kinds_scrubbed(self):
        self.assertEqual(interactions.create_interaction(
            self.store, "other", self.tag, str(self.project), "job-v", "task-1", "p")["reason"],
            "invalid_kind")
        self.assertEqual(interactions.create_interaction(
            self.store, "approval", self.tag, str(self.project), "job-v", "task-1", "p", ttl_sec=0)["reason"],
            "invalid_ttl")
        self.assertEqual(self.respond("int_missing", "approve")["reason"], "not_found")

        approved = self.create(job="job-e1", prompt=f"approve {SECRET}")["interaction_id"]
        self.respond(approved, "approve", now=1002.0)
        denied = self.create(job="job-e2")["interaction_id"]
        self.respond(denied, "deny", now=1002.0)
        cancelled = self.create(job="job-e3")["interaction_id"]
        interactions.cancel_interactions(self.store, "job-e3", scope_id=self.tag, now=1002.0)
        expired = self.create(job="job-e4", ttl=1, now=1000.0)["interaction_id"]
        self.respond(expired, "approve", now=1002.0)
        answered = self.create(kind="question", job="job-e5")["interaction_id"]
        self.respond(answered, "answer", answer=f"answer {SECRET}", now=1002.0)

        kinds = set(self.event_kinds())
        self.assertTrue({
            "interaction_pending", "interaction_approved", "interaction_denied",
            "interaction_expired", "interaction_cancelled", "interaction_answered",
        } <= kinds, kinds)
        with sessions.index(self.store) as db:
            payloads = [r[0] for r in db.execute("SELECT payload FROM events")]
        self.assertTrue(payloads)
        for payload in payloads:
            self.assertNotIn(SECRET, payload)

    def test_cancel_requires_explicit_scope(self):
        iid = self.create(job="job-cancel-scope")["interaction_id"]
        with self.assertRaises(ValueError):
            interactions.cancel_interactions(self.store, "job-cancel-scope", now=1002.0)
        with self.assertRaises(ValueError):
            interactions.cancel_interactions(self.store, "job-cancel-scope", scope_id="", now=1002.0)
        self.assertEqual(self.raw_row(iid)["status"], "pending")
        scoped = interactions.cancel_interactions(self.store, "job-cancel-scope",
                                                  scope_id=self.tag, now=1003.0)
        self.assertTrue(scoped["ok"], scoped)
        self.assertEqual(scoped["cancelled"], [iid])
        other = self.create(job="job-all-scope")["interaction_id"]
        all_scopes = interactions.cancel_interactions(self.store, "job-all-scope",
                                                      allow_all_scopes=True, now=1004.0)
        self.assertTrue(all_scopes["ok"], all_scopes)
        self.assertEqual(all_scopes["cancelled"], [other])

    def test_non_finite_float_inputs_rejected(self):
        bad_values = (float("nan"), float("inf"), float("-inf"))
        for bad in bad_values:
            with self.assertRaises(ValueError):
                self.create(ttl=bad)
            with self.assertRaises(ValueError):
                self.create(now=bad)
            with self.assertRaises(ValueError):
                interactions.list_pending(self.store, self.tag, now=bad)
            with self.assertRaises(ValueError):
                self.respond("int_missing", "approve", now=bad)
            with self.assertRaises(ValueError):
                interactions.cancel_interactions(self.store, "job-x", scope_id=self.tag, now=bad)
        iid = self.create(job="job-finite")["interaction_id"]
        record = dict(interaction_id=iid, kind="approval", scope_id=self.tag,
                      cwd=str(self.project), job_id="job-finite", task_id="task-1",
                      run_id="run-1")
        for bad in bad_values:
            with self.assertRaises(ValueError):
                interactions._emit(None, record, "pending", created_at=bad)
        self.assertEqual(interactions.create_interaction(
            self.store, "approval", self.tag, str(self.project), "job-v", "task-1", "p",
            ttl_sec=0)["reason"], "invalid_ttl")

    def test_operational_error_returns_structured_results(self):
        def broken(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        with patch.object(interactions, "_store", broken), \
                patch.object(interactions.time, "sleep", lambda _seconds: None):
            created = interactions.create_interaction(
                self.store, "approval", self.tag, str(self.project), "job-err",
                "task-1", "p", now=1000.0)
            self.assertFalse(created["ok"])
            self.assertEqual(created["reason"], "store_busy")
            self.assertIn("interaction_id", created)
            listed = interactions.list_pending(self.store, self.tag, now=1001.0)
            self.assertFalse(listed["ok"])
            self.assertEqual(listed["reason"], "store_busy")
            self.assertEqual((listed["interactions"], listed["expired"], listed["count"]),
                             ([], [], 0))
            responded = interactions.respond_interaction(
                self.store, "int_x", self.tag, str(self.project), "approve", now=1002.0)
            self.assertFalse(responded["ok"])
            self.assertEqual(responded["reason"], "store_busy")
            cancelled = interactions.cancel_interactions(
                self.store, "job-err", scope_id=self.tag, now=1003.0)
            self.assertFalse(cancelled["ok"])
            self.assertEqual(cancelled["reason"], "store_busy")
            self.assertEqual(cancelled["cancelled"], [])
            consumed = interactions.consume_approval(
                self.store, "int_x", self.tag, str(self.project), "job-err")
            self.assertFalse(consumed["ok"])
            self.assertEqual(consumed["reason"], "store_busy")
            self.assertFalse(consumed["consumed"])

    def test_interaction_audit_events_recorded_after_job_terminal(self):
        job_id = "job-done"
        events.append_event(self.store, event_id=f"{job_id}:completed", kind="completed",
                            scope_id=self.tag, job_id=job_id, task_id="task-1", created_at=1000.0)
        # Job lifecycle events remain terminal-locked.
        late = events.append_event(self.store, event_id=f"{job_id}:late", kind="failed",
                                   scope_id=self.tag, job_id=job_id, task_id="task-1", created_at=1001.0)
        self.assertTrue(late["ignored"])
        self.assertEqual(late["reason"], "terminal_locked")
        # Interaction audit events for the same job_id must still be persisted.
        created = self.create(job=job_id, ttl=1, now=1001.0)
        self.assertTrue(created["ok"], created)
        iid = created["interaction_id"]
        listed = interactions.list_pending(self.store, self.tag, job_id=job_id, now=1003.0)
        self.assertIn(iid, listed["expired"])
        page = events.read_events(self.store, job_id=job_id, scope_id=self.tag, after_seq=0, limit=20)
        ids = {e["event_id"] for e in page["events"]}
        kinds = [e["kind"] for e in page["events"]]
        self.assertIn(f"{iid}:pending", ids)
        self.assertIn(f"{iid}:expired", ids)
        self.assertIn("interaction_pending", kinds)
        self.assertIn("interaction_expired", kinds)


if __name__ == "__main__":
    unittest.main()
