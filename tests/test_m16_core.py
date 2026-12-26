"""M16.1 core bug fixes, version single source and update parsing tests."""
import concurrent.futures
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib import error as urlerror

import dsh_mcp
from dsh_mcp import __main__ as entry, backends, events, runtime_config, sessions, updates, version_info
from dsh_mcp.policy import Policy
from ops import m0_package

ROOT = Path(__file__).resolve().parents[1]


class VersionSingleSourceTests(unittest.TestCase):
    def test_server_uses_package_version(self):
        source = (ROOT / "dsh_mcp" / "server.py").read_text(encoding="utf8")
        self.assertIn("version=__version__", source)
        self.assertNotIn('version="2.1.0rc9"', source)
        self.assertIn("from . import __version__", source)

    def test_cli_version_flag(self):
        proc = subprocess.run([sys.executable, "-m", "dsh_mcp", "--version"],
                              capture_output=True, text=True, cwd=ROOT, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(),
                         f"dsh-mcp {dsh_mcp.__version__} (plugin {dsh_mcp.PLUGIN_VERSION})")

    def test_non_windows_message_has_no_development_wording(self):
        source = (ROOT / "dsh_mcp" / "__main__.py").read_text(encoding="utf8")
        self.assertNotIn("development version", source)
        self.assertIn("This build requires Windows.", source)
        stderr = io.StringIO()
        with patch.object(sys, "platform", "linux"), \
             patch.object(sys, "argv", ["dsh-mcp", "serve"]), \
             contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                entry.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("This build requires Windows.", stderr.getvalue())
        self.assertNotIn("development version", stderr.getvalue())

    def test_doctor_json_reports_bridge_and_plugin_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / "home"
            (home / "profiles" / "desktop").mkdir(parents=True)
            (home / "profiles" / "desktop" / "cordis.patch.yml").write_text("[]", encoding="utf8")
            env = dict(os.environ, USERPROFILE=str(base), DSH_HOME=str(home))
            env.pop("DSH_MCP_POLICY", None)
            proc = subprocess.run([sys.executable, "-m", "dsh_mcp", "doctor", "--json"],
                                  capture_output=True, text=True, env=env, cwd=ROOT, timeout=60)
            report = json.loads(proc.stdout)
            self.assertEqual(report["bridge_version"], dsh_mcp.__version__)
            self.assertEqual(report["plugin_version"], dsh_mcp.PLUGIN_VERSION)


class EventsHardeningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"

    def test_concurrent_append_path_is_serialized(self):
        def add(i):
            return events.append_event(self.store, event_id=f"e-{i}", kind="progress",
                                       scope_id="scope", run_id="run", job_id=f"job-{i}",
                                       payload={"i": i})
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(add, range(40)))
        self.assertTrue(all(r["ok"] and not r["duplicate"] for r in results), results)
        with sessions.index(self.store) as db:
            count = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        self.assertEqual(count, 40)
        self.assertIn("BEGIN IMMEDIATE", (ROOT / "dsh_mcp" / "events.py").read_text(encoding="utf8"))

    def test_truncation_strict_limit_with_extreme_escaping(self):
        nasty = "".join(chr(i % 32) + "\\\"" for i in range(3000))
        for payload in ({"text": nasty}, {"text": "\x01" * 12000}, {"text": "x" * 12000}):
            cleaned = events._clean_payload(payload)
            self.assertLessEqual(len(cleaned), events.MAX_PAYLOAD)
            parsed = json.loads(cleaned)
            self.assertTrue(parsed.get("truncated"))
        result = events.append_event(self.store, event_id="trunc", kind="progress",
                                     scope_id="s", run_id="r", job_id="j", payload={"text": nasty})
        self.assertTrue(result["ok"], result)
        with sessions.index(self.store) as db:
            raw = db.execute("SELECT payload FROM events WHERE event_id='trunc'").fetchone()[0]
        self.assertLessEqual(len(raw), events.MAX_PAYLOAD)
        self.assertTrue(json.loads(raw).get("truncated"))

    def test_last_error_is_thread_local(self):
        events.clear_error()
        seen = {}
        def worker(name):
            events.clear_error()
            events._note(name)
            time.sleep(0.05)
            seen[name] = events.last_error()
        t1 = threading.Thread(target=worker, args=("thread-a",))
        t2 = threading.Thread(target=worker, args=("thread-b",))
        t1.start(); t2.start(); t1.join(); t2.join()
        self.assertEqual(seen, {"thread-a": "thread-a", "thread-b": "thread-b"})
        self.assertEqual(events.last_error(), "")
        self.assertIn("v3 events schema", (ROOT / "dsh_mcp" / "events.py").read_text(encoding="utf8"))


