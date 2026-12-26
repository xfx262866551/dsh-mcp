"""M15.2 autonomous budget and legacy runtime-config compatibility tests."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from dsh_mcp import delegation, runtime_config, scope, server as srv
from dsh_mcp.policy import Policy

SECRET = "sk-" + "z" * 28


def make_bridge(home, rules):
    calls = []
    class Caps:
        @staticmethod
        def plan(*args, **kwargs):
            return {"plugins": [], "revision": "offline"}
    class Mcp:
        def __init__(self):
            self.tools = {}
        def tool(self):
            def register(fn):
                self.tools[fn.__name__] = fn
                return fn
            return register
    class Bridge:
        _LIMIT = 3
        _EXTENDED = False
        DSH_HOME = home
        POLICY = rules
        caps = Caps()
        mcp = Mcp()
        def _preflight(self):
            pass
        def dsh_list_models(self):
            return json.dumps({
                "providers": [{"provider": "my", "models": [{"id": "m1"}]}],
                "default_model": {},
                "cooling_down": [],
            })
        def dsh_start_task(self, task, scope_id, cwd, intent, task_id, permission_mode,
                           token_budget, verify_files, max_repairs, auto_fallback, max_fallbacks):
            pass
        def _submit(self, options, asynchronous, expected_job=None, delegation=None):
            calls.append(dict(options))
            return {"job_id": "job-%d" % len(calls)}
    return Bridge(), calls


class BudgetSampleTests(unittest.TestCase):
    """Five fixed legacy-config samples from docs/specs/m15/tasks.md M15.2."""
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.rules = Policy((self.root,), maximum="workspace-write", providers=("my",))
        self.tag = scope.scope_id("chat", str(self.root))

    def write_config(self, text):
        (self.home / runtime_config.FILENAME).write_text(text, encoding="utf8")

    def submit(self, bridge, calls, goal, parallel=(), write=False, budget=0, request_id=""):
        calls.clear()
        result = delegation.submit(bridge, str(self.root), self.tag, goal, list(parallel),
                                   "", request_id, write, [], budget, "default", 0)
        self.assertTrue(result["ok"], result)
        return [c["token_budget"] for c in calls]

    def test_sample1_fresh_install_defaults_to_autonomous(self):
        cfg, status, error, warning = runtime_config.load_report(self.home, self.rules)
        self.assertEqual(status, "default")
        self.assertEqual((error, warning), ("", ""))
        self.assertEqual((cfg["read_token_budget"], cfg["write_token_budget"]), (0, 0))
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["status"], "default")
        self.assertEqual(snap["budget_mode"], "autonomous")
        self.assertEqual(snap["budget_source"], "default")
        bridge, calls = make_bridge(self.home, self.rules)
        info = delegation.ready(bridge, str(self.root), self.tag)
        self.assertTrue(info["ok"], info)
        self.assertEqual((info["read_token_budget"], info["write_token_budget"]), (0, 0))
        self.assertEqual(info["budget_mode"], "autonomous")
        self.assertEqual(self.submit(bridge, calls, "fresh read"), [0])
        self.assertEqual(self.submit(bridge, calls, "fresh a", ["fresh b", "fresh c"]), [0, 0, 0])
        self.assertEqual(self.submit(bridge, calls, "fresh write", write=True), [0])

    def test_sample2_upgrade_missing_budget_fields_keeps_legacy_defaults(self):
        legacy = {
            "permission_mode": "read-only",
            "superagent": False,
            "follow_host_cwd": False,
            "agent_preset": "",
            "session_mode": "compat",
            "context_compact_mode": "off",
            "queue": [],
        }
        self.write_config(json.dumps(legacy))
        cfg, status, error, warning = runtime_config.load_report(self.home, self.rules)
        self.assertEqual(status, "configured")
        self.assertEqual((error, warning), ("", ""))
        self.assertEqual(cfg["read_token_budget"], 100000)
        self.assertEqual(cfg["write_token_budget"], 300000)
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["budget_mode"], "limited")
        self.assertEqual(snap["budget_source"], "configured")
        bridge, calls = make_bridge(self.home, self.rules)
        self.assertEqual(self.submit(bridge, calls, "legacy read"), [100000])
        self.assertEqual(self.submit(bridge, calls, "legacy a", ["legacy b", "legacy c"]),
                         [100000, 100000, 100000])
        calls.clear()
        denied = delegation.submit(bridge, str(self.root), self.tag, "legacy write", [], "", "",
                                   True, [], 0, "default", 0)
        self.assertEqual(denied["reason"], "policy_denied")
        self.assertFalse(calls)
        self.write_config(json.dumps(dict(legacy, permission_mode="workspace-write")))
        self.assertEqual(self.submit(bridge, calls, "legacy write", write=True), [300000])

    def test_sample3_saved_legacy_defaults_are_not_silently_changed(self):
        saved = {
            "permission_mode": "workspace-write",
            "superagent": False,
            "follow_host_cwd": False,
            "agent_preset": "",
            "session_mode": "compat",
            "context_compact_mode": "off",
            "read_token_budget": 100000,
            "write_token_budget": 300000,
            "queue": [],
        }
        self.write_config(json.dumps(saved))
        cfg, status = runtime_config.load(self.home, self.rules)
        self.assertEqual(status, "configured")
        self.assertEqual((cfg["read_token_budget"], cfg["write_token_budget"]), (100000, 300000))
        resaved = runtime_config.save(self.home, cfg, self.rules)
        self.assertEqual((resaved["read_token_budget"], resaved["write_token_budget"]), (100000, 300000))
        reloaded, status2 = runtime_config.load(self.home, self.rules)
        self.assertEqual(status2, "configured")
        self.assertEqual((reloaded["read_token_budget"], reloaded["write_token_budget"]), (100000, 300000))
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["budget_mode"], "limited")
        bridge, calls = make_bridge(self.home, self.rules)
        self.assertEqual(self.submit(bridge, calls, "saved read"), [100000])
        self.assertEqual(self.submit(bridge, calls, "saved write", write=True), [300000])

    def test_sample4_custom_values_and_autonomous_zero_are_preserved(self):
        runtime_config.save(self.home, {"read_token_budget": 50000, "write_token_budget": 150000}, self.rules)
        cfg, status = runtime_config.load(self.home, self.rules)
        self.assertEqual(status, "configured")
        self.assertEqual((cfg["read_token_budget"], cfg["write_token_budget"]), (50000, 150000))
        bridge, calls = make_bridge(self.home, self.rules)
        self.assertEqual(self.submit(bridge, calls, "custom read"), [50000])
        self.assertEqual(self.submit(bridge, calls, "custom a", ["custom b", "custom c"]),
                         [50000, 50000, 50000])
        self.assertEqual(self.submit(bridge, calls, "custom write", write=True), [150000])
        self.assertEqual(self.submit(bridge, calls, "explicit", budget=12345), [12345])
        negative = delegation.submit(bridge, str(self.root), self.tag, "negative", [], "", "",
                                     False, [], -1, "default", 0)
        self.assertEqual(negative["reason"], "invalid_plan")
        runtime_config.save(self.home, {"read_token_budget": 0, "write_token_budget": 0}, self.rules)
        auto, auto_status = runtime_config.load(self.home, self.rules)
        self.assertEqual(auto_status, "configured")
        self.assertEqual((auto["read_token_budget"], auto["write_token_budget"]), (0, 0))
        self.assertEqual(runtime_config.snapshot(self.home, self.rules, [], {})["budget_mode"],
                         "autonomous")
        self.assertEqual(self.submit(bridge, calls, "auto read"), [0])
        self.assertEqual(self.submit(bridge, calls, "auto write", write=True), [0])
        runtime_config.save(self.home, {"read_token_budget": 0, "write_token_budget": 150000}, self.rules)
        mixed, mixed_status = runtime_config.load(self.home, self.rules)
        self.assertEqual(mixed_status, "configured")
        self.assertEqual((mixed["read_token_budget"], mixed["write_token_budget"]), (0, 150000))
        self.assertEqual(self.submit(bridge, calls, "mixed read"), [0])
        self.assertEqual(self.submit(bridge, calls, "mixed write", write=True), [150000])

    def test_sample5_corrupted_unknown_and_invalid_degrade_conservatively(self):
        cases = (
            ("not json " + SECRET, "not valid JSON", None),
            (json.dumps({"unknown_setting": SECRET}), "Unknown runtime config setting", "unknown_setting"),
            (json.dumps({"read_token_budget": 999}), "read_token_budget must be 0", None),
            (json.dumps({"write_token_budget": True}), "write_token_budget must be 0", None),
        )
        bridge, calls = make_bridge(self.home, self.rules)
        for text, expected, key in cases:
            self.write_config(text)
            cfg, status, error, warning = runtime_config.load_report(self.home, self.rules)
            self.assertEqual(status, "invalid", text)
            self.assertIn(expected, error, text)
            self.assertEqual(warning, runtime_config.INVALID_WARNING)
            self.assertNotIn(SECRET, error + warning)
            if key:
                self.assertIn(key, error)
            self.assertEqual((cfg["read_token_budget"], cfg["write_token_budget"]), (100000, 300000))
            snap = runtime_config.snapshot(self.home, self.rules, [], {})
            self.assertEqual(snap["status"], "invalid")
            self.assertEqual(snap["budget_mode"], "limited")
            self.assertEqual(snap["budget_source"], "fallback")
            self.assertEqual(snap["read_token_budget"], 100000)
            self.assertEqual(snap["write_token_budget"], 300000)
            self.assertTrue(snap["error"])
            self.assertEqual(self.submit(bridge, calls, "fallback read"), [100000])


class SimulatedMeteringTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.policy = Policy((self.root,), maximum="danger-full-access")
        for name, value in dict(
            POLICY=self.policy,
            DSH_HOME=self.root / "home",
            DESKTOP_PATCH=self.root / "absent.yml",
            FALLBACKS_FILE=self.root / "absent.json",
            _STORE=self.root / "state",
            _COOLDOWN={},
        ).items():
            self.enterContext(patch.object(srv, name, value))
        self.enterContext(patch.object(srv, "_preflight"))
        self.enterContext(patch.object(srv, "_load_desktop_model_entries", return_value=([], {})))

    def run_script(self, body, budget):
        script = self.root / "fake.py"
        script.write_text(body, encoding="utf8")
        with patch.object(srv, "_resolve_node", return_value=sys.executable), \
             patch.object(srv, "DSH_CLI_JS", script):
            return json.loads(srv.dsh_run("x", cwd=str(self.root), temporary=True,
                                          token_budget=budget))

    def test_autonomous_budget_crosses_old_read_and_write_thresholds(self):
        body = (
            "import json,sys,time\n"
            "sys.stdin.read()\n"
            "print(json.dumps(dict(type='session', sessionId='auto-session')), flush=True)\n"
            "print(json.dumps(dict(type='status', phase='step_end', "
            "usage=dict(inputTokens=150000, outputTokens=25000))), flush=True)\n"
            "time.sleep(0.6)\n"
            "print(json.dumps(dict(type='status', phase='step_end', "
            "usage=dict(inputTokens=200000, outputTokens=50000))), flush=True)\n"
            "print(json.dumps(dict(type='final', reason=dict(kind='completed'), "
            "sessionId='auto-session', text='autonomous done')), flush=True)\n"
            "time.sleep(0.2)\n"
        )
        result = self.run_script(body, 0)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["reason"], "completed")
        self.assertFalse(result["budget_exceeded"])
        self.assertEqual(result["total_usage"]["totalTokens"], 425000)
        self.assertEqual(result["usage_status"], "reported")
        self.assertEqual(result["text"], "autonomous done")
        snap = json.loads(srv.dsh_get_task(result["job_id"], scope_id="", task_id=""))
        self.assertEqual(snap["status"], "completed")
        self.assertFalse(snap["budget_exceeded"])
        self.assertEqual(snap["progress"]["usage"]["totalTokens"], 425000)

    def test_explicit_positive_budget_still_stops_midflight_and_warns_completed(self):
        over = (
            "sys.stdin.read()\n"
            "print(json.dumps(dict(type='session', sessionId='limited-session')), flush=True)\n"
            "print(json.dumps(dict(type='status', phase='step_end', "
            "usage=dict(inputTokens=120000, outputTokens=30000))), flush=True)\n"
            "time.sleep(12)\n"
        )
        result = self.run_script("import json,sys,time\n" + over, 100000)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "token_budget")
        self.assertFalse(result["budget_exceeded"])
        self.assertEqual(result["total_usage"]["totalTokens"], 150000)
        snap = json.loads(srv.dsh_get_task(result["job_id"], scope_id="", task_id=""))
        self.assertEqual(snap["status"], "failed")
        self.assertEqual(snap["reason"], "token_budget")
        done = (
            "sys.stdin.read()\n"
            "print(json.dumps(dict(type='session', sessionId='limited-done')), flush=True)\n"
            "print(json.dumps(dict(type='status', phase='step_end', "
            "usage=dict(inputTokens=120000, outputTokens=30000))), flush=True)\n"
            "print(json.dumps(dict(type='final', reason=dict(kind='completed'), "
            "sessionId='limited-done', text='final answer')), flush=True)\n"
            "time.sleep(0.3)\n"
        )
        result = self.run_script("import json,sys,time\n" + done, 100000)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["reason"], "completed")
        self.assertTrue(result["budget_exceeded"])
        self.assertEqual(result["text"], "final answer")
        self.assertEqual(result["total_usage"]["totalTokens"], 150000)
        snap = json.loads(srv.dsh_get_task(result["job_id"], scope_id="", task_id=""))
        self.assertEqual(snap["status"], "completed")
        self.assertTrue(snap["budget_exceeded"])

    def test_missing_usage_reports_unknown_not_zero(self):
        body = (
            "import json,sys,time\n"
            "sys.stdin.read()\n"
            "print(json.dumps(dict(type='session', sessionId='unk-session')), flush=True)\n"
            "print(json.dumps(dict(type='status', phase='step_end')), flush=True)\n"
            "print(json.dumps(dict(type='status', phase='step_end', usage=dict(inputTokens='x'))), flush=True)\n"
            "print(json.dumps(dict(type='final', reason=dict(kind='completed'), "
            "sessionId='unk-session', text='unknown usage done')), flush=True)\n"
            "time.sleep(0.2)\n"
        )
        result = self.run_script(body, 0)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["reason"], "completed")
        self.assertIsNone(result["total_usage"]["totalTokens"])
        self.assertEqual(result["usage_status"], "unknown")
        self.assertEqual(result["unreported_steps"], 2)
        self.assertFalse(result["budget_exceeded"])
        snap = json.loads(srv.dsh_get_task(result["job_id"], scope_id="", task_id=""))
        self.assertEqual(snap["progress"]["usage_status"], "unknown")
        self.assertIsNone(snap["progress"]["usage"]["totalTokens"])
        limited = self.run_script(body, 10000)
        self.assertTrue(limited["ok"], limited)
        self.assertEqual(limited["usage_status"], "unknown")
        self.assertIsNone(limited["total_usage"]["totalTokens"])
        class UnknownBridge:
            _ACTIVE = ("running", "queued")
            @staticmethod
            def _plain_task_id(row):
                return row["task_id"]
            @staticmethod
            def dsh_get_task(job_id, scope_id="", task_id=""):
                return json.dumps({
                    "status": "completed",
                    "reason": "completed",
                    "result": {"text": "done"},
                    "progress": {"usage_status": "unknown"},
                })
        summary = delegation.job_summary(
            UnknownBridge(),
            {"job_id": "j1", "task_id": "t1", "budget": 0, "delegation": {"index": 0}},
            scope.scope_id("chat", str(self.root)),
        )
        self.assertIsNone(summary["tokens"])
        self.assertEqual(summary["usage_status"], "unknown")
        self.assertEqual(summary["budget"], 0)
        self.assertFalse(summary["budget_exceeded"])


if __name__ == "__main__":
    unittest.main()
