"""M26 Codex parity: live permission config, worker modes, delegation and UI contracts."""
import contextlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from dsh_mcp import codex_worker, dashboard_ui, delegation, panel_ui, policy, runtime_config, scope
from ops import release

ROOT = Path(__file__).resolve().parents[1]


def segment(text, start, end):
    return text[text.index(start):text.index(end)]


class RuntimeConfigPermissionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.rules = policy.Policy((self.root,), maximum="workspace-write")

    def test_legacy_config_without_permission_keys_uses_safe_defaults(self):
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
        self.assertEqual(cfg["codex_permission_mode"], "read-only")
        self.assertIs(cfg["codex_allow_network_env"], False)
        defaults = runtime_config.defaults(self.rules)
        self.assertEqual(defaults["codex_permission_mode"], "read-only")
        self.assertIs(defaults["codex_allow_network_env"], False)
        for key in ("codex_permission_mode", "codex_allow_network_env"):
            self.assertIn(key, runtime_config.ALLOWED_KEYS)

    def test_rejects_invalid_permission_mode_and_network_env(self):
        for bad in ("admin", "READ-ONLY", "write", "", 1, None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                runtime_config.validate({"codex_permission_mode": bad})
        for bad in ("yes", "true", 1, 0, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                runtime_config.validate({"codex_allow_network_env": bad})

    def test_round_trip_saves_and_loads_both_keys(self):
        for mode in ("read-only", "workspace-write", "danger-full-access"):
            cleaned = runtime_config.save(self.home, {
                "codex_permission_mode": mode,
                "codex_allow_network_env": mode == "danger-full-access",
            }, self.rules)
            self.assertEqual(cleaned["codex_permission_mode"], mode)
            loaded, status = runtime_config.load(self.home, self.rules)
            self.assertEqual(status, "configured")
            self.assertEqual(loaded["codex_permission_mode"], mode)
            self.assertIs(loaded["codex_allow_network_env"], mode == "danger-full-access")


class EffectivePermissionTests(unittest.TestCase):
    def test_effective_permission_is_clamped_by_policy_maximum(self):
        cfg = {"codex_permission_mode": "danger-full-access"}
        for maximum, expected in (("read-only", "read-only"),
                                  ("workspace-write", "workspace-write"),
                                  ("danger-full-access", "danger-full-access")):
            rules = policy.Policy((Path.cwd(),), maximum=maximum)
            self.assertEqual(codex_worker.effective_permission(cfg, rules), expected)
        workspace = {"codex_permission_mode": "workspace-write"}
        readonly = policy.Policy((Path.cwd(),), maximum="read-only")
        self.assertEqual(codex_worker.effective_permission(workspace, readonly), "read-only")
        self.assertEqual(codex_worker.effective_permission(workspace, None), "workspace-write")
        self.assertEqual(codex_worker.effective_permission({}, None), "read-only")
        self.assertEqual(codex_worker.effective_permission({"codex_permission_mode": "bad"}, None),
                         "read-only")

    def test_status_reports_effective_mode_and_network_env(self):
        exe = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "codex.exe"
        exe.write_bytes(b"stub")
        cfg = {"codex_enabled": True, "codex_exe": str(exe),
               "codex_permission_mode": "danger-full-access", "codex_allow_network_env": True}
        workspace = policy.Policy((Path.cwd(),), maximum="workspace-write")
        clamped = codex_worker.status(cfg, workspace)
        self.assertEqual(clamped["effective_permission"], "workspace-write")
        self.assertEqual(clamped["mode"], "workspace-write")
        self.assertFalse(clamped["allow_network_env"])
        full = policy.Policy((Path.cwd(),), maximum="danger-full-access")
        allowed = codex_worker.status(cfg, full)
        self.assertEqual(allowed["effective_permission"], "danger-full-access")
        self.assertTrue(allowed["allow_network_env"])


class CommandAndEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.exe = self.root / "codex.exe"
        self.exe.write_bytes(b"stub")
        self.folder = self.root / "project"
        self.folder.mkdir()

    def test_read_only_command_is_ephemeral_and_closed(self):
        args = codex_worker.command(self.exe, self.folder)
        self.assertEqual(args[0], str(self.exe))
        self.assertIn("--ephemeral", args)
        self.assertIn("--ignore-user-config", args)
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        self.assertEqual(args[args.index("--cd") + 1], str(self.folder))
        self.assertNotIn("resume", args)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", args)
        self.assertEqual(args[-1], "-")

    def test_workspace_write_command_uses_real_directory_without_ephemeral(self):
        args = codex_worker.command(self.exe, self.folder, "gpt-5.1-codex", "high",
                                    permission_mode="workspace-write")
        self.assertNotIn("--ephemeral", args)
        self.assertEqual(args[args.index("--sandbox") + 1], "workspace-write")
        self.assertEqual(args[args.index("--cd") + 1], str(self.folder))
        self.assertIn("--ignore-user-config", args)
        self.assertEqual(args[args.index("-m") + 1], "gpt-5.1-codex")
        self.assertEqual(args[args.index("-c") + 1], "model_reasoning_effort=high")
        self.assertEqual(args[-1], "-")

    def test_danger_full_access_command_bypasses_sandbox(self):
        args = codex_worker.command(self.exe, self.folder,
                                    permission_mode="danger-full-access")
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", args)
        self.assertNotIn("--sandbox", args)
        self.assertNotIn("--ephemeral", args)
        self.assertEqual(args[args.index("--cd") + 1], str(self.folder))

    def test_resume_command_keeps_session_and_mode(self):
        args = codex_worker.command(self.exe, self.folder, permission_mode="workspace-write",
                                    session_id="thread-abc")
        self.assertEqual(args[3:5], ["exec", "resume"])
        self.assertEqual(args[5], "thread-abc")
        self.assertEqual(args[args.index("--sandbox") + 1], "workspace-write")
        self.assertNotIn("--ephemeral", args)
        self.assertEqual(args[-1], "-")
        full = codex_worker.command(self.exe, self.folder,
                                    permission_mode="danger-full-access", session_id="thread-abc")
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", full)
        self.assertNotIn("--sandbox", full)
        with self.assertRaises(ValueError):
            codex_worker.command(self.exe, self.folder, session_id="-bad")
        invalid = codex_worker.command(self.exe, self.folder, permission_mode="root")
        self.assertIn("--ephemeral", invalid)
        self.assertEqual(invalid[invalid.index("--sandbox") + 1], "read-only")

    def test_environment_filters_by_default_and_inherits_only_when_allowed(self):
        marker = {"DSH_HOME": str(self.root), "M26_GIT_MARKER": "keep-me"}
        with patch.dict(os.environ, marker):
            filtered = codex_worker.environment()
            self.assertNotIn("DSH_HOME", filtered)
            self.assertNotIn("M26_GIT_MARKER", filtered)
            self.assertIn("PATH", {k.upper() for k in filtered})
            inherited = codex_worker.environment(inherit_all=True)
            self.assertEqual(inherited["DSH_HOME"], str(self.root))
            self.assertEqual(inherited["M26_GIT_MARKER"], "keep-me")


class _Sink:
    def __init__(self, sink):
        self.sink = sink
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def write(self, data):
        self.sink.append(data)
        return len(data)


class _FakeProc:
    def __init__(self, events, written):
        import io
        self.returncode = 0
        self.stdout = io.StringIO("".join(json.dumps(e) + "\n" for e in events))
        self.stdin = _Sink(written)
    def poll(self):
        return self.returncode
    def wait(self, timeout=None):
        return self.returncode


class CodexWorkerRunTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.exe = self.root / "bin" / "codex.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"stub")
        self.exe = self.exe.resolve()
        self.calls = []
        self.written = []
        self.events = [
            {"type": "thread.started", "thread_id": "thread-m26"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "codex answer"}},
            {"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 2}},
        ]

    def run_worker(self, goal="review", files=None, config=None, permission_mode="read-only",
                   session_id=""):
        def fake_popen(args, cwd=None, env=None, stdin=None, stdout=None, stderr=None,
                       creationflags=None):
            self.calls.append(dict(args=list(args), cwd=cwd, env=env))
            return _FakeProc(self.events, self.written)
        with patch.object(codex_worker.subprocess, "Popen", side_effect=fake_popen):
            return codex_worker.run(
                self.exe, str(self.project), goal, files or [], policy.progress(),
                lambda phase: None, lambda proc: None, lambda: False,
                time.monotonic() + 10, 0, config=config or {"codex_enabled": True,
                "codex_exe": str(self.exe)}, permission_mode=permission_mode,
                session_id=session_id)

    def test_run_captures_thread_id_as_session_id(self):
        result = self.run_worker()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["text"], "codex answer")
        self.assertEqual(result["session_id"], "thread-m26")
        self.assertEqual(result["attempts"][0]["permission"], "read-only")
        self.assertEqual(self.calls[0]["args"][-1], "-")

    def test_read_only_default_uses_temporary_directory_and_rejects_secrets(self):
        result = self.run_worker()
        self.assertTrue(result["ok"], result)
        workdir = Path(self.calls[0]["cwd"])
        self.assertTrue(workdir.name.startswith("bridge-review-"))
        self.assertNotEqual(workdir.resolve(), self.project.resolve())
        self.assertIn("--ephemeral", self.calls[0]["args"])
        self.assertTrue(self.written[0].startswith(b"Read-only analysis"))
        secret = "api_key = " + "q" * 24
        self.calls.clear()
        denied = self.run_worker(goal="inspect " + secret)
        self.assertEqual(denied["reason"], "codex_input_denied")
        self.assertEqual(denied["denied_file"], "goal")
        self.assertEqual(self.calls, [])

    def test_workspace_write_uses_real_cwd_and_filtered_environment(self):
        cfg = {"codex_enabled": True, "codex_exe": str(self.exe),
               "codex_permission_mode": "workspace-write"}
        with patch.dict(os.environ, {"M26_MARKER": "drop-me"}):
            result = self.run_worker(goal="write the file", config=cfg,
                                     permission_mode="workspace-write")
        self.assertTrue(result["ok"], result)
        self.assertEqual(Path(self.calls[0]["cwd"]).resolve(), self.project.resolve())
        args = self.calls[0]["args"]
        self.assertNotIn("--ephemeral", args)
        self.assertEqual(args[args.index("--sandbox") + 1], "workspace-write")
        self.assertEqual(args[args.index("--cd") + 1], str(self.project))
        self.assertEqual(self.written[0], b"write the file")
        self.assertNotIn("M26_MARKER", self.calls[0]["env"])

    def test_danger_full_access_inherits_environment_only_with_network_flag(self):
        base = {"codex_enabled": True, "codex_exe": str(self.exe),
                "codex_permission_mode": "danger-full-access"}
        with patch.dict(os.environ, {"M26_MARKER": "keep-me"}):
            filtered = self.run_worker(goal="status", config=dict(base),
                                       permission_mode="danger-full-access")
            inherited = self.run_worker(goal="status", config=dict(base, codex_allow_network_env=True),
                                        permission_mode="danger-full-access")
        self.assertTrue(filtered["ok"], filtered)
        self.assertTrue(inherited["ok"], inherited)
        self.assertNotIn("M26_MARKER", self.calls[0]["env"])
        self.assertEqual(self.calls[1]["env"]["M26_MARKER"], "keep-me")
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", self.calls[1]["args"])
        self.assertNotIn("--sandbox", self.calls[1]["args"])

    def test_resume_uses_existing_thread_id_and_rejects_unknown_mode(self):
        cfg = {"codex_enabled": True, "codex_exe": str(self.exe),
               "codex_permission_mode": "workspace-write"}
        result = self.run_worker(goal="continue", config=cfg, permission_mode="workspace-write",
                                 session_id="thread-m26")
        self.assertTrue(result["ok"], result)
        args = self.calls[0]["args"]
        self.assertIn("resume", args)
        self.assertEqual(args[args.index("resume") + 1], "thread-m26")
        self.assertEqual(result["session_id"], "thread-m26")
        self.calls.clear()
        bad = self.run_worker(goal="x", permission_mode="root")
        self.assertEqual(bad["reason"], "invalid_permission")
        self.assertEqual(self.calls, [])


class DelegationParityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.folder = self.root / "project"
        self.folder.mkdir()
        self.exe = self.root / "bin" / "codex.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"stub")
        self.tag = scope.scope_id("chat", str(self.folder))
        self.calls = []
        self.rows = {}

    def make_bridge(self, maximum):
        rules = policy.Policy((self.root,), maximum=maximum)
        calls, rows = self.calls, self.rows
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
            POLICY = rules
            caps = Caps()
            mcp = Mcp()
            def _preflight(self, *args, **kwargs):
                pass
            def _journal(self):
                return contextlib.nullcontext()
            def _read(self, db, job_id):
                return rows.get(job_id)
            @staticmethod
            def _plain_task_id(row):
                return row.get("task_id", "")
            def dsh_list_models(self):
                return json.dumps({"providers": [{"provider": "my", "models": [{"id": "m1"}]}],
                                   "default_model": {}, "cooling_down": []})
            def dsh_start_task(self, task, scope_id, cwd, intent, task_id, permission_mode,
                               token_budget, verify_files, max_repairs, auto_fallback,
                               max_fallbacks):
                pass
            def _submit(self, options, asynchronous, expected_job=None, delegation=None,
                        review_files=None):
                calls.append(dict(options, expected_job=expected_job,
                                  review_files=review_files))
                return {"job_id": "job-%d" % len(calls)}
        return Bridge()

    def save_config(self, **values):
        payload = {"codex_exe": str(self.exe)}
        payload.update(values)
        runtime_config.save(self.home, payload, policy.Policy((self.root,),
                                                            maximum="danger-full-access"))

    def prior(self, executor, session_id="thread-prior", task_id="task-1"):
        row = dict(job_id="job-prior", executor=executor, scope_id=self.tag,
                   cwd=str(self.folder), status="completed", session_id=session_id,
                   delegation={"index": 0}, task_id=task_id, roots=[str(self.folder)])
        self.rows["job-prior"] = row
        return row

    def submit(self, bridge, executor="codex", write=False, previous="", goal="do work",
               repairs=0, mode="default", request_id=""):
        return delegation.submit(bridge, str(self.folder), self.tag, goal, [], previous,
                                 request_id, write, [], 1000, mode, repairs, executor=executor)

    def test_ready_reports_effective_permission_and_write_capability(self):
        self.save_config(codex_permission_mode="workspace-write")
        bridge = self.make_bridge("workspace-write")
        info = delegation.ready(bridge, str(self.folder), self.tag, executor="codex")
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["effective_permission"], "workspace-write")
        self.assertTrue(info["can_write"])
        self.assertFalse(info["ephemeral"])
        self.assertEqual(info["evidence"], "cwd")
        self.assertEqual(info["codex_permission_mode"], "workspace-write")
        self.assertFalse(info["codex_allow_network_env"])
        self.save_config(codex_permission_mode="danger-full-access",
                         codex_allow_network_env=True)
        clamped = delegation.ready(bridge, str(self.folder), self.tag, executor="codex")
        self.assertEqual(clamped["effective_permission"], "workspace-write")
        self.assertFalse(clamped["codex_allow_network_env"])
        full_bridge = self.make_bridge("danger-full-access")
        full = delegation.ready(full_bridge, str(self.folder), self.tag, executor="codex")
        self.assertEqual(full["effective_permission"], "danger-full-access")
        self.assertTrue(full["codex_allow_network_env"])

    def test_read_only_refuses_write_and_continue_from(self):
        self.save_config()
        bridge = self.make_bridge("workspace-write")
        refused_write = self.submit(bridge, write=True)
        self.assertFalse(refused_write["ok"])
        self.assertEqual(refused_write["reason"], "codex_read_only_ephemeral")
        self.prior("codex")
        refused_continue = self.submit(bridge, previous="job-prior")
        self.assertEqual(refused_continue["reason"], "codex_read_only_ephemeral")
        self.assertEqual(self.calls, [])
        allowed_read = self.submit(bridge, goal="read only review")
        self.assertTrue(allowed_read["ok"], allowed_read)
        self.assertEqual(self.calls[0]["permission_mode"], "read-only")
        self.assertEqual(self.calls[0]["review_files"], [])

    def test_workspace_write_allows_write_and_same_assistant_continuation(self):
        self.save_config(codex_permission_mode="workspace-write")
        bridge = self.make_bridge("workspace-write")
        written = self.submit(bridge, write=True, goal="edit files")
        self.assertTrue(written["ok"], written)
        self.assertEqual(self.calls[0]["permission_mode"], "workspace-write")
        self.assertEqual(self.calls[0]["intent"], "new")
        self.calls.clear()
        self.prior("codex")
        followed = self.submit(bridge, previous="job-prior", goal="continue the edit")
        self.assertTrue(followed["ok"], followed)
        self.assertEqual(self.calls[0]["intent"], "continue")
        self.assertEqual(self.calls[0]["expected_job"], "job-prior")
        self.assertEqual(self.calls[0]["permission_mode"], "read-only")

    def test_danger_full_access_allows_write_and_continuation(self):
        self.save_config(codex_permission_mode="danger-full-access", codex_allow_network_env=True)
        bridge = self.make_bridge("danger-full-access")
        written = self.submit(bridge, write=True, goal="push branch")
        self.assertTrue(written["ok"], written)
        self.assertEqual(self.calls[0]["permission_mode"], "danger-full-access")
        self.prior("codex")
        followed = self.submit(bridge, previous="job-prior", goal="tag release")
        self.assertTrue(followed["ok"], followed)
        self.assertEqual(self.calls[1]["intent"], "continue")

    def test_cross_assistant_continuation_is_rejected_both_ways(self):
        self.save_config(codex_permission_mode="workspace-write")
        bridge = self.make_bridge("workspace-write")
        self.prior("dsh", session_id="dsh-session")
        codex_continue = self.submit(bridge, previous="job-prior")
        self.assertFalse(codex_continue["ok"])
        self.assertEqual(codex_continue["reason"], "select_completed_delegation")
        self.rows.clear()
        self.prior("codex", session_id="codex-session")
        dsh_continue = self.submit(bridge, executor="dsh", previous="job-prior")
        self.assertFalse(dsh_continue["ok"])
        self.assertEqual(dsh_continue["reason"], "select_completed_delegation")
        self.assertEqual(self.calls, [])
        self.rows.clear()
        self.prior("dsh", session_id="dsh-session")
        same = self.submit(bridge, executor="dsh", previous="job-prior")
        self.assertTrue(same["ok"], same)
        self.assertEqual(self.calls[0]["intent"], "continue")
        self.assertEqual(self.calls[0]["task_id"], "task-1")


