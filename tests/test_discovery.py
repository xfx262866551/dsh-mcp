import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from dsh_mcp import discovery as d


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"USERPROFILE": str(self.root), "PATH": ""}
        self.cli = self.root / "中文 便携" / d.SUFFIX
        self.node = self.root / "node.exe"

    def scan(self, discover=d.discover):
        return discover(self.env, registry=(), drives=())

    def install(self):
        self.cli.parent.mkdir(parents=True)
        self.cli.touch()
        self.node.touch()
        self.env.update(DSH_MCP_ROOT=str(self.root/"中文 便携"), DSH_MCP_NODE=str(self.node))

    def test_empty_then_install(self):
        first = self.scan()
        self.assertIsNone(first.cli)
        self.assertIsNone(first.node)
        self.install()
        self.assertTrue(self.scan().ready)

    def test_invalid_override(self):
        self.install()
        self.env["DSH_MCP_CLI_JS"] = str(self.root/"absent")
        self.assertIn("DSH_MCP_CLI_JS", self.scan().errors)

    def test_multiple(self):
        self.install()
        self.env.pop("DSH_MCP_ROOT")
        second = self.root/"second"
        second.mkdir()
        (second/"dsh-cli.cjs").touch()
        self.env["PATH"] = os.pathsep.join([str(second), str(self.root/"中文 便携"), str(second)])
        self.assertIn("multiple_cli", self.scan().errors)
        self.assertIsNone(self.scan().cli)

    def test_registry_and_path_never_launch(self):
        self.install()
        self.env = dict(USERPROFILE=str(self.root), PATH=str(self.root))
        with patch("subprocess.Popen") as spawn:
            snap = d.discover(self.env, registry=[self.root/"中文 便携"], drives=())
            self.assertEqual(set(snap.errors), {"confirm_node", "confirm_cli"})
            self.assertNotIn(str(self.root), json.dumps(snap.report()))
            spawn.assert_not_called()

    def test_saved_overrides_and_user_boundary(self):
        self.install()
        d.save_selection(self.root, {k:self.env.pop(k) for k in ("DSH_MCP_NODE","DSH_MCP_ROOT")})
        self.assertTrue(self.scan().ready)
        self.env["DSH_MCP_NODE"] = "relative.exe"
        self.assertIn("DSH_MCP_NODE", self.scan().errors)
        self.env = dict(USERPROFILE=str(self.root/"other"))
        self.assertIsNone(self.scan().cli)

    def test_windows_optional_and_unc(self):
        self.install()
        self.env["DSH_MCP_WINDOWS_EXE"] = str(self.root/"absent")
        self.assertTrue(self.scan().ready)
        self.assertIn("DSH_MCP_WINDOWS_EXE",self.scan().warnings)
        self.env["DSH_MCP_NODE"] = r"\\example.invalid\share\node.exe"
        self.assertIn("DSH_MCP_NODE", self.scan().errors)

    def test_junction_rejected(self):
        import subprocess
        self.install()
        link = self.root/"linked"
        subprocess.run(["cmd","/c","mklink","/J",str(link),str(self.cli.parent)],
                       capture_output=True,check=True)
        self.env["DSH_MCP_CLI_JS"] = str(link/self.cli.name)
        self.assertIsNone(self.scan().cli)

    def test_refresh_and_revocation(self):
        from concurrent.futures import ThreadPoolExecutor
        self.install()
        with patch.object(d,"discover",side_effect=self.scan), patch.object(d,"probe",return_value=("v22.0.0",None)) as probe:
            runtime = d.Environment()
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda _: runtime.refresh(verify=True), range(8)))
            self.assertEqual(probe.call_count,1)
            runtime.refresh(force=True,verify=True)
            self.assertEqual(probe.call_count,2)
            self.cli.write_text("updated")
            with self.assertRaises(ValueError):
                runtime.check()
            self.assertIsNone(runtime.result)
            runtime = d.Environment()
            policy = runtime.initial.home/"mcp-bridge-policy.json"
            policy.parent.mkdir()
            policy.write_text("{}")
            with self.assertRaises(ValueError):
                runtime.check()
            runtime = d.Environment()
            self.node.unlink()
            with self.assertRaises(ValueError):
                runtime.check()

    def test_timeout_and_bad_output(self):
        import subprocess
        self.install()
        with patch.object(d, "run_probe", side_effect=subprocess.TimeoutExpired("fixture",1)):
            self.assertEqual(d.probe(self.scan()),(None,"timeout"))
        with patch.object(d, "run_probe", return_value=b"private string"):
            self.assertEqual(d.probe(self.scan()),(None,"probe"))

    def test_policy_blocks_submission(self):
        from dsh_mcp import server
        self.install()
        with patch.object(d,"discover",side_effect=self.scan), patch.object(server,"_RUNTIME",d.Environment()):
            self.node.unlink()
            with patch.object(server, "_journal") as jobs:
                self.assertEqual(json.loads(server.dsh_run("sample"))["reason"],"environment")
                jobs.assert_not_called()

    def test_handshake_only_once_and_never_after_replacement(self):
        self.install()
        with patch.object(d, "discover", side_effect=self.scan), patch.object(d, "probe", return_value=("v24.0.0",None)) as probe:
            runtime = d.Environment()
            runtime.check(handshake=True)
            runtime.check(handshake=True)
            self.assertEqual(probe.call_count,1)
            self.node.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                runtime.check(handshake=True)
            self.assertEqual(probe.call_count,1)

    def test_real_timeout_cleanup(self):
        import subprocess
        marker = self.root/"started"
        script = self.root/"sleep.py"
        script.write_text("import time, pathlib\npathlib.Path('started').touch()\ntime.sleep(30)")
        with self.assertRaises(subprocess.TimeoutExpired):
            d.run_probe([sys.executable, script],self.root,os.environ.copy(),1.5)
        self.assertTrue(marker.exists())

    def test_static_doctor_never_executes_and_rejects_bad_policy(self):
        import subprocess
        self.install()
        home = self.root/"data"
        home.mkdir()
        (home/"mcp-bridge-policy.json").write_text('{"secret":"do-not-echo"}')
        env = dict(os.environ, DSH_HOME=str(home), DSH_MCP_NODE=str(self.node),
                   DSH_MCP_CLI_JS=str(self.cli))
        env.pop("DSH_MCP_POLICY",None)
        p = subprocess.run([sys.executable,"-m","dsh_mcp","doctor","--json"],
                           env=env,capture_output=True,check=False)
        self.assertEqual(p.returncode,2)
        result = json.loads(p.stdout)
        self.assertIn("policy",result["errors"])
        self.assertNotIn("do-not-echo",str(result))
        self.assertNotIn(self.root.name,str(result))
        self.assertEqual(result["probe"],"not_run")
        self.assertFalse((home/"mcp-bridge-dev").exists())

    def test_store_bound_to_install_and_user(self):
        self.install()
        a = self.scan()
        self.env["USERPROFILE"] = str(self.root/"other")
        self.env["DSH_HOME"] = str(a.home)
        b = self.scan()
        self.assertNotEqual(a.namespace(), b.namespace())
        self.env["DSH_MCP_CLI_JS"] = str(self.node)
        self.assertNotEqual(b.namespace(),self.scan().namespace())


    def test_known_system_layout_and_spoofed_root(self):
        pf = self.root/"system"
        cli = pf/"DeepSeek Harness"/d.SUFFIX
        node = pf/"nodejs/node.exe"
        cli.parent.mkdir(parents=True)
        node.parent.mkdir()
        node.touch()
        cli.touch()
        (cli.parent.parent/"package.json").write_text(json.dumps({"name":"@deepseek-ai/dsh","version":"1.2.3"}))
        self.env["ProgramFiles"] = str(pf)
        self.assertFalse(self.scan().ready)
        with patch.object(d,"program_files",return_value=pf):
            snap = self.scan()
            self.assertTrue(snap.ready)
            self.assertEqual(snap.version,"1.2.3")

    def test_clean_python_reports_dependencies(self):
        import subprocess
        env = dict(os.environ)
        env.pop("PYTHONPATH",None)
        proc = subprocess.run([sys.executable,"-S","-m","dsh_mcp","doctor","--json"],
                              capture_output=True,env=env)
        report = json.loads(proc.stdout)
        self.assertIn("dependencies", report["errors"])
        self.assertIn("mcp",report["missing_packages"])