class BackendUnhashableTests(unittest.TestCase):
    def test_unhashable_error_codes_never_raise(self):
        for code in ({"code": "ECONNREFUSED"}, ["ECONNREFUSED"], {"a": 1}, ["-32002"]):
            self.assertFalse(backends.is_not_delivered(code))
        self.assertTrue(backends.is_not_delivered("ECONNREFUSED"))
        self.assertFalse(backends.is_not_delivered(-32002))
        self.assertFalse(backends.is_not_delivered("-32002"))
        self.assertEqual(backends.classify_replay("send_message", delivered=False,
                                                  error_code={"code": "ECONNREFUSED"}),
                         "pending_reconcile")


class PackageUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.missing = self.root / "missing-config.json"
        self.dest = self.root / "dsh-delegate"

    def test_merge_preserves_all_custom_fields(self):
        m0_package.build(self.dest, self.missing)
        mcp = self.dest / "mcp.json"
        data = json.loads(mcp.read_text(encoding="utf8"))
        entry = data["mcpServers"]["dsh"]
        entry.update(command="custom-python", args=["-u", "C:/custom/serve.py"],
                     env={"DSH_MCP_POLICY": "X:\\policy.json"}, timeout=42,
                     customField={"keep": True})
        mcp.write_text(json.dumps(data, indent=2), encoding="utf8")
        with self.assertWarns(RuntimeWarning):
            mode = m0_package.build(self.dest, self.missing, upgrade=True)
        self.assertEqual(mode, "bundled")
        merged = json.loads(mcp.read_text(encoding="utf8"))["mcpServers"]["dsh"]
        self.assertEqual(merged["command"], "custom-python")
        self.assertEqual(merged["args"], ["-u", "C:/custom/serve.py"])
        self.assertEqual(merged["env"], {"DSH_MCP_POLICY": "X:\\policy.json"})
        self.assertEqual(merged["timeout"], 42)
        self.assertEqual(merged["customField"], {"keep": True})

    def test_corrupted_existing_mcp_json_refuses_silent_overwrite(self):
        m0_package.build(self.dest, self.missing)
        mcp = self.dest / "mcp.json"
        mcp.write_text("{broken json", encoding="utf8")
        marker = self.dest / "user-note.txt"
        marker.write_text("keep", encoding="utf8")
        with self.assertRaises(ValueError) as caught:
            m0_package.build(self.dest, self.missing, upgrade=True, force=True)
        self.assertIn("mcp.json", str(caught.exception))
        self.assertEqual(mcp.read_text(encoding="utf8"), "{broken json")
        self.assertEqual(marker.read_text(encoding="utf8"), "keep")

    def test_failed_replace_rolls_back_and_keeps_backup_path(self):
        m0_package.build(self.dest, self.missing)
        marker = self.dest / "user-note.txt"
        marker.write_text("keep", encoding="utf8")
        original_plugin = (self.dest / "plugin.json").read_text(encoding="utf8")
        def broken_replace(staged, dest):
            (dest / "plugin.json").write_text("partial", encoding="utf8")
            raise OSError("simulated file lock")
        with patch.object(m0_package, "_replace_tree", side_effect=broken_replace):
            with self.assertRaises(RuntimeError) as caught:
                m0_package.build(self.dest, self.missing, upgrade=True, force=True)
        message = str(caught.exception)
        self.assertIn("backup", message.lower())
        self.assertEqual((self.dest / "plugin.json").read_text(encoding="utf8"), original_plugin)
        self.assertEqual(marker.read_text(encoding="utf8"), "keep")
        backups = [p for p in self.root.iterdir() if p.name.startswith(".dsh-delegate.backup-")]
        self.assertTrue(backups)
        self.assertTrue(any(str(p) in message for p in backups))

    def test_downgrade_warns_and_force_suppresses(self):
        m0_package.build(self.dest, self.missing)
        bundle = self.dest / "bundle_version.json"
        data = json.loads(bundle.read_text(encoding="utf8"))
        data["dsh_mcp_version"] = "9.9.9"
        bundle.write_text(json.dumps(data), encoding="utf8")
        with self.assertWarns(RuntimeWarning) as caught:
            m0_package.build(self.dest, self.missing, upgrade=True)
        self.assertIn("Downgrade", str(caught.warning))
        bundle.write_text(json.dumps(data), encoding="utf8")
        with patch("warnings.warn") as warn:
            m0_package.build(self.dest, self.missing, upgrade=True, force=True)
        warn.assert_not_called()


