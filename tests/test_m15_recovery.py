"""M15.6 recovery and isolation tests.

Crash points are simulated by dropping an unfinished SQLite connection (the write
stays uncommitted and disappears) and then checking state through brand-new
connections, exactly as a restarted process would see it.
"""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from dsh_mcp import backends, events, interactions, scope, sessions

EVENT_COLUMNS = "event_id,scope_id,run_id,job_id,task_id,kind,payload,created_at"


def raw_connect(store):
    """Open a fresh connection, like a restarted process would."""
    return sqlite3.connect(Path(store) / "tasks.sqlite", timeout=5)


def raw_rows(store, sql, args=()):
    db = raw_connect(store)
    try:
        return [tuple(row) for row in db.execute(sql, args).fetchall()]
    finally:
        db.close()


def raw_value(store, sql, args=()):
    rows = raw_rows(store, sql, args)
    return rows[0][0] if rows else None


def crash_mid_write(store, event_id, scope_id="", job_id="", run_id="", task_id=""):
    """Simulate a process that dies with an event write still in flight."""
    db = raw_connect(store)
    try:
        db.execute(
            f"INSERT INTO events({EVENT_COLUMNS}) VALUES(?,?,?,?,?,?,?,?)",
            (event_id, scope_id, run_id, job_id, task_id, "progress",
             json.dumps({"crashed": True}, sort_keys=True), 999.0))
        # No commit: closing the connection rolls the in-flight write back.
    finally:
        db.close()


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.project = self.root / "project"
        self.project.mkdir()
        self.cwd = str(self.project)
        self.tag = scope.scope_id("chat", self.cwd)
        self.run = "run_" + "a" * 32
        events.ensure_schema(self.store)

    def add(self, event_id, kind, job="job-1", payload=None, run_id=None, scope_id=None):
        return events.append_event(
            self.store, event_id=event_id, kind=kind,
            scope_id=self.tag if scope_id is None else scope_id,
            run_id=self.run if run_id is None else run_id, job_id=job,
            task_id="task-1", payload=payload or {})

    def page(self, job="", run_id=None):
        return events.read_events(self.store, after_seq=0, limit=200,
                                  scope_id=self.tag, job_id=job,
                                  run_id=self.run if run_id is None else run_id)


