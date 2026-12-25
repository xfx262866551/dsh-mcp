"""M6.5 convergence: option matrix, single-source checks, fallback hardening and gitignore rules."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

from dsh_mcp import discovery, policy as rules, repair, server as bridge
from dsh_mcp.policy import Policy, Denied

ROOT = Path(__file__).resolve().parents[1]


def request(**overrides):
    opts = dict(
        task="sample", cwd=str(ROOT), permission_mode="read-only", approval_policy="never",
        session_id="", add_dirs=None, enable_windows_mcp=False, enable_plugin_manager=False,
        worktree=False, temporary=False, task_id="", handoff_summary="", resume_job_id="",
        routing_mode="default", expected_input_tokens=0, expected_output_tokens=0,
        provider="", model="", reasoning_effort="", scope_id="", intent="",
        required_plugins=None, optional_plugins=None, verify_suite="", verify_files=None,
        depends_on=None, token_budget=0, max_repairs=0, repair_cost_limit="", ptc_mode=True,
        auto_fallback=True, max_fallbacks=3, timeout_sec=300,
    )
    opts.update(overrides)
    return opts


class MatrixTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.pool = self.root / "trees"
        self.pool.mkdir()
        self.readonly = Policy((self.project,))
        self.full = Policy((self.project,), "danger-full-access", providers=("p",), desktop=True,
                           plugins=True, suites=("unittest", "pytest"), native=("demo@1.0.0",),
                           worktree_root=self.pool, max_repairs=2, repair_token_limit=1000)
        self.worktree = Policy((self.project,), "workspace-write", worktree_root=self.pool,
                               max_repairs=2, repair_token_limit=1000)
        self.unit_only = Policy((self.project,), "danger-full-access", suites=("unittest",))
        self.repair_full = Policy((self.project,), "danger-full-access",
                                  suites=("unittest", "pytest", "git_diff"),
                                  max_repairs=2, repair_token_limit=1000)

    def assert_problem(self, problem, expected, label):
        if expected is None:
            self.assertIsNone(problem, label)
            return
        self.assertIsNotNone(problem, label)
        self.assertEqual(problem[0], expected[0], label)
        if len(expected) > 1:
            self.assertEqual(problem[1], expected[1], label)

    def test_worktree_matrix(self):
        base = dict(worktree=True, permission_mode="workspace-write", task_id="task")
        cases = [
            ("valid", self.worktree, {}, None),
            ("no pool", self.readonly, {}, ("policy_denied",)),
            ("read only", self.worktree, {"permission_mode": "read-only"}, ("policy_denied",)),
            ("temporary", self.worktree, {"temporary": True}, ("policy_denied",)),
            ("session", self.worktree, {"session_id": "raw"}, ("policy_denied",)),
            ("add_dirs", self.worktree, {"add_dirs": [str(self.root)]}, ("policy_denied",)),
            ("windows", self.worktree, {"enable_windows_mcp": True}, ("policy_denied",)),
            ("plugins", self.worktree, {"enable_plugin_manager": True}, ("policy_denied",)),
            ("handoff", self.worktree, {"handoff_summary": "summary"}, ("policy_denied",)),
            ("no task", self.worktree, {"task_id": ""}, ("policy_denied",)),
            ("resume", self.worktree, {"task_id": "", "resume_job_id": "job"}, None),
        ]
        for label, policy, overrides, expected in cases:
            opts = request(cwd=str(self.project), **(base | overrides))
            problem = rules.request_problem(opts, policy)
            if label == "resume":
                # resume_job_id alone still satisfies the worktree selector rule
                self.assert_problem(rules.worktree_problem(opts, policy), None, label)
            else:
                self.assert_problem(problem, expected, label)

    def test_routing_matrix(self):
        cases = [
            ("default", {}, None),
            ("economy", {"routing_mode": "economy", "expected_input_tokens": 10,
                         "expected_output_tokens": 5}, None),
            ("unknown mode", {"routing_mode": "random"}, ("invalid_input",)),
            ("zero estimates", {"routing_mode": "economy"}, ("invalid_input",)),
            ("negative estimate", {"routing_mode": "economy", "expected_input_tokens": -1,
                                   "expected_output_tokens": 5}, ("invalid_input",)),
            ("bool estimate", {"routing_mode": "economy", "expected_input_tokens": True,
                               "expected_output_tokens": 5}, ("invalid_input",)),
            ("oversize estimate", {"expected_input_tokens": 10**9 + 1}, ("invalid_input",)),
        ]
        for label, overrides, expected in cases:
            opts = request(cwd=str(self.project), **overrides)
            self.assert_problem(rules.request_problem(opts, self.readonly), expected, label)

    def test_selection_and_plugin_matrix(self):
        selection_cases = [
            ("bad scope", True, False, {}, ("selection_required",)),
            ("scoped session", True, True, {"session_id": "raw"}, ("conflict",)),
            ("scoped temporary task", True, True, {"temporary": True, "task_id": "a"}, ("conflict",)),
            ("scoped temporary intent", True, True, {"temporary": True, "intent": "new"}, ("conflict",)),
            ("scoped temporary resume", True, True, {"temporary": True, "resume_job_id": "job"}, ("conflict",)),
            ("scoped temporary handoff", True, True, {"temporary": True, "handoff_summary": "s"}, ("conflict",)),
            ("scoped temporary", True, True, {"temporary": True}, None),
            ("legacy session", False, True, {"session_id": "raw"}, None),
            ("scoped task", True, True, {"task_id": "a", "intent": "new"}, None),
        ]
        for label, scoped, scope_ok, overrides, expected in selection_cases:
            opts = request(cwd=str(self.project), **overrides)
            problem = rules.request_problem(opts, self.readonly, scoped=scoped, scope_ok=scope_ok)
            self.assert_problem(problem, expected, label)
        plugin_cases = [
            ("plugin session", {"session_id": "raw"}, ("capability_denied",)),
            ("plugin manager", {"enable_plugin_manager": True}, ("capability_denied",)),
            ("plugin desktop", {"enable_windows_mcp": True}, ("capability_denied",)),
            ("plugin only", {}, None),
        ]
        for label, overrides, expected in plugin_cases:
            opts = request(cwd=str(self.project), **overrides)
            problem = rules.request_problem(opts, self.full, plugins=("demo",))
            self.assert_problem(problem, expected, label)

    def test_suite_matrix(self):
        cases = [
            ("read-only suite", self.full, {"verify_suite": "unittest"}, ("invalid_suite",)),
            ("approval ask", self.full, {"verify_suite": "unittest", "approval_policy": "ask",
                                          "permission_mode": "danger-full-access"}, ("invalid_suite",)),
            ("unknown suite", self.full, {"verify_suite": "cmd", "permission_mode": "danger-full-access"},
             ("invalid_suite",)),
            ("policy suite denied", self.unit_only,
             {"verify_suite": "pytest", "permission_mode": "danger-full-access"}, ("policy_denied",)),
            ("allowed suite", self.full,
             {"verify_suite": "pytest", "permission_mode": "danger-full-access"}, None),
        ]
        for label, policy, overrides, expected in cases:
            opts = request(cwd=str(self.project), **overrides)
            self.assert_problem(rules.request_problem(opts, policy), expected, label)

    def test_repair_matrix(self):
        base = dict(permission_mode="danger-full-access", verify_suite="unittest", token_budget=500,
                    max_repairs=2, task_id="task")
        cases = [
            ("valid suite", {}, None, None),
            ("valid files", {"verify_suite": "", "verify_files": ["out.txt"]}, None, None),
            ("valid ceiling", {"repair_cost_limit": "USD 1"}, None, None),
            ("limit over policy", {"max_repairs": 3}, None,
             ("policy_denied", "max_repairs exceeds local policy")),
            ("limit over hard cap", {"max_repairs": 4}, None,
             ("policy_denied", "max_repairs exceeds local policy")),
            ("ceiling without repair", {"max_repairs": 0, "repair_cost_limit": "USD 1"}, None,
             ("policy_denied", "repair_cost_limit requires bounded repairs")),
            ("zero budget", {"token_budget": 0}, None, ("policy_denied",)),
            ("budget over policy", {"token_budget": 1001}, None, ("policy_denied",)),
            ("no verification", {"verify_suite": ""}, None, ("policy_denied",)),
            ("read-only", {"permission_mode": "read-only", "verify_suite": "",
                           "verify_files": ["out.txt"]}, None, ("policy_denied",)),
            ("temporary", {"temporary": True}, None, ("policy_denied",)),
            ("session", {"session_id": "raw"}, None, ("policy_denied",)),
            ("plugin manager", {"enable_plugin_manager": True}, None, ("policy_denied",)),
            ("windows mcp", {"enable_windows_mcp": True}, None, ("policy_denied",)),
            ("native plugin", {}, {"native": ("demo",)}, ("policy_denied",)),
            ("handoff", {"handoff_summary": "summary"}, None, ("policy_denied",)),
            ("resume", {"resume_job_id": "job"}, None, ("policy_denied",)),
            ("git diff suite", {"verify_suite": "git_diff", "verify_files": ["out.txt"]}, None,
             ("policy_denied", "Repairs require a persistent writable task, verification and bounded token_budget without extra privileges")),
            ("bad ceiling", {"repair_cost_limit": "usd 1"}, None,
             ("policy_denied", "Use repair_cost_limit like USD 0.50")),
            ("zero ceiling", {"repair_cost_limit": "USD 0"}, None,
             ("policy_denied", "Use repair_cost_limit like USD 0.50")),
        ]
        for label, overrides, kwargs, expected in cases:
            opts = request(cwd=str(self.project), **(base | overrides))
            problem = rules.request_problem(opts, self.repair_full, **(kwargs or {}))
            self.assert_problem(problem, expected, label)

    def test_policy_check_matrix(self):
        cases = [
            ("permission", self.readonly, {"permission_mode": "workspace-write"}, ("policy_denied",)),
            ("outside cwd", self.readonly, {"cwd": str(self.root)}, ("policy_denied",)),
            ("outside add_dirs", self.readonly, {"add_dirs": [str(self.root)]}, ("policy_denied",)),
            ("missing add_dirs", self.readonly, {"add_dirs": [str(self.root / "missing")]},
             ("policy_denied",)),
            ("desktop denied", self.readonly, {"enable_windows_mcp": True}, ("policy_denied",)),
            ("plugin manager denied", self.readonly, {"enable_plugin_manager": True},
             ("policy_denied",)),
            ("desktop allowed", self.full,
             {"permission_mode": "danger-full-access", "enable_windows_mcp": True,
              "enable_plugin_manager": True}, None),
        ]
        for label, policy, overrides, expected in cases:
            opts = request(**(({"cwd": str(self.project)} | overrides)))
            self.assert_problem(rules.request_problem(opts, policy), expected, label)

    def test_temporary_and_handoff_helpers(self):
        for key in ({"task_id": "a"}, {"session_id": "s"}, {"handoff_summary": "h"}):
            problem = rules.temporary_problem(dict(temporary=True, **key))
            self.assertEqual(problem[0], "invalid_input")
            self.assertIsNone(rules.temporary_problem(dict(temporary=False, **key)))
        self.assertIsNone(rules.temporary_problem({"temporary": True}))
        self.assertEqual(rules.handoff_problem({"handoff_summary": "h"}, False, "")[0], "invalid_input")
        self.assertEqual(rules.handoff_problem({"handoff_summary": "h"}, True, "sid")[0], "invalid_input")
        self.assertIsNone(rules.handoff_problem({"handoff_summary": "h"}, True, ""))
        self.assertIsNone(rules.handoff_problem({"handoff_summary": ""}, False, ""))

    def test_suite_problem_and_policy_check_share_rule(self):
        opts = request(cwd=str(self.project), permission_mode="danger-full-access")
        self.assertEqual(rules.suite_problem(self.unit_only, "pytest", "danger-full-access")[0], "policy_denied")
        self.assertEqual(rules.suite_problem(self.unit_only, "unittest", "read-only")[0], "invalid_suite")
        self.assertEqual(rules.suite_problem(self.unit_only, "cmd", "danger-full-access")[0], "invalid_suite")
        self.assertEqual(rules.suite_problem(self.unit_only, "unittest", "danger-full-access", "ask")[0], "invalid_suite")
        self.assertIsNone(rules.suite_problem(self.unit_only, "unittest", "danger-full-access", "never"))
        with self.assertRaisesRegex(Denied, "Verification suite is not allowed"):
            self.unit_only.check(opts, "pytest")
        self.unit_only.check(opts, "unittest")


class ConfigSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()

    def test_policy_file_single_source(self):
        path, usable = rules.policy_file({}, self.home)
        self.assertEqual(path, self.home / "mcp-bridge-policy.json")
        self.assertTrue(usable)
        cfg = self.root / "policy.json"
        cfg.write_text(json.dumps({"roots": [str(self.project)]}), encoding="utf8")
        path, usable = rules.policy_file({"DSH_MCP_POLICY": str(cfg)}, self.home)
        self.assertEqual(path, cfg)
        self.assertTrue(usable)
        for bad in ("policy.json", r"\\example.invalid\share\policy.json"):
            path, usable = rules.policy_file({"DSH_MCP_POLICY": bad}, self.home)
            self.assertFalse(usable, bad)
            with patch.dict(os.environ, {"DSH_MCP_POLICY": bad}):
                with self.assertRaises(Denied):
                    Policy.load(self.home)
            snap = discovery.discover({"USERPROFILE": str(self.root), "PATH": "",
                                       "DSH_MCP_POLICY": bad}, registry=(), drives=())
            self.assertIn("policy", snap.errors, bad)
        with patch.dict(os.environ, {"DSH_MCP_POLICY": str(cfg)}):
            loaded = Policy.load(self.home)
            self.assertEqual(loaded.roots, (self.project.resolve(),))

    def test_repair_validate_reuses_policy_rule(self):
        self.assertEqual(repair.MAX_ROUNDS, rules.MAX_REPAIRS)
        self.assertEqual(rules.MAX_REPAIRS, 3)
        policy = Policy((self.project,), "danger-full-access", suites=("unittest",),
                        max_repairs=2, repair_token_limit=1000)
        opts = request(cwd=str(self.project), permission_mode="danger-full-access",
                       verify_suite="unittest", token_budget=500, max_repairs=3, task_id="t")
        with self.assertRaisesRegex(Denied, "max_repairs exceeds local policy"):
            repair.validate(policy, opts, "unittest", [], 3, 500, "", self.home, ())
        opts["max_repairs"] = 1
        with self.assertRaisesRegex(Denied, "Cost limit requires matching local prices"):
            repair.validate(policy, opts, "unittest", [], 1, 500, "USD 1", self.home, ())


class FallbackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.file = self.home / "mcp-fallbacks.json"
        self.enterContext(patch.object(bridge, "DSH_HOME", self.home))
        self.enterContext(patch.object(bridge, "FALLBACKS_FILE", self.file))
        self.enterContext(patch.object(bridge, "DESKTOP_PATCH", self.root / "absent.yml"))
        self.enterContext(patch.object(bridge, "POLICY", Policy((self.root,), providers=("p",))))

    def test_fallback_state_and_hardening(self):
        self.assertEqual(bridge._fallback_state(), ([], "absent"))
        self.file.write_text(json.dumps([
            {"provider": "p", "model": "m", "reasoningEffort": "high"},
            {"provider": "p", "model": "m2"},
            {"provider": "", "model": "bad"},
            "not-a-dict",
            {"provider": "sk-" + "a" * 20, "model": "secret"},
            {"provider": "p", "model": "m3", "reasoningEffort": "sk-" + "b" * 20},
        ]), encoding="utf8")
        rows, status = bridge._fallback_state()
        self.assertEqual(status, "ok")
        self.assertEqual(rows, [{"provider": "p", "model": "m", "reasoningEffort": "high"},
                                 {"provider": "p", "model": "m2"}])
        self.assertEqual(bridge._load_fallback_prefs(), rows)
        self.file.write_text("{", encoding="utf8")
        self.assertEqual(bridge._fallback_state(), ([], "invalid"))
        self.file.write_text(json.dumps({"provider": "p", "model": "m"}), encoding="utf8")
        self.assertEqual(bridge._fallback_state(), ([], "invalid"))
        self.file.write_text("[" + " " * (bridge.FALLBACKS_LIMIT + 1) + "]", encoding="utf8")
        self.assertEqual(bridge._fallback_state(), ([], "invalid"))

    def test_unsafe_or_relative_path_is_ignored(self):
        for bad in (Path("mcp-fallbacks.json"), Path(r"\\example.invalid\share\mcp-fallbacks.json")):
            with patch.object(bridge, "FALLBACKS_FILE", bad):
                self.assertEqual(bridge._fallback_state(), ([], "invalid"))
                self.assertEqual(bridge._load_fallback_prefs(), [])

    def test_list_models_reports_fallback_state(self):
        self.file.write_text(json.dumps([{"provider": "p", "model": "m"}]), encoding="utf8")
        data = json.loads(bridge.dsh_list_models())
        self.assertEqual(data["fallbacks_status"], "ok")
        self.assertEqual(data["fallbacks_entries"], 1)
        self.assertEqual(data["fallback_order"], [{"provider": "p", "model": "m"}])
        self.assertIn("policy_effective", data)
        self.assertNotIn(str(self.root), json.dumps(data))
        self.file.write_text("bad", encoding="utf8")
        data = json.loads(bridge.dsh_list_models())
        self.assertEqual(data["fallbacks_status"], "invalid")
        self.assertEqual(data["fallbacks_entries"], 0)
        self.assertEqual(data["fallback_order"], [])

    def test_fallback_prefs_affect_candidate_order(self):
        patch_file = self.root / "desktop.yml"
        patch_file.write_text(yaml.safe_dump([
            dict(id="llm-pi-ai", config=dict(providers=dict(
                p=dict(models=[dict(id="m1"), dict(id="m2")]),
                q=dict(models=[dict(id="q1")])))),
            dict(id="agent-default-model", config=dict(provider="p", model="m1"))
        ]), encoding="utf8")
        with patch.object(bridge, "DESKTOP_PATCH", patch_file), patch.object(
                bridge, "POLICY", Policy((self.root,), providers=("p", "q"))), patch.object(
                bridge, "_COOLDOWN", {}):
            self.file.write_text(json.dumps([{"provider": "p", "model": "m2"}]), encoding="utf8")
            ordered, _ = bridge._build_candidates("p", "m1", "", True, 3)
            self.assertEqual([(c["provider"], c["model"]) for c in ordered[:2]],
                             [("p", "m1"), ("p", "m2")])
            self.file.write_text("not json", encoding="utf8")
            ordered, _ = bridge._build_candidates("p", "m1", "", True, 3)
            self.assertEqual([(c["provider"], c["model"]) for c in ordered],
                             [("p", "m1"), ("q", "q1"), ("p", "m2")])


class ServerPreflightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cwd = self.root / "project"
        self.cwd.mkdir()
        self.policy = Policy((self.cwd,), "danger-full-access", suites=("unittest",))
        for name, value in dict(POLICY=self.policy, _STORE=self.root / "store",
                                DSH_HOME=self.root / "home", DESKTOP_PATCH=self.root / "none",
                                FALLBACKS_FILE=self.root / "none", DSH_CLI_JS=Path(__file__)).items():
            self.enterContext(patch.object(bridge, name, value))
        self.enterContext(patch.object(bridge, "_preflight"))
        self.enterContext(patch.object(bridge, "_load_desktop_model_entries", return_value=([], {})))

    def call(self, **opts):
        return json.loads(bridge.dsh_run(**(({"task": "t", "cwd": str(self.cwd)} | opts))))

    def test_submit_uses_shared_preflight_and_keeps_reasons(self):
        with patch.object(bridge, "_execute_dsh", return_value={"ok": True, "session_id": "s"}) as run:
            self.assertEqual(self.call(verify_suite="unittest", permission_mode="read-only")["reason"],
                             "invalid_suite")
            self.assertEqual(self.call(verify_suite="pytest", permission_mode="danger-full-access")["reason"],
                             "policy_denied")
            self.assertEqual(self.call(worktree=True, permission_mode="workspace-write",
                                       task_id="a")["reason"], "policy_denied")
            self.assertEqual(self.call(routing_mode="random")["reason"], "invalid_input")
            self.assertEqual(self.call(temporary=True, task_id="a")["reason"], "invalid_input")
            self.assertEqual(self.call(task_id="newtask", handoff_summary="old")["reason"],
                             "invalid_input")
            self.assertFalse(run.called)
            self.assertTrue(self.call(permission_mode="danger-full-access")["ok"])
            self.assertEqual(run.call_count, 1)


class GitignoreRules(unittest.TestCase):
    def ignored(self, rel):
        proc = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel],
                              cwd=self.repo, env=self.git_env, capture_output=True)
        self.assertIn(proc.returncode, (0, 1), proc.stderr.decode(errors="replace"))
        return proc.returncode == 0

    def test_gitignore_local_state_and_examples(self):
        try:
            subprocess.run(["git", "--version"], capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git not available")
        # Test the shipped rules independently of the checkout and user excludes.
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git_env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        self.git_env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, env=self.git_env, check=True)
        (self.repo / ".gitignore").write_bytes((ROOT / ".gitignore").read_bytes())
        for rel in ("examples/mcp-bridge-policy.json", "examples/mcp-prices.json",
                    "examples/repair-policy.json", "examples/worktree-policy.json",
                    "examples/stdio.json"):
            self.assertFalse(self.ignored(rel), rel)
        for rel in ("sub/mcp-bridge-policy.json", "sub/mcp-fallbacks.json", "sub/mcp-prices.json",
                    "sub/worktree-policy.json", "sub/repair-policy.json", "sub/selection.json",
                    "sub/.dsh-mcp/state.json", ".mypy_cache/x", ".ruff_cache/x", ".coverage",
                    "htmlcov/index.html", "dist/candidate.whl", "venv/Scripts/python.exe",
                    "node_modules/pkg/index.js", ".tox/py312"):
            self.assertTrue(self.ignored(rel), rel)
        self.assertIn("!examples/*.json", (ROOT / ".gitignore").read_text(encoding="utf8"))


class BudgetTests(unittest.TestCase):
    def test_budget_tokens_table(self):
        cases = [
            ("zero cache keeps total", dict(inputTokens=20, outputTokens=5, cacheReadTokens=0, totalTokens=25), 25),
            ("missing cache keeps total", dict(totalTokens=500), 500),
            ("real ptc cache excluded", dict(inputTokens=8000, outputTokens=1400,
                                             cacheReadTokens=25216, totalTokens=34616), 9400),
            ("cache above total is safe", dict(totalTokens=100, cacheReadTokens=200), 100),
            ("cache equals total", dict(totalTokens=100, cacheReadTokens=100), 0),
            ("missing total is none", dict(inputTokens=1, outputTokens=2, cacheReadTokens=3), None),
            ("missing usage is none", None, None),
            ("bool total is rejected", dict(totalTokens=True, cacheReadTokens=0), None),
        ]
        for label, usage, expected in cases:
            self.assertEqual(rules.budget_tokens(usage), expected, label)


class YamlLoaderTests(unittest.TestCase):
    def test_desktop_loader_preserves_bool_like_mapping_keys(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        patch_file = root / "desktop.yml"
        patch_file.write_text(
            "- id: llm-pi-ai\n"
            "  config:\n"
            "    enabled: true\n"
            "    providers:\n"
            "      p:\n"
            "        models:\n"
            "        - id: m\n"
            "          reasoningEfforts:\n"
            "            off: null\n"
            "            low: low\n"
            "            high: high\n"
            "            on: null\n"
            "            yes: null\n"
            "            no: null\n"
            "            OFF: null\n"
            "            Yes: null\n"
            "            y: null\n"
            "            n: null\n",
            encoding="utf8")
        with patch.object(bridge, "DESKTOP_PATCH", patch_file):
            entries, _ = bridge._load_desktop_model_entries()
        config = entries[0]["config"]
        re_map = config["providers"]["p"]["models"][0]["reasoningEfforts"]
        self.assertEqual(list(re_map), ["off", "low", "high", "on", "yes", "no", "OFF", "Yes", "y", "n"])
        self.assertIs(config["enabled"], True)


class StreamBudgetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.policy = Policy((self.root,), maximum="danger-full-access")
        for name, value in dict(POLICY=self.policy, DSH_HOME=self.root / "home",
                                DESKTOP_PATCH=self.root / "absent.yml",
                                FALLBACKS_FILE=self.root / "absent.json",
                                _STORE=self.root / "state", _COOLDOWN={}).items():
            self.enterContext(patch.object(bridge, name, value))
        self.enterContext(patch.object(bridge, "_preflight"))
        self.enterContext(patch.object(bridge, "_load_desktop_model_entries", return_value=([], {})))

    def run_usage(self, usage, budget):
        script = self.root / "fake.py"
        script.write_text(
            "import json,sys\n"
            "sys.stdin.read()\n"
            f"usage = {usage!r}\n"
            "print(json.dumps(dict(type='session', sessionId='budget-session')), flush=True)\n"
            "print(json.dumps(dict(type='status', phase='step_end', usage=usage)), flush=True)\n"
            "print(json.dumps(dict(type='final', reason=dict(kind='completed'), "
            "sessionId='budget-session', text='ok')), flush=True)\n",
            encoding="utf8")
        with patch.object(bridge, "_resolve_node", return_value=sys.executable), \
             patch.object(bridge, "DSH_CLI_JS", script):
            return json.loads(bridge.dsh_run("x", cwd=str(self.root), temporary=True,
                                              token_budget=budget))

    def test_stream_budget_table(self):
        cases = [
            ("no cache triggers soft budget warning", dict(inputTokens=21, outputTokens=4, totalTokens=25), 10, True),
            ("real ptc cache does not trigger", dict(inputTokens=8000, outputTokens=1400,
                                                     cacheReadTokens=25216, totalTokens=34616), 25000, False),
            ("high non-cache still triggers soft budget warning", dict(inputTokens=20000, outputTokens=6000,
                                                                       cacheReadTokens=30000, totalTokens=56000), 25000, True),
            ("cache above total still triggers soft budget warning", dict(inputTokens=21, outputTokens=4,
                                                                          cacheReadTokens=500, totalTokens=25), 20, True),
        ]
        for label, usage, budget, expected_exceeded in cases:
            result = self.run_usage(usage, budget)
            self.assertEqual(result["ok"], True, label)
            self.assertEqual(result["reason"], "completed", label)
            self.assertEqual(result["budget_exceeded"], expected_exceeded, label)
            self.assertEqual(result["total_usage"]["totalTokens"], usage["totalTokens"], label)
            self.assertEqual(result["total_usage"]["cacheReadTokens"], usage.get("cacheReadTokens"), label)


if __name__ == "__main__":
    unittest.main()
