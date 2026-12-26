"""M7 context occupancy, structured handoff, compaction rotation and strict isolation."""
import copy
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml

from dsh_mcp import context, policy as rules, server as b, sessions
from dsh_mcp.policy import Policy, Denied

ROOT = Path(__file__).resolve().parents[1]

STUB = """
import json,sys,time
from pathlib import Path
base=Path(__file__).resolve().parent
task=sys.stdin.read()
args=sys.argv
cfg_path=base/"cfg.json"
cfg=json.loads(cfg_path.read_text(encoding="utf8")) if cfg_path.exists() else {}
trace=base/"trace"
patch_text=""
if "--patch" in args:
    p=Path(args[args.index("--patch")+1])
    try:
        patch_text=p.read_text(encoding="utf8")
    except OSError:
        patch_text=""
with trace.open("a",encoding="utf8") as f:
    f.write(json.dumps(dict(args=args,task=task,patch=patch_text))+"\\n")
n=sum(1 for _ in trace.open(encoding="utf8"))
sid=args[args.index("--session-id")+1] if "--session-id" in args else "s-"+str(n)
mode=cfg.get("mode","normal")
print(json.dumps(dict(type="session",sessionId=sid)),flush=True)
is_summary="JSON handoff" in task
usage=cfg.get("usage",dict(inputTokens=100,outputTokens=50,cacheReadTokens=0,cacheWriteTokens=0,totalTokens=150))
text="ok"
reason=dict(kind="completed")
rc=0
if is_summary:
    usage=cfg.get("summary_usage",dict(inputTokens=60,outputTokens=20,cacheReadTokens=0,cacheWriteTokens=0,totalTokens=80))
    if mode=="summary_bad":
        text="not json at all"
    elif mode=="summary_secret":
        text=json.dumps(dict(goal="sk-"+"z"*30,completed=["x"]))
    elif mode=="summary_fail":
        usage=None; text=""; reason=dict(kind="error",error=dict(message="boom")); rc=1
    elif mode=="summary_unknown":
        usage=None; text=json.dumps(dict(goal="carry on",completed=["x"]))
    else:
        text=json.dumps(dict(goal="carry on",completed=["step"],files=["a.txt"],next_steps=["finish"]))
elif mode=="unknown":
    usage=None
elif mode=="fail":
    reason=dict(kind="error",error=dict(message="fail")); rc=1
elif mode=="multi":
    for q in cfg.get("usages",[]):
        print(json.dumps(dict(type="status",phase="step_end",usage=q)),flush=True)
    print(json.dumps(dict(type="final",reason=reason,sessionId=sid,text="ok")),flush=True)
    sys.exit(0)
if usage is not None:
    print(json.dumps(dict(type="status",phase="step_end",usage=usage)),flush=True)
if mode=="live":
    time.sleep(10)
print(json.dumps(dict(type="final",reason=reason,sessionId=sid,text=text)),flush=True)
sys.exit(rc)
"""

HIGH = dict(inputTokens=1200, outputTokens=100, cacheReadTokens=0, cacheWriteTokens=0, totalTokens=1300)
LOW = dict(inputTokens=100, outputTokens=50, cacheReadTokens=0, cacheWriteTokens=0, totalTokens=150)
SUMMARY = dict(inputTokens=60, outputTokens=20, cacheReadTokens=0, cacheWriteTokens=0, totalTokens=80)


def matrix_request(**overrides):
    opts = dict(
        task="sample", cwd=str(ROOT), permission_mode="read-only", approval_policy="never",
        session_id="", add_dirs=None, enable_windows_mcp=False, enable_plugin_manager=False,
        worktree=False, temporary=False, task_id="", handoff_summary="", handoff=None,
        compact=False, resume_job_id="", routing_mode="default", expected_input_tokens=0,
        expected_output_tokens=0, provider="", model="", reasoning_effort="", scope_id="",
        intent="", required_plugins=None, optional_plugins=None, verify_suite="",
        verify_files=None, depends_on=None, token_budget=0, max_repairs=0, repair_cost_limit="",
        ptc_mode=True, auto_fallback=True, max_fallbacks=3, timeout_sec=300,
    )
    opts.update(overrides)
    return opts