class ParseVersionTests(unittest.TestCase):
    def test_prerelease_semver_ordering(self):
        self.assertLess(updates.parse_version("2.0.9"), updates.parse_version("2.1.0rc9"))
        self.assertLess(updates.parse_version("2.1.0rc9"), updates.parse_version("v2.1.0rc10"))
        self.assertLess(updates.parse_version("2.1.0rc10"), updates.parse_version("2.1.0"))
        self.assertEqual(updates.parse_version("v2.1.0"), updates.parse_version("2.1.0"))
        self.assertLess(updates.parse_version("2.1.0"), updates.parse_version("2.1.0.post1"))
        self.assertLess(updates.parse_version("2.1.0.dev0"), updates.parse_version("2.1.0a1"))
        for bad in ("", "not-a-version", "2.1", None):
            with self.assertRaises(ValueError):
                updates.parse_version(bad)
        source = (ROOT / "dsh_mcp" / "updates.py").read_text(encoding="utf8")
        self.assertNotIn("import packaging", source)
        self.assertNotIn("from packaging", source)


class UpdateCheckTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cache = self.root / "state" / updates.CACHE_FILENAME
        self.releases = [
            {"tag_name": "v2.1.0rc10", "prerelease": True, "draft": False,
             "published_at": "2026-01-01T00:00:00Z", "html_url": "https://github.com/xfx262866551/dsh-mcp/releases/tag/v2.1.0rc10",
             "body": "A" * 2000},
            {"tag_name": "v2.1.0rc9", "prerelease": True, "draft": False, "body": "old"},
            {"tag_name": "v2.0.0", "prerelease": False, "draft": False, "body": "stable"},
        ]

    def test_update_available_and_cache_isolation(self):
        calls = []
        def fetcher(url, timeout=5):
            calls.append((url, timeout))
            return self.releases
        result = updates.check_for_updates("2.1.0rc9", self.cache, fetcher=fetcher)
        self.assertEqual(result["status"], "update_available")
        self.assertEqual(result["latest_version"], "2.1.0rc10")
        self.assertTrue(result["is_prerelease"])
        self.assertEqual(result["checked_at"] > 0, True)
        self.assertFalse(result["cached"])
        self.assertLessEqual(len(result["changelog_summary"]), 600)
        self.assertTrue(result["upgrade_command"])
        self.assertIn("在途任务", result["warning"])
        self.assertIn("Windows", result["warning"])
        self.assertIn("重启", result["warning"])
        self.assertTrue(self.cache.is_file())
        self.assertFalse((self.cache.parent / runtime_config.FILENAME).exists())
        self.assertEqual(calls[0][0], "https://api.github.com/repos/xfx262866551/dsh-mcp/releases?per_page=10")
        self.assertEqual(calls[0][1], updates.TIMEOUT)
        cached = updates.check_for_updates("2.1.0rc9", self.cache,
                                           fetcher=lambda url: (_ for _ in ()).throw(AssertionError("network used")))
        self.assertTrue(cached["cached"])
        self.assertEqual(cached["status"], "update_available")
        self.assertEqual(cached["latest_version"], "2.1.0rc10")

    def test_cache_ttl_expiry_and_channel(self):
        updates.check_for_updates("2.1.0rc9", self.cache, fetcher=lambda url: self.releases)
        data = json.loads(self.cache.read_text(encoding="utf8"))
        data["checked_at"] = time.time() - updates.DEFAULT_TTL - 10
        self.cache.write_text(json.dumps(data), encoding="utf8")
        result = updates.check_for_updates("2.1.0", self.cache, fetcher=lambda url: self.releases,
                                           include_prerelease=False)
        self.assertEqual(result["latest_version"], "2.0.0")
        self.assertEqual(result["status"], "up_to_date")
        self.assertFalse(result["cached"])

    def test_up_to_date_and_prerelease_filtering(self):
        result = updates.check_for_updates("2.1.0", self.cache,
                                           fetcher=lambda url: [{"tag_name": "v2.1.0", "body": "notes"}],
                                           force=True)
        self.assertEqual(result["status"], "up_to_date")
        filtered = updates.check_for_updates("2.1.0", self.root / "other.json",
                                             fetcher=lambda url: self.releases,
                                             include_prerelease=False, force=True)
        self.assertEqual(filtered["latest_version"], "2.0.0")
        self.assertEqual(filtered["status"], "up_to_date")

    def test_offline_rate_limited_and_error_degrade_with_stale_cache(self):
        updates.check_for_updates("2.1.0rc9", self.cache, fetcher=lambda url: self.releases)
        data = json.loads(self.cache.read_text(encoding="utf8"))
        data["checked_at"] = time.time() - updates.DEFAULT_TTL - 10
        self.cache.write_text(json.dumps(data), encoding="utf8")
        offline = updates.check_for_updates("2.1.0rc9", self.cache,
                                            fetcher=lambda url: (_ for _ in ()).throw(urlerror.URLError("offline")),
                                            force=True)
        self.assertEqual(offline["status"], "offline")
        self.assertTrue(offline["cached"])
        self.assertEqual(offline["latest_version"], "2.1.0rc10")
        limited = updates.check_for_updates("2.1.0rc9", self.root / "fresh.json",
                                            fetcher=lambda url: (_ for _ in ()).throw(urlerror.HTTPError(url, 403, "rate", {}, None)),
                                            force=True)
        self.assertEqual(limited["status"], "rate_limited")
        self.assertIn("限流", limited["message"])
        rate_dict = updates.check_for_updates("2.1.0rc9", self.root / "fresh2.json",
                                              fetcher=lambda url: {"message": "API rate limit exceeded"}, force=True)
        self.assertEqual(rate_dict["status"], "rate_limited")
        errored = updates.check_for_updates("2.1.0rc9", self.root / "fresh3.json",
                                            fetcher=lambda url: object(), force=True)
        self.assertEqual(errored["status"], "error")
        self.assertIn("error", errored["message"].lower())

    def test_fetcher_signatures_and_cache_only_read(self):
        one_arg = updates.check_for_updates("2.1.0rc9", self.root / "one.json",
                                            fetcher=lambda url: [{"tag_name": "v2.1.0", "body": ""}],
                                            force=True)
        self.assertEqual(one_arg["status"], "update_available")
        empty = updates.read_update_cache("2.1.0rc9", self.root / "missing.json")
        self.assertEqual(empty["status"], "offline")
        self.assertFalse(empty["cached"])
        cached = updates.read_update_cache("2.1.0rc9", self.root / "one.json")
        self.assertTrue(cached["cached"])
        self.assertEqual(cached["latest_version"], "2.1.0")


