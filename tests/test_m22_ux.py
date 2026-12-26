"""M22 UX: precise secret gate, reasoning-level link, 7-day health and channel probe."""
import http.client
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dsh_mcp import codex_worker, dashboard, dashboard_ui, panel, panel_ui, policy, scheduler
from ops import release

ROOT = Path(__file__).resolve().parents[1]


def segment(text, start, end):
    return text[text.index(start):text.index(end)]


class SecretKindTests(unittest.TestCase):
    def test_normal_docs_code_and_placeholders_never_flagged(self):
        samples = [
            "token_budget=0 and read_token_budget=100000",
            "secret_name: example_secret_name",
            "api_key = os.environ.get(\"OPENAI_API_KEY\")",
            "api_key: YOUR_KEY / xxx / <token> / example / env:MY_TOKEN",
            "password = YOUR_PASSWORD_HERE_PLEASE_SET_IT",
            "access_token = env_access_token_reference_value",
            "Use Authorization: Bearer <token> in docs",
            "E:\\Projects\\MyApp\\README.md and /home/user/project/file.py",
            "sk-short ghp_short github_pat_short",
        ]
        for text in samples:
            self.assertIsNone(policy.find_secret_kind(text), text)

    def test_real_secret_shapes_are_detected(self):
        private_key = "-----BEGIN " + "RSA PRIVATE KEY-----\nbody"
        cases = [
            ("private_key", private_key),
            ("provider_token", "sk-" + "a" * 24),
            ("provider_token", "ghp_" + "b" * 24),
            ("provider_token", "github_pat_" + "c" * 24),
            ("provider_token", "AKIA" + "A" * 16),
            ("provider_token", "AIza" + "d" * 32),
            ("provider_token", "xoxb-" + "e" * 24),
            ("bearer_token", "Bearer " + "f" * 22),
            ("authorization", "Authorization: Bearer " + "g" * 22),
            ("credential_assignment", "api_key = " + "h" * 24),
            ("credential_assignment", "password: " + "p" * 24),
            ("credential_assignment", "OPENAI_API_KEY=" + "k" * 24),
            ("credential_assignment", '{"api_key": "' + "m" * 22 + '"}'),
            ("credential_assignment", "DB_PASSWORD=" + "q" * 16 + "xxxx" + "r" * 6),
            ("jwt_token", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"),
            ("basic_auth", "Basic " + "dXNlcjpwYXNzd29yZA=="),
            ("url_credential", "https://alice:secretpass@example.com/repo.git"),
        ]
        for expected, text in cases:
            self.assertEqual(policy.find_secret_kind(text), expected, text)
        self.assertIsNone(policy.find_secret_kind("sk-" + "a" * 10))
        self.assertIsNone(policy.find_secret_kind("Bearer short"))
        self.assertIsNone(policy.find_secret_kind("password = " + "x" * 24))

    def test_repository_docs_and_code_are_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            public = Path(tmp)
            release.stage(ROOT, public)
            self.assertFalse((public / "docs/state").exists())
            self.assertFalse((public / "tests/test_workspace.py").exists())
            for relative in ("README.md", "CHANGELOG.md", "docs/reports/m3.md",
                             "dsh_mcp/delegation.py"):
                with self.subTest(relative=relative):
                    text = (ROOT / relative).read_text(encoding="utf-8")
                    self.assertEqual((public / relative).read_text(encoding="utf-8"), text)
                    self.assertIsNone(policy.find_secret_kind(text), relative)

    def test_scrub_still_redacts_display_text(self):
        raw = "Authorization: Bearer " + "z" * 20
        scrubbed = policy.scrub(raw)
        self.assertNotEqual(scrubbed, raw)
        self.assertIn(policy.MASK, scrubbed)


class CodexInputTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_safe_review_file_is_allowed(self):
        (self.root / "safe.txt").write_text(
            "README notes: token_budget=0, secret_name, api_key=YOUR_KEY", encoding="utf8")
        data = codex_worker.prompt(str(self.root), "review normal docs", ["safe.txt"])
        self.assertIn(b"token_budget=0", data)

    def test_secret_goal_and_file_denials_are_structured_without_raw_text(self):
        secret = "api_key = " + "q" * 24
        with self.assertRaises(codex_worker.InputDenied) as caught:
            codex_worker.prompt(str(self.root), "review " + secret, [])
        self.assertEqual(caught.exception.denied_file, "goal")
        self.assertEqual(caught.exception.denied_kind, "credential_assignment")
        self.assertNotIn(secret, str(caught.exception))
        (self.root / "evidence.txt").write_text(secret, encoding="utf8")
        with self.assertRaises(policy.Denied) as caught:
            codex_worker.prompt(str(self.root), "review", ["evidence.txt"])
        self.assertEqual(caught.exception.denied_file, "evidence.txt")
        self.assertEqual(caught.exception.denied_kind, "credential_assignment")
        self.assertNotIn(secret, str(caught.exception))

    def test_legacy_bearer_boundary_still_denied(self):
        (self.root / "config.txt").write_text("Bearer " + "a" * 18, encoding="utf8")
        with self.assertRaises(policy.Denied):
            codex_worker.prompt(str(self.root), "review", ["config.txt"])

    def test_run_returns_denied_fields_and_never_leaks_secret(self):
        exe = self.root / "codex.exe"
        exe.write_bytes(b"stub")
        secret = "sk-" + "r" * 24
        with patch.object(codex_worker, "executable", return_value=exe):
            goal_result = codex_worker.run(
                exe, str(self.root), "inspect " + secret, [], policy.progress(),
                lambda p: None, lambda p: None, lambda: False, time.monotonic() + 5, 0,
                config={"codex_enabled": True})
            (self.root / "evidence.txt").write_text(secret, encoding="utf8")
            file_result = codex_worker.run(
                exe, str(self.root), "inspect", ["evidence.txt"], policy.progress(),
                lambda p: None, lambda p: None, lambda: False, time.monotonic() + 5, 0,
                config={"codex_enabled": True})
        self.assertEqual(goal_result["reason"], "codex_input_denied")
        self.assertEqual(goal_result["denied_file"], "goal")
        self.assertEqual(goal_result["denied_kind"], "provider_token")
        self.assertEqual(file_result["reason"], "codex_input_denied")
        self.assertEqual(file_result["denied_file"], "evidence.txt")
        self.assertEqual(file_result["denied_kind"], "provider_token")
        self.assertNotIn(secret, json.dumps(goal_result, ensure_ascii=False))
        self.assertNotIn(secret, json.dumps(file_result, ensure_ascii=False))


class ReasoningEffortUiTests(unittest.TestCase):
    def setUp(self):
        self.page = dashboard_ui.PAGE
        self.panel = panel_ui.render(False)
        self.panel_source = (ROOT / "dsh_mcp" / "panel_ui.py").read_text(encoding="utf8")

    def test_effort_options_follow_model_reasoning_levels(self):
        for html in (self.page, self.panel):
            for token in ("reasoning_levels", "syncCodexEffortUi", "CODEX_EFFORTS",
                          "（当前模型未列出）", "默认（跟随 Codex CLI）", "opt.disabled=true",
                          "已保留", 'id="cfgCodexEffort"'):
                self.assertIn(token, html)
        page_load = segment(self.page, "async function loadConfig(", "async function saveConfig(")
        self.assertIn("syncCodexEffortUi(ccfg.codex_reasoning_effort||'')", page_load)
        self.assertIn("renderCodexModelOptions(", page_load)
        bridge_render = segment(panel_ui.BRIDGE, "function renderConfigRows(", "async function loadConfig(")
        self.assertIn("syncCodexEffortUi(ccfg.codex_reasoning_effort||'')", bridge_render)
        self.assertIn("syncCodexModelUi", self.page)
        self.assertIn("sel.onchange=syncCodexModelUi", self.page)
        self.assertIn("[data-theme=dark] .probeBadge", self.panel_source)


class HealthAndProbeTests(unittest.TestCase):
    def test_provider_health_seven_day_window_summary(self):
        now = 1700000000
        secret = "Authorization: Bearer " + "s" * 24
        rows = [
            {"finished_at": now - 100, "attempts": [
                {"provider": "p", "model": "a", "ok": True, "elapsed_sec": 2.0},
                {"provider": "p", "model": "b", "ok": False, "elapsed_sec": 1.0, "error": secret},
            ]},
            {"finished_at": now - 10 * 86400, "attempts": [
                {"provider": "old", "model": "m", "ok": False, "elapsed_sec": 99.0},
            ]},
        ]
        health = dashboard.provider_health(rows, window_days=7, now=now)
        self.assertEqual(health["window_days"], 7)
        summary = health["summary"]
        self.assertEqual(summary["total_ok"], 1)
        self.assertEqual(summary["total_fail"], 1)
        self.assertEqual(summary["success_rate"], 50.0)
        self.assertEqual(summary["avg_elapsed_sec"], 1.5)
        self.assertEqual(summary["top_provider"], "p/a")
        self.assertNotIn("old/m", health)
        self.assertNotIn(secret, json.dumps(health, ensure_ascii=False))
        empty = dashboard.provider_health([], window_days=7, now=now)
        self.assertEqual(empty["summary"]["success_rate"], 0)
        self.assertIsNone(empty["summary"]["top_provider"])

    def test_snapshot_exposes_health_7d(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        store = root / "store"
        now = int(time.time())
        with scheduler.journal(store) as db:
            scheduler._save(db, dict(
                job_id="j1", task_id="t1", cwd=str(root), status="completed",
                started_at=now - 30, finished_at=now - 10, progress={"usage": {}},
                attempts=[{"provider": "p", "model": "m", "ok": True, "elapsed_sec": 2.0}],
            ))
        snap = dashboard.snapshot(store, policy.Policy((root,), maximum="workspace-write"))
        self.assertEqual(snap["health"]["p/m"]["status"], "healthy")
        self.assertEqual(snap["health_7d"]["window_days"], 7)
        self.assertEqual(snap["health_7d"]["summary"]["total_ok"], 1)
        self.assertEqual(snap["health_7d"]["summary"]["top_provider"], "p/m")

    def test_probe_channels_codex_dsh_reachable_unreachable_and_no_secret(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = root / "home"
        home.mkdir()
        cli = root / "bin.js"
        node = root / "node.exe"
        cli.write_text("// stub", encoding="utf8")
        node.write_bytes(b"stub")
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        secret = "sk-" + "t" * 24
        config = {
            "queue": [{"provider": "local", "model": "m", "weight": 100, "enabled": True},
                      {"provider": "cloud", "model": "m2", "weight": 50, "enabled": True}],
            "providers": {"local": {"baseURL": "http://127.0.0.1:%d/v1" % port,
                                    "apiKey": secret}},
        }
        rules = policy.Policy((root,), maximum="workspace-write")
        codex_status = {"enabled": True, "available": True, "source": "config",
                        "mode": "read-only-ephemeral"}
        env = {"DSH_MCP_CLI_JS": str(cli), "DSH_MCP_NODE": str(node)}
        try:
            with patch.dict(os.environ, env, clear=False), \
                    patch.object(dashboard.codex_worker, "status", return_value=codex_status) as status, \
                    patch.object(dashboard, "_probe_cli_node",
                                 return_value=({"status": "ok", "source": "env"},
                                               {"status": "ok", "source": "env"})):
                result = dashboard.probe_channels(home=home, config=config, rules=rules)
                status.assert_called_once()
                self.assertTrue(result["ok"])
                codex = result["channels"]["codex"]
                self.assertEqual(codex["status"], "available")
                self.assertEqual(codex["source"], "config")
                dsh = result["channels"]["dsh"]
                self.assertEqual(dsh["home"]["status"], "ok")
                self.assertEqual(dsh["status"], "ok")
                providers = {p["provider"]: p for p in dsh["providers"]}
                self.assertEqual(providers["local"]["status"], "reachable")
                self.assertEqual(providers["local"]["port"], port)
                self.assertEqual(providers["cloud"]["status"], "configured")
                self.assertEqual(providers["cloud"]["reason"], "no_endpoint")
                self.assertNotIn(secret, json.dumps(result, ensure_ascii=False))
        finally:
            listener.close()
        with patch.object(dashboard, "_probe_cli_node",
                          return_value=({"status": "ok", "source": "env"},
                                        {"status": "ok", "source": "env"})), \
                patch.object(dashboard.codex_worker, "status", return_value=codex_status):
            failed = dashboard.probe_channels(home=home, config=config, rules=rules)
        providers = {p["provider"]: p for p in failed["channels"]["dsh"]["providers"]}
        self.assertEqual(providers["local"]["status"], "unreachable")
        self.assertTrue(providers["local"]["reason"])
        self.assertNotIn(secret, json.dumps(failed, ensure_ascii=False))

    def test_probe_channels_reads_desktop_patch_endpoint_without_secret_fields(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = root / "home"
        patch_dir = home / "profiles" / "desktop"
        patch_dir.mkdir(parents=True)
        secret = "sk-" + "u" * 24
        (patch_dir / "cordis.patch.yml").write_text(
            "- id: llm-pi-ai\n"
            "  config:\n"
            "    providers:\n"
            "      local:\n"
            "        apiKey: %s\n" % secret +
            "        models:\n"
            "          - id: m\n", encoding="utf8")
        with patch.object(dashboard, "_probe_cli_node",
                          return_value=({"status": "missing", "source": "missing"},
                                        {"status": "ok", "source": "path"})), \
                patch.object(dashboard.codex_worker, "status",
                             return_value={"enabled": False, "available": False,
                                           "source": "missing", "mode": "read-only-ephemeral"}), \
                patch.object(policy.Policy, "load",
                             return_value=policy.Policy((root,), maximum="workspace-write")):
            result = dashboard.probe_channels(home=home)
        self.assertEqual(result["channels"]["codex"]["status"], "disabled")
        providers = {p["provider"]: p for p in result["channels"]["dsh"]["providers"]}
        self.assertEqual(providers["local"]["status"], "configured")
        self.assertEqual(providers["local"]["reason"], "no_endpoint")
        self.assertNotIn(secret, json.dumps(result, ensure_ascii=False))

    def test_post_probe_requires_auth_and_returns_canonical_json(self):
        payload = {"ok": True, "probed_at": 1, "channels": {"codex": {"status": "unavailable"}}}
        calls = {"probe": 0}

        def probe():
            calls["probe"] += 1
            return payload

        server_http, url = dashboard.server(lambda: {"jobs": []}, probe=probe)
        port = server_http.server_port
        secret = url.split("#", 1)[1]
        thread = threading.Thread(target=server_http.serve_forever, kwargs={"poll_interval": 0.01},
                                  daemon=True)
        thread.start()
        try:
            def request(method, path, token=True, origin=None):
                headers = {}
                if token:
                    headers["Authorization"] = "Bearer " + secret
                if origin is not None:
                    headers["Origin"] = origin
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                try:
                    conn.request(method, path, headers=headers)
                    response = conn.getresponse()
                    return response.status, response.getheader("Content-Type", ""), response.read()
                finally:
                    conn.close()
            status, ctype, body = request("POST", "/probe", token=False)
            self.assertEqual(status, 403)
            self.assertIn("application/json", ctype)
            self.assertEqual(json.loads(body.decode("utf8"))["error"], "forbidden")
            self.assertEqual(calls["probe"], 0)
            status, _, body = request("POST", "/probe", origin="http://evil.example")
            self.assertEqual(status, 403)
            self.assertEqual(calls["probe"], 0)
            status, _, body = request("POST", "/probe")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body.decode("utf8")), payload)
            self.assertEqual(calls["probe"], 1)
        finally:
            server_http.shutdown()
            server_http.server_close()
            thread.join(timeout=5)
        def broken():
            raise RuntimeError("down")
        server_http, url = dashboard.server(lambda: {"jobs": []}, probe=broken)
        port = server_http.server_port
        secret = url.split("#", 1)[1]
        thread = threading.Thread(target=server_http.serve_forever, kwargs={"poll_interval": 0.01},
                                  daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("POST", "/probe", headers={"Authorization": "Bearer " + secret})
                response = conn.getresponse()
                body = json.loads(response.read().decode("utf8"))
                self.assertEqual(response.status, 503)
            finally:
                conn.close()
        finally:
            server_http.shutdown()
            server_http.server_close()
            thread.join(timeout=5)
        self.assertEqual(body, {"ok": False, "status": "error", "error": "unavailable",
                                "message": "Channel probe failed"})

    def test_panel_runtime_config_probe_action(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = root / "home"
        home.mkdir()
        rules = policy.Policy((root,), maximum="workspace-write")
        bridge = SimpleNamespace(DSH_HOME=str(home), _STORE=None)
        apps = panel.extension(bridge)
        fn = next(binding.fn for binding, _ in apps._tools
                  if binding.fn.__name__ == "dsh_runtime_config")
        payload = {"ok": True, "probed_at": 1, "channels": {"codex": {"status": "available"}}}
        with patch.object(panel, "client_supports_apps", return_value=True), \
                patch.object(panel.policy.Policy, "load", return_value=rules), \
                patch.object(panel.dashboard, "_discover_desktop_models", return_value=([], {})), \
                patch.object(panel.dashboard, "probe_channels", return_value=payload) as probe:
            self.assertEqual(fn(None, "probe"), json.dumps(payload, ensure_ascii=False))
            probe.assert_called_once_with(home=str(home), rules=rules)
        source = (ROOT / "dsh_mcp" / "panel.py").read_text(encoding="utf8")
        self.assertIn('if action == "probe":', source)
        self.assertIn("dashboard.probe_channels(home=b.DSH_HOME, rules=rules)", source)


class ChannelUiAndReleaseTests(unittest.TestCase):
    def setUp(self):
        self.page = dashboard_ui.PAGE
        self.panel = panel_ui.render(False)
        self.panel_source = (ROOT / "dsh_mcp" / "panel_ui.py").read_text(encoding="utf8")

    def test_channel_bar_probe_button_and_queue_placement(self):
        for html in (self.page, self.panel):
            for token in ('id="cfgHealth7d"', 'id="cfgProbeBtn"', 'id="cfgProbeResult"',
                          "7 天通道汇总", "成功率", "平均耗时", "最稳通道", "测连通",
                          "renderHealth7d", "renderProbeResult", "health_7d"):
                self.assertIn(token, html)
            self.assertLess(html.index('id="cfgChannelBar"'),
                            html.index("<summary>模型权重队列</summary>"))
        self.assertIn("fetch('/probe'", self.page)
        self.assertIn("tool('dsh_runtime_config',{action:'probe'})", panel_ui.BRIDGE)
        self.assertNotIn("fetch(", self.panel_source)
        self.assertNotIn("fetch(", self.panel)

    def test_release_whitelist_includes_m22_ux(self):
        self.assertIn("tests/test_m22_ux.py", release.FILES)
        release.review("tests/test_m22_ux.py", (ROOT / "tests" / "test_m22_ux.py").read_bytes())


if __name__ == "__main__":
    unittest.main()