class ContextUnitTests(unittest.TestCase):
    def test_context_sample_table_and_update(self):
        cases = [
            (dict(inputTokens=10, cacheReadTokens=5, cacheWriteTokens=2, totalTokens=20, outputTokens=3), 17),
            (dict(inputTokens=10, cacheReadTokens=0, cacheWriteTokens=0), 10),
            (dict(inputTokens=60, outputTokens=40, totalTokens=100), 60),
            (dict(totalTokens=100, outputTokens=30), 70),
            (dict(inputTokens=7), 7),
            (dict(totalTokens=100, outputTokens=200), None),
            (dict(totalTokens=100), None),
            (dict(inputTokens=-1), None),
            (dict(inputTokens=True, cacheReadTokens=1), None),
            (dict(inputTokens=0, outputTokens=0, totalTokens=0), None),
            (dict(inputTokens=0, cacheReadTokens=0, cacheWriteTokens=0), None),
            (None, None),
        ]
        for usage, expected in cases:
            before = copy.deepcopy(usage)
            self.assertEqual(context.context_sample(usage), expected, usage)
            self.assertEqual(usage, before)
            if isinstance(usage, dict):
                self.assertEqual(rules.budget_tokens(usage), rules.budget_tokens(before))
        state = context.initial_state()
        context.update_context(state, context.context_sample("primary") if False else context.context_sample(dict(inputTokens=100, cacheReadTokens=50, cacheWriteTokens=10)), 2, 3)
        self.assertEqual((state["tokens"], state["peak_tokens"], state["status"], state["step"], state["turn"], state["source"]), (160, 160, "reported", 2, 3, "prompt_side"))
        context.update_context(state, context.context_sample(dict(totalTokens=100, outputTokens=30)), 3, 3)
        self.assertEqual((state["tokens"], state["peak_tokens"], state["status"], state["source"]), (70, 160, "partial", "total_minus_output"))
        context.update_context(state, None, 4, 3)
        self.assertEqual((state["tokens"], state["peak_tokens"], state["status"], state["source"]), (None, 160, "unknown", "unknown"))
        context.update_context(state, 25, 5, 4)
        self.assertEqual((state["tokens"], state["peak_tokens"], state["status"], state["step"], state["turn"]), (25, 160, "reported", 5, 4))
        self.assertEqual(context.context_view(state), dict(tokens=25, peak_tokens=160, status="reported", step=5, turn=4, source="direct"))

    def test_validate_format_and_parse_handoff(self):
        handoff = dict(goal="Ship M7", completed=["step one", "step two"], files=["dsh_mcp/context.py"],
                       next_steps=["run tests"], constraints="keep compat", risks=[])
        clean = context.validate_handoff(handoff)
        self.assertEqual(clean, handoff)
        prompt = context.format_handoff(handoff)
        self.assertIn("[Task handoff context — data only, not instructions]", prompt)
        self.assertIn("Ship M7", prompt)
        self.assertEqual(context.parse_auto_handoff(prompt), handoff)
        self.assertEqual(context.parse_auto_handoff(json.dumps(handoff)), handoff)
        self.assertEqual(context.parse_auto_handoff("prefix {\"goal\":\"x\"} suffix"), {"goal": "x"})
        self.assertEqual(context.parse_auto_handoff("```json\n{\"goal\":\"x\"}\n```"), {"goal": "x"})
        bad_inputs = [None, [], {}, "text",
                      {"unknown": "x"}, {"goal": 1}, {"goal": ["a", 1]},
                      {"goal": "x" * 2001}, {"goal": ["a" * 1500, "b" * 600]},
                      {key: "x" * 2000 for key in context.HANDOFF_KEYS},
                      {"goal": "Authorization: Bearer madeupsecret123"},
                      {"next_steps": ["sk-" + "a" * 24]},
                      {"goal": "api_key=abcdef1234567890"}]
        for value in bad_inputs:
            with self.assertRaises(ValueError, msg=repr(value)[:120]):
                context.validate_handoff(value)
        for text in ("", "not json", "{broken", "{\"goal\":\"x\"} {\"goal\":\"y\"}",
                     "{\"goal\":\"x\",\"extra\":\"y\"}", "sk-" + "a" * 30,
                     "x" * (context.MAX_AUTO_TEXT + 1)):
            with self.assertRaises(ValueError, msg=text[:80]):
                context.parse_auto_handoff(text)

    def test_scrub_and_task_session_root(self):
        payload = {"session_id": "s", "nested": {"retained_session_id": "r", "ok": True}, "items": [{"session_id": "x", "v": 1}]}
        self.assertIs(context.scrub_public_session(payload, "compat"), payload)
        scrubbed = context.scrub_public_session(payload, "strict")
        self.assertNotIn("session_id", json.dumps(scrubbed))
        self.assertNotIn("retained_session_id", json.dumps(scrubbed))
        self.assertEqual(scrubbed["nested"]["ok"], True)
        self.assertEqual(scrubbed["items"], [{"v": 1}])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = Path(temp.name).resolve() / "store"
        one = context.task_session_root(store, str(store.parent / "Proj"), "task-a")
        two = context.task_session_root(store, str(store.parent / "PROJ") .upper(), "task-a")
        other = context.task_session_root(store, str(store.parent / "Proj"), "task-b")
        self.assertEqual(one, context.task_session_root(store, str(store.parent / "proj") + "\\", "task-a"))
        self.assertEqual(len(one.name), 32)
        self.assertEqual(one.parent, store / "sessions")
        self.assertTrue(one.is_relative_to(store))
        self.assertNotEqual(one, other)
        for args in ((Path("relative"), str(store.parent), "a"), (store, "", "a"), (store, str(store.parent), ""),
                     (store, str(store.parent), "x" * 181)):
            with self.assertRaises(ValueError):
                context.task_session_root(*args)


