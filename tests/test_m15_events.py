"""M15.3 persistent events, long waits and follow fallback tests."""
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from dsh_mcp import delegation, events, scope, sessions
from ops.m0_package import build
from ops.m0_probe import connect
from ops.m7_trial import caller, make_home

SECRET = "sk-" + "z" * 28


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.store.mkdir()

    def legacy_db(self, version, with_root=False):
        db = sqlite3.connect(self.store / "tasks.sqlite")
        db.execute("""CREATE TABLE tasks (cwd TEXT, task_id TEXT, session_id TEXT, managed INTEGER,
            updated REAL, turns INTEGER, archived INTEGER, PRIMARY KEY(cwd,task_id))""")
        if with_root:
            db.execute("ALTER TABLE tasks ADD COLUMN session_root TEXT NOT NULL DEFAULT ''")
        db.execute("INSERT INTO tasks (cwd,task_id,session_id,managed,updated,turns,archived) "
                   "VALUES(?,?,?,?,?,?,?)", ("E:\\proj", "old", "sid-old", 1, 10.0, 2, 0))
        db.execute("CREATE TABLE bindings(session_id TEXT PRIMARY KEY, revision TEXT)")
        if version:
            db.execute(f"PRAGMA user_version = {int(version)}")
        db.commit()
        db.close()

    def check_upgraded(self):
        for _ in range(2):
            with sessions.index(self.store) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
                self.assertEqual(sessions.SCHEMA_VERSION, 3)
                cols = {r[1] for r in db.execute("PRAGMA table_info(tasks)")}
                self.assertIn("session_root", cols)
                row = db.execute("SELECT session_id,session_root,turns FROM tasks WHERE task_id='old'").fetchone()
                self.assertEqual(tuple(row), ("sid-old", "", 2))
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn("events", tables)
                indexes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
                self.assertTrue({"events_run_seq", "events_job_seq", "events_scope_seq"} <= indexes, indexes)
        result = events.append_event(self.store, event_id="mig-1", kind="queued",
                                     scope_id="scope-a", run_id="run-a", job_id="job-a",
                                     payload=dict(status="queued"))
        self.assertTrue(result["ok"] and not result["duplicate"], result)
        with sessions.index(self.store) as db:
            row = db.execute("SELECT session_id FROM tasks WHERE task_id='old'").fetchone()
            self.assertEqual(row[0], "sid-old")
            count = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            self.assertEqual(count, 1)

    def test_v0_database_upgrades_losslessly(self):
        self.legacy_db(0)
        self.check_upgraded()

    def test_v1_database_upgrades_losslessly(self):
        self.legacy_db(1, with_root=True)
        self.check_upgraded()


class EventStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.tag = scope.scope_id("chat", str(self.root))
        self.other = scope.scope_id("other", str(self.root))

    def add(self, event_id, kind, job_id="job-1", scope_id=None, run_id="run-1", payload=None):
        return events.append_event(self.store, event_id=event_id, kind=kind,
                                   scope_id=self.tag if scope_id is None else scope_id,
                                   run_id=run_id, job_id=job_id, task_id="task-1",
                                   payload=payload or {})

    def test_seq_monotonic_and_cursor_pagination(self):
        seqs = [self.add(f"e{i}", "progress", payload=dict(i=i))["seq"] for i in range(1, 8)]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(set(seqs)), 7)
        first = events.read_events(self.store, after_seq=0, limit=3, run_id="run-1", scope_id=self.tag)
        self.assertEqual([e["seq"] for e in first["events"]], seqs[:3])
        self.assertTrue(first["has_more"])
        self.assertEqual(first["next_seq"], seqs[2])
        self.assertEqual(first["last_seq"], seqs[-1])
        second = events.read_events(self.store, after_seq=first["next_seq"], limit=3,
                                    run_id="run-1", scope_id=self.tag)
        self.assertEqual([e["seq"] for e in second["events"]], seqs[3:6])
        self.assertTrue(second["has_more"])
        third = events.read_events(self.store, after_seq=second["next_seq"], limit=3,
                                   run_id="run-1", scope_id=self.tag)
        self.assertEqual([e["seq"] for e in third["events"]], seqs[6:])
        self.assertFalse(third["has_more"])
        self.assertEqual(third["next_seq"], seqs[-1])
        end = events.read_events(self.store, after_seq=third["next_seq"], limit=3,
                                 run_id="run-1", scope_id=self.tag)
        self.assertEqual(end["events"], [])
        self.assertFalse(end["has_more"])
        self.assertEqual(end["next_seq"], seqs[-1])

    def test_duplicate_event_id_is_ignored(self):
        first = self.add("dup-1", "running")
        second = self.add("dup-1", "completed")
        self.assertTrue(first["ok"] and not first["duplicate"])
        self.assertTrue(second["duplicate"], second)
        self.assertEqual(second["seq"], first["seq"])
        page = events.read_events(self.store, scope_id=self.tag, run_id="run-1")
        self.assertEqual(len(page["events"]), 1)
        self.assertEqual(page["events"][0]["kind"], "running")

    def test_terminal_protection_blocks_late_and_conflicting_events(self):
        self.assertTrue(self.add("t-q", "queued")["ok"])
        self.assertTrue(self.add("t-r", "running")["ok"])
        done = self.add("t-c", "completed", payload=dict(status="completed"))
        self.assertTrue(done["ok"] and not done["ignored"], done)
        late = self.add("t-late", "running")
        self.assertTrue(late["ignored"], late)
        conflict = self.add("t-fail", "failed")
        self.assertTrue(conflict["ignored"], conflict)
        repeat = self.add("t-c2", "completed")
        self.assertTrue(repeat["ignored"], repeat)
        exact = self.add("t-c", "completed")
        self.assertTrue(exact["duplicate"], exact)
        page = events.read_events(self.store, scope_id=self.tag, job_id="job-1")
        self.assertEqual([e["kind"] for e in page["events"]], ["queued", "running", "completed"])
        self.assertTrue(self.add("t-other", "running", job_id="job-2")["ok"])

    def test_out_of_order_events_do_not_regress_terminal_state(self):
        self.assertTrue(self.add("o-c", "completed", job_id="job-3")["ok"])
        for eid, kind in (("o-q", "queued"), ("o-r", "running"), ("o-p", "progress"), ("o-f", "failed")):
            result = self.add(eid, kind, job_id="job-3")
            self.assertTrue(result["ignored"], result)
        page = events.read_events(self.store, scope_id=self.tag, job_id="job-3")
        self.assertEqual([e["kind"] for e in page["events"]], ["completed"])
        self.assertTrue(self.add("o-run-first", "running", job_id="job-4")["ok"])
        self.assertTrue(self.add("o-queued-late", "queued", job_id="job-4")["ok"])
        ordered = events.read_events(self.store, scope_id=self.tag, job_id="job-4")
        self.assertEqual([e["seq"] for e in ordered["events"]],
                         sorted(e["seq"] for e in ordered["events"]))
        self.assertEqual([e["kind"] for e in ordered["events"]], ["running", "queued"])

    def test_scope_isolation(self):
        self.assertTrue(self.add("a1", "running", job_id="job-a")["ok"])
        self.assertTrue(self.add("b1", "running", job_id="job-b", scope_id=self.other)["ok"])
        self.assertTrue(self.add("a2", "progress", job_id="job-a2", run_id="run-2")["ok"])
        a = events.read_events(self.store, scope_id=self.tag, run_id="run-1")
        self.assertEqual([e["event_id"] for e in a["events"]], ["a1"])
        b = events.read_events(self.store, scope_id=self.other, run_id="run-1")
        self.assertEqual([e["event_id"] for e in b["events"]], ["b1"])
        cross = events.read_events(self.store, scope_id=self.tag, job_id="job-b")
        self.assertEqual(cross["events"], [])
        all_a = events.read_events(self.store, scope_id=self.tag)
        self.assertEqual({e["event_id"] for e in all_a["events"]}, {"a1", "a2"})
        empty = events.read_events(self.store, scope_id="")
        self.assertEqual(empty["events"], [])

    def test_sensitive_payload_redaction_and_truncation(self):
        result = events.append_event(
            self.store, event_id="secret-1", kind="progress", scope_id=self.tag,
            run_id="run-1", job_id="job-s",
            payload=dict(api_key=SECRET, password="hunter2", note=f"Bearer {SECRET}",
                         text="x" * 12000))
        self.assertTrue(result["ok"], result)
        page = events.read_events(self.store, scope_id=self.tag, job_id="job-s")
        self.assertEqual(len(page["events"]), 1)
        serialized = json.dumps(page["events"][0]["payload"])
        self.assertNotIn(SECRET, serialized)
        self.assertNotIn("hunter2", serialized)
        self.assertTrue(page["events"][0]["payload"].get("truncated"))
        with sessions.index(self.store) as db:
            raw = db.execute("SELECT payload FROM events WHERE event_id='secret-1'").fetchone()[0]
        self.assertLessEqual(len(raw), events.MAX_PAYLOAD)
        self.assertNotIn(SECRET, raw)
        self.assertNotIn("hunter2", raw)


class _Clock:
    def __init__(self):
        self.now = 1000.0
        self.started = self.now

    def monotonic(self):
        return self.now

    async def sleep(self, delay):
        self.now += max(0.0, float(delay))


class FollowLongWaitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.tag = scope.scope_id("chat", str(self.root))
        self.run = "run_" + "a" * 32

    def test_long_run_converges_in_one_follow_beyond_old_20s_window(self):
        bridge = types.SimpleNamespace(_STORE=self.store)
        clock = _Clock()
        real_to_thread = asyncio.to_thread
        calls = []
        events.append_event(self.store, event_id="job-1:queued", kind="queued",
                            scope_id=self.tag, run_id=self.run, job_id="job-1",
                            task_id="task-1", payload=dict(status="queued"))

        def fake_status(b, tag, run):
            calls.append(clock.now - clock.started)
            elapsed = clock.now - clock.started
            done = elapsed >= 25.0
            job = dict(job_id="job-1", status="completed" if done else "running",
                       verification="not_run")
            return dict(ok=True, run_id=run, jobs=[job], expected=1, pending=not done,
                        terminal_count=1 if done else 0, summary_ready=done,
                        outcome="completed" if done else "running",
                        reported_non_cached_tokens=0 if done else None,
                        usage_complete=done,
                        next="review_results_and_checks" if done else "dsh_follow")

        fake_asyncio = types.SimpleNamespace(sleep=clock.sleep, to_thread=real_to_thread)
        with patch.object(delegation, "time", types.SimpleNamespace(monotonic=clock.monotonic)), \
             patch.object(delegation, "asyncio", fake_asyncio), \
             patch.object(delegation, "status", fake_status):
            report = asyncio.run(delegation.follow(bridge, self.tag, self.run, 60, 0))
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["summary_ready"], report)
        self.assertEqual(report["terminal_count"], 1)
        self.assertEqual(report["expected"], 1)
        self.assertEqual(report["outcome"], "completed")
        self.assertFalse(report["pending"])
        self.assertGreaterEqual(clock.now - clock.started, 25.0)
        self.assertGreater(len(calls), 1)
        self.assertEqual(report["after_seq"], report["next_seq"])
        self.assertTrue(report["events"])
        self.assertEqual(sum(1 for e in report["events"] if e["event_id"] == self.run + ":summary"), 1)
        with patch.object(delegation, "time", types.SimpleNamespace(monotonic=clock.monotonic)), \
             patch.object(delegation, "asyncio", fake_asyncio), \
             patch.object(delegation, "status", fake_status):
            again = asyncio.run(delegation.follow(bridge, self.tag, self.run, 0, report["next_seq"]))
            too_long = asyncio.run(delegation.follow(bridge, self.tag, self.run, 121, 0))
            max_ok = asyncio.run(delegation.follow(bridge, self.tag, self.run, 120, 0))
        self.assertEqual(again["events"], [])
        self.assertEqual(too_long["reason"], "invalid_wait")
        self.assertTrue(max_ok["ok"], max_ok)
        self.assertEqual(delegation.MAX_WAIT, 120)
        page = events.read_events(self.store, scope_id=self.tag, run_id=self.run, limit=200)
        summaries = [e for e in page["events"] if e["event_id"] == self.run + ":summary"]
        self.assertEqual(len(summaries), 1, page["events"])


class DelegationEventTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        plugin = self.root / "plugin"
        build(plugin, self.root / "no-registration")
        self.cmd = [sys.executable, str(plugin / "serve.py")]
        self.home = make_home(self.root, "home", self.root, 1, dict(memory_isolation="strict"))
        stub = self.root / "offline.py"
        stub.write_text("""import json,os,sys,time,uuid
from pathlib import Path
text=sys.stdin.read()
sid=sys.argv[sys.argv.index('--session-id')+1] if '--session-id' in sys.argv else uuid.uuid4().hex
counter=Path('order.bin')
fd=os.open(str(counter),os.O_CREAT|os.O_WRONLY|os.O_APPEND)
try:
    os.write(fd,b'x')
finally:
    os.close(fd)
n=max(0,counter.stat().st_size-1)
time.sleep((0.25,0.55,0.85)[n%3])
print(json.dumps(dict(type='session',sessionId=sid)),flush=True)
print(json.dumps(dict(type='status',phase='step_end',usage=dict(inputTokens=12,outputTokens=4))))
print(json.dumps(dict(type='final',reason=dict(kind='completed'),sessionId=sid,text='done')))
""", encoding="utf8")
        self.env = dict({k: v for k, v in os.environ.items() if not k.startswith("DSH_")},
                        DSH_HOME=str(self.home), DSH_MCP_NODE=sys.executable,
                        DSH_MCP_CLI_JS=str(stub))
        self.tag = scope.scope_id("chat", str(self.root))
        self.other = scope.scope_id("other", str(self.root))
        self.sel = dict(cwd=str(self.root), scope_id=self.tag)

    def store_dir(self):
        stores = list(self.home.rglob("tasks.sqlite"))
        self.assertEqual(len(stores), 1, stores)
        return stores[0].parent

    def test_parallel_staggered_jobs_summarize_once_with_cursor(self):
        plan = dict(self.sel, goal="read sources", parallel_goals=["check tests", "check docs"],
                    request_id="m153-1", token_budget=30001)
        with connect(self.cmd, self.root, self.env) as rpc:
            call = caller(rpc)
            first = call("dsh_delegate", **plan, wait_seconds=0)
            self.assertTrue(first.get("ok"), first)
            self.assertTrue(first["pending"], first)
            self.assertEqual(first["terminal_count"], 0)
            self.assertFalse(first["summary_ready"])
            run = first["run_id"]
            report = call("dsh_follow", run_id=run, scope_id=self.tag, wait_seconds=30)
            self.assertTrue(report.get("ok"), report)
            self.assertTrue(report["summary_ready"], report)
            self.assertEqual(report["terminal_count"], 3)
            self.assertEqual(report["expected"], 3)
            self.assertEqual(report["outcome"], "completed", report)
            self.assertFalse(report["pending"])
            self.assertEqual(len(report["jobs"]), 3)
            self.assertTrue(all(j["status"] == "completed" for j in report["jobs"]))
            self.assertEqual(report["after_seq"], report["next_seq"])
            self.assertTrue(report["events"])
            self.assertTrue(all(e["scope_id"] == self.tag for e in report["events"]))
            again = call("dsh_follow", run_id=run, scope_id=self.tag, wait_seconds=0,
                         after_seq=report["next_seq"])
            self.assertEqual(again["events"], [], again)
            self.assertEqual(again["terminal_count"], 3)
            self.assertTrue(again["summary_ready"])
            self.assertEqual(again["next_seq"], report["next_seq"])
        store = self.store_dir()
        page = events.read_events(store, after_seq=0, limit=200, scope_id=self.tag, run_id=run)
        all_events = page["events"]
        summary = [e for e in all_events if e["event_id"] == run + ":summary"]
        self.assertEqual(len(summary), 1, all_events)
        self.assertEqual(summary[0]["kind"], "completed")
        self.assertEqual(summary[0]["payload"]["terminal_count"], 3)
        self.assertEqual(summary[0]["payload"]["expected"], 3)
        self.assertEqual(summary[0]["payload"]["outcome"], "completed")
        terminals = [e for e in all_events if e["job_id"] and e["kind"] in events.TERMINAL_KINDS]
        self.assertEqual(len(terminals), 3, all_events)
        self.assertEqual({e["job_id"] for e in terminals}, {j["job_id"] for j in report["jobs"]})
        self.assertTrue(any(e["kind"] == "queued" for e in all_events))
        self.assertTrue(any(e["kind"] == "running" for e in all_events))
        other = events.read_events(store, after_seq=0, limit=200, scope_id=self.other, run_id=run)
        self.assertEqual(other["events"], [])

    def test_legacy_calls_and_wait_bounds_remain_compatible(self):
        with connect(self.cmd, self.root, self.env) as rpc:
            call = caller(rpc)
            self.assertEqual(call("dsh_follow", run_id="run_" + "0" * 32,
                                  scope_id=self.tag, wait_seconds=121)["reason"], "invalid_wait")
            self.assertEqual(call("dsh_delegate", goal="x", **self.sel,
                                  wait_seconds=121)["reason"], "invalid_wait")
            res = call("dsh_delegate", goal="short", **self.sel, wait_seconds=0)
            self.assertTrue(res["pending"], res)
            run = res["run_id"]
            report = call("dsh_follow", run_id=run, scope_id=self.tag)
            self.assertTrue(report["ok"], report)
            for key in ("run_id", "jobs", "expected", "pending", "outcome",
                        "reported_non_cached_tokens", "usage_complete", "next",
                        "terminal_count", "summary_ready"):
                self.assertIn(key, report)
            job = report["jobs"][0]
            for key in ("job_id", "task_id", "index", "status", "phase", "steps", "reason",
                        "next", "verification", "checks", "result_available", "text",
                        "truncated", "turns", "possibly_stalled", "budget", "tokens",
                        "usage_status", "routing", "budget_exceeded", "model", "attempts",
                        "compact_hint", "repair_stop"):
                self.assertIn(key, job)
            self.assertEqual(job["status"], "completed")
            self.assertEqual(job["text"], "done")
            self.assertEqual(report["outcome"], "completed")
            self.assertTrue(report["summary_ready"])
            old_upper = call("dsh_follow", run_id=run, scope_id=self.tag, wait_seconds=20)
            self.assertTrue(old_upper["ok"], old_upper)
            new_upper = call("dsh_follow", run_id=run, scope_id=self.tag, wait_seconds=120)
            self.assertTrue(new_upper["ok"], new_upper)
            self.assertTrue(new_upper["summary_ready"])


if __name__ == "__main__":
    unittest.main()