class CodexPermissionUiTests(unittest.TestCase):
    def setUp(self):
        self.page = dashboard_ui.PAGE
        self.panel = panel_ui.render(False)
        self.card = panel_ui.render(True)
        self.bridge = panel_ui.BRIDGE
        self.panel_source = (ROOT / "dsh_mcp" / "panel_ui.py").read_text(encoding="utf8")

    def test_controls_render_in_dashboard_and_panel(self):
        tokens = [
            'id="cfgCodexPerm"', '<select id="cfgCodexPerm">',
            '<option value="read-only">只读 (read-only)</option>',
            '<option value="workspace-write">工作区可写 (workspace-write)</option>',
            '<option value="danger-full-access">全权限无审批 (danger-full-access)</option>',
            'id="cfgCodexNetEnv"',
            "Codex 权限模式",
            "允许完全权限下继承本机 git/gh 环境（可推送/发 tag）",
            "codex_permission_mode", "codex_allow_network_env", "policy.json",
        ]
        for html in (self.page, self.panel, self.card):
            for token in tokens:
                self.assertIn(token, html)
        self.assertNotIn("固定只读", self.page)

    def test_load_and_save_handle_permission_fields(self):
        page_load = segment(self.page, "async function loadConfig(", "async function saveConfig(")
        page_save = segment(self.page, "async function saveConfig(){", "async function loadUpdate(")
        bridge_render = segment(self.bridge, "function renderConfigRows(", "async function loadConfig(")
        bridge_save = segment(self.bridge, "async function saveConfig(){", "let updateBusy=false;")
        for part in (page_load, page_save, bridge_render, bridge_save):
            for token in ("codex_permission_mode", "codex_allow_network_env",
                          "cfgCodexPerm", "cfgCodexNetEnv"):
                self.assertIn(token, part)

    def test_panel_never_fetches_and_release_whitelists_m26(self):
        for html in (self.panel, self.card):
            self.assertNotIn("fetch(", html)
        self.assertNotIn("fetch(", self.panel_source)
        self.assertIn("tests/test_m26_codex_parity.py", release.FILES)
        self.assertEqual(len(release.FILES), len(set(release.FILES)))
        missing = [name for name in release.FILES if not (release.ROOT / name).is_file()]
        self.assertEqual(missing, [])
        release.review("tests/test_m26_codex_parity.py",
                       (ROOT / "tests" / "test_m26_codex_parity.py").read_bytes())


if __name__ == "__main__":
    unittest.main()
