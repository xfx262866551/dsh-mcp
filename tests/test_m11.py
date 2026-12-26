from http.client import HTTPConnection
import inspect
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from dsh_mcp import dashboard as dash, delegation, runtime_config, scheduler, scope, server as srv
from dsh_mcp import dashboard_ui, panel_ui
from dsh_mcp.policy import Policy
from ops import release

ROOT = Path(__file__).resolve().parents[1]


class RuntimeConfigTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.rules = Policy((self.root,), maximum="workspace-write", providers=("my",))

    def test_defaults_and_hot_reload(self):
        cfg, status = runtime_config.load(self.home, self.rules)
        self.assertEqual(status, "default")
        self.assertEqual(cfg["permission_mode"], "workspace-write")
        self.assertFalse(cfg["superagent"])
        saved = runtime_config.save(self.home, {
            "permission_mode": "read-only",
            "superagent": True,
            "session_mode": "strict",
            "context_compact_mode": "auto",
            "queue": [
                {"provider": "my", "model": "m-low", "weight": 20, "enabled": True, "reasoningEffort": "low"},
                {"provider": "my", "model": "m-high", "weight": 90, "enabled": True, "reasoningEffort": "high"},
                {"provider": "my", "model": "m-off", "weight": 999, "enabled": False, "reasoningEffort": ""},
            ],
        }, self.rules)
        self.assertEqual(saved["superagent"], True)
        loaded, status2 = runtime_config.load(self.home, self.rules)
        self.assertEqual(status2, "configured")
        self.assertEqual(runtime_config.effective_permission(loaded, self.rules), "read-only")
        self.assertFalse(runtime_config.snapshot(self.home, self.rules, [], {})["superagent_active"])
        ranked = runtime_config.ordered_queue(loaded)
        self.assertEqual([x["model"] for x in ranked], ["m-high", "m-low"])

    def test_disallowed_desktop_default_falls_back_to_allowed_model(self):
        # Mirrors the real-device bug: desktop default is qunyou, policy allows only my.
        catalog = {("my", "deepseek-v4.1-flash-1214"): {"reasoningEfforts": ["low", "high"]}}
        default_cfg = {"provider": "qunyou", "model": "global:kimi-k3.2-flash", "reasoningEffort": "high"}
        cfg, _ = runtime_config.load(self.home, self.rules)
        p, m, e = runtime_config.resolve_primary(cfg, catalog, default_cfg, self.rules)
        self.assertEqual((p, m), ("my", "deepseek-v4.1-flash-1214"))
        self.assertEqual(e, "low")

    def test_weighted_queue_skips_cooling_model(self):
        runtime_config.save(self.home, {
            "queue": [
                {"provider": "my", "model": "m-top", "weight": 200, "enabled": True},
                {"provider": "my", "model": "m-second", "weight": 100, "enabled": True},
            ]
        }, self.rules)
        cfg, _ = runtime_config.load(self.home, self.rules)
        catalog = {("my", "m-top"): {}, ("my", "m-second"): {}}
        p, m, _ = runtime_config.resolve_primary(cfg, catalog, {}, self.rules, cooldowns={("my", "m-top")})
        self.assertEqual((p, m), ("my", "m-second"))

    def test_rejects_unknown_keys_and_secrets(self):
        with self.assertRaises(ValueError):
            runtime_config.validate({"unknown": 1})
        with self.assertRaises(ValueError):
            fake_secret = "sk-" + "a" * 28
            runtime_config.validate({"queue": [{"provider": "my", "model": fake_secret, "weight": 10}]})
        with self.assertRaises(ValueError):
            runtime_config.validate({"queue": [{"provider": "my", "model": "m", "weight": 0}]})

    def test_token_budget_defaults_validation_and_snapshot(self):
        defaults = runtime_config.defaults(self.rules)
        self.assertEqual(defaults["read_token_budget"], 100000)
        self.assertEqual(defaults["write_token_budget"], 300000)
        fresh = runtime_config.defaults(self.rules, autonomous=True)
        self.assertEqual((fresh["read_token_budget"], fresh["write_token_budget"]), (0, 0))
        cfg, status = runtime_config.load(self.home, self.rules)
        self.assertEqual(status, "default")
        # M15.2: a fresh install without a config file is autonomous (0 = no bridge default cap).
        self.assertEqual((cfg["read_token_budget"], cfg["write_token_budget"]), (0, 0))
        self.assertIn("read_token_budget", runtime_config.ALLOWED_KEYS)
        self.assertIn("write_token_budget", runtime_config.ALLOWED_KEYS)
        for bad in (999, 10000001, "100000", 1000.0, True, None):
            for key in ("read_token_budget", "write_token_budget"):
                with self.assertRaises(ValueError, msg=key):
                    runtime_config.validate({key: bad})
        bounds = runtime_config.validate({"read_token_budget": 1000, "write_token_budget": 10000000})
        self.assertEqual((bounds["read_token_budget"], bounds["write_token_budget"]), (1000, 10000000))
        auto = runtime_config.validate({"read_token_budget": 0, "write_token_budget": 0})
        self.assertEqual((auto["read_token_budget"], auto["write_token_budget"]), (0, 0))
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["read_token_budget"], 0)
        self.assertEqual(snap["write_token_budget"], 0)
        self.assertEqual(snap["budget_mode"], "autonomous")
        self.assertEqual(snap["budget_source"], "default")

    def test_legacy_config_without_budget_keys_loads_defaults(self):
        legacy = {
            "permission_mode": "read-only",
            "superagent": False,
            "follow_host_cwd": False,
            "agent_preset": "",
            "session_mode": "compat",
            "context_compact_mode": "off",
            "queue": [],
        }
        (self.home / runtime_config.FILENAME).write_text(json.dumps(legacy), encoding="utf8")
        cfg, status = runtime_config.load(self.home, self.rules)
        self.assertEqual(status, "configured")
        self.assertEqual(cfg["read_token_budget"], 100000)
        self.assertEqual(cfg["write_token_budget"], 300000)

    def test_dashboard_config_endpoints_auth_and_save(self):
        rules = self.rules
        def config_get():
            return runtime_config.snapshot(self.home, rules, [{"provider": "my", "models": [{"id": "m1"}]}], {})
        def config_save(raw):
            runtime_config.save(self.home, raw, rules)
            return {"ok": True, **config_get()}
        http, url = dash.server(lambda: {"jobs": []}, config_get=config_get, config_save=config_save)
        self.enterContext(http)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.shutdown)
        auth = {"Authorization": "Bearer " + url.split("#")[1]}

        def req(method, path, body=None, headers=None):
            conn = HTTPConnection(*http.server_address, timeout=3)
            try:
                h = dict(headers or {})
                raw = json.dumps(body).encode() if body is not None else None
                if raw is not None:
                    h["Content-Type"] = "application/json"
                    h["Content-Length"] = str(len(raw))
                conn.request(method, path, body=raw, headers=h)
                res = conn.getresponse()
                return res.status, res.read()
            finally:
                conn.close()

        self.assertEqual(req("GET", "/config")[0], 403)
        self.assertEqual(req("POST", "/config", body={"superagent": True})[0], 403)
        code, data = req("GET", "/config", headers=auth)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(data)["status"], "default")
        code, saved = req("POST", "/config", body={"superagent": True, "queue": [{"provider": "my", "model": "m1", "weight": 88, "enabled": True}]}, headers=auth)
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(saved)["superagent"])
        self.assertEqual(json.loads(saved)["active_primary"]["model"], "m1")

    def test_invalid_config_reports_readable_reason_without_values(self):
        (self.home / runtime_config.FILENAME).write_text('{"unknown_key": "secret-value"}', encoding="utf8")
        cfg, status = runtime_config.load(self.home, self.rules)
        self.assertEqual(status, "invalid")
        self.assertEqual(cfg["permission_mode"], self.rules.maximum)
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["status"], "invalid")
        self.assertIn("unknown_key", snap["error"])
        self.assertTrue(snap["warning"])
        self.assertNotIn("secret-value", snap["error"] + snap["warning"])
        (self.home / runtime_config.FILENAME).write_text("{not-json", encoding="utf8")
        broken = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(broken["status"], "invalid")
        self.assertIn("JSON", broken["error"])
        (self.home / runtime_config.FILENAME).unlink()
        clean = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual((clean["status"], clean["error"], clean["warning"]), ("default", "", ""))

    def test_release_whitelist_includes_m11(self):
        self.assertIn("runtime_config", release.MODULES)
        self.assertIn("dsh_mcp/runtime_config.py", release.FILES)
        self.assertIn("tests/test_m11.py", release.FILES)


