from http.client import HTTPConnection
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from dsh_mcp import dashboard as dash, delegation, runtime_config, server as srv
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
        self.assertEqual(runtime_config.effective_permission(loaded, self.rules), "danger-full-access")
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