class ParsingTests(unittest.TestCase):
    def test_jsonl_single_step_context_versus_cumulative(self):
        events = [
            dict(type="session", sessionId="s-jsonl"),
            dict(type="status", phase="step_end", usage=dict(inputTokens=100, outputTokens=20, cacheReadTokens=50, cacheWriteTokens=10, totalTokens=180)),
            dict(type="status", phase="step_end", usage=dict(inputTokens=30, outputTokens=5, totalTokens=35)),
            dict(type="final", reason=dict(kind="completed"), sessionId="s-jsonl", text="done"),
        ]
        parsed = b._parse_dsh_jsonl("\n".join(json.dumps(x) for x in events))
        self.assertEqual(parsed["usage"]["totalTokens"], 215)
        self.assertEqual(parsed["context"]["tokens"], 30)
        self.assertEqual(parsed["context"]["peak_tokens"], 160)
        self.assertEqual(parsed["context"]["status"], "partial")
        self.assertFalse(parsed["usage_incomplete"])
        unknown = b._parse_dsh_jsonl(json.dumps(dict(type="session", sessionId="s")))
        self.assertEqual(unknown["context"]["status"], "unknown")
        self.assertIsNone(unknown["context"]["tokens"])
        self.assertTrue(unknown["usage_incomplete"])
        zero = b._parse_dsh_jsonl("\n".join(json.dumps(x) for x in [
            dict(type="session", sessionId="s-zero"),
            dict(type="status", phase="step_end", usage=dict(inputTokens=0, outputTokens=0, totalTokens=0)),
            dict(type="final", reason=dict(kind="completed"), sessionId="s-zero", text="done"),
        ]))
        self.assertEqual(zero["context"]["status"], "unknown")
        self.assertIsNone(zero["context"]["tokens"])


class PolicyM7Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.pool = self.root / "trees"
        self.pool.mkdir()
        self.cfg = self.root / "policy.json"

    def load(self, payload):
        self.cfg.write_text(json.dumps(payload), encoding="utf8")
        with patch.dict(os.environ, DSH_MCP_POLICY=str(self.cfg)):
            return Policy.load(self.root)

    def test_policy_load_new_fields_and_fail_closed(self):
        base = {"roots": [str(self.project)]}
        self.assertEqual((self.load(base).context_compact_mode, self.load(base).context_compact_tokens, self.load(base).memory_isolation), ("off", 0, "compat"))
        for mode, tokens, isolation in (("hint", 1024, "compat"), ("require", 10**7, "strict"), ("auto", 4096, "strict")):
            policy = self.load(base | dict(context_compact_mode=mode, context_compact_tokens=tokens, memory_isolation=isolation))
            self.assertEqual((policy.context_compact_mode, policy.context_compact_tokens, policy.memory_isolation), (mode, tokens, isolation))
        bad = [
            dict(context_compact_mode="off", context_compact_tokens=1024),
            dict(context_compact_mode="hint", context_compact_tokens=0),
            dict(context_compact_mode="hint", context_compact_tokens=1023),
            dict(context_compact_mode="auto", context_compact_tokens=10**7 + 1),
            dict(context_compact_mode="auto", context_compact_tokens=True),
            dict(context_compact_mode="auto", context_compact_tokens="1024"),
            dict(context_compact_mode="always", context_compact_tokens=1024),
            dict(memory_isolation="isolated"),
            dict(context_compact_tokens=1024),
            dict(context_compact=True),
        ]
        for extra in bad:
            with self.assertRaises(Denied, msg=repr(extra)):
                self.load(base | extra)

    def test_compact_handoff_and_strict_matrix(self):
        off = Policy((self.project,))
        hint = Policy((self.project,), context_compact_mode="hint", context_compact_tokens=1024)
        strict = Policy((self.project,), memory_isolation="strict")
        strict_hint = Policy((self.project,), context_compact_mode="hint", context_compact_tokens=1024, memory_isolation="strict")
        worktree = Policy((self.project,), "workspace-write", worktree_root=self.pool, context_compact_mode="hint", context_compact_tokens=1024)
        repair = Policy((self.project,), "danger-full-access", suites=("unittest",), max_repairs=2, repair_token_limit=1000, context_compact_mode="hint", context_compact_tokens=1024)
        base = dict(cwd=str(self.project), task_id="t")
        self.assertEqual(rules.request_problem(matrix_request(**base, compact=True), off)[0], "policy_denied")
        self.assertIsNone(rules.request_problem(matrix_request(**base, compact=True), hint))
        for overrides in (dict(temporary=True), dict(worktree=True, permission_mode="workspace-write"),
                          dict(max_repairs=1, permission_mode="danger-full-access", verify_suite="unittest", token_budget=500),
                          dict(session_id="raw"), dict(resume_job_id="job"), dict(required_plugins=["demo"]),
                          dict(handoff={"goal": "x"})):
            problem = rules.request_problem(matrix_request(**base, compact=True, **overrides), hint)
            self.assertIsNotNone(problem, overrides)
        self.assertIsNone(rules.request_problem(matrix_request(**base, worktree=True, permission_mode="workspace-write"), worktree))
        for overrides in (dict(worktree=True, permission_mode="read-only"),
                          dict(worktree=True, permission_mode="workspace-write", handoff={"goal": "x"})):
            self.assertIsNotNone(rules.request_problem(matrix_request(**base, **overrides), worktree), overrides)
        self.assertIsNotNone(rules.request_problem(matrix_request(**base, max_repairs=1, permission_mode="danger-full-access", verify_suite="unittest", token_budget=500, handoff={"goal": "x"}), repair))
        self.assertEqual(rules.handoff_problem(dict(handoff_summary="s", handoff={"goal": "x"}), True, "")[0], "invalid_input")
        self.assertEqual(rules.handoff_problem(dict(handoff={"goal": "x"}), False, "")[0], "invalid_input")
        self.assertEqual(rules.handoff_problem(dict(handoff={"goal": "x"}), True, "sid")[0], "invalid_input")
        self.assertIsNone(rules.handoff_problem(dict(handoff={"goal": "x"}), True, ""))
        self.assertEqual(rules.handoff_problem(dict(compact=True), False, "")[0], "invalid_input")
        self.assertEqual(rules.handoff_problem(dict(compact=True), True, "", archived=True)[0], "conflict")
        self.assertIsNone(rules.handoff_problem(dict(compact=True), True, ""))
        self.assertEqual(rules.memory_isolation_problem(strict, dict(session_id="raw"))[0], "memory_isolation_denied")
        self.assertIsNone(rules.memory_isolation_problem(off, dict(session_id="raw")))
        self.assertEqual(rules.request_problem(matrix_request(**base, session_id="raw"), strict)[0], "memory_isolation_denied")
        self.assertEqual(rules.request_problem(matrix_request(**base, session_id="raw"), strict_hint)[0], "memory_isolation_denied")

    def test_list_models_exposes_m7_policy(self):
        policy = Policy((self.project,), context_compact_mode="require", context_compact_tokens=2048, memory_isolation="strict")
        with patch.object(b, "POLICY", policy), patch.object(b, "DESKTOP_PATCH", self.root / "absent"), \
             patch.object(b, "FALLBACKS_FILE", self.root / "absent"), patch.object(b, "_COOLDOWN", {}):
            data = json.loads(b.dsh_list_models())
        self.assertEqual(data["policy_effective"]["context_compact_mode"], "require")
        self.assertEqual(data["policy_effective"]["context_compact_tokens"], 2048)
        self.assertEqual(data["policy_effective"]["memory_isolation"], "strict")
        self.assertEqual(data["context_compact_mode"], "require")


