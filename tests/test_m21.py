"""M21 dashboard open, provider health, result summary persistence and release checks."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dsh_mcp import dashboard, dashboard_ui, history, panel_ui, policy, runtime_config, scheduler, server as b
from ops import release

ROOT = Path(__file__).resolve().parents[1]


class PluginEnvTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.plugin = self.root / "plugin"
        self.plugin.mkdir()
        self.path = self.plugin / "mcp.json"
        base = {k: v for k, v in os.environ.items() if not k.startswith("DSH_")}
        self.enterContext(patch.dict(os.environ, base, clear=True))

    def write(self, env, extra=None):
        spec = {"mcpServers": {"dsh": {"env": env}}}
        if extra:
            spec.update(extra)
        self.path.write_text(json.dumps(spec), encoding="utf8")

    def test_load_plugin_env_whitelist_and_preserves_existing(self):
        secret = "secret-value"
        self.write({
            "DSH_MCP_NODE": "C:/tools/node.exe",
            "DSH_MCP_CLI_JS": "C:/tools/bin.js",
            "DSH_MCP_POLICY": "C:/tools/policy.json",
            "DSH_MCP_CODEX_EXE": "C:/tools/codex.exe",
            "DSH_MCP_HOME": "C:/tools/home",
            "DSH_MCP_ROOT": "C:/tools/root",
            "OPENAI_API_KEY": secret,
            "DSH_HOME": "C:/other/home",
        })
        os.environ["DSH_MCP_NODE"] = "user-node"
        applied = dashboard._load_plugin_env(self.plugin)
        self.assertEqual(os.environ["DSH_MCP_NODE"], "user-node")
        self.assertNotIn("DSH_MCP_NODE", applied)
        for key, value in (("DSH_MCP_CLI_JS", "C:/tools/bin.js"),
                           ("DSH_MCP_POLICY", "C:/tools/policy.json"),
                           ("DSH_MCP_CODEX_EXE", "C:/tools/codex.exe"),
                           ("DSH_MCP_HOME", "C:/tools/home"),
                           ("DSH_MCP_ROOT", "C:/tools/root")):
            self.assertEqual(os.environ[key], value)
            self.assertEqual(applied[key], value)
        self.assertNotIn("OPENAI_API_KEY", os.environ)
        self.assertNotIn("DSH_HOME", os.environ)
        self.assertNotIn(secret, json.dumps(applied))

    def test_load_plugin_env_accepts_file_and_ignores_bad_input(self):
        self.write({"DSH_MCP_NODE": "C:/tools/node.exe"})
        self.assertEqual(dashboard._load_plugin_env(self.path),
                         {"DSH_MCP_NODE": "C:/tools/node.exe"})
        os.environ.pop("DSH_MCP_NODE")
        self.path.write_text("{bad", encoding="utf8")
        self.assertEqual(dashboard._load_plugin_env(self.plugin), {})
        self.assertNotIn("DSH_MCP_NODE", os.environ)
        self.assertEqual(dashboard._load_plugin_env(self.root / "missing"), {})


class DashboardOpenTests(unittest.TestCase):
    def test_open_flag_calls_browser_and_failures_do_not_block(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = root / "home"
        home.mkdir()
        initial = SimpleNamespace(home=home, cli=None, user=root,
                                  namespace=lambda: "namespace")
        fake_env = SimpleNamespace(initial=initial)
        events = []

        class FakeHttp:
            server_port = 12345

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def serve_forever(self):
                events.append("serve")

        url = "http://127.0.0.1:12345/#token"

        def fake_server(*args, **kwargs):
            return FakeHttp(), url

        def fake_open(target):
            events.append(("open", target))

        out = io.StringIO()
        with patch.object(dashboard.discovery, "Environment", return_value=fake_env), \
                patch.object(dashboard, "_load_plugin_env", return_value={}), \
                patch.object(dashboard, "server", fake_server), \
                patch.object(dashboard.webbrowser, "open", fake_open), \
                patch.object(dashboard.version_info, "collect_version_info",
                             return_value={"bridge_version": "x", "plugin_version": "y"}), \
                patch.object(dashboard.version_info, "summary",
                             return_value={"bridge_version": "x", "plugin_version": "y",
                                           "cli_version": None, "db_schema_version": 1,
                                           "plugin_version_mismatch": False,
                                           "plugin_version_mismatch_reason": ""}), \
                patch.object(dashboard.runtime_config, "live_policy",
                             return_value=policy.Policy((root,))), \
                redirect_stdout(out):
            dashboard.main(["--open"])
        self.assertIn(url, out.getvalue())
        self.assertIn(("open", url), events)
        self.assertIn("serve", events)

        events.clear()
        out = io.StringIO()
        with patch.object(dashboard.discovery, "Environment", return_value=fake_env), \
                patch.object(dashboard, "_load_plugin_env", return_value={}), \
                patch.object(dashboard, "server", fake_server), \
                patch.object(dashboard.webbrowser, "open", side_effect=RuntimeError("no browser")), \
                patch.object(dashboard.version_info, "collect_version_info",
                             return_value={"bridge_version": "x", "plugin_version": "y"}), \
                patch.object(dashboard.version_info, "summary",
                             return_value={"bridge_version": "x", "plugin_version": "y",
                                           "cli_version": None, "db_schema_version": 1,
                                           "plugin_version_mismatch": False,
                                           "plugin_version_mismatch_reason": ""}), \
                patch.object(dashboard.runtime_config, "live_policy",
                             return_value=policy.Policy((root,))), \
                redirect_stdout(out):
            dashboard.main(["--open"])
        self.assertIn("serve", events)


class ProviderHealthTests(unittest.TestCase):
    def test_provider_health_statuses_scrub_and_truncate(self):
        secret = "sk-" + "a" * 24
        rows = [
            {"started_at": 1, "finished_at": 2, "attempts": [
                {"provider": "p1", "model": "good", "ok": True, "elapsed_sec": 2.0},
                {"provider": "p1", "model": "good", "ok": True, "elapsed_sec": 4.0},
                {"provider": "p2", "model": "bad", "ok": False, "elapsed_sec": 1.5,
                 "error": "Authorization: Bearer " + secret},
            ]},
            {"started_at": 2, "finished_at": 3, "attempts": [
                {"provider": "p2", "model": "bad", "ok": False, "elapsed_sec": 2.5,
                 "error": "x" * 300},
                {"provider": "p3", "model": "cool", "ok": True, "elapsed_sec": 0.4},
                {"provider": "p4", "model": "none", "status": "running"},
            ]},
        ]
        health = dashboard.provider_health(rows, cooling={("p3", "cool")})
        self.assertEqual(health["p1/good"]["status"], "healthy")
        self.assertEqual(health["p1/good"]["ok_count"], 2)
        self.assertEqual(health["p1/good"]["fail_count"], 0)
        self.assertEqual(health["p1/good"]["avg_elapsed_sec"], 3.0)
        self.assertEqual(health["p1/good"]["last_error"], "")
        self.assertEqual(health["p2/bad"]["status"], "failing")
        self.assertEqual(health["p2/bad"]["ok_count"], 0)
        self.assertEqual(health["p2/bad"]["fail_count"], 2)
        self.assertEqual(health["p2/bad"]["avg_elapsed_sec"], 2.0)
        self.assertLessEqual(len(health["p2/bad"]["last_error"]), 120)
        self.assertNotIn(secret, health["p2/bad"]["last_error"])
        self.assertEqual(health["p3/cool"]["status"], "cooling")
        self.assertEqual(health["p4/none"]["status"], "unknown")
        self.assertEqual(dashboard.provider_health([], cooling=["p5/m5"])["p5/m5"]["status"],
                         "cooling")

    def test_snapshot_exposes_health_elapsed_silent_and_summary(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        store = root / "store"
        with scheduler.journal(store) as db:
            scheduler._save(db, dict(
                job_id="j1", task_id="t1", cwd=str(root), status="running",
                started_at=100, progress={"usage": {}, "last_event": 150},
                attempts=[{"provider": "p", "model": "m", "ok": True, "elapsed_sec": 1.0}],
            ))
        snap = dashboard.snapshot(store, policy.Policy((root,), maximum="workspace-write"))
        job = snap["jobs"][0]
        self.assertEqual(snap["health"]["p/m"]["status"], "healthy")
        self.assertIn("elapsed_sec", job)
        self.assertIn("silent_sec", job)
        self.assertIn("result_summary", job)
        self.assertEqual(job["result_summary"], "")


class ResultSummaryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.store = self.root / "store"
        self.cwd = str(self.root)
        self.policy = policy.Policy((self.root,), maximum="workspace-write")
        for key, value in {"_STORE": self.store, "DSH_HOME": self.home, "POLICY": self.policy,
                           "DESKTOP_PATCH": self.root / "fake.yml",
                           "FALLBACKS_FILE": self.root / "fake.json",
                           "DSH_CLI_JS": Path(__file__)}.items():
            self.enterContext(patch.object(b, key, value))
        self.enterContext(patch.object(b, "_preflight"))
        self.execute = self.enterContext(patch.object(b, "_execute_dsh"))
        self.execute.return_value = {"ok": True, "session_id": "first", "text": "done"}

    def run_task(self, **kwargs):
        return json.loads(b.dsh_run("mock", cwd=self.cwd, **kwargs))

    def job_row(self, jid):
        with scheduler.journal(self.store) as db:
            return scheduler._read(db, jid)

    def test_runtime_config_default_compat_and_validation(self):
        self.assertIn("save_result_summary", runtime_config.ALLOWED_KEYS)
        self.assertIs(runtime_config.defaults(self.policy)["save_result_summary"], True)
        legacy = {
            "permission_mode": "read-only", "superagent": False, "follow_host_cwd": False,
            "agent_preset": "", "session_mode": "compat", "context_compact_mode": "off",
            "queue": [],
        }
        (self.home / runtime_config.FILENAME).write_text(json.dumps(legacy), encoding="utf8")
        cfg, status = runtime_config.load(self.home, self.policy)
        self.assertEqual(status, "configured")
        self.assertIs(cfg["save_result_summary"], True)
        for bad in (1, 0, "true", None):
            with self.assertRaises(ValueError):
                runtime_config.validate({"save_result_summary": bad})
        saved = runtime_config.save(self.home, {"save_result_summary": False}, self.policy)
        self.assertIs(saved["save_result_summary"], False)

    def test_summary_persisted_scrubbed_truncated_and_in_snapshot(self):
        secret = "sk-" + "b" * 24
        text = "prefix " + secret + " tail " + "C" * 2500
        self.execute.return_value = {
            "ok": True, "session_id": "first", "text": text,
            "attempts": [{"provider": "p", "model": "m", "ok": True, "elapsed_sec": 2.0}],
        }
        result = self.run_task(task_id="example")
        self.assertTrue(result["ok"], result)
        row = self.job_row(result["job_id"])
        summary = row["result_summary"]
        self.assertLessEqual(len(summary), 2000)
        self.assertEqual(len(summary), 2000)
        self.assertNotIn(secret, summary)
        self.assertIn("[REDACTED]", summary)
        snap = dashboard.snapshot(self.store, self.policy)
        job = snap["jobs"][0]
        self.assertEqual(job["result_summary"], summary)
        self.assertEqual(snap["health"]["p/m"]["status"], "healthy")

    def test_temporary_and_strict_summaries_never_persist(self):
        for mode in ("compat", "strict"):
            for temporary in (True, False):
                for enabled in (True, False):
                    with self.subTest(mode=mode, temporary=temporary, enabled=enabled):
                        runtime_config.save(self.home, {"session_mode": mode,
                                            "save_result_summary": enabled}, self.policy)
                        args = {"temporary": True} if temporary else {"task_id": f"{mode}-{enabled}"}
                        result = self.run_task(**args)
                        self.assertTrue(result["ok"], result)
                        jid = result["job_id"]
                        allowed = enabled and mode == "compat"
                        row = self.job_row(jid)
                        if allowed and not temporary:
                            self.assertEqual(row["result_summary"], "done")
                        else:
                            self.assertNotIn("result_summary", row)
                        self.assertEqual(b._temporary_summary(jid),
                                         "done" if allowed and temporary else "")

    def test_summary_disabled_not_written(self):
        runtime_config.save(self.home, {"save_result_summary": False}, self.policy)
        self.execute.return_value = {"ok": True, "session_id": "", "text": "hidden summary"}
        result = self.run_task(temporary=True)
        self.assertTrue(result["ok"], result)
        row = self.job_row(result["job_id"])
        self.assertNotIn("result_summary", row)
        snap = dashboard.snapshot(self.store, self.policy)
        self.assertEqual(snap["jobs"][0]["result_summary"], "")

    def test_permanent_purge_removes_summary_with_job(self):
        self.execute.return_value = {"ok": True, "session_id": "first", "text": "purgeable-summary"}
        result = self.run_task(task_id="example")
        self.assertTrue(result["ok"], result)
        snap = dashboard.snapshot(self.store, self.policy)
        self.assertEqual(snap["jobs"][0]["result_summary"], "purgeable-summary")
        ref = snap["tasks"][0]["ref"]
        trashed = history.apply(self.store, self.policy,
                                dict(action="trash", confirmed=True, refs=[ref]))
        self.assertTrue(trashed["ok"], trashed)
        ref = dashboard.snapshot(self.store, self.policy)["tasks"][0]["ref"]
        purged = history.apply(self.store, self.policy,
                               dict(action="purge", confirmed=True, refs=[ref], phrase="永久删除"))
        self.assertTrue(purged["ok"], purged)
        self.assertIsNone(self.job_row(result["job_id"]))
        after = dashboard.snapshot(self.store, self.policy)
        self.assertEqual(after["jobs"], [])
        self.assertEqual(after["tasks"], [])


class UiAndReleaseTests(unittest.TestCase):
    def setUp(self):
        self.page = dashboard_ui.PAGE
        self.panel = panel_ui.render(False)
        self.card = panel_ui.render(True)
        self.panel_source = (ROOT / "dsh_mcp" / "panel_ui.py").read_text(encoding="utf8")

    def test_health_dots_elapsed_silent_and_summary_in_ui(self):
        for html in (self.page, self.panel, self.card):
            self.assertIn("healthDot", html)
            self.assertIn("providerHealthState", html)
            self.assertIn("health-healthy", html)
            self.assertIn("health-cooling", html)
            self.assertIn("health-failing", html)
            self.assertIn("health-unknown", html)
            self.assertIn("result_summary", html)
            self.assertIn("silent_sec", html)
            self.assertIn("健康", html)
        self.assertIn("健康", self.page)
        self.assertIn("结果摘要", self.page)
        self.assertIn("结果摘要", self.panel)
        self.assertIn("静默", self.panel)
        self.assertIn("healthDot(m.provider,m.model,cfgData)", self.panel_source)
        self.assertIn("result_summary", self.panel_source)

    def test_windows_workflow_marks_prerelease_tags(self):
        text = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf8")
        self.assertIn("softprops/action-gh-release", text)
        self.assertIn("prerelease:", text)
        line = next(line for line in text.splitlines() if "prerelease:" in line)
        for marker in ("rc", "alpha", "beta"):
            self.assertIn(marker, line)
        self.assertIn("github.ref_name", line)

    def test_release_whitelist_and_build_isolation(self):
        self.assertIn("tests/test_m21.py", release.FILES)
        self.assertIn("ops/release.py", release.FILES)
        for module in release.MODULES:
            self.assertIn("dsh_mcp/" + module + ".py", release.FILES)
        source = (ROOT / "ops" / "release.py").read_text(encoding="utf8")
        self.assertIn("except subprocess.CalledProcessError:", source)
        self.assertIn('base+["--no-cache-dir","-w",tmp,"."]', source)
        self.assertIn('"--no-build-isolation"', source)


if __name__ == "__main__":
    unittest.main()