class CrashPointTests(StoreCase):
    def test_crash_point_1_queued_creation_resumes(self):
        created = self.add("job-1:queued", "queued", payload=dict(status="queued"))
        self.assertTrue(created["ok"] and not created["duplicate"], created)
        crash_mid_write(self.store, "job-1:running", scope_id=self.tag,
                        job_id="job-1", run_id=self.run)
        self.assertEqual(raw_value(
            self.store, "SELECT COUNT(*) FROM events WHERE event_id=?", ("job-1:running",)), 0)
        # After the restart the stored event and the observable state agree.
        page = self.page()
        self.assertEqual([e["kind"] for e in page["events"]], ["queued"])
        self.assertEqual(page["events"][0]["event_id"], "job-1:queued")
        self.assertEqual(page["events"][0]["payload"]["status"], "queued")
        self.assertEqual(page["events"][0]["scope_id"], self.tag)
        self.assertEqual(events.terminal_kinds([e["kind"] for e in page["events"]]), set())
        self.assertEqual(raw_rows(self.store, "SELECT event_id, kind, job_id FROM events"),
                         [("job-1:queued", "queued", "job-1")])
        # The recovered task keeps advancing on the same cursor chain.
        running = self.add("job-1:running", "running")
        done = self.add("job-1:completed", "completed", payload=dict(status="completed"))
        self.assertTrue(running["ok"] and done["ok"], (running, done))
        self.assertGreater(running["seq"], created["seq"])
        self.assertGreater(done["seq"], running["seq"])
        final = self.page("job-1")
        self.assertEqual([e["kind"] for e in final["events"]], ["queued", "running", "completed"])
        self.assertEqual(final["next_seq"], done["seq"])
        self.assertEqual(final["last_seq"], done["seq"])

    def test_crash_point_2_running_write_requires_reconcile(self):
        self.add("job-2:queued", "queued", job="job-2")
        running = self.add("job-2:running", "running", job="job-2",
                           payload=dict(status="running"))
        self.assertTrue(running["ok"], running)
        crash_mid_write(self.store, "job-2:progress", scope_id=self.tag,
                        job_id="job-2", run_id=self.run)
        # Restart shows the interrupted run with no receipt and no terminal event.
        page = self.page("job-2")
        self.assertEqual([e["kind"] for e in page["events"]], ["queued", "running"])
        self.assertEqual(raw_value(
            self.store, "SELECT COUNT(*) FROM events WHERE event_id=?", ("job-2:progress",)), 0)
        self.assertEqual(events.terminal_kinds([e["kind"] for e in page["events"]]), set())
        # A delivered, unacknowledged write is never silently replayed.
        self.assertFalse(backends.is_replay_safe("dsh_delegate"))
        for kwargs in (dict(delivered=True), dict(delivered=True, attempt=1),
                       dict(delivered=True, error_code="ECONNREFUSED"),
                       dict(delivered=True, error_code="-32002"),
                       dict(delivered=False, error_code="-32002"),
                       dict(delivered=False)):
            self.assertEqual(backends.classify_replay("dsh_delegate", **kwargs),
                             "pending_reconcile", kwargs)
        self.assertEqual(backends.classify_replay("read_events", delivered=True),
                         "retry_read_safe")
        # Classification is read-only: nothing is replayed and no terminal is invented.
        after = self.page("job-2")
        self.assertEqual([e["seq"] for e in after["events"]],
                         [e["seq"] for e in page["events"]])
        self.assertEqual(raw_value(
            self.store,
            "SELECT COUNT(*) FROM events WHERE kind IN ('completed','failed','cancelled')"), 0)

    def test_crash_point_3_pending_approval_survives_restart(self):
        approval = interactions.create_interaction(
            self.store, "approval", self.tag, self.cwd, "job-3", "task-1",
            "deploy release", ttl_sec=300, run_id=self.run, now=1000.0)
        question = interactions.create_interaction(
            self.store, "question", self.tag, self.cwd, "job-3b", "task-1",
            "which branch?", ttl_sec=10, run_id=self.run, now=1000.0)
        self.assertTrue(approval["ok"] and question["ok"], (approval, question))
        crash_mid_write(self.store, "crashed-interaction", scope_id=self.tag)
        listed = interactions.list_pending(self.store, self.tag, cwd=self.cwd, now=1001.0)
        self.assertTrue(listed["ok"], listed)
        self.assertEqual(sorted(x["interaction_id"] for x in listed["interactions"]),
                         sorted([approval["interaction_id"], question["interaction_id"]]))
        approved = interactions.respond_interaction(
            self.store, approval["interaction_id"], self.tag, self.cwd, "approve", now=1002.0,
            job_id="job-3")
        self.assertTrue(approved["ok"], approved)
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(raw_rows(
            self.store,
            "SELECT status, decision, consumed FROM interactions WHERE interaction_id=?",
            (approval["interaction_id"],)), [("approved", "approve", 0)])
        # A stale pending interaction expires after the restart instead of resolving.
        stale = interactions.list_pending(self.store, self.tag, cwd=self.cwd, now=1020.0)
        self.assertEqual(stale["interactions"], [])
        self.assertEqual(stale["expired"], [question["interaction_id"]])
        late = interactions.respond_interaction(
            self.store, question["interaction_id"], self.tag, self.cwd,
            "answer", answer="main", now=1021.0, job_id="job-3b")
        self.assertFalse(late["ok"])
        self.assertEqual(late["reason"], "already_resolved")
        self.assertEqual(raw_value(
            self.store, "SELECT status FROM interactions WHERE interaction_id=?",
            (question["interaction_id"],)), "expired")
        self.assertEqual(raw_value(
            self.store,
            "SELECT COUNT(*) FROM events WHERE event_id=?",
            (question["interaction_id"] + ":expired",)), 1)

    def test_crash_point_4_approved_consumes_once_after_restart(self):
        created = interactions.create_interaction(
            self.store, "approval", self.tag, self.cwd, "job-4", "task-1",
            "write build artifact", ttl_sec=300, run_id=self.run, now=1000.0)
        self.assertTrue(created["ok"], created)
        iid = created["interaction_id"]
        approved = interactions.respond_interaction(
            self.store, iid, self.tag, self.cwd, "approve", now=1002.0, job_id="job-4")
        self.assertTrue(approved["ok"] and approved["status"] == "approved", approved)
        self.assertEqual(raw_value(
            self.store, "SELECT consumed FROM interactions WHERE interaction_id=?", (iid,)), 0)
        crash_mid_write(self.store, "crashed-consume", scope_id=self.tag)
        self.assertEqual(raw_rows(
            self.store,
            "SELECT status, decision, consumed FROM interactions WHERE interaction_id=?",
            (iid,)), [("approved", "approve", 0)])
        counter = self.root / "writes.bin"
        first = interactions.consume_approval(self.store, iid, self.tag, self.cwd, "job-4", now=1003.0)
        self.assertTrue(first["ok"] and first["consumed"], first)
        if first["ok"]:
            with open(counter, "ab") as handle:
                handle.write(b"x")
        second = interactions.consume_approval(self.store, iid, self.tag, self.cwd, "job-4", now=1003.1)
        self.assertFalse(second["ok"], second)
        self.assertEqual(second["reason"], "already_consumed")
        self.assertEqual(counter.stat().st_size, 1)
        self.assertEqual(raw_value(
            self.store, "SELECT consumed FROM interactions WHERE interaction_id=?", (iid,)), 1)

    def test_crash_point_5_terminal_locked_summary_reconciled_once(self):
        job = "job-5"
        for event_id, kind, payload in (
                ("job-5:queued", "queued", dict(status="queued")),
                ("job-5:running", "running", dict(status="running")),
                ("job-5:completed", "completed", dict(status="completed"))):
            result = self.add(event_id, kind, job=job, payload=payload)
            self.assertTrue(result["ok"] and not result["ignored"], result)
        summary_id = self.run + ":summary"
        crash_mid_write(self.store, summary_id, scope_id=self.tag, run_id=self.run)
        self.assertEqual(raw_value(
            self.store, "SELECT COUNT(*) FROM events WHERE event_id=?", (summary_id,)), 0)
        terminal = self.page(job)
        self.assertEqual([e["kind"] for e in terminal["events"]],
                         ["queued", "running", "completed"])
        self.assertEqual(events.terminal_kinds([e["kind"] for e in terminal["events"]]),
                         {"completed"})
        late = self.add("job-5:failed", "failed", job=job)
        self.assertTrue(late["ignored"], late)
        self.assertEqual(late["reason"], "terminal_locked")
        self.assertEqual(late["terminal_kind"], "completed")
        summary = dict(outcome="completed", expected=1, terminal_count=1,
                       jobs=[dict(job_id=job, status="completed", verification="not_run")])
        written = events.append_event(
            self.store, event_id=summary_id, kind="completed", scope_id=self.tag,
            run_id=self.run, job_id="", task_id="", payload=summary)
        self.assertTrue(written["ok"] and not written["duplicate"], written)
        self.assertFalse(written["ignored"])
        retry = events.append_event(
            self.store, event_id=summary_id, kind="completed", scope_id=self.tag,
            run_id=self.run, job_id="", task_id="", payload=summary)
        self.assertTrue(retry["duplicate"], retry)
        self.assertEqual(retry["seq"], written["seq"])
        self.assertEqual(raw_value(
            self.store, "SELECT COUNT(*) FROM events WHERE event_id=?", (summary_id,)), 1)
        page = self.page()
        self.assertEqual([e["kind"] for e in page["events"]],
                         ["queued", "running", "completed", "completed"])
        summaries = [e for e in page["events"] if e["event_id"] == summary_id]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["kind"], "completed")
        self.assertEqual(summaries[0]["payload"]["outcome"], "completed")
        # The terminal job state stays protected after reconciliation.
        for event_id, kind in (("job-5:late-running", "running"),
                               ("job-5:late-failed", "failed"),
                               ("job-5:late-cancelled", "cancelled")):
            result = self.add(event_id, kind, job=job)
            self.assertTrue(result["ignored"], result)
        final = self.page(job)
        self.assertEqual([e["event_id"] for e in final["events"]],
                         ["job-5:queued", "job-5:running", "job-5:completed"])
        self.assertEqual(raw_rows(
            self.store, "SELECT kind FROM events WHERE job_id=? ORDER BY seq", (job,)),
            [("queued",), ("running",), ("completed",)])