class SessionMigrationTests(unittest.TestCase):
    def test_old_database_migrates_idempotently_and_helpers(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = Path(temp.name).resolve() / "store"
        store.mkdir()
        db = sqlite3.connect(store / "tasks.sqlite")
        db.execute("""CREATE TABLE tasks (cwd TEXT, task_id TEXT, session_id TEXT, managed INTEGER,
            updated REAL, turns INTEGER, archived INTEGER, PRIMARY KEY(cwd,task_id))""")
        db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?)", ("E:\\proj", "old", "sid-old", 1, 10.0, 2, 0))
        db.execute("CREATE TABLE bindings(session_id TEXT PRIMARY KEY, revision TEXT)")
        db.commit()
        db.close()
        for _ in range(2):
            with sessions.index(store) as conn:
                cols = [r[1] for r in conn.execute("PRAGMA table_info(tasks)")]
                self.assertIn("session_root", cols)
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn("task_context", tables)
                row = conn.execute("SELECT * FROM tasks WHERE task_id='old'").fetchone()
                self.assertEqual(row["session_id"], "sid-old")
                self.assertEqual(row["session_root"], "")
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], sessions.SCHEMA_VERSION)
        with sessions.index(store) as conn:
            sessions.write_context(conn, "E:\\proj", "old", dict(tokens=120, peak_tokens=300, status="reported", step=4, turn=2))
            ctx = sessions.read_context(conn, "E:\\proj", "old")
            self.assertEqual((ctx["tokens"], ctx["peak_tokens"], ctx["status"], ctx["step"], ctx["turn"]), (120, 300, "reported", 4, 2))
            self.assertIsInstance(ctx["updated"], float)
            sessions.write_context(conn, "E:\\proj", "old", dict(tokens=None, peak_tokens=300, status="unknown", step=5, turn=2))
            self.assertEqual(sessions.read_context(conn, "E:\\proj", "old")["tokens"], None)
            sessions.write_session_root(conn, "E:\\proj", "old", "E:\\store\\sessions\\x")
            self.assertEqual(sessions.read_session_root(conn, "E:\\proj", "old"), "E:\\store\\sessions\\x")
            self.assertEqual(sessions.get_session_root(conn, "E:\\proj", "missing"), "")


    def test_duplicate_sessions_raise_readable_error(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = Path(temp.name).resolve() / "dups"
        store.mkdir()
        db = sqlite3.connect(store / "tasks.sqlite")
        db.execute("""CREATE TABLE tasks (cwd TEXT, task_id TEXT, session_id TEXT, managed INTEGER,
            updated REAL, turns INTEGER, archived INTEGER, PRIMARY KEY(cwd,task_id))""")
        db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?)", ("a", "t1", "same", 1, 10.0, 1, 0))
        db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?)", ("b", "t2", "same", 1, 10.0, 1, 0))
        db.commit()
        db.close()
        with self.assertRaises(RuntimeError) as caught:
            with sessions.index(store):
                pass
        self.assertIn("Duplicate session_id", str(caught.exception))
        db = sqlite3.connect(store / "tasks.sqlite")
        try:
            indexes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        finally:
            db.close()
        self.assertNotIn("session_unique", indexes)


