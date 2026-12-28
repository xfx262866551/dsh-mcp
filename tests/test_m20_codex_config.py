"""M20 Codex live configuration, worker command safety and UI contracts."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from dsh_mcp import codex_worker, dashboard_ui, panel_ui, policy, runtime_config
from ops import release
from tests import test_m18

ROOT = Path(__file__).resolve().parents[1]


def segment(text, start, end):
    return text[text.index(start):text.index(end)]


class RuntimeConfigCodexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.rules = policy.Policy((self.root,), maximum="workspace-write")

    def test_legacy_config_without_codex_keys_stays_valid_with_defaults(self):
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
        self.assertIs(cfg["codex_enabled"], True)
        self.assertEqual(cfg["codex_model"], "")
        self.assertEqual(cfg["codex_reasoning_effort"], "")
        self.assertEqual(cfg["codex_timeout_sec"], 0)
        self.assertEqual(cfg["codex_exe"], "")
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["status"], "configured")
        codex = snap["codex_status"]
        self.assertTrue(codex["enabled"])
        self.assertEqual(codex["mode"], "read-only-ephemeral")
        self.assertIn(codex["source"], ("env", "config", "path", "localappdata", "missing"))
        for key in ("available", "model", "reasoning_effort", "timeout_sec"):
            self.assertIn(key, codex)

    def test_defaults_and_allowed_keys_include_codex_settings(self):
        defaults = runtime_config.defaults(self.rules)
        self.assertIs(defaults["codex_enabled"], True)
        self.assertEqual(defaults["codex_model"], "")
        self.assertEqual(defaults["codex_reasoning_effort"], "")
        self.assertEqual(defaults["codex_timeout_sec"], 0)
        self.assertEqual(defaults["codex_exe"], "")
        for key in ("codex_enabled", "codex_model", "codex_reasoning_effort",
                    "codex_timeout_sec", "codex_exe"):
            self.assertIn(key, runtime_config.ALLOWED_KEYS)

    def test_rejects_invalid_codex_values(self):
        for bad in ("-c", "-bad", "bad model", "bad;cmd", "a" * 129, "bad\tname", 12, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                runtime_config.validate({"codex_model": bad})
        for bad in ("turbo", "HIGH", "maximal", 1, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                runtime_config.validate({"codex_reasoning_effort": bad})
        for bad in (1, 9, 1801, -1, "60", True, 60.0, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                runtime_config.validate({"codex_timeout_sec": bad})
        for bad in ("yes", 1, 0, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                runtime_config.validate({"codex_enabled": bad})
        good_exe = self.root / "codex.exe"
        good_exe.write_bytes(b"stub")
        wrong = self.root / "other.exe"
        wrong.write_bytes(b"stub")
        for bad in ("codex.exe", str(wrong), str(self.root / "missing" / "codex.exe"),
                    str(good_exe) + "\n", " " + str(good_exe), str(self.root), 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                runtime_config.validate({"codex_exe": bad})

    def test_accepts_valid_codex_values_and_round_trips(self):
        for model in ("", "gpt-5.1-codex", "openai/gpt-5:mini_1.2"):
            self.assertEqual(runtime_config.validate({"codex_model": model})["codex_model"], model)
        for effort in ("", "low", "medium", "high", "xhigh", "max"):
            self.assertEqual(
                runtime_config.validate({"codex_reasoning_effort": effort})["codex_reasoning_effort"],
                effort)
        for timeout in (0, 10, 600, 1800):
            self.assertEqual(
                runtime_config.validate({"codex_timeout_sec": timeout})["codex_timeout_sec"], timeout)
        good_exe = self.root / "codex.exe"
        good_exe.write_bytes(b"stub")
        cleaned = runtime_config.save(self.home, {
            "codex_enabled": False,
            "codex_model": "gpt-5.1-codex",
            "codex_reasoning_effort": "high",
            "codex_timeout_sec": 120,
            "codex_exe": str(good_exe),
        }, self.rules)
        self.assertFalse(cleaned["codex_enabled"])
        self.assertEqual(cleaned["codex_exe"], str(good_exe))
        loaded, status = runtime_config.load(self.home, self.rules)
        self.assertEqual(status, "configured")
        self.assertEqual(loaded["codex_model"], "gpt-5.1-codex")
        self.assertEqual(loaded["codex_reasoning_effort"], "high")
        self.assertEqual(loaded["codex_timeout_sec"], 120)
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["codex_status"]["model"], "gpt-5.1-codex")
        self.assertEqual(snap["codex_status"]["reasoning_effort"], "high")
        self.assertEqual(snap["codex_status"]["timeout_sec"], 120)
        self.assertFalse(snap["codex_status"]["enabled"])
        self.assertFalse(snap["codex_status"]["available"])
        self.assertIn("warning", snap["codex_status"])

    def test_snapshot_reports_configured_executable_source(self):
        good_exe = self.root / "codex.exe"
        good_exe.write_bytes(b"stub")
        runtime_config.save(self.home, {"codex_exe": str(good_exe)}, self.rules)
        snap = runtime_config.snapshot(self.home, self.rules, [], {})
        codex = snap["codex_status"]
        self.assertTrue(codex["enabled"])
        self.assertTrue(codex["available"])
        self.assertEqual(codex["source"], "config")
        self.assertEqual(codex["path"], str(good_exe.resolve()))
        self.assertEqual(codex["mode"], "read-only-ephemeral")

    def test_snapshot_exposes_codex_models_and_caps_100(self):
        codex_home = self.root / "codex-home"
        codex_home.mkdir()
        models = [{
            "slug": "model-%03d" % i,
            "display_name": "Model %d" % i,
            "supported_reasoning_levels": [{"effort": "high"}],
        } for i in range(120)]
        (codex_home / "models_cache.json").write_text(
            json.dumps({"models": models}), encoding="utf8")
        with patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}):
            snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(len(snap["codex_models"]), 100)
        self.assertEqual(snap["codex_models"][0]["slug"], "model-000")
        self.assertEqual(snap["codex_models"][0]["reasoning_levels"], ["high"])
        self.assertNotIn("codex_models", snap["codex_status"])
        self.assertNotIn("codex_models", snap["config"])

    def test_snapshot_codex_models_fallback_on_error(self):
        with patch.object(codex_worker, "list_models", side_effect=RuntimeError("boom")):
            snap = runtime_config.snapshot(self.home, self.rules, [], {})
        self.assertEqual(snap["codex_models"], [])


class CodexModelsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.codex = self.root / "codex-home"
        self.codex.mkdir()
        self.cache = self.codex / "models_cache.json"

    def write_cache(self, payload):
        self.cache.write_text(json.dumps(payload), encoding="utf8")

    def test_list_models_parses_filters_and_dedupes(self):
        self.write_cache({"models": [
            {"slug": "gpt-5.1-codex", "display_name": "GPT-5.1 Codex", "visibility": "list",
             "default_reasoning_level": "high",
             "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"},
                                             {"effort": "turbo"}, {"effort": "high"}]},
            {"slug": "bad slug", "display_name": "Bad"},
            {"slug": "-dash", "display_name": "Dash"},
            {"slug": "hidden", "display_name": "Hidden", "visibility": "hidden"},
            {"slug": "gpt-5.1-codex", "display_name": "Duplicate"},
            {"slug": "plain-model", "supported_reasoning_levels": ["medium", {"effort": "max"}]},
            {"slug": "long-name", "display_name": "x" * 120},
            {"slug": 123, "display_name": "Number"},
            "not-a-dict",
        ]})
        models = codex_worker.list_models(codex_home=self.codex)
        self.assertEqual([m["slug"] for m in models],
                         ["gpt-5.1-codex", "plain-model", "long-name"])
        first = models[0]
        self.assertEqual(first["display_name"], "GPT-5.1 Codex")
        self.assertEqual(first["default_reasoning_level"], "high")
        self.assertEqual(first["reasoning_levels"], ["low", "high"])
        second = models[1]
        self.assertEqual(second["display_name"], "plain-model")
        self.assertEqual(second["default_reasoning_level"], "")
        self.assertEqual(second["reasoning_levels"], ["medium", "max"])
        self.assertLessEqual(len(models[2]["display_name"]), 80)

    def test_list_models_missing_corrupt_oversized_and_env(self):
        self.assertEqual(codex_worker.list_models(codex_home=self.root / "missing"), [])
        self.cache.write_text("{not json", encoding="utf8")
        self.assertEqual(codex_worker.list_models(codex_home=self.codex), [])
        self.write_cache({"models": "nope"})
        self.assertEqual(codex_worker.list_models(codex_home=self.codex), [])
        self.write_cache({"models": [{"slug": "ok"}]})
        with patch.object(codex_worker, "MAX_MODELS_CACHE", 5):
            self.assertEqual(codex_worker.list_models(codex_home=self.codex), [])
        with patch.dict(os.environ, {"CODEX_HOME": str(self.codex)}):
            self.assertEqual([m["slug"] for m in codex_worker.list_models()], ["ok"])
        (self.codex / "auth.json").write_text(json.dumps({"token": "secret"}), encoding="utf8")
        self.cache.unlink()
        self.assertEqual(codex_worker.list_models(codex_home=self.codex), [])


class CodexWorkerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def make_exe(self, *parts):
        folder = self.root.joinpath(*parts)
        folder.mkdir(parents=True, exist_ok=True)
        exe = folder / "codex.exe"
        exe.write_bytes(b"stub")
        return exe

    def test_command_keeps_sandbox_and_appends_model_options(self):
        exe = self.make_exe("bin")
        folder = self.root / "review"
        folder.mkdir()
        base = codex_worker.command(exe, folder)
        for flag in ("-a", "never", "exec", "--json", "--ephemeral", "--ignore-user-config",
                     "--no-subagents", "--no-read-memories", "--sandbox", "read-only",
                     "--skip-git-repo-check"):
            self.assertIn(flag, base)
        self.assertNotIn("-m", base)
        self.assertNotIn("-c", base)
        self.assertEqual(base[-1], "-")
        full = codex_worker.command(exe, folder, "gpt-5.1-codex", "high")
        self.assertIn("--ignore-user-config", full)
        self.assertIn("read-only", full)
        self.assertEqual(full[full.index("-m") + 1], "gpt-5.1-codex")
        self.assertEqual(full[full.index("-c") + 1], "model_reasoning_effort=high")
        self.assertEqual(full[-1], "-")
        maxed = codex_worker.command(exe, folder, "", "max")
        self.assertNotIn("-m", maxed)
        self.assertEqual(maxed[maxed.index("-c") + 1], "model_reasoning_effort=max")

    def test_command_rejects_unsafe_model_and_effort(self):
        exe = self.make_exe("bin")
        folder = self.root / "review"
        folder.mkdir()
        for model in ("-c", "-gpt", "bad model", "bad;cmd"):
            args = codex_worker.command(exe, folder, model, "")
            self.assertNotIn("-m", args)
            self.assertEqual(args[-1], "-")
        for effort in ("turbo", "HIGH", " max"):
            args = codex_worker.command(exe, folder, "", effort)
            self.assertNotIn("-c", args)
        self.assertTrue(codex_worker.model_valid("gpt-5.1-codex"))
        self.assertFalse(codex_worker.model_valid("-bad"))
        self.assertTrue(codex_worker.effort_valid("xhigh"))
        self.assertFalse(codex_worker.effort_valid("turbo"))

    def test_run_refuses_when_codex_disabled(self):
        exe = self.make_exe("bin")
        result = codex_worker.run(
            exe, str(self.root), "review", [], policy.progress(),
            lambda p: None, lambda p: None, lambda: False,
            time.monotonic() + 5, 0, config={"codex_enabled": False})
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "codex_disabled")
        self.assertEqual(result["executor"], "codex")

    def test_environment_off_overrides_dashboard_and_stops_worker(self):
        exe = self.make_exe("cfg")
        cfg = {"codex_enabled": True, "codex_exe": str(exe)}
        rules = policy.Policy((self.root,), providers=("only-dsh",))
        for value in ("off", " OFF "):
            with self.subTest(value=value), patch.dict(os.environ, {"DSH_MCP_CODEX_EXE": value}):
                self.assertEqual(codex_worker.resolve_executable(str(exe)), (None, "env"))
                self.assertFalse(codex_worker.permitted(rules, str(exe)))
                status = codex_worker.status(cfg, rules)
                self.assertFalse(status["enabled"])
                self.assertFalse(status["available"])
                self.assertEqual(status["source"], "env")
                self.assertIn("DSH_MCP_CODEX_EXE", status["warning"])
                with patch.object(codex_worker.subprocess, "Popen") as launch:
                    result = codex_worker.run(
                        exe, str(self.root), "review", [], policy.progress(),
                        lambda p: None, lambda p: None, lambda: False,
                        time.monotonic() + 5, 0, config=cfg)
                    self.assertEqual(result["reason"], "codex_disabled")
                    launch.assert_not_called()

    def test_environment_auto_opts_in_and_discovers_latest(self):
        local_root = self.root / "local-auto"
        older = self.make_exe("local-auto", "OpenAI", "Codex", "bin", "hash-old")
        newer = self.make_exe("local-auto", "OpenAI", "Codex", "bin", "hash-new")
        os.utime(older, (1000, 1000))
        os.utime(newer, (2000, 2000))
        rules = policy.Policy((self.root,), providers=("only-dsh",))
        with patch.dict(os.environ, {"DSH_MCP_CODEX_EXE": "auto", "LOCALAPPDATA": str(local_root)}):
            self.assertTrue(codex_worker.permitted(rules, ""))
            with patch.object(codex_worker.shutil, "which", return_value=None):
                self.assertEqual(codex_worker.resolve_executable(""), (newer.resolve(), "localappdata"))

    def test_resolve_executable_priority(self):
        cfg_exe = self.make_exe("cfg")
        env_exe = self.make_exe("env")
        path_exe = self.make_exe("path")
        local_root = self.root / "local"
        local_exe = self.make_exe("local", "OpenAI", "Codex", "bin")
        wrong = self.root / "cfg" / "other.exe"
        wrong.write_bytes(b"stub")
        with patch.dict(os.environ, {"DSH_MCP_CODEX_EXE": str(env_exe),
                                     "LOCALAPPDATA": str(local_root)}):
            self.assertEqual(codex_worker.resolve_executable(str(cfg_exe)),
                             (cfg_exe.resolve(), "config"))
            self.assertEqual(codex_worker.resolve_executable(), (env_exe.resolve(), "env"))
            self.assertEqual(codex_worker.resolve_executable(str(wrong)),
                             (env_exe.resolve(), "env"))
            with patch.dict(os.environ, {"DSH_MCP_CODEX_EXE": str(wrong)}):
                self.assertEqual(codex_worker.resolve_executable(), (None, "missing"))
        env = {k: v for k, v in os.environ.items() if k != "DSH_MCP_CODEX_EXE"}
        env["LOCALAPPDATA"] = str(local_root)
        with patch.dict(os.environ, env, clear=True):
            with patch.object(codex_worker.shutil, "which", return_value=str(path_exe)):
                self.assertEqual(codex_worker.resolve_executable(), (path_exe.resolve(), "path"))
            with patch.object(codex_worker.shutil, "which", return_value=None):
                self.assertEqual(codex_worker.resolve_executable(),
                                 (local_exe.resolve(), "localappdata"))
        empty = {k: v for k, v in os.environ.items() if k != "DSH_MCP_CODEX_EXE"}
        empty["LOCALAPPDATA"] = ""
        with patch.dict(os.environ, empty, clear=True):
            with patch.object(codex_worker.shutil, "which", return_value=None):
                self.assertEqual(codex_worker.resolve_executable(), (None, "missing"))

    def clean_localappdata_env(self, local_root):
        env = {k: v for k, v in os.environ.items() if k != "DSH_MCP_CODEX_EXE"}
        env["LOCALAPPDATA"] = str(local_root)
        return env

    def test_resolve_executable_finds_hashed_localappdata_subdir(self):
        local_root = self.root / "local"
        exe = self.make_exe("local", "OpenAI", "Codex", "bin", "d4f3af0af09861c7")
        with patch.dict(os.environ, self.clean_localappdata_env(local_root), clear=True):
            with patch.object(codex_worker.shutil, "which", return_value=None):
                self.assertEqual(codex_worker.resolve_executable(),
                                 (exe.resolve(), "localappdata"))

    def test_resolve_executable_localappdata_picks_newest_hash_subdir(self):
        local_root = self.root / "local"
        older = self.make_exe("local", "OpenAI", "Codex", "bin", "zzz-older")
        newer = self.make_exe("local", "OpenAI", "Codex", "bin", "aaa-newer")
        os.utime(older, ns=(1_000_000_000, 1_000_000_000))
        os.utime(newer, ns=(2_000_000_000, 2_000_000_000))
        with patch.dict(os.environ, self.clean_localappdata_env(local_root), clear=True):
            with patch.object(codex_worker.shutil, "which", return_value=None):
                self.assertEqual(codex_worker.resolve_executable(),
                                 (newer.resolve(), "localappdata"))
        os.utime(older, ns=(3_000_000_000, 3_000_000_000))
        with patch.dict(os.environ, self.clean_localappdata_env(local_root), clear=True):
            with patch.object(codex_worker.shutil, "which", return_value=None):
                self.assertEqual(codex_worker.resolve_executable(),
                                 (older.resolve(), "localappdata"))

    def test_resolve_executable_explicit_pins_do_not_fall_back_to_hash_subdir(self):
        local_root = self.root / "local"
        hashed = self.make_exe("local", "OpenAI", "Codex", "bin", "d4f3af0af09861c7")
        for value in ("off", " OFF "):
            env = self.clean_localappdata_env(local_root)
            env["DSH_MCP_CODEX_EXE"] = value
            with self.subTest(value=value), patch.dict(os.environ, env, clear=True):
                with patch.object(codex_worker.shutil, "which", return_value=None):
                    self.assertEqual(codex_worker.resolve_executable(), (None, "env"))
        env = self.clean_localappdata_env(local_root)
        env["DSH_MCP_CODEX_EXE"] = str(self.root / "no-such-dir" / "codex.exe")
        with patch.dict(os.environ, env, clear=True):
            with patch.object(codex_worker.shutil, "which", return_value=None):
                self.assertEqual(codex_worker.resolve_executable(), (None, "missing"))
        self.assertTrue(hashed.exists())

    def test_status_fields_and_local_opt_in(self):
        exe = self.make_exe("cfg")
        with patch.dict(os.environ, {"DSH_MCP_CODEX_EXE": "", "LOCALAPPDATA": ""}):
            with patch.object(codex_worker.shutil, "which", return_value=None):
                missing = codex_worker.status({"codex_enabled": True}, None)
        self.assertEqual(missing["source"], "missing")
        self.assertFalse(missing["available"])
        self.assertEqual(missing["mode"], "read-only-ephemeral")
        self.assertIn("warning", missing)
        self.assertNotIn("path", missing)
        disabled = codex_worker.status({"codex_enabled": False, "codex_exe": str(exe)}, None)
        self.assertFalse(disabled["enabled"])
        self.assertFalse(disabled["available"])
        self.assertEqual(disabled["mode"], "read-only-ephemeral")
        self.assertIn("warning", disabled)
        ready = codex_worker.status({
            "codex_enabled": True,
            "codex_exe": str(exe),
            "codex_model": "gpt-5.1-codex",
            "codex_reasoning_effort": "medium",
            "codex_timeout_sec": 300,
        }, None)
        self.assertTrue(ready["enabled"])
        self.assertTrue(ready["available"])
        self.assertEqual(ready["source"], "config")
        self.assertEqual(ready["path"], str(exe.resolve()))
        self.assertEqual(ready["model"], "gpt-5.1-codex")
        self.assertEqual(ready["reasoning_effort"], "medium")
        self.assertEqual(ready["timeout_sec"], 300)
        self.assertEqual(ready["mode"], "read-only-ephemeral")
        self.assertNotIn("warning", ready)
        restricted = policy.Policy((self.root,), providers=("only-dsh",))
        with patch.dict(os.environ, {"DSH_MCP_CODEX_EXE": ""}):
            os.environ.pop("DSH_MCP_CODEX_EXE", None)
            self.assertFalse(codex_worker.permitted(restricted))
            self.assertFalse(codex_worker.allowed(restricted))
            self.assertTrue(codex_worker.allowed(restricted, str(exe)))
            os.environ["DSH_MCP_CODEX_EXE"] = str(exe)
            self.assertTrue(codex_worker.permitted(restricted))


class CodexIntegrationTests(unittest.TestCase):
    setUp = test_m18.DualAssistants.setUp
    start = test_m18.DualAssistants.start

    def test_environment_off_blocks_only_codex_before_dispatch(self):
        exe = self.base / "codex.exe"
        exe.write_bytes(b"stub")
        runtime_config.save(self.home, {"codex_exe": str(exe)}, policy.Policy.load(self.home))
        connect = test_m18.connect

        def disabled(cmd, cwd, env, caps):
            return connect(cmd, cwd, dict(env, DSH_MCP_CODEX_EXE=" OFF "), caps)

        with patch.object(test_m18, "connect", disabled):
            call = self.start(offline=False)
        self.assertEqual(call("dsh_ready", **self.request)["reason"], "codex_disabled")
        refused = call("dsh_delegate", goal="review", **self.request)
        self.assertEqual(refused["reason"], "codex_disabled")
        self.assertFalse((self.base / "reviews").exists())
        self.assertTrue(call("dsh_ready", **self.sel)["ok"])

    def test_ready_exposes_live_config_and_disabled_refuses(self):
        marker = 'assert "--ephemeral" in sys.argv and "read-only" in sys.argv and "--ignore-user-config" in sys.argv'
        extra = (marker + "\nassert 'gpt-5.1-codex' in sys.argv and 'model_reasoning_effort=high' in sys.argv")
        self.assertIn(marker, test_m18.FAKE)
        self.fake.write_text(test_m18.FAKE.replace(marker, extra), encoding="utf8")
        rules = policy.Policy.load(self.home)
        runtime_config.save(self.home, {
            "codex_model": "gpt-5.1-codex",
            "codex_reasoning_effort": "high",
            "codex_timeout_sec": 120,
        }, rules)
        call = self.start()
        ready = call("dsh_ready", **self.request)
        self.assertTrue(ready["ok"], ready)
        self.assertIs(ready["codex_enabled"], True)
        self.assertEqual(ready["codex_model"], "gpt-5.1-codex")
        self.assertEqual(ready["codex_reasoning_effort"], "high")
        self.assertEqual(ready["codex_timeout_sec"], 120)
        self.assertIn(ready["codex_exe_source"],
                      ("env", "config", "path", "localappdata", "missing"))
        self.assertEqual(ready["codex_status"]["mode"], "read-only-ephemeral")
        result = call("dsh_delegate", goal="review", request_id="m20", **self.request)
        self.assertEqual(result.get("outcome"), "completed", result)
        self.assertEqual(result["jobs"][0]["executor"], "codex")
        runtime_config.save(self.home, {"codex_enabled": False}, rules)
        disabled = call("dsh_ready", **self.request)
        self.assertFalse(disabled["ok"])
        self.assertEqual(disabled["reason"], "codex_disabled")
        refused = call("dsh_delegate", goal="review again", request_id="m20b", **self.request)
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["reason"], "codex_disabled")
        self.assertEqual((self.base / "reviews").read_text().splitlines(), ["codex"])


class CodexUiContractTests(unittest.TestCase):
    def setUp(self):
        self.page = dashboard_ui.PAGE
        self.panel = panel_ui.render(False)
        self.bridge = panel_ui.BRIDGE
        self.panel_source = (ROOT / "dsh_mcp" / "panel_ui.py").read_text(encoding="utf8")

    def test_dashboard_and_panel_render_codex_fields(self):
        tokens = [
            'id="cfgCodexEnabled"', 'id="cfgCodexModel"', 'id="cfgCodexEffort"',
            'id="cfgCodexTimeout"', 'id="cfgCodexExe"', 'id="cfgCodexState"',
            'id="cfgCodexPath"', 'id="cfgCodexSource"',
            "启用 Codex 执行助手", "Codex 模型名", "Codex 推理档位",
            "Codex 超时上限（秒）", "codex.exe 路径覆盖",
            "临时只读 · 不读用户配置 · 不转发密钥",
            "可用", "未检测到", "已停用",
            '<option value="low">low</option>',
            '<option value="medium">medium</option>',
            '<option value="high">high</option>',
            '<option value="xhigh">xhigh</option>',
            '<option value="max">max</option>',
        ]
        for html in (self.page, self.panel):
            for token in tokens:
                self.assertIn(token, html)

    def test_load_and_save_handle_all_codex_fields(self):
        fields = ("codex_enabled", "codex_model", "codex_reasoning_effort",
                  "codex_timeout_sec", "codex_exe")
        page_load = segment(self.page, "async function loadConfig(", "async function saveConfig(")
        page_save = segment(self.page, "async function saveConfig(){", "async function loadUpdate(")
        for field in fields:
            self.assertIn(field, page_load)
            self.assertIn(field, page_save)
        bridge_render = segment(self.bridge, "function renderConfigRows(", "async function loadConfig(")
        bridge_save = segment(self.bridge, "async function saveConfig(){", "let updateBusy=false;")
        for field in fields:
            self.assertIn(field, bridge_render)
            self.assertIn(field, bridge_save)
        self.assertIn("codex_status", page_load)
        self.assertIn("codex_status", bridge_render)
        for html in (self.page, self.panel):
            self.assertIn("$('#cfgCodexEnabled')", html)
            self.assertIn("$('#cfgCodexExe')", html)
            self.assertIn("$('#cfgCodexTimeout')", html)

    def test_dark_theme_and_release_whitelist(self):
        for token in ("[data-theme=dark] .codexSafe", "[data-theme=dark] .codexOn",
                      "[data-theme=dark] .codexMissing", "[data-theme=dark] .codexOff"):
            self.assertIn(token, self.panel_source)
        self.assertIn("tests/test_m20_codex_config.py", release.FILES)

    def test_codex_model_dropdown_and_custom_fallback_contract(self):
        for html in (self.page, self.panel):
            for token in ('<select id="cfgCodexModel"', 'id="cfgCodexModelCustom"',
                          'id="cfgCodexModelHint"',
                          '未检测到 models_cache.json，可手动输入模型名',
                          '默认（跟随 Codex CLI）', '自定义模型名…', "'__custom__'"):
                self.assertIn(token, html)
        page_load = segment(self.page, "async function loadConfig(", "async function saveConfig(")
        page_save = segment(self.page, "async function saveConfig(){", "async function loadUpdate(")
        bridge_render = segment(self.bridge, "function renderConfigRows(", "async function loadConfig(")
        bridge_save = segment(self.bridge, "async function saveConfig(){", "let updateBusy=false;")
        for part in (page_load, bridge_render):
            self.assertIn("codex_models", part)
            self.assertIn("renderCodexModelOptions(", part)
        for part in (page_save, bridge_save):
            self.assertIn("codex_model:codexModelValue()", part)
            self.assertNotIn("codex_model:($('#cfgCodexModel')", part)
            self.assertNotIn("codex_model:$('#cfgCodexModel')", part)
        self.assertIn("function codexModelValue(){", self.page)
        self.assertIn("v==='__custom__'?'':v", self.page)
        self.assertIn("[data-theme=dark] #cfgCodexModelHint", self.panel_source)


if __name__ == "__main__":
    unittest.main()
