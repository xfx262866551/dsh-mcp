"""M16.3 interactions hardening, optional ACP adapter and M15 MCP wiring tests."""
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

from dsh_mcp import acp, backends, delegation, events, interactions, scope, sessions

SECRET = "sk-" + "z" * 28


def raw_sql(store, sql, args=()):
    db = sqlite3.connect(Path(store) / "tasks.sqlite", timeout=10)
    try:
        rows = db.execute(sql, args).fetchall()
        return rows
    finally:
        db.close()


class InteractionHardeningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.project = self.root / "proj"
        self.other_project = self.root / "other"
        self.project.mkdir()
        self.other_project.mkdir()
        self.tag = scope.scope_id("chat", str(self.project))
        self.other_tag = scope.scope_id("chat", str(self.other_project))
        with sessions.index(self.store):
            pass

    def create(self, kind="approval", job="job-1", iid="", ttl=300, now=1000.0, run_id="run_1"):
        return interactions.create_interaction(
            self.store, kind, self.tag, str(self.project), job, "task-1", "approve action",
            ttl_sec=ttl, interaction_id=iid, run_id=run_id, now=now)

    def test_norm_cwd_rejects_empty_and_none(self):
        for bad in (None, "", "   "):
            with self.assertRaises(ValueError):
                interactions._norm_cwd(bad)
            with self.assertRaises(ValueError):
                interactions.create_interaction(
                    self.store, "approval", self.tag, bad, "job-x", "t", "p")
            with self.assertRaises(ValueError):
                interactions.respond_interaction(
                    self.store, "int_missing", self.tag, bad, "approve", job_id="job-x")
            with self.assertRaises(ValueError):
                interactions.consume_approval(self.store, "int_missing", self.tag, bad, "job-x")

    def test_respond_requires_matching_job_id(self):
        iid = self.create(job="job-bound")["interaction_id"]
        missing = interactions.respond_interaction(
            self.store, iid, self.tag, str(self.project), "approve", now=1002.0)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["reason"], "invalid_input")

        wrong = interactions.respond_interaction(
            self.store, iid, self.tag, str(self.project), "approve", now=1002.0, job_id="job-other")
        self.assertFalse(wrong["ok"])
        self.assertEqual(wrong["reason"], "job_mismatch")
        self.assertNotIn("status", wrong)

        cross_scope = interactions.respond_interaction(
            self.store, iid, self.other_tag, str(self.project), "approve", now=1002.0, job_id="job-bound")
        self.assertEqual(cross_scope["reason"], "not_found")

        ok = interactions.respond_interaction(
            self.store, iid, self.tag, str(self.project), "approve", now=1002.0, job_id="job-bound")
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(ok["status"], "approved")

    def test_consume_checks_expiry_and_writes_consumed_audit(self):
        iid = self.create(job="job-exp-consume", ttl=10, now=1000.0)["interaction_id"]
        self.assertTrue(interactions.respond_interaction(
            self.store, iid, self.tag, str(self.project), "approve", now=1002.0, job_id="job-exp-consume")["ok"])
        late = interactions.consume_approval(
            self.store, iid, self.tag, str(self.project), "job-exp-consume", now=1010.0)
        self.assertFalse(late["ok"], late)
        self.assertEqual(late["reason"], "expired")
        self.assertFalse(late["consumed"])
        status = raw_sql(self.store, "SELECT status, consumed FROM interactions WHERE interaction_id=?", (iid,))[0]
        self.assertEqual(status, ("expired", 0))
        kinds = [r[0] for r in raw_sql(self.store, "SELECT kind FROM events")]
        self.assertIn("interaction_expired", kinds)
        self.assertNotIn("interaction_consumed", kinds)

        fresh = self.create(job="job-consume", now=1000.0)["interaction_id"]
        self.assertTrue(interactions.respond_interaction(
            self.store, fresh, self.tag, str(self.project), "approve", now=1002.0, job_id="job-consume")["ok"])
        first = interactions.consume_approval(
            self.store, fresh, self.tag, str(self.project), "job-consume", now=1003.0)
        self.assertTrue(first["ok"] and first["consumed"], first)
        again = interactions.consume_approval(
            self.store, fresh, self.tag, str(self.project), "job-consume", now=1004.0)
        self.assertEqual(again["reason"], "already_consumed")
        rows = raw_sql(self.store, "SELECT event_id, kind, payload FROM events WHERE kind='interaction_consumed'")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], f"{fresh}:consumed")
        self.assertEqual(json.loads(rows[0][2])["interaction_id"], fresh)

    def test_store_uses_immediate_and_concurrent_duplicate_returns_duplicate(self):
        with interactions._store(self.store) as db:
            self.assertTrue(db.in_transaction)

        count = 6
        barrier = threading.Barrier(count)
        results = []
        lock = threading.Lock()

        def worker(n):
            barrier.wait(timeout=5)
            r = interactions.create_interaction(
                self.store, "approval", self.tag, str(self.project), "job-dup", "task-1",
                "same id", interaction_id="int_concurrent_dup")
            with lock:
                results.append(r)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
        self.assertEqual(len(results), count)
        oks = [r for r in results if r["ok"]]
        self.assertEqual(len(oks), 1, results)
        for r in results:
            if not r["ok"]:
                self.assertEqual(r["reason"], "duplicate", r)
        self.assertEqual(raw_sql(self.store, "SELECT COUNT(*) FROM interactions WHERE interaction_id='int_concurrent_dup'")[0][0], 1)

    def test_cancel_requires_job_or_explicit_cancel_all(self):
        a = self.create(job="job-a")["interaction_id"]
        b = self.create(job="job-b")["interaction_id"]
        c = self.create(job="job-c")["interaction_id"]
        with self.assertRaises(ValueError):
            interactions.cancel_interactions(self.store, "", scope_id=self.tag)
        with self.assertRaises(ValueError):
            interactions.cancel_interactions(self.store, scope_id=self.tag)
        self.assertEqual(len(interactions.list_pending(self.store, self.tag, now=1001.0)["interactions"]), 3)

        one = interactions.cancel_interactions(self.store, "job-a", scope_id=self.tag)
        self.assertEqual(one["cancelled"], [a])

        all_in_scope = interactions.cancel_interactions(
            self.store, scope_id=self.tag, cancel_all=True)
        self.assertTrue(all_in_scope["ok"])
        self.assertEqual(set(all_in_scope["cancelled"]), {b, c})

        other_scope_iid = interactions.create_interaction(
            self.store, "approval", self.other_tag, str(self.other_project), "job-o", "t",
            "other scope")["interaction_id"]
        interactions.cancel_interactions(self.store, scope_id=self.tag, cancel_all=True)
        row = raw_sql(self.store, "SELECT status FROM interactions WHERE interaction_id=?", (other_scope_iid,))[0]
        self.assertEqual(row[0], "pending")