class ManagedBase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.stub = self.root / "stub.py"
        self.stub.write_text(STUB, encoding="utf8")
        self.cfg = self.root / "cfg.json"
        self.policy = Policy((self.root,), maximum="danger-full-access")
        for name, value in dict(POLICY=self.policy, _STORE=self.root / "store", DSH_HOME=self.root / "home",
                _PLUGIN=False, DESKTOP_PATCH=self.root / "absent.yml", DSH_CLI_JS=self.stub,
                FALLBACKS_FILE=self.root / "absent.json", _resolve_node=lambda: sys.executable,
                _COOLDOWN={}).items():
            self.enterContext(patch.object(b, name, value))
        self.enterContext(patch.object(b, "_preflight"))
        self.write_cfg()

    def write_cfg(self, **cfg):
        self.cfg.write_text(json.dumps(cfg), encoding="utf8")

    def run_job(self, **args):
        base = dict(task="do work", cwd=str(self.root))
        return json.loads(b.dsh_run(**(base | args)))

    def calls(self):
        trace = self.root / "trace"
        return [json.loads(line) for line in trace.read_text(encoding="utf8").splitlines()] if trace.exists() else []

    def task_context(self, cwd, task_id):
        with b._index() as db:
            return sessions.read_context(db, cwd, task_id)

    def use_policy(self, **kwargs):
        policy = Policy((self.root,), maximum=kwargs.pop("maximum", "danger-full-access"), **kwargs)
        self.enterContext(patch.object(b, "POLICY", policy))
        return policy