class AnomalyInjectionTests(StoreCase):
    def test_duplicate_injection_is_written_once(self):
        first = self.add("dup-event", "running")
        self.assertTrue(first["ok"] and not first["duplicate"], first)
        for i in range(4):
            again = self.add("dup-event", "completed", payload=dict(attempt=i))
            self.assertTrue(again["ok"], again)
            self.assertTrue(again["duplicate"], again)
            self.assertFalse(again["ignored"], again)
            self.assertEqual(again["seq"], first["seq"])
        self.assertEqual(raw_value(self.store, "SELECT COUNT(*) FROM events"), 1)
        page = self.page()
        self.assertEqual(len(page["events"]), 1)
        self.assertEqual(page["events"][0]["event_id"], "dup-event")
        self.assertEqual(page["events"][0]["kind"], "running")

    def test_out_of_order_injection_does_not_regress_terminal(self):
        completed = self.add("o-completed", "completed", job="job-9",
                             payload=dict(status="completed"))
        self.assertTrue(completed["ok"] and not completed["ignored"], completed)
        for event_id, kind in (("o-running", "running"), ("o-queued", "queued"),
                               ("o-progress", "progress")):
            late = self.add(event_id, kind, job="job-9")
            self.assertTrue(late["ok"], late)
            self.assertTrue(late["ignored"], late)
            self.assertEqual(late["reason"], "terminal_locked")
            self.assertEqual(late["terminal_kind"], "completed")
            self.assertIsNone(late["seq"])
        page = self.page("job-9")
        self.assertEqual([e["event_id"] for e in page["events"]], ["o-completed"])
        self.assertEqual(page["events"][0]["kind"], "completed")
        self.assertEqual(page["events"][0]["payload"], {"status": "completed"})
        self.assertEqual(raw_rows(
            self.store, "SELECT event_id FROM events WHERE job_id=?", ("job-9",)),
            [("o-completed",)])
        # Non-terminal out-of-order delivery is stored in arrival order with a rising cursor.
        running = self.add("p-running", "running", job="job-10")
        queued = self.add("p-queued", "queued", job="job-10")
        self.assertTrue(running["ok"] and queued["ok"])
        self.assertGreater(queued["seq"], running["seq"])
        ordered = self.page("job-10")
        self.assertEqual([e["kind"] for e in ordered["events"]], ["running", "queued"])
        self.assertEqual([e["seq"] for e in ordered["events"]],
                         sorted(e["seq"] for e in ordered["events"]))

    def test_missing_seq_gap_keeps_cursor_monotonic(self):
        written = []
        for i in range(1, 6):
            result = self.add(f"gap-{i}", "progress", payload=dict(i=i))
            self.assertTrue(result["ok"], result)
            written.append(result["seq"])
        self.assertEqual(written, sorted(written))
        self.assertEqual(len(set(written)), 5)
        db = raw_connect(self.store)
        try:
            db.execute("DELETE FROM events WHERE seq=?", (written[2],))
            db.commit()
        finally:
            db.close()
        self.assertEqual(raw_value(self.store, "SELECT COUNT(*) FROM events"), 4)
        self.assertIsNone(raw_value(
            self.store, "SELECT seq FROM events WHERE seq=?", (written[2],)))
        tail = events.read_events(self.store, after_seq=written[1], limit=10,
                                  scope_id=self.tag, run_id=self.run)
        self.assertEqual([e["event_id"] for e in tail["events"]], ["gap-4", "gap-5"])
        self.assertEqual([e["seq"] for e in tail["events"]], [written[3], written[4]])
        self.assertGreater(tail["events"][0]["seq"] - written[1], 1)
        seen = []
        cursor = 0
        while True:
            page = events.read_events(self.store, after_seq=cursor, limit=1,
                                      scope_id=self.tag, run_id=self.run)
            if not page["events"]:
                self.assertEqual(page["next_seq"], cursor)
                self.assertFalse(page["has_more"])
                break
            event = page["events"][0]
            self.assertGreater(event["seq"], cursor)
            self.assertEqual(page["next_seq"], event["seq"])
            self.assertEqual(page["last_seq"], written[-1])
            seen.append(event["event_id"])
            cursor = page["next_seq"]
        self.assertEqual(seen, ["gap-1", "gap-2", "gap-4", "gap-5"])

    def test_late_conflicting_terminal_is_ignored(self):
        done = self.add("late-completed", "completed", job="job-late",
                        payload=dict(status="completed", outcome="completed"))
        self.assertTrue(done["ok"] and not done["ignored"], done)
        failed = self.add("late-failed", "failed", job="job-late",
                          payload=dict(status="failed"))
        self.assertTrue(failed["ok"], failed)
        self.assertTrue(failed["ignored"], failed)
        self.assertFalse(failed["duplicate"])
        self.assertIsNone(failed["seq"])
        self.assertEqual(failed["reason"], "terminal_locked")
        self.assertEqual(failed["terminal_kind"], "completed")
        cancelled = self.add("late-cancelled", "cancelled", job="job-late")
        self.assertTrue(cancelled["ignored"], cancelled)
        page = self.page("job-late")
        self.assertEqual([(e["event_id"], e["kind"]) for e in page["events"]],
                         [("late-completed", "completed")])
        self.assertEqual(page["events"][0]["payload"]["status"], "completed")
        self.assertEqual(raw_rows(
            self.store, "SELECT event_id, kind FROM events WHERE job_id=?", ("job-late",)),
            [("late-completed", "completed")])