class FakeTransport:
    """Scripted duplex JSON-RPC transport for ACP unit tests."""

    def __init__(self):
        self.sent = []
        self.inbox = []
        self.closed = False
        self.on_send = None
        self._cv = threading.Condition()

    def feed(self, message):
        with self._cv:
            self.inbox.append(message)
            self._cv.notify_all()

    def send(self, message):
        self.sent.append(message)
        if self.on_send is not None:
            self.on_send(message)

    def recv(self, timeout=None):
        with self._cv:
            if not self.inbox:
                self._cv.wait(timeout if timeout is not None else 0.1)
            if self.inbox:
                return self.inbox.pop(0)
            return None

    def close(self):
        self.closed = True


class ACPTurnTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        with sessions.index(self.store):
            pass
        self.tag = scope.scope_id("chat", str(self.root))
        self.cwd = str(self.root)

    def scripted_transport(self, permission_options=None, hold_prompt=True):
        t = FakeTransport()
        state = {"prompt_id": None}
        options = permission_options or [
            {"optionId": "opt-allow", "kind": "allow_once"},
            {"optionId": "opt-reject", "kind": "reject_once"},
        ]

        def on_send(msg):
            method = msg.get("method")
            if method == "initialize":
                t.feed({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": 1}})
            elif method == "session/new":
                t.feed({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": "sess-1"}})
            elif method == "session/prompt":
                state["prompt_id"] = msg["id"]
                t.feed({"jsonrpc": "2.0", "method": "session/update",
                        "params": {"sessionId": "sess-1",
                                   "update": {"sessionUpdate": "agent_message_chunk",
                                              "content": {"type": "text", "text": "working"}}}})
                t.feed({"jsonrpc": "2.0", "id": "srv-perm-1", "method": "session/requestPermission",
                        "params": {"sessionId": "sess-1",
                                   "toolCall": {"title": "Write file", "kind": "edit"},
                                   "options": options}})
                if not hold_prompt:
                    t.feed({"jsonrpc": "2.0", "id": state["prompt_id"], "result": {"stopReason": "end_turn"}})
            # JSON-RPC response to the server's permission request (has result, no method)
            if msg.get("id") == "srv-perm-1" and "method" not in msg and hold_prompt:
                t.feed({"jsonrpc": "2.0", "id": state["prompt_id"], "result": {"stopReason": "end_turn"}})
        t.on_send = on_send
        return t

    @staticmethod
    def _finish_prompt(t, prompt_msg):
        t.feed({"jsonrpc": "2.0", "id": prompt_msg["id"], "result": {"stopReason": "end_turn"}})

    def _prompt_request(self, transport):
        for m in transport.sent:
            if m.get("method") == "session/prompt":
                return m
        return None

    def test_gate_rejects_without_opt_in_and_never_starts(self):
        t = self.scripted_transport()
        client = acp.ACPClient(transport=t, cwd=self.cwd, allow_unverified=False)
        state = client.start()
        self.assertFalse(state["ok"])
        self.assertEqual(state["reason"], "backend_unverified")
        self.assertEqual(t.sent, [])
        client.close()

        result = acp.run_acp_turn("hello", transport=t, cwd=self.cwd, allow_unverified=False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "backend_unverified")
        self.assertEqual(t.sent, [])

    def test_allow_deny_and_timeout_paths_via_handler(self):
        for decision, expected_kind, expected_option in (
                ("allow", "approved", "opt-allow"),
                ("deny", "denied", "opt-reject")):
            t = self.scripted_transport()
            handler_calls = []

            def handler(ctx, _d=decision):
                handler_calls.append(ctx)
                return _d

            result = acp.run_acp_turn(
                "do work", transport=t, cwd=self.cwd, scope_id=self.tag, job_id="job-acp",
                task_id="task-acp", run_id="run_acp", store=self.store,
                allow_unverified=True, on_permission=handler)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["experimental"])
            self.assertEqual(result["session_id"], "sess-1")
            self.assertEqual(result["stop_reason"], "end_turn")
            self.assertEqual(len(handler_calls), 1)
            self.assertIsNotNone(handler_calls[0]["interaction"])
            perm_resp = [m for m in t.sent if m.get("id") == "srv-perm-1"][0]
            self.assertEqual(perm_resp["result"], {"outcome": {"outcome": "selected", "optionId": expected_option}})
            iid = handler_calls[0]["interaction"]["interaction_id"]
            status = raw_sql(self.store, "SELECT status FROM interactions WHERE interaction_id=?", (iid,))[0][0]
            self.assertEqual(status, expected_kind)

        # Timeout from handler decision never approves; interaction left to expire.
        t = self.scripted_transport()
        result = acp.run_acp_turn(
            "do work", transport=t, cwd=self.cwd, scope_id=self.tag, job_id="job-timeout",
            store=self.store, allow_unverified=True, on_permission=lambda ctx: "timeout",
            permission_timeout=0.2)
        self.assertTrue(result["ok"], result)
        perm_resp = [m for m in t.sent if m.get("id") == "srv-perm-1"][0]
        self.assertEqual(perm_resp["result"], {"outcome": {"outcome": "cancelled"}})

    def test_session_update_written_to_event_stream(self):
        t = self.scripted_transport(hold_prompt=False)
        result = acp.run_acp_turn(
            "hello", transport=t, cwd=self.cwd, scope_id=self.tag, job_id="job-ev",
            run_id="run_ev", store=self.store, allow_unverified=True,
            on_permission=lambda ctx: "allow")
        self.assertTrue(result["ok"], result)
        page = events.read_events(self.store, scope_id=self.tag, run_id="run_ev")
        updates = [e for e in page["events"] if e["kind"] == "session_update"]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["payload"]["update"]["sessionUpdate"], "agent_message_chunk")

    def test_external_interaction_responder_and_default_deny(self):
        # Without handler, external dsh_respond_interaction resolution bridges the callback.
        t = self.scripted_transport()
        seen_iids = []

        def external_responder():
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                listed = interactions.list_pending(self.store, self.tag, job_id="job-ext")
                if listed.get("interactions"):
                    rec = listed["interactions"][0]
                    seen_iids.append(rec["interaction_id"])
                    interactions.respond_interaction(
                        self.store, rec["interaction_id"], self.tag, self.cwd, "approve",
                        job_id="job-ext")
                    return
                time.sleep(0.02)

        th = threading.Thread(target=external_responder)
        th.start()
        result = acp.run_acp_turn(
            "external approve", transport=t, cwd=self.cwd, scope_id=self.tag, job_id="job-ext",
            store=self.store, allow_unverified=True, permission_timeout=5, timeout=10)
        th.join(timeout=6)
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(seen_iids), 1)
        perm_resp = [m for m in t.sent if m.get("id") == "srv-perm-1"][0]
        self.assertEqual(perm_resp["result"]["outcome"]["optionId"], "opt-allow")

        # No store and no handler must default to deny (reject option), never auto-allow.
        t2 = self.scripted_transport()
        result2 = acp.run_acp_turn(
            "no context", transport=t2, cwd=self.cwd, allow_unverified=True)
        self.assertTrue(result2["ok"], result2)
        perm_resp2 = [m for m in t2.sent if m.get("id") == "srv-perm-1"][0]
        self.assertEqual(perm_resp2["result"]["outcome"]["optionId"], "opt-reject")

    def test_real_subprocess_stdio_turn(self):
        server_script = (
            "import sys, json\n"
            "for line in sys.stdin:\n"
            "    line = line.strip()\n"
            "    if not line: continue\n"
            "    m = json.loads(line)\n"
            "    if m.get('method') == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':1}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "    elif m.get('method') == 'session/new':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':{'sessionId':'sub-1'}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "    elif m.get('method') == 'session/prompt':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc':'2.0','method':'session/update','params':{'sessionId':'sub-1','update':{'sessionUpdate':'agent_message_chunk','content':{'text':'ok'}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':{'stopReason':'end_turn'}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
        )
        result = acp.run_acp_turn(
            "ping", command=[sys.executable, "-c", server_script],
            cwd=self.cwd, scope_id=self.tag, run_id="run_sub", store=self.store,
            allow_unverified=True, timeout=15)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["session_id"], "sub-1")
        self.assertEqual(result["stop_reason"], "end_turn")
        page = events.read_events(self.store, scope_id=self.tag, run_id="run_sub")
        self.assertTrue(any(e["kind"] == "session_update" for e in page["events"]))


class _FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn
        return decorator


class _FakePolicy:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def contains(self, cwd, tag=''):
        try:
            Path(cwd).resolve().relative_to(self.root)
            return True
        except Exception:
            return False

    def accepts_row(self, row):
        return True

    maximum = "workspace-write"
    suites = []
    max_repairs = 0
    worktree_root = ""
    memory_isolation = "strict"


class _FakeBridge:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.project_dir = self.root / "proj"
        self.other_dir = self.root / "other"
        self.project_dir.mkdir()
        self.other_dir.mkdir()
        self._STORE = self.root / "store"
        self.POLICY = _FakePolicy(self.root)
        self._ACTIVE = ("queued", "running", "cancelling")
        self._LIMIT = 4
        self.mcp = _FakeMCP()
        self._jobs = {}
        with sessions.index(self._STORE):
            pass
        with self._journal() as db:
            db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, state TEXT, ts REAL, data TEXT)")

    def _preflight(self, *args, **kwargs):
        return None

    @contextmanager
    def _journal(self):
        db = sqlite3.connect(self._STORE / "jobs.sqlite", timeout=10)
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def _plain_task_id(self, row):
        return row.get("task_id", "task-1")

    def add_job(self, jid, tag, run_id, status="running", index=0, count=1, cwd=None):
        row = dict(job_id=jid, task_id=f"task-{index}", scope_id=tag, cwd=str(cwd or self.project_dir),
                   status=status, started_at=time.time(), finished_at=None,
                   progress={"last_event": time.time(), "phase": "tool"},
                   budget=1000, delegation=dict(run_id=run_id, index=index, count=count))
        self._jobs[jid] = row
        with self._journal() as db:
            db.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?,?)",
                       (jid, status, row["started_at"], json.dumps(row)))

    def dsh_get_task(self, jid, scope_id="", task_id=""):
        row = self._jobs.get(jid, {})
        return json.dumps(dict(status=row.get("status", "running"), progress=row.get("progress", {})))


class DelegationWiringTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.b = _FakeBridge(self.root)
        delegation.register(self.b)
        self.tools = self.b.mcp.tools
        self.cwd = str(self.b.project_dir)
        self.tag = scope.scope_id("chat", self.cwd)
        self.other_cwd = str(self.b.other_dir)
        self.other_tag = scope.scope_id("chat", self.other_cwd)

    def call(self, name, **kwargs):
        return json.loads(self.tools[name](**kwargs))

    def test_three_tools_registered_and_tool_contract_sets(self):
        self.assertTrue({"dsh_list_pending_interactions", "dsh_respond_interaction", "dsh_read_events"} <= set(self.tools))
        self.assertEqual(delegation.TOOLS, set(self.tools))

    def test_list_and_respond_scope_job_binding(self):
        own = interactions.create_interaction(
            self.b._STORE, "approval", self.tag, self.cwd, "job-1", "t1", "deploy " + SECRET,
            run_id="run_own")
        foreign = interactions.create_interaction(
            self.b._STORE, "approval", self.other_tag, self.other_cwd, "job-x", "t2", "foreign",
            run_id="run_other")
        q = interactions.create_interaction(
            self.b._STORE, "question", self.tag, self.cwd, "job-2", "t3", "which branch?",
            run_id="run_q")

        listed = self.call("dsh_list_pending_interactions", cwd=self.cwd, scope_id=self.tag)
        self.assertTrue(listed["ok"])
        ids = {x["interaction_id"] for x in listed["interactions"]}
        self.assertEqual(ids, {own["interaction_id"], q["interaction_id"]})
        self.assertNotIn(SECRET, json.dumps(listed))

        filtered = self.call("dsh_list_pending_interactions", cwd=self.cwd, scope_id=self.tag, job_id="job-2")
        self.assertEqual([x["interaction_id"] for x in filtered["interactions"]], [q["interaction_id"]])

        # Wrong job_id / empty job_id rejected; cross-scope cwd+scope pair denied or not_found.
        wrong_job = self.call("dsh_respond_interaction", cwd=self.cwd, scope_id=self.tag,
                              job_id="job-wrong", interaction_id=own["interaction_id"], decision="approve")
        self.assertFalse(wrong_job["ok"])
        self.assertEqual(wrong_job["reason"], "job_mismatch")

        ok = self.call("dsh_respond_interaction", cwd=self.cwd, scope_id=self.tag,
                       job_id="job-1", interaction_id=own["interaction_id"], decision="approve")
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(ok["status"], "approved")

        cross = self.call("dsh_respond_interaction", cwd=self.cwd, scope_id=self.tag,
                          job_id="job-x", interaction_id=foreign["interaction_id"], decision="approve")
        self.assertFalse(cross["ok"])
        self.assertIn(cross["reason"], ("not_found", "job_mismatch"))

        bad_scope = self.call("dsh_list_pending_interactions", cwd=self.cwd, scope_id=self.other_tag)
        self.assertFalse(bad_scope["ok"])

        answered = self.call("dsh_respond_interaction", cwd=self.cwd, scope_id=self.tag,
                             job_id="job-2", interaction_id=q["interaction_id"], decision="answer", answer="main")
        self.assertTrue(answered["ok"], answered)
        self.assertEqual(answered["status"], "answered")

    def test_read_events_cursor_and_isolation(self):
        for i in range(5):
            events.append_event(self.b._STORE, event_id=f"e{i}", kind="progress", scope_id=self.tag,
                                run_id="run_A", job_id="job-1", payload={"i": i})
        events.append_event(self.b._STORE, event_id="other-1", kind="progress", scope_id=self.other_tag,
                            run_id="run_A", job_id="job-1", payload={"foreign": True})

        page1 = self.call("dsh_read_events", cwd=self.cwd, scope_id=self.tag, run_id="run_A", limit=2)
        self.assertTrue(page1["ok"])
        self.assertEqual(len(page1["events"]), 2)
        self.assertTrue(page1["has_more"])
        self.assertTrue(all(e["scope_id"] == self.tag for e in page1["events"]))
        cursor = page1["next_seq"]

        page2 = self.call("dsh_read_events", cwd=self.cwd, scope_id=self.tag,
                          after_seq=cursor, limit=10)
        ids = [e["event_id"] for e in page2["events"]]
        self.assertTrue(all(e["scope_id"] == self.tag for e in page2["events"]))
        self.assertNotIn("other-1", ids)
        self.assertTrue(all(e["seq"] > cursor for e in page2["events"]))

        by_job = self.call("dsh_read_events", cwd=self.cwd, scope_id=self.tag, job_id="missing-job")
        self.assertEqual(by_job["events"], [])

    def test_follow_reports_input_required_without_breaking_contract(self):
        run = "run_" + "b" * 32
        self.b.add_job("j1", self.tag, run, status="running", index=0, count=1)
        # Also add a foreign-scope interaction that must never leak into this run's follow.
        interactions.create_interaction(
            self.b._STORE, "approval", self.other_tag, self.other_cwd, "job-other", "t",
            "other run", run_id=run)
        inter = interactions.create_interaction(
            self.b._STORE, "approval", self.tag, self.cwd, "j1", "task-0", "allow write?",
            run_id=run)

        report = asyncio.run(delegation.follow(self.b, self.tag, run, 1.0, 0))
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["input_required"])
        self.assertEqual([x["interaction_id"] for x in report["pending_interactions"]],
                         [inter["interaction_id"]])
        self.assertTrue(report["pending"])
        self.assertEqual(report["expected"], 1)
        self.assertIn("outcome", report)
        self.assertIn("events", report)

        # Resolving interaction lets follow converge to the terminal contract.
        interactions.respond_interaction(
            self.b._STORE, inter["interaction_id"], self.tag, self.cwd, "deny", job_id="j1")
        self.b.add_job("j1", self.tag, run, status="completed", index=0, count=1)
        final = asyncio.run(delegation.follow(self.b, self.tag, run, 0.2, 0))
        self.assertTrue(final["ok"])
        self.assertFalse(final["input_required"])
        self.assertEqual(final["pending_interactions"], [])
        self.assertTrue(final["summary_ready"])
        self.assertEqual(final["outcome"], "completed")

    def test_delegate_replay_assessment_fields(self):
        undelivered = delegation.replay_assessment(delivered=False, error_code="ECONNREFUSED")
        self.assertTrue(undelivered["safe_to_retry"])
        self.assertEqual(undelivered["replay_policy"], "retry_pre_dispatch")
        self.assertTrue(undelivered["not_delivered"])

        ambiguous = delegation.replay_assessment(delivered=False, error_code=-32002)
        self.assertFalse(ambiguous["safe_to_retry"])
        self.assertEqual(ambiguous["replay_policy"], "pending_reconcile")
        self.assertFalse(ambiguous["not_delivered"])

        capped = delegation.replay_assessment(
            delivered=False, error_code="ECONNREFUSED", attempt=backends.MAX_REPLAY_ATTEMPTS)
        self.assertFalse(capped["safe_to_retry"])
        self.assertEqual(capped["replay_policy"], "stop_replay_limit")

        # submission_uncertain path via dsh_delegate wrapper
        async def run_uncertain():
            orig = delegation.submit
            def boom(*args, **kwargs):
                raise RuntimeError("transport dropped after write")
            delegation.submit = boom
            try:
                fn = self.tools["dsh_delegate"]
                raw = await fn(goal="edit code", cwd=self.cwd, scope_id=self.tag)
                return json.loads(raw)
            finally:
                delegation.submit = orig

        reply = asyncio.run(run_uncertain())
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["reason"], "submission_uncertain")
        self.assertIn("replay_policy", reply)
        self.assertFalse(reply["safe_to_retry"])

        # Non-ok submit reply also carries structured replay fields.
        def reject_plan(*args, **kwargs):
            return {"ok": False, "reason": "request_conflict"}
        orig = delegation.submit
        delegation.submit = reject_plan
        try:
            raw = asyncio.run(self.tools["dsh_delegate"](goal="edit", cwd=self.cwd, scope_id=self.tag))
            failed = json.loads(raw)
        finally:
            delegation.submit = orig
        self.assertEqual(failed["reason"], "request_conflict")
        self.assertIn("replay_policy", failed)
        self.assertFalse(failed["safe_to_retry"])


if __name__ == "__main__":
    unittest.main()