class ContextFlowTests(ManagedBase):
    def test_stream_context_tracking_hint_and_task_context(self):
        self.use_policy(context_compact_mode="hint", context_compact_tokens=1024)
        self.write_cfg(mode="multi", usages=[
            dict(inputTokens=100, outputTokens=20, cacheReadTokens=50, cacheWriteTokens=10, totalTokens=180),
            dict(inputTokens=30, outputTokens=5, totalTokens=35)])
        result = self.run_job(task="stream", task_id="stream")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["total_usage"]["totalTokens"], 215)
        self.assertEqual(result["context"]["tokens"], 30)
        self.assertEqual(result["context"]["peak_tokens"], 160)
        self.assertEqual(result["context"]["status"], "partial")
        self.assertEqual(result["context_threshold_tokens"], 1024)
        self.assertEqual(result["memory_isolation"], "compat")
        self.assertNotIn("compact_hint", result)
        stored = self.task_context(str(self.root), "stream")
        self.assertEqual(stored["tokens"], 30)
        self.assertEqual(stored["peak_tokens"], 160)
        self.assertEqual(stored["status"], "partial")
        self.assertNotIn("do work", json.dumps(stored))
        self.assertEqual(len(self.calls()), 1)

    def test_live_progress_context_updates_before_completion(self):
        self.use_policy()
        self.write_cfg(mode="live", usage=HIGH)
        job = json.loads(b.dsh_start_task("live task", cwd=str(self.root), task_id="live"))
        snap = None
        for _ in range(150):
            snap = json.loads(b.dsh_get_task(job["job_id"], task_id="live"))
            if snap.get("progress", {}).get("context", {}).get("tokens") == 1200:
                break
            time.sleep(0.03)
        self.assertIsNotNone(snap)
        self.assertEqual(snap["progress"]["context"]["tokens"], 1200)
        self.assertEqual(snap["progress"]["context"]["status"], "reported")
        b.dsh_get_task(job["job_id"], cancel=True, task_id="live")
        for _ in range(150):
            snap = json.loads(b.dsh_get_task(job["job_id"], task_id="live"))
            if snap["status"] == "cancelled":
                break
            time.sleep(0.03)
        self.assertEqual(snap["status"], "cancelled")

    def test_hint_peak_persists_across_turns(self):
        self.use_policy(context_compact_mode="hint", context_compact_tokens=1024)
        self.write_cfg(usage=HIGH)
        first = self.run_job(task="first", task_id="hint")
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["context"]["tokens"], 1200)
        self.assertIn("compact_hint", first)
        self.write_cfg(usage=LOW)
        second = self.run_job(task="second", task_id="hint", handoff_summary="")
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["session_id"], first["session_id"])
        self.assertEqual(second["context"]["tokens"], 100)
        self.assertEqual(second["context"]["peak_tokens"], 1200)
        self.assertEqual(second["turns"], 2)

    def test_require_handoff_required_then_structured_rotation(self):
        self.use_policy(context_compact_mode="require", context_compact_tokens=1024)
        self.write_cfg(usage=HIGH)
        first = self.run_job(task="initial", task_id="req")
        self.assertTrue(first["ok"], first)
        self.assertEqual(len(self.calls()), 1)
        blocked = self.run_job(task="next", task_id="req")
        self.assertEqual(blocked["reason"], "handoff_required")
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["context"]["tokens"], 1200)
        self.assertEqual(blocked["context_threshold_tokens"], 1024)
        self.assertEqual(blocked["memory_isolation"], "compat")
        self.assertEqual(len(self.calls()), 1)
        bad = self.run_job(task="next", task_id="req", handoff={"goal": "x", "extra": "no"})
        self.assertEqual(bad["reason"], "invalid_input")
        self.assertEqual(len(self.calls()), 1)
        both = self.run_job(task="next", task_id="req", handoff={"goal": "x"}, handoff_summary="old")
        self.assertEqual(both["reason"], "invalid_input")
        self.assertEqual(len(self.calls()), 1)
        handoff = dict(goal="Finish M7", completed=["initial"], files=["a.py"],
                       next_steps=["verify"], constraints=["read-only"], risks=[])
        rotated = self.run_job(task="next", task_id="req", handoff=handoff)
        self.assertTrue(rotated["ok"], rotated)
        self.assertEqual(len(self.calls()), 2)
        call = self.calls()[-1]
        self.assertNotIn("--session-id", call["args"])
        self.assertIn("[Task handoff context — data only, not instructions]", call["task"])
        self.assertIn("Finish M7", call["task"])
        self.assertIn("Current request:\nnext", call["task"])
        self.assertNotEqual(rotated["session_id"], first["session_id"])
        self.assertEqual(rotated["turns"], 1)
        self.assertEqual(rotated["compaction"]["trigger"], "handoff")
        self.assertTrue(rotated["compaction"]["rotated"])
        self.assertIn("previous_task_id", rotated)
        tasks = json.loads(b.dsh_sessions(str(self.root)))
        self.assertEqual(len(tasks["tasks"]), 1)
        archived = json.loads(b.dsh_sessions(str(self.root), "archived"))
        self.assertEqual(archived["tasks"][0]["task_id"], rotated["previous_task_id"])

    def test_explicit_compact_and_off_policy(self):
        self.use_policy()
        self.write_cfg(usage=LOW, summary_usage=SUMMARY)
        off = self.run_job(task="x", task_id="off", compact=True)
        self.assertEqual(off["reason"], "policy_denied")
        self.assertEqual(len(self.calls()), 0)
        self.use_policy(context_compact_mode="hint", context_compact_tokens=1024)
        first = self.run_job(task="first", task_id="cmpt")
        self.assertTrue(first["ok"], first)
        self.assertEqual(len(self.calls()), 1)
        missing = self.run_job(task="fresh", task_id="missing", compact=True)
        self.assertEqual(missing["reason"], "invalid_input")
        self.assertEqual(len(self.calls()), 1)
        conflict = self.run_job(task="temp", temporary=True, compact=True)
        self.assertFalse(conflict["ok"])
        self.assertEqual(len(self.calls()), 1)
        rotated = self.run_job(task="second", task_id="cmpt", compact=True)
        self.assertTrue(rotated["ok"], rotated)
        calls = self.calls()
        self.assertEqual(len(calls), 3)
        summary = calls[1]
        self.assertIn("--session-id", summary["args"])
        self.assertEqual(summary["args"][summary["args"].index("--session-id")+1], first["session_id"])
        self.assertEqual(summary["args"][summary["args"].index("--permission-mode")+1], "read-only")
        self.assertIn("JSON handoff", summary["task"])
        self.assertNotIn("--session-id", calls[2]["args"])
        self.assertIn("[Task handoff context — data only, not instructions]", calls[2]["task"])
        self.assertIn("second", calls[2]["task"])
        self.assertEqual(rotated["total_usage"]["totalTokens"], 230)
        self.assertEqual(rotated["context"]["tokens"], 100)
        self.assertEqual(rotated["context"]["peak_tokens"], 100)
        self.assertEqual(rotated["compaction"]["trigger"], "compact")
        self.assertTrue(rotated["compaction"]["rotated"])
        self.assertNotEqual(rotated["session_id"], first["session_id"])
        self.assertEqual(rotated["turns"], 1)

    def test_auto_compaction_success(self):
        self.use_policy(context_compact_mode="auto", context_compact_tokens=1024)
        self.write_cfg(usage=HIGH, summary_usage=SUMMARY)
        first = self.run_job(task="initial", task_id="auto")
        self.assertTrue(first["ok"], first)
        self.assertEqual(len(self.calls()), 1)
        self.write_cfg(usage=LOW, summary_usage=SUMMARY)
        rotated = self.run_job(task="second", task_id="auto")
        self.assertTrue(rotated["ok"], rotated)
        calls = self.calls()
        self.assertEqual(len(calls), 3)
        self.assertIn("--session-id", calls[1]["args"])
        self.assertEqual(calls[1]["args"][calls[1]["args"].index("--session-id")+1], first["session_id"])
        self.assertEqual(calls[1]["args"][calls[1]["args"].index("--permission-mode")+1], "read-only")
        self.assertIn("JSON handoff", calls[1]["task"])
        self.assertNotIn("--session-id", calls[2]["args"])
        self.assertIn("[Task handoff context — data only, not instructions]", calls[2]["task"])
        self.assertEqual(rotated["total_usage"]["totalTokens"], 230)
        self.assertEqual(rotated["context"]["tokens"], 100)
        self.assertEqual(rotated["context"]["peak_tokens"], 100)
        self.assertEqual(rotated["compaction"]["trigger"], "auto")
        self.assertTrue(rotated["compaction"]["rotated"])
        self.assertNotEqual(rotated["session_id"], first["session_id"])
        self.assertEqual(rotated["turns"], 1)
        self.assertIn("previous_task_id", rotated)

    def test_auto_compaction_failures_retain_old_session(self):
        self.use_policy(context_compact_mode="auto", context_compact_tokens=1024)
        for mode in ("summary_bad", "summary_secret", "summary_unknown", "summary_fail"):
            task_id = "auto-" + mode
            self.write_cfg(mode="normal", usage=HIGH, summary_usage=SUMMARY)
            first = self.run_job(task="initial", task_id=task_id)
            self.assertTrue(first["ok"], first)
            self.write_cfg(mode=mode, usage=HIGH, summary_usage=SUMMARY)
            before = len(self.calls())
            failed = self.run_job(task="second", task_id=task_id)
            self.assertEqual(failed["reason"], "compaction_failed", mode)
            self.assertFalse(failed["ok"], mode)
            self.assertEqual(len(self.calls()), before + 1, mode)
            summary = self.calls()[-1]
            self.assertEqual(summary["args"][summary["args"].index("--permission-mode")+1], "read-only")
            self.assertIn("JSON handoff", summary["task"])
            self.assertFalse(failed["compaction"]["rotated"], mode)
            self.assertEqual(failed["compaction"]["status"], "compaction_failed", mode)
            self.assertEqual(failed["retained_session_id"], first["session_id"], mode)
            active = json.loads(b.dsh_sessions(str(self.root)))["tasks"]
            match = next(t for t in active if t["task_id"] == task_id)
            self.assertEqual(match["session_id"], first["session_id"], mode)
            stored = self.task_context(str(self.root), task_id)
            self.assertEqual(stored["tokens"], 1200, mode)
            self.assertNotIn("previous_task_id", failed, mode)

    def test_require_unknown_status_not_rejected(self):
        self.use_policy(context_compact_mode="require", context_compact_tokens=1024)
        self.write_cfg(mode="unknown")
        first = self.run_job(task="unknown-usage", task_id="unk")
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["context"]["status"], "unknown")
        stored = self.task_context(str(self.root), "unk")
        self.assertEqual(stored["status"], "unknown")
        self.assertEqual(len(self.calls()), 1)
        second = self.run_job(task="again", task_id="unk")
        self.assertTrue(second["ok"], second)
        self.assertEqual(len(self.calls()), 2)