class BuildCandidatesM11Tests(unittest.TestCase):
    def test_build_candidates_prefers_weighted_queue_and_allowed_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            rules = Policy((home,), maximum="workspace-write", providers=("my",))
            runtime_config.save(home, {
                "queue": [
                    {"provider": "my", "model": "m-b", "weight": 50, "enabled": True, "reasoningEffort": "low"},
                    {"provider": "my", "model": "m-a", "weight": 200, "enabled": True, "reasoningEffort": "high"},
                ]
            }, rules)
            fake_entries = [{
                "id": "llm-pi-ai",
                "config": {"providers": {
                    "qunyou": {"models": [{"id": "q1"}]},
                    "my": {"models": [
                        {"id": "m-a", "reasoningEfforts": {"high": {}}},
                        {"id": "m-b", "reasoningEfforts": {"low": {}}},
                    ]},
                }},
            }]
            fake_default = {"provider": "qunyou", "model": "q1", "reasoningEffort": "high"}
            with (
                patch.object(srv, "DSH_HOME", home),
                patch.object(srv, "POLICY", rules),
                patch.object(srv, "_load_desktop_model_entries", return_value=(fake_entries, fake_default)),
                patch.object(srv, "_get_cooldown_reason", return_value=""),
                patch.object(srv, "_load_fallback_prefs", return_value=[]),
            ):
                pool, primary = srv._build_candidates("", "", "", True, 3)
            self.assertEqual(primary["provider"], "my")
            self.assertEqual(primary["model"], "m-a")
            self.assertEqual([c["model"] for c in pool], ["m-a", "m-b"])


class DelegationBudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.rules = Policy((self.root,), maximum="workspace-write", providers=("my",))
        runtime_config.save(self.home, {"read_token_budget": 4000, "write_token_budget": 6000}, self.rules)
        self.tag = scope.scope_id("chat", str(self.root))

    def make_bridge(self):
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
            DSH_HOME = self.home
            POLICY = self.rules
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

    def test_ready_and_delegate_defaults_from_live_config(self):
        bridge, calls = self.make_bridge()
        info = delegation.ready(bridge, str(self.root), self.tag)
        self.assertTrue(info.get("ok"), info)
        self.assertEqual(info["read_token_budget"], 4000)
        self.assertEqual(info["write_token_budget"], 6000)
        result = delegation.submit(bridge, str(self.root), self.tag, "read one", [], "", "",
                                   False, [], 0, "default", 0)
        self.assertTrue(result["ok"], result)
        self.assertEqual([c["token_budget"] for c in calls], [4000])
        calls.clear()
        result = delegation.submit(bridge, str(self.root), self.tag, "read one",
                                   ["read two", "read three"], "", "", False, [], 0, "default", 0)
        self.assertTrue(result["ok"], result)
        self.assertEqual([c["token_budget"] for c in calls], [4000, 4000, 4000])
        self.assertEqual(sum(c["token_budget"] for c in calls), 12000)
        calls.clear()
        result = delegation.submit(bridge, str(self.root), self.tag, "write one", [], "", "",
                                   True, [], 0, "default", 0)
        self.assertTrue(result["ok"], result)
        self.assertEqual([c["token_budget"] for c in calls], [6000])
        calls.clear()
        result = delegation.submit(bridge, str(self.root), self.tag, "explicit read", [], "",
                                   "request-explicit", False, [], 12345, "default", 0)
        self.assertTrue(result["ok"], result)
        self.assertEqual([c["token_budget"] for c in calls], [12345])
        negative = delegation.submit(bridge, str(self.root), self.tag, "negative", [], "", "",
                                     False, [], -1, "default", 0)
        self.assertEqual(negative["reason"], "invalid_plan")
        delegation.register(bridge)
        fn = bridge.mcp.tools["dsh_delegate"]
        self.assertEqual(inspect.signature(fn).parameters["token_budget"].default, 0)

    def test_job_summary_includes_budget_exceeded(self):
        class SummaryBridge:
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
                    "progress": {},
                    "budget_exceeded": True,
                })
        summary = delegation.job_summary(
            SummaryBridge(),
            {"job_id": "j1", "task_id": "t1", "budget": 1000, "delegation": {"index": 0}},
            self.tag,
        )
        self.assertTrue(summary["budget_exceeded"])


class SoftBudgetTests(unittest.TestCase):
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

    def test_soft_budget_completion_keeps_final_text_and_warns(self):
        body = (
            "import json,sys,time\n"
            "sys.stdin.read()\n"
            "print(json.dumps(dict(type='session', sessionId='soft-session')), flush=True)\n"
            "print(json.dumps(dict(type='status', phase='step_end', "
            "usage=dict(inputTokens=21, outputTokens=4))), flush=True)\n"
            "print(json.dumps(dict(type='final', reason=dict(kind='completed'), "
            "sessionId='soft-session', text='final answer')), flush=True)\n"
            "time.sleep(0.3)\n"
        )
        result = self.run_script(body, 10)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["reason"], "completed")
        self.assertTrue(result["budget_exceeded"])
        self.assertEqual(result["text"], "final answer")
        self.assertEqual(result["total_usage"]["totalTokens"], 25)
        snap = json.loads(srv.dsh_get_task(result["job_id"], scope_id="", task_id=""))
        self.assertEqual(snap["status"], "completed")
        self.assertEqual(snap["reason"], "completed")
        self.assertTrue(snap["budget_exceeded"])
        self.assertTrue(snap["result"]["budget_exceeded"])

    def test_midflight_budget_overrun_without_final_fails(self):
        body = (
            "import json,sys,time\n"
            "sys.stdin.read()\n"
            "print(json.dumps(dict(type='session', sessionId='mid-session')), flush=True)\n"
            "print(json.dumps(dict(type='status', phase='step_end', "
            "usage=dict(inputTokens=21, outputTokens=4))), flush=True)\n"
            "time.sleep(12)\n"
        )
        result = self.run_script(body, 10)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "token_budget")
        self.assertFalse(result["budget_exceeded"])
        self.assertEqual(result["total_usage"]["totalTokens"], 25)
        snap = json.loads(srv.dsh_get_task(result["job_id"], scope_id="", task_id=""))
        self.assertEqual(snap["status"], "failed")
        self.assertEqual(snap["reason"], "token_budget")
        self.assertFalse(snap["budget_exceeded"])