class VersionInfoTests(unittest.TestCase):
    def test_collect_version_info_defaults(self):
        info = version_info.collect_version_info()
        self.assertEqual(info["bridge_version"], dsh_mcp.__version__)
        self.assertEqual(info["plugin_version"], dsh_mcp.PLUGIN_VERSION)
        self.assertEqual(info["protocol_version"], "2026-01-26")
        self.assertEqual(info["db_schema_version"], sessions.SCHEMA_VERSION)
        self.assertIn(info["install_mode"], ("editable", "source", "wheel", "plugin_bundle"))
        self.assertEqual(info["release_url"], "https://github.com/xfx262866551/dsh-mcp/releases")
        self.assertTrue(info["upgrade_command"])
        self.assertIsInstance(info["plugin_version_mismatch"], bool)

    def test_plugin_bundle_without_dist_info_and_mismatch(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        module_dir = root / "plugin" / "dsh_mcp"
        module_dir.mkdir(parents=True)
        bundle = root / "plugin" / "bundle_version.json"
        bundle.write_text(json.dumps({"dsh_mcp_version": dsh_mcp.__version__,
                                      "plugin_version": dsh_mcp.PLUGIN_VERSION}), encoding="utf8")
        info = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertEqual(info["install_mode"], "plugin_bundle")
        self.assertEqual(info["bundle_version"], dsh_mcp.__version__)
        self.assertIsNone(info["package_version"])
        self.assertFalse(info["plugin_version_mismatch"])
        self.assertIn("m0_package", info["upgrade_command"])
        bundle.write_text(json.dumps({"dsh_mcp_version": "0.0.1", "plugin_version": "0.0.2"}), encoding="utf8")
        mismatch = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertTrue(mismatch["plugin_version_mismatch"])
        self.assertIn("0.0.1", mismatch["plugin_version_mismatch_reason"])

    def test_wheel_editable_and_cli_version(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        site = root / "site-packages"
        module_dir = site / "dsh_mcp"
        module_dir.mkdir(parents=True)
        dist = site / "dsh_mcp-2.1.0.dist-info"
        dist.mkdir()
        (dist / "METADATA").write_text("Name: dsh-mcp\nVersion: 2.1.0\n", encoding="utf8")
        wheel = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertEqual(wheel["install_mode"], "wheel")
        self.assertEqual(wheel["package_version"], "2.1.0")
        editable_root = root / "checkout"
        editable_module = editable_root / "dsh_mcp"
        editable_module.mkdir(parents=True)
        (editable_root / "pyproject.toml").write_text("[project]\nname=\"dsh-mcp\"\n", encoding="utf8")
        (editable_root / "dsh_mcp.egg-info").mkdir()
        editable = version_info.collect_version_info(module_dir=editable_module, environ={})
        self.assertEqual(editable["install_mode"], "editable")
        pkg = root / "resources" / "app" / "dsh" / "node_modules" / "@deepseek-ai" / "dsh"
        (pkg / "lib").mkdir(parents=True)
        cli = pkg / "lib" / "bin.js"
        cli.write_text("", encoding="utf8")
        (pkg / "package.json").write_text(json.dumps({"name": "@deepseek-ai/dsh", "version": "1.2.3"}), encoding="utf8")
        with_cli = version_info.collect_version_info(module_dir=module_dir, cli=cli, environ={})
        self.assertEqual(with_cli["cli_version"], "1.2.3")


class RuntimeConfigM16Tests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.rules = Policy((self.root,), maximum="workspace-write", providers=("my",))

    def test_validate_rules_and_backward_compatible_signature(self):
        clean = runtime_config.validate({"read_token_budget": 0})
        self.assertEqual(clean["read_token_budget"], 0)
        with self.assertRaises(ValueError) as caught:
            runtime_config.validate({"queue": [{"provider": "other", "model": "m1",
                                                "weight": 10, "enabled": True}]}, self.rules)
        self.assertIn("disabled by policy", str(caught.exception))
        allowed_disabled = runtime_config.validate({"queue": [{"provider": "other", "model": "m1",
                                                            "weight": 10, "enabled": False}]}, self.rules)
        self.assertFalse(allowed_disabled["queue"][0]["enabled"])
        self.assertNotIn("budget_mode", runtime_config.ALLOWED_KEYS)
        self.assertNotIn("version", runtime_config.ALLOWED_KEYS)

    def test_snapshot_exposes_budget_mode_and_version_summary(self):
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["budget_mode"], "autonomous")
        self.assertEqual(snap["version"]["bridge_version"], dsh_mcp.__version__)
        self.assertEqual(snap["version"]["plugin_version"], dsh_mcp.PLUGIN_VERSION)
        runtime_config.save(self.home, {"read_token_budget": 5000, "write_token_budget": 6000}, self.rules)
        limited = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(limited["budget_mode"], "limited")


if __name__ == "__main__":
    unittest.main()