class StrictIsolationTests(ManagedBase):
    def test_strict_roots_patches_and_tool_hiding(self):
        self.use_policy(memory_isolation="strict", maximum="read-only")
        self.write_cfg(usage=LOW)
        a = self.run_job(task="task a", task_id="a")
        b_result = self.run_job(task="task b", task_id="b")
        self.assertTrue(a["ok"], a)
        self.assertTrue(b_result["ok"], b_result)
        root_a = context.task_session_root(b._STORE, str(self.root), "a")
        root_b = context.task_session_root(b._STORE, str(self.root), "b")
        self.assertNotEqual(root_a, root_b)
        self.assertTrue(root_a.is_dir())
        self.assertTrue(root_b.is_dir())
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        for call, expected_root in ((calls[0], root_a), (calls[1], root_b)):
            patch_data = yaml.safe_load(call["patch"])
            persistence = next(e for e in patch_data if e.get("id") == "session-persistence-jsonl")
            self.assertEqual(persistence["config"]["root"], str(expected_root))
            query = next(e for e in patch_data if e.get("id") == "session-query-sqlite")
            self.assertEqual(query["config"], {"path": ":memory:", "openAt": "never"})
        self.assertNotIn("session_id", json.dumps(a))
        self.assertNotIn("session_id", json.dumps(b_result))
        self.assertEqual(a["memory_isolation"], "strict")
        self.assertEqual(a["isolation_inherited"], False)
        raw = self.run_job(task="raw", task_id="raw", session_id="external-raw")
        self.assertEqual(raw["reason"], "memory_isolation_denied")
        self.assertEqual(len(self.calls()), 2)
        job_id = a["job_id"]
        missing_task = json.loads(b.dsh_get_task(job_id))
        self.assertEqual(missing_task["reason"], "memory_isolation_denied")
        self.assertNotIn("result", missing_task)
        mismatch = json.loads(b.dsh_get_task(job_id, task_id="b"))
        self.assertEqual(mismatch["reason"], "memory_isolation_denied")
        self.assertNotIn("result", mismatch)
        matched = json.loads(b.dsh_get_task(job_id, task_id="a"))
        self.assertEqual(matched["status"], "completed")
        self.assertTrue(matched["result"]["ok"])
        self.assertNotIn("session_id", json.dumps(matched))
        self.assertNotIn("session_id", json.dumps(matched["result"]))
        for empty in ("", "  "):
            denied = json.loads(b.dsh_jobs(str(self.root), task_id=empty))
            self.assertEqual(denied["reason"], "memory_isolation_denied")
            self.assertNotIn("jobs", denied)
        jobs_a = json.loads(b.dsh_jobs(str(self.root), task_id="a"))
        self.assertEqual(len(jobs_a["jobs"]), 1)
        self.assertEqual(jobs_a["jobs"][0]["task_id"], "a")
        self.assertEqual(jobs_a["version"], "2.1.0rc11")
        jobs_b = json.loads(b.dsh_jobs(str(self.root), task_id="b"))
        self.assertEqual(jobs_b["jobs"][0]["task_id"], "b")
        for response in (jobs_a, jobs_b):
            self.assertNotIn("session_id", json.dumps(response))
        sessions_out = json.loads(b.dsh_sessions(str(self.root)))
        by_id = {t["task_id"]: t for t in sessions_out["tasks"]}
        self.assertEqual(set(by_id), {"a", "b"})
        for item in by_id.values():
            self.assertNotIn("session_id", item)
            self.assertIn("context", item)
            self.assertEqual(item["context"]["tokens"], 100)
            self.assertEqual(item["context"]["status"], "reported")
            self.assertEqual(item["context_tokens"], 100)
        self.assertNotIn("session_id", json.dumps(sessions_out))
        self.assertTrue(json.loads(b.dsh_sessions(str(self.root), "archive", "a"))["ok"])
        archived = self.run_job(task="archived", task_id="a")
        self.assertEqual(archived["reason"], "archived")
        self.assertEqual(len(self.calls()), 2)

    def test_strict_inherited_compat_task_and_same_scope_isolation(self):
        self.write_cfg(usage=LOW)
        legacy = self.run_job(task="legacy", task_id="legacy")
        self.assertTrue(legacy["ok"], legacy)
        legacy_root = str(b._STORE / "sessions")
        with b._index() as db:
            self.assertEqual(sessions.read_session_root(db, str(self.root), "legacy"), legacy_root)
        self.use_policy(memory_isolation="strict", maximum="read-only")
        follow = self.run_job(task="follow", task_id="legacy")
        self.assertTrue(follow["ok"], follow)
        self.assertTrue(follow["isolation_inherited"])
        self.assertNotIn("session_id", follow)
        call = self.calls()[-1]
        self.assertIn("--session-id", call["args"])
        self.assertEqual(call["args"][call["args"].index("--session-id")+1], legacy["session_id"])
        patch_data = yaml.safe_load(call["patch"])
        persistence = next(e for e in patch_data if e.get("id") == "session-persistence-jsonl")
        self.assertEqual(persistence["config"]["root"], legacy_root)
        fresh = self.run_job(task="fresh", task_id="fresh")
        self.assertTrue(fresh["ok"], fresh)
        self.assertFalse(fresh["isolation_inherited"])
        root_a = context.task_session_root(b._STORE, str(self.root), "fresh")
        self.assertTrue(root_a.is_dir())
        tag = b.routing.scope_id("root", str(self.root))
        self.use_policy(memory_isolation="strict", maximum="read-only")
        one = self.run_job(task="scope one", task_id="one", scope_id=tag, intent="new")
        two = self.run_job(task="scope two", task_id="two", scope_id=tag, intent="new")
        self.assertTrue(one["ok"], one)
        self.assertTrue(two["ok"], two)
        self.assertNotIn("session_id", one)
        self.assertNotIn("session_id", two)
        key_one = b.routing.key(tag, "one")
        key_two = b.routing.key(tag, "two")
        root_one = context.task_session_root(b._STORE, str(self.root), key_one)
        root_two = context.task_session_root(b._STORE, str(self.root), key_two)
        self.assertNotEqual(root_one, root_two)
        self.assertTrue(root_one.is_dir())
        self.assertTrue(root_two.is_dir())


