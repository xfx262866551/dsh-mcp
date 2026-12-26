"""M0 simulated host scenarios and real MCP stdio handshake."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ops.m0_package import build, SOURCE
from ops.m0_probe import probe


class PluginChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.cfg=self.root/"mcp_config.json"
        self.bundle=self.root/"plugin with spaces"

    def test_plugin_and_standalone(self):
        self.assertEqual(build(self.bundle,self.cfg),"bundled")
        self.assertEqual(probe(self.bundle),dict(plugin_tools=12,standalone_tools=6,
                                                 submissions=1,jobs=1,executions=1))

    def test_manual_config(self):
        for i,(name, command) in enumerate([("dsh",["custom"]), ("alias",["-m","dsh_mcp","serve"]),
                                             ("local",["dsh_mcp_server.py"])]):
            cfg={"mcpServers":{name:{"command":"python","args":command}}}
            self.cfg.write_text(json.dumps(cfg))
            dest=self.root/str(i)
            self.assertEqual(build(dest,self.cfg),"skills-only")
            self.assertEqual({x.name for x in dest.iterdir()},{"plugin.json","skills","bundle_version.json"})
            self.assertEqual(json.loads(self.cfg.read_text()),cfg)

    def test_existing_bundled_and_module_commands(self):
        for i,entry in enumerate((dict(command="python",args=["-m","dsh_mcp"]),
                dict(command="python",args=["C:/plugins/dsh-delegate/serve.py"]),
                dict(command="uvx",args=["dsh-mcp"]))):
            self.cfg.write_text(json.dumps({"mcpServers":{"custom":entry}}))
            self.assertEqual(build(self.root/f"existing{i}",self.cfg),"skills-only")

    def test_invalid_and_rebuild(self):
        for bad in ("{", "[]", '{"mcpServers":null}'):
            self.cfg.write_text(bad)
            with self.assertRaises(ValueError):
                build(self.bundle,self.cfg)
            self.assertFalse(self.bundle.exists())
        self.cfg.write_text('{"mcpServers": {}}')
        build(self.bundle,self.cfg)
        with self.assertRaises(FileExistsError):
            build(self.bundle,self.cfg)

    def test_bundle_version_and_upgrade_keeps_user_files(self):
        self.cfg.write_text('{"mcpServers": {}}')
        self.assertEqual(build(self.bundle,self.cfg),"bundled")
        version=json.loads((self.bundle/"bundle_version.json").read_text(encoding="utf8"))
        self.assertEqual(set(version),{"dsh_mcp_version","plugin_version"})
        self.assertEqual(version["plugin_version"],"0.10.0")
        self.assertTrue(version["dsh_mcp_version"])
        (self.bundle/"user-note.txt").write_text("keep me",encoding="utf8")
        (self.bundle/"skills"/"user-skill.txt").write_text("drop me",encoding="utf8")
        with self.assertRaises(FileExistsError):
            build(self.bundle,self.cfg)
        self.assertEqual(build(self.bundle,self.cfg,upgrade=True),"bundled")
        self.assertEqual((self.bundle/"user-note.txt").read_text(encoding="utf8"),"keep me")
        self.assertFalse((self.bundle/"skills"/"user-skill.txt").exists())
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".")],[])

    def test_upgrade_refuses_foreign_directory(self):
        other=self.root/"foreign"
        other.mkdir()
        (other/"note.txt").write_text("keep",encoding="utf8")
        with self.assertRaises(ValueError):
            build(other,self.root/"none",upgrade=True)
        self.assertEqual((other/"note.txt").read_text(encoding="utf8"),"keep")
        self.assertFalse((other/"plugin.json").exists())

    def hook(self,event="UserPromptSubmit",session="R-secret",cwd=r"E:\scope-test",**extra):
        data=dict(hook_event_name=event,session_id=session,cwd=cwd,prompt="prompt-secret",**extra)
        entry=json.loads((SOURCE/"hooks.json").read_text())["hooks"][event][0]
        args=[a.replace("${PLUGIN_ROOT}",str(SOURCE)) for a in entry["args"]]
        p=subprocess.run([entry["command"],*args],input=json.dumps(data),text=True,
                         capture_output=True,cwd=self.root,timeout=8,check=True)
        self.assertFalse(p.stderr)
        self.assertNotIn("secret",p.stdout)
        self.assertNotIn("scope-test",p.stdout)
        return json.loads(p.stdout or "{}").get("additional_context","")

    def test_session_matrix(self):
        start=self.hook("SessionStart")
        main=self.hook("UserPromptSubmit")
        self.assertRegex(main,r"scope [0-9a-f]{24}")
        self.assertTrue(start.startswith(main))
        self.assertEqual(main,self.hook(cwd="e:/scope-test/"))
        self.assertEqual(main,self.hook(agent_id="child"))
        self.assertNotEqual(main,self.hook(session="fresh-root"))
        self.assertNotEqual(main,self.hook(cwd=r"E:\other"))
        self.assertFalse(list(self.root.iterdir()))

    def test_missing_scope(self):
        for fields in [dict(session=""),dict(session=None),dict(cwd="../relative"),dict(cwd="")]:
            self.assertIn("explicit",self.hook(**fields))

    def test_tool_payload(self):
        data=dict(tool_use_id="secret",tool_name="mcp_dsh_dsh_start_task",
                  tool_input={"task":"secret"},tool_result="secret")
        self.assertFalse(self.hook("PreToolUse",**data))
        self.assertIn("explicit",self.hook("PostToolUse",**data))
        data["tool_input"]["task_id"]="secret"
        self.assertFalse(self.hook("PostToolUse",**data))
        data.update(tool_input={},tool_name="other")
        self.assertFalse(self.hook("PostToolUse",**data))

