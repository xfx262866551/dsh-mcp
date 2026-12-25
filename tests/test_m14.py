import json
import re
import tempfile
import unittest
from pathlib import Path

import yaml

import dsh_mcp
from dsh_mcp import panel_ui
from ops import m0_package, release

ROOT = Path(__file__).resolve().parents[1]


class PackageMetadata(unittest.TestCase):
    def test_declared_dependencies(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        block = text.split("dependencies = [", 1)[1].split("]", 1)[0]
        for name in ("mcp", "mcp-types", "PyYAML", "psutil", "pywin32"):
            self.assertIn('"' + name, block)
        self.assertRegex(block, r"\"pywin32[^\"\n]*sys_platform == 'win32'")

    def test_single_version_source(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        version = re.search(r'(?m)^version = "([^"]+)"', text).group(1)
        self.assertEqual(dsh_mcp.__version__, version)
        plugin = json.loads((ROOT / "plugins/antigravity/plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(dsh_mcp.PLUGIN_VERSION, plugin["version"])
        self.assertIn(dsh_mcp.PLUGIN_VERSION, panel_ui.render(True))


class PluginBundle(unittest.TestCase):
    def test_bundle_version_and_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            missing = base / "missing-config.json"
            dest = base / "dsh-delegate"
            self.assertEqual(m0_package.build(dest, missing), "bundled")
            version = json.loads((dest / "bundle_version.json").read_text(encoding="utf-8"))
            self.assertEqual(version, {"dsh_mcp_version": dsh_mcp.__version__,
                                       "plugin_version": dsh_mcp.PLUGIN_VERSION})
            self.assertTrue((dest / "mcp.json").is_file())
            keep = dest / "my-notes.txt"
            keep.write_text("user file", encoding="utf-8")
            stale = dest / "dsh_mcp" / "stale.py"
            stale.write_text("old", encoding="utf-8")
            mcp_file = dest / "mcp.json"
            mcp_data = json.loads(mcp_file.read_text(encoding="utf-8"))
            mcp_data["mcpServers"]["dsh"]["command"] = "custom-python"
            mcp_data["mcpServers"]["dsh"]["env"] = {"DSH_MCP_POLICY": "X:\\policy.json", "DSH_MCP_DELEGATION": "1"}
            mcp_file.write_text(json.dumps(mcp_data, indent=2), encoding="utf-8")
            self.assertEqual(m0_package.build(dest, missing, upgrade=True), "bundled")
            self.assertEqual(keep.read_text(encoding="utf-8"), "user file")
            self.assertFalse(stale.exists())
            merged_entry = json.loads(mcp_file.read_text(encoding="utf-8"))["mcpServers"]["dsh"]
            self.assertEqual(merged_entry["command"], "custom-python")
            self.assertEqual(merged_entry["env"], {"DSH_MCP_POLICY": "X:\\policy.json", "DSH_MCP_DELEGATION": "1"})
            self.assertEqual(json.loads((dest / "bundle_version.json").read_text(encoding="utf-8")), version)
            with self.assertRaises(FileExistsError):
                m0_package.build(dest, missing)
            other = base / "other"
            other.mkdir()
            (other / "plugin.json").write_text('{"name": "unrelated"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                m0_package.build(other, missing, upgrade=True)
            empty = base / "empty"
            empty.mkdir()
            with self.assertRaises(ValueError):
                m0_package.build(empty, missing, upgrade=True)


class ReleaseWorkflow(unittest.TestCase):
    def test_workflow_parses_with_release_job(self):
        text = (ROOT / ".github/workflows/windows.yml").read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        trigger = data.get("on", data.get(True))
        self.assertIn("v*", trigger["push"]["tags"])
        jobs = data["jobs"]
        self.assertEqual(jobs["verify"]["runs-on"], "windows-latest")
        job = jobs["release"]
        self.assertEqual(job["needs"], "verify")
        self.assertEqual(job["runs-on"], "windows-latest")
        self.assertIn("refs/tags/v", job["if"])
        self.assertEqual(job["permissions"], {"contents": "write"})
        steps = job["steps"]
        self.assertIn("softprops/action-gh-release@v2", [step.get("uses") for step in steps])
        joined = json.dumps(steps)
        for needle in ("ops.release", "ops.m0_package", "dsh-mcp-antigravity-plugin.zip",
                       "SHA256SUMS.txt", "dsh-mcp-source.zip"):
            self.assertIn(needle, joined)


class ReleaseWhitelist(unittest.TestCase):
    def test_m14_listed_and_present(self):
        self.assertIn("tests/test_m14.py", release.FILES)
        missing = [name for name in release.FILES if not (release.ROOT / name).is_file()]
        self.assertEqual(missing, [])