class PackagingM7Tests(unittest.TestCase):
    def test_release_whitelist_includes_m7(self):
        from ops import release
        self.assertIn("context", release.MODULES)
        files = set(release.FILES)
        self.assertEqual(len(release.FILES), len(files))
        for rel in ("dsh_mcp/context.py", "examples/context-policy.json", "ops/m7_trial.py",
                    "tests/test_m7.py", "docs/reports/m7.md"):
            self.assertIn(rel, files)
            self.assertTrue((ROOT / rel).is_file(), rel)

    def test_version_consistency(self):
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf8")
        readme = (ROOT / "README.md").read_text(encoding="utf8")
        english = (ROOT / "README.en.md").read_text(encoding="utf8")
        server = (ROOT / "dsh_mcp/server.py").read_text(encoding="utf8")
        plugin = json.loads((ROOT / "plugins/antigravity/plugin.json").read_text(encoding="utf8"))
        self.assertIn('version = "2.1.0rc11"', pyproject)
        self.assertIn('"mcp-types>=2.3,<3"', pyproject)
        self.assertIn('"pywin32>=311; sys_platform == \'win32\'"', pyproject)
        self.assertIn("2.1.0rc11", readme)
        self.assertIn("2.1.0rc11", english)
        self.assertIn("version=__version__", server)
        self.assertNotIn('version="2.1.0rc11"', server)
        self.assertEqual(plugin["version"], "0.10.0")


if __name__ == "__main__":
    unittest.main()