class DualConversationIsolationTests(unittest.TestCase):
    ROUNDS = 8

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.project = self.root / "shared-project"
        self.project.mkdir()
        self.cwd = str(self.project)
        self.scope_a = "scope-A"
        self.scope_b = "scope-B"
        self.counter = self.root / "writes.bin"
        events.ensure_schema(self.store)

    def test_two_conversations_same_cwd_are_isolated(self):
        approvals = {}
        for tag, suffix in ((self.scope_a, "A"), (self.scope_b, "B")):
            created = interactions.create_interaction(
                self.store, "approval", tag, self.cwd, "job-" + suffix, "task-" + suffix,
                "write file for " + tag, ttl_sec=300, run_id="run-" + suffix, now=1000.0)
            self.assertTrue(created["ok"], created)
            approvals[tag] = (created["interaction_id"], "job-" + suffix)
        self.assertNotEqual(approvals[self.scope_a][0], approvals[self.scope_b][0])
        errors = []
        results = {}
        lock = threading.Lock()
        barrier = threading.Barrier(2)

        def worker(tag, other_tag):
            own_iid, own_job = approvals[tag]
            other_iid, other_job = approvals[other_tag]
            try:
                barrier.wait(timeout=10)
                for i in range(self.ROUNDS):
                    event_id = f"{tag}:e{i}"
                    written = events.append_event(
                        self.store, event_id=event_id, kind="progress", scope_id=tag,
                        run_id="run-own-" + tag, job_id=own_job, task_id="task",
                        payload=dict(tag=tag, i=i))
                    if not (written["ok"] and not written["duplicate"]):
                        raise AssertionError(("append", tag, written))
                    own = events.read_events(self.store, scope_id=tag,
                                             run_id="run-own-" + tag, limit=200)
                    own_ids = [e["event_id"] for e in own["events"]]
                    if any(e["scope_id"] != tag for e in own["events"]):
                        raise AssertionError(("foreign scope in own read", tag, own["events"]))
                    if any(eid.startswith(other_tag + ":") for eid in own_ids):
                        raise AssertionError(("other conversation visible", tag, own_ids))
                    if event_id not in own_ids:
                        raise AssertionError(("own event missing", tag, own_ids))
                    foreign = events.read_events(self.store, scope_id=other_tag,
                                                 run_id="run-own-" + other_tag, limit=200)
                    if any(e["scope_id"] == tag for e in foreign["events"]):
                        raise AssertionError(("own event leaked", tag, foreign["events"]))
                    if any(e["event_id"].startswith(tag + ":") for e in foreign["events"]):
                        raise AssertionError(("own event visible elsewhere", tag, foreign["events"]))
                    own_pending = interactions.list_pending(
                        self.store, tag, cwd=self.cwd, now=1001.0)
                    own_pending_ids = [x["interaction_id"] for x in own_pending["interactions"]]
                    if own_iid not in own_pending_ids:
                        raise AssertionError(("own approval missing", tag, own_pending))
                    if other_iid in own_pending_ids:
                        raise AssertionError(("foreign approval listed", tag, own_pending))
                    other_pending = interactions.list_pending(
                        self.store, other_tag, cwd=self.cwd, now=1001.0)
                    other_ids = [x["interaction_id"] for x in other_pending["interactions"]]
                    if any(x["scope_id"] != other_tag for x in other_pending["interactions"]):
                        raise AssertionError(("foreign scope leaked", tag, other_pending))
                    if own_iid in other_ids:
                        raise AssertionError(("own approval in foreign list", tag, other_pending))
                    if other_iid not in other_ids and other_ids:
                        raise AssertionError(("foreign pending mismatch", tag, other_pending))
                    cross_respond = interactions.respond_interaction(
                        self.store, other_iid, tag, self.cwd, "approve", now=1002.0,
                        job_id=own_job)
                    if cross_respond["ok"] or cross_respond["reason"] != "not_found":
                        raise AssertionError(("cross respond accepted", tag, cross_respond))
                    cross_consume = interactions.consume_approval(
                        self.store, other_iid, tag, self.cwd, other_job, now=1002.0)
                    if cross_consume["ok"] or cross_consume["reason"] != "not_found":
                        raise AssertionError(("cross consume accepted", tag, cross_consume))
                approved = interactions.respond_interaction(
                    self.store, own_iid, tag, self.cwd, "approve", now=1005.0, job_id=own_job)
                if not (approved["ok"] and approved["status"] == "approved"):
                    raise AssertionError(("own approve failed", tag, approved))
                wrong_scope = interactions.consume_approval(
                    self.store, own_iid, other_tag, self.cwd, own_job, now=1006.0)
                if wrong_scope["ok"] or wrong_scope["reason"] != "not_found":
                    raise AssertionError(("wrong-scope consume accepted", tag, wrong_scope))
                consumed = interactions.consume_approval(
                    self.store, own_iid, tag, self.cwd, own_job, now=1006.0)
                if not (consumed["ok"] and consumed["consumed"]):
                    raise AssertionError(("own consume failed", tag, consumed))
                with open(self.counter, "ab") as handle:
                    handle.write(b"x")
                again = interactions.consume_approval(
                    self.store, own_iid, tag, self.cwd, own_job, now=1006.0)
                if again["ok"] or again["reason"] != "already_consumed":
                    raise AssertionError(("approval consumed twice", tag, again))
                with lock:
                    results[tag] = (approved["decision"], consumed["status"],
                                    again["reason"])
            except BaseException as exc:
                with lock:
                    errors.append((tag, repr(exc)))

        threads = [threading.Thread(target=worker, args=(self.scope_a, self.scope_b)),
                   threading.Thread(target=worker, args=(self.scope_b, self.scope_a))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(errors, [])
        self.assertEqual(set(results), {self.scope_a, self.scope_b})
        for tag, outcome in results.items():
            self.assertEqual(outcome, ("approve", "approved", "already_consumed"), tag)
        self.assertEqual(self.counter.stat().st_size, 2)
        rows = raw_rows(
            self.store,
            "SELECT interaction_id, scope_id, status, decision, consumed, cwd "
            "FROM interactions ORDER BY scope_id")
        self.assertEqual(len(rows), 2)
        expected_cwd = os.path.normcase(os.path.abspath(self.cwd))
        for iid, tag, status, decision, consumed, cwd in rows:
            self.assertEqual(iid, approvals[tag][0])
            self.assertEqual((status, decision, consumed), ("approved", "approve", 1))
            self.assertEqual(cwd, expected_cwd)
        for tag in (self.scope_a, self.scope_b):
            kinds = [r[0] for r in raw_rows(
                self.store, "SELECT kind FROM events WHERE scope_id=? ORDER BY seq", (tag,))]
            self.assertEqual(kinds.count("interaction_pending"), 1)
            self.assertEqual(kinds.count("interaction_approved"), 1)
            self.assertEqual(kinds.count("interaction_consumed"), 1)
            self.assertEqual(kinds.count("progress"), self.ROUNDS)
            self.assertEqual(len(kinds), self.ROUNDS + 3)
        self.assertEqual(raw_value(self.store, "SELECT COUNT(*) FROM events"), 2 * (self.ROUNDS + 3))

    def test_cross_scope_event_id_collision_is_refused_not_leaked(self):
        first = events.append_event(
            self.store, event_id="shared-event", kind="progress", scope_id=self.scope_a,
            run_id="collide-run", job_id="collide-A", payload=dict(owner="A"))
        self.assertTrue(first["ok"] and not first["duplicate"], first)
        foreign = events.append_event(
            self.store, event_id="shared-event", kind="progress", scope_id=self.scope_b,
            run_id="collide-run", job_id="collide-B", payload=dict(owner="B"))
        self.assertFalse(foreign["ok"], foreign)
        self.assertFalse(foreign["duplicate"], foreign)
        self.assertTrue(foreign["ignored"], foreign)
        self.assertEqual(foreign["reason"], "scope_conflict")
        self.assertIsNone(foreign["seq"])
        self.assertEqual(raw_rows(
            self.store, "SELECT scope_id, event_id FROM events WHERE event_id=?",
            ("shared-event",)), [(self.scope_a, "shared-event")])
        self.assertEqual(events.read_events(
            self.store, scope_id=self.scope_b, run_id="collide-run")["events"], [])
        own = events.read_events(self.store, scope_id=self.scope_a, run_id="collide-run")
        self.assertEqual([e["event_id"] for e in own["events"]], ["shared-event"])
        repeat = events.append_event(
            self.store, event_id="shared-event", kind="progress", scope_id=self.scope_a,
            run_id="collide-run", job_id="collide-A", payload=dict(owner="A"))
        self.assertTrue(repeat["ok"] and repeat["duplicate"], repeat)
        self.assertEqual(repeat["seq"], first["seq"])
        self.assertEqual(raw_value(self.store, "SELECT COUNT(*) FROM events"), 1)

    def test_cross_scope_list_pending_cannot_expire_or_reveal(self):
        created = interactions.create_interaction(
            self.store, "approval", self.scope_a, self.cwd, "job-A", "task-A",
            "approve A", ttl_sec=10, run_id="run-A", now=1000.0)
        self.assertTrue(created["ok"], created)
        iid = created["interaction_id"]
        other = interactions.list_pending(self.store, self.scope_b, cwd=self.cwd, now=5000.0)
        self.assertTrue(other["ok"], other)
        self.assertEqual(other["interactions"], [])
        self.assertEqual(other["expired"], [])
        expected = ("pending", None, None, 0)
        select = ("SELECT status, resolved_at, decision, consumed FROM interactions "
                  "WHERE interaction_id=?")
        self.assertEqual(raw_rows(self.store, select, (iid,)), [expected])
        for decision in ("approve", "deny"):
            rejected = interactions.respond_interaction(
                self.store, iid, self.scope_b, self.cwd, decision, now=1001.0, job_id="job-A")
            self.assertFalse(rejected["ok"], rejected)
            self.assertEqual(rejected["reason"], "not_found")
            self.assertNotIn("status", rejected)
            self.assertEqual(raw_rows(self.store, select, (iid,)), [expected])
        rejected_consume = interactions.consume_approval(
            self.store, iid, self.scope_b, self.cwd, "job-A", now=1001.0)
        self.assertFalse(rejected_consume["ok"], rejected_consume)
        self.assertEqual(rejected_consume["reason"], "not_found")
        self.assertNotIn("status", rejected_consume)
        self.assertEqual(raw_rows(self.store, select, (iid,)), [expected])
        foreign_events = [r[0] for r in raw_rows(
            self.store, "SELECT kind FROM events WHERE scope_id=?", (self.scope_b,))]
        self.assertEqual(foreign_events, [])
        still_pending = interactions.list_pending(self.store, self.scope_a, cwd=self.cwd,
                                                  now=1001.0)
        self.assertEqual([x["interaction_id"] for x in still_pending["interactions"]], [iid])
        approve = interactions.respond_interaction(
            self.store, iid, self.scope_a, self.cwd, "approve", now=1002.0, job_id="job-A")
        self.assertTrue(approve["ok"], approve)
        self.assertEqual(approve["status"], "approved")


if __name__ == "__main__":
    unittest.main()
