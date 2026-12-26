"""M23 refactor tests: shared UI fragments and job_helpers extraction."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dsh_mcp import dashboard_ui, job_helpers, panel_ui, server, ui_shared
from ops import release

ROOT = Path(__file__).resolve().parents[1]
SERVER_LINES_BEFORE = 2112
SERVER_LINES_AFTER_TARGET = SERVER_LINES_BEFORE - 250


def line_count(relative):
    return len((ROOT / relative).read_text(encoding="utf8").splitlines())


class SharedUiModuleTests(unittest.TestCase):
    def test_dashboard_and_panel_import_and_reuse_ui_shared(self):
        dashboard_source = (ROOT / "dsh_mcp" / "dashboard_ui.py").read_text(encoding="utf8")
        panel_source = (ROOT / "dsh_mcp" / "panel_ui.py").read_text(encoding="utf8")
        shared_source = (ROOT / "dsh_mcp" / "ui_shared.py").read_text(encoding="utf8")
        self.assertIn("from .ui_shared import", dashboard_source)
        self.assertIn("from .ui_shared import", panel_source)
        self.assertIn("ROOT_VARS_CSS", dashboard_source)
        self.assertIn("SHARED_JS_HELPERS", dashboard_source)
        self.assertIn("PANEL_LAYOUT_CSS", panel_source)
        self.assertIn(ui_shared.ROOT_VARS_CSS, dashboard_ui.PAGE)
        self.assertIn(ui_shared.CODEX_CSS, dashboard_ui.PAGE)
        self.assertIn(ui_shared.HEALTH_CSS, dashboard_ui.PAGE)
        self.assertIn(ui_shared.PROBE_CSS, dashboard_ui.PAGE)
        self.assertIn(ui_shared.SHARED_JS_HELPERS, dashboard_ui.PAGE)
        self.assertIn(ui_shared.PANEL_LAYOUT_CSS, panel_ui.STYLE)
        self.assertNotIn("__ROOT_VARS_CSS__", dashboard_ui.PAGE)
        self.assertNotIn("__SHARED_JS_HELPERS__", dashboard_ui.PAGE)
        self.assertNotIn("__PANEL_LAYOUT_CSS__", panel_ui.STYLE)
        self.assertIn("healthDot", shared_source)

    def test_shared_js_helpers_are_present_and_rendered(self):
        helpers = ui_shared.SHARED_JS_HELPERS
        for token in ("function healthDotHtml(", "function healthSummaryText(",
                      "function codexReasoningOptions(", "function codexModelValue(){",
                      "function probeBadgeHtml(", "function formatElapsed(",
                      "const budgetValue=", "const STATE_LABELS=",
                      "function collectQueue(){"):
            self.assertIn(token, helpers)
        page = dashboard_ui.PAGE
        panel = panel_ui.render(False)
        card = panel_ui.render(True)
        for html in (page, panel, card):
            for token in ("healthDotHtml", "healthSummaryText", "codexReasoningOptions",
                          "probeBadgeHtml", "formatElapsed", "codexModelValue", "budgetValue",
                          "collectQueue"):
                self.assertIn(token, html)
            self.assertNotIn("__SHARED_JS_HELPERS__", html)
        for html in (panel, card):
            self.assertNotIn("fetch(", html)
        self.assertNotIn("fetch(", (ROOT / "dsh_mcp" / "panel_ui.py").read_text(encoding="utf8"))

    def test_shared_helpers_produce_non_empty_values(self):
        self.assertIn("healthDot health-", ui_shared.SHARED_JS_HELPERS)
        self.assertIn("7 天通道汇总：成功率", ui_shared.SHARED_JS_HELPERS)
        self.assertIn("probeBadge probe-", ui_shared.SHARED_JS_HELPERS)
        self.assertIn("默认（跟随 Codex CLI）", ui_shared.SHARED_JS_HELPERS)
        self.assertIn("function codexModelValue(){", dashboard_ui.PAGE)
        self.assertIn("v==='__custom__'?'':v", dashboard_ui.PAGE)


class JobHelpersExtractionTests(unittest.TestCase):
    def test_server_imports_helpers_and_shrank(self):
        source = (ROOT / "dsh_mcp" / "server.py").read_text(encoding="utf8")
        self.assertIn("from .job_helpers import (", source)
        self.assertIn("_compact_result_summary", source)
        self.assertIn("_attempt_record", source)
        before = SERVER_LINES_BEFORE
        after = line_count("dsh_mcp/server.py")
        self.assertLessEqual(after, SERVER_LINES_AFTER_TARGET,
                             f"server.py {before} -> {after} lines")
        self.assertLessEqual(line_count("dsh_mcp/dashboard_ui.py"), 586)
        self.assertLessEqual(line_count("dsh_mcp/panel_ui.py"), 301)

    def test_server_preserves_original_exports(self):
        names = ("_error", "_fix_yaml11_bool_keys", "_index_available_models",
                 "_pick_supported_effort", "_context_over", "_seed_live_context",
                 "_current_context", "_plain_task_id", "_completed_final_text",
                 "_elapsed_seconds", "_normalise_progress", "_compact_result_summary",
                 "_compact_attempts", "_compact_checks", "_load_desktop_model_entries",
                 "_load_fallback_prefs", "_fallback_state", "_valid_task_root",
                 "_JsExpr", "_DshLoader", "_DshDumper", "YAML_BOOL_LIKE", "EFFORT_RANK")
        for name in names:
            self.assertTrue(hasattr(server, name), name)
        self.assertIs(server._error, job_helpers._error)
        self.assertIs(server._pick_supported_effort, job_helpers._pick_supported_effort)
        self.assertIs(server._compact_attempts, job_helpers._compact_attempts)
        self.assertIs(server._completed_final_text, job_helpers._completed_final_text)

    def test_pure_helper_behaviour_matches_server_contract(self):
        self.assertEqual(server._error("x", "y"), {"ok": False, "reason": "x", "error": "y"})
        self.assertEqual(server._pick_supported_effort("budget", ["low", "high"]), "high")
        self.assertEqual(server._pick_supported_effort("low", ["low", "high"]), "low")
        self.assertEqual(server._pick_supported_effort("max", []), "")
        fixed = server._fix_yaml11_bool_keys({False: {"x": True}, "k": [False]})
        self.assertEqual(fixed, {"off": {"x": True}, "k": [False]})
        self.assertEqual(server._fix_yaml11_bool_keys([{True: 1}]), [{"on": 1}])
        entries = [{"id": "llm-pi-ai", "config": {"providers": {"p": {"models": [
            {"id": "m", "reasoningEfforts": {"low": "low", "high": "high"}}]}}}}]
        self.assertEqual(server._index_available_models(entries), {("p", "m"): ["low", "high"]})
        self.assertEqual(server._compact_result_summary(""), None)
        self.assertEqual(server._compact_result_summary(None), None)
        self.assertEqual(server._compact_result_summary("abc"), "abc")
        self.assertEqual(len(server._compact_result_summary("x" * 3000)), 2000)
        attempts = [
            {"provider": "p", "model": "m", "ok": False, "error": "Authorization: Bearer " + "s" * 24},
            {"provider": "", "model": "m"},
            "bad",
        ]
        compacted = server._compact_attempts(attempts)
        self.assertEqual(len(compacted), 1)
        self.assertNotIn("s" * 24, compacted[0]["error"])
        self.assertEqual(server._compact_attempts([]), None)
        checks = server._compact_checks([
            {"check": "a", "ok": True, "exit_code": 0, "error": "", "extra": 1},
            {"check": "b", "ok": False, "detail": "x"},
        ])
        self.assertEqual(checks, [{"check": "a", "ok": True, "exit_code": 0, "error": ""},
                                  {"check": "b", "ok": False}])
        self.assertEqual(server._elapsed_seconds({"started_at": 10, "finished_at": 12.5}), 2.5)
        self.assertTrue(server._completed_final_text(
            '{"type":"final","reason":{"kind":"completed"},"text":"done"}'))
        self.assertFalse(server._completed_final_text("not json"))
        summary = server._summary_call({"cwd": "C:/tmp", "timeout_sec": 1}, "sid")
        self.assertEqual(summary["timeout_sec"], 15)
        self.assertEqual(summary["permission_mode"], "read-only")
        self.assertEqual(server._summary_call({"cwd": "C:/tmp", "timeout_sec": 999}, "sid")["timeout_sec"], 60)

    def test_server_wrappers_keep_patch_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            patch_file = Path(tmp) / "desk.yml"
            patch_file.write_text("- id: agent-default-model\n  config:\n    provider: p\n    model: m\n",
                                  encoding="utf8")
            with patch.object(server, "DESKTOP_PATCH", patch_file):
                entries, default = server._load_desktop_model_entries()
            self.assertEqual(default["provider"], "p")
            self.assertEqual(entries[0]["id"], "agent-default-model")
        self.assertEqual(server._valid_task_root("relative"), False)
        with patch.object(server, "FALLBACKS_FILE", Path("missing.json")):
            self.assertEqual(server._fallback_state(), ([], "invalid"))


class ReleaseWhitelistM23Tests(unittest.TestCase):
    def test_release_whitelist_includes_m23(self):
        self.assertIn("ui_shared", release.MODULES)
        self.assertIn("job_helpers", release.MODULES)
        self.assertIn("tests/test_m23_refactor.py", release.FILES)
        self.assertIn("dsh_mcp/ui_shared.py", release.FILES)
        self.assertIn("dsh_mcp/job_helpers.py", release.FILES)


if __name__ == "__main__":
    unittest.main()