class UiBudgetTests(unittest.TestCase):
    def test_budget_inputs_amber_badge_and_panel_no_fetch(self):
        page = dashboard_ui.PAGE
        panel = panel_ui.render(False)
        card = panel_ui.render(True)
        for html in (page, panel, card):
            self.assertIn('id="cfgReadBudget"', html)
            self.assertIn('id="cfgWriteBudget"', html)
            self.assertIn('min="0"', html)
            self.assertIn('max="10000000"', html)
            self.assertIn("已完成（超预算）", html)
            self.assertIn("budget_exceeded", html)
            self.assertIn("read_token_budget", html)
            self.assertIn("write_token_budget", html)
        for source in (page, panel_ui.BRIDGE):
            self.assertIn("cfgReadBudget", source)
            self.assertIn("cfgWriteBudget", source)
        self.assertNotIn("fetch(", panel)
        self.assertNotIn("fetch(", card)
        panel_source = (ROOT / "dsh_mcp" / "panel_ui.py").read_text(encoding="utf8")
        self.assertNotIn("fetch(", panel_source)
        for html in (page, panel, card):
            self.assertIn('id="cfgWarning"', html)
            self.assertIn("cfgData.status==='invalid'", html)
        self.assertIn("version:'0.10.0'", panel)
        self.assertNotIn("'0.10.0'", panel_source)

    def test_dashboard_projection_exposes_budget_exceeded(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        store = root / "store"
        with scheduler.journal(store) as db:
            scheduler._save(db, dict(
                job_id="j1", task_id="t1", cwd=str(root), progress=dict(usage={}),
                started_at=1, finished_at=2, status="completed", budget=1000,
                budget_exceeded=True,
            ))
        rows = dash.snapshot(store, Policy((root,), maximum="workspace-write"))["jobs"]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["budget_exceeded"])


class OnboardingGuidanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()

    def test_console_onboarding_bar_hidden_until_configured(self):
        panel = panel_ui.render(False)
        for page in (dashboard_ui.PAGE, panel):
            self.assertIn('id="cfgOnboard" hidden', page)
            self.assertIn("首次使用 3 步", page)
            self.assertIn("勾选「自动放行当前打开的项目目录」", page)
            self.assertIn("保存成功后本提示自动隐藏", page)
            self.assertIn("cfgData.status!=='default'", page)
        self.assertNotIn("fetch(", panel)

    def test_hook_routing_and_first_run_reminder(self):
        spec = importlib.util.spec_from_file_location("dsh_antigravity_context",
                                                      ROOT / "plugins/antigravity/context.py")
        ctx = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ctx)
        base = dict(session_id="chat-root", cwd=str(self.root))
        with patch.dict(os.environ, {"DSH_HOME": str(self.home)}):
            start = ctx.handle(dict(base, hook_event_name="SessionStart"))["additional_context"]
            prompt = ctx.handle(dict(base, hook_event_name="UserPromptSubmit"))["additional_context"]
            self.assertRegex(start, r"DSH scope [0-9a-f]{24}")
            for text in (start, prompt):
                self.assertIn("dsh_ready", text)
                self.assertIn("dsh_delegate", text)
                self.assertIn("dsh_follow", text)
                self.assertIn("multi-file", text)
                self.assertIn("1-2 line", text)
            self.assertIn("实时配置", start)
            self.assertNotIn("实时配置", prompt)
            # Existence only: an unparsable file still counts as configured and hides the reminder.
            (self.home / "mcp-runtime-config.json").write_text("not-json", encoding="utf8")
            configured = ctx.handle(dict(base, hook_event_name="SessionStart"))
            self.assertEqual(configured, ctx.handle(dict(base, hook_event_name="UserPromptSubmit")))
            self.assertNotIn("实时配置", configured["additional_context"])
