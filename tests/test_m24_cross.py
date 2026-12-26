"""M24 tests: one-step PowerShell distribution scripts and cross-assistant review shortcut."""
from pathlib import Path
import shutil
import subprocess
import unittest

from dsh_mcp import dashboard_ui, panel_ui, ui_shared
from ops import release

ROOT = Path(__file__).resolve().parents[1]


def read(relative):
    return (ROOT / relative).read_text(encoding="utf8")


def powershell():
    for name in ("powershell", "pwsh"):
        path = shutil.which(name)
        if path:
            return path
    return None


class DistributionScriptTests(unittest.TestCase):
    def test_scripts_exist_and_avoid_ps7_operators(self):
        for relative in ("ops/install.ps1", "ops/upgrade.ps1"):
            text = read(relative)
            self.assertTrue(text.strip(), relative)
            self.assertNotIn("&&", text)
            self.assertNotIn("||", text)

    def test_scripts_parse_with_zero_errors(self):
        shell = powershell()
        self.assertIsNotNone(shell, "PowerShell executable is required for syntax validation")
        for relative in ("ops/install.ps1", "ops/upgrade.ps1"):
            path = str((ROOT / relative).resolve()).replace("'", "''")
            script = (
                "$errors = $null; $tokens = $null; "
                "[void][System.Management.Automation.Language.Parser]::ParseFile('" + path +
                "', [ref]$tokens, [ref]$errors); "
                "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }; "
                "Write-Output 'OK'"
            )
            result = subprocess.run(
                [shell, "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, relative + ": " + result.stdout + result.stderr)
            self.assertIn("OK", result.stdout)

    def test_install_script_contract(self):
        text = read("ops/install.ps1")
        for token in ("$PluginDir", ".gemini\\config\\plugins\\dsh-delegate",
                      "$Wheel", "$NoPlugin", "$OpenDashboard", "pip install .",
                      "--no-deps", "--force-reinstall", "ops.m0_package",
                      "dashboard --open", "--version", "dsh-mcp",
                      "Get-Command python"):
            self.assertIn(token, text)
        for boundary in ("dsh_mcp_server.py", "mcp-bridge", "mcp_config.json",
                         ".local", "Assert-SafeTarget", "Write-Error", "exit 1"):
            self.assertIn(boundary, text)

    def test_upgrade_script_contract(self):
        text = read("ops/upgrade.ps1")
        for token in ("$PluginDir", "$Wheel", "$BackupDir", "$Force",
                      "tasks.sqlite", "jobs.sqlite", "mcp-bridge-policy.json",
                      "Test-Path", "Copy-Item", "pip install -U .",
                      "--no-deps", "--force-reinstall", "ops.m0_package",
                      "--upgrade", "--force", "bundle_version.json", "--version"):
            self.assertIn(token, text)
        for boundary in ("dsh_mcp_server.py", "mcp-bridge", "mcp_config.json",
                         "Assert-SafeTarget", "mcp-bridge-dev", "backups"):
            self.assertIn(boundary, text)


class CrossReviewUiTests(unittest.TestCase):
    def test_shared_helpers_switch_assistant_and_use_fresh_request(self):
        helpers = ui_shared.SHARED_JS_HELPERS
        self.assertIn("function crossReviewTarget(executor)", helpers)
        self.assertIn("function crossReviewPrompt(job)", helpers)
        self.assertIn("?'dsh':'codex'", helpers)
        self.assertIn("让 Codex 复审", helpers)
        self.assertIn("让 DSH 复审", helpers)
        start = helpers.index("function crossReviewPrompt(")
        end = helpers.index("function crossReviewFallback(")
        prompt = helpers[start:end]
        self.assertIn("request_id", prompt)
        self.assertIn("Date.now", prompt)
        self.assertIn("result_summary", prompt)
        self.assertIn("task", prompt)
        self.assertNotIn("session_id", prompt)
        self.assertNotIn("job_id", prompt)
        self.assertNotIn(".id", prompt)

    def test_manual_review_copy_uses_active_modal_and_selects_text(self):
        for html in (dashboard_ui.PAGE, panel_ui.render(False), panel_ui.render(True)):
            fallback = html.split("function crossReviewFallback(text){", 1)[1].split(
                "function crossReviewCopy(", 1)[0]
            self.assertIn("document.querySelector('dialog[open]')||document.body", fallback)
            self.assertIn("document.createElement('dialog')", fallback)
            self.assertLess(fallback.index("host.append(box)"), fallback.index("box.showModal()"))
            self.assertLess(fallback.index("box.showModal()"), fallback.index("area.focus()"))
            self.assertLess(fallback.index("area.focus()"), fallback.index("area.select()"))
            self.assertIn("box.onclose=()=>box.remove()", fallback)

    def test_dashboard_and_panel_render_review_shortcut(self):
        page = dashboard_ui.PAGE
        panel_source = read("dsh_mcp/panel_ui.py")
        for html in (page, panel_ui.render(False), panel_ui.render(True)):
            for token in ("crossReviewTarget", "crossReviewPrompt", "crossReviewLabel",
                          "crossReviewCopy", "让 Codex 复审", "让 DSH 复审"):
                self.assertIn(token, html)
        self.assertIn("r.status==='completed'&&r.result_summary", page)
        self.assertIn("crossReviewCopy(r,b)", page)
        self.assertIn("r.status==='completed'&&r.result_summary", panel_source)
        self.assertIn("crossReviewCopy(r,crossBtn)", panel_source)
        self.assertNotIn("fetch(", panel_source)
        for html in (panel_ui.render(False), panel_ui.render(True)):
            self.assertNotIn("fetch(", html)
        self.assertIn("clipboard", ui_shared.SHARED_JS_HELPERS)
        self.assertIn("crossReviewFallback", ui_shared.SHARED_JS_HELPERS)
        self.assertIn("textarea", ui_shared.SHARED_JS_HELPERS)


class ReleaseWhitelistM24Tests(unittest.TestCase):
    def test_release_whitelist_includes_m24_files_and_none_missing(self):
        for name in ("ops/install.ps1", "ops/upgrade.ps1", "tests/test_m24_cross.py",
                     "dsh_mcp/ui_shared.py", "dsh_mcp/dashboard_ui.py", "dsh_mcp/panel_ui.py"):
            self.assertIn(name, release.FILES)
        self.assertEqual(len(release.FILES), len(set(release.FILES)))
        missing = [name for name in release.FILES if not (release.ROOT / name).is_file()]
        self.assertEqual(missing, [])


class ReadmeM24Tests(unittest.TestCase):
    def test_readmes_document_scripts_and_review_shortcut(self):
        for relative, phrase in (("README.md", "让 Codex 复审"), ("README.en.md", "Review with Codex/DSH")):
            text = read(relative)
            self.assertIn("ops/install.ps1", text)
            self.assertIn("ops/upgrade.ps1", text)
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
