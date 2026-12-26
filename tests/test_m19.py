"""Offline permission, directory, runtime and cross-review regression."""
import json
import os
import sys
import subprocess
from unittest.mock import patch
import unittest
from dsh_mcp import policy, runtime_config
from tests import test_m18

class Controls(unittest.TestCase):
    setUp = test_m18.DualAssistants.setUp
    start = test_m18.DualAssistants.start

    def save(self, **cfg):
        runtime_config.save(self.home, cfg, policy.Policy.load(self.home))

    def test_permissions(self):
        path = self.home/"mcp-bridge-policy.json"
        rules = json.loads(path.read_text())
        rules["max_permission"] = "danger-full-access"
        path.write_text(json.dumps(rules))
        self.save(permission_mode="read-only", superagent=True)
        call = self.start(False)
        ready = call("dsh_ready", **self.sel)
        self.assertEqual(ready["effective_permission"], "read-only")
        self.assertFalse(call("dsh_delegate", goal="no", write=True, **self.sel)["ok"])
        self.assertFalse((self.repo/"dsh-called").exists())

    def test_directory(self):
        self.save(follow_host_cwd=True)
        call = self.start(False)
        from dsh_mcp.scope import scope_id
        self.assertTrue(call("dsh_ready", **self.request)["ok"])
        wrong = dict(cwd=str(self.base),scope_id=scope_id("chat",str(self.base)),executor="codex")
        self.assertFalse(call("dsh_ready", **wrong)["ok"])

    def test_session(self):
        self.save(session_mode="compat", context_compact_mode="auto")
        call=self.start(False)
        ready = call("dsh_ready",**self.sel)
        self.assertEqual(ready["isolation"],"strict")
        self.assertEqual(ready["compaction"],"auto")
        self.assertGreater(ready["context_compact_tokens"],0)


    def test_direct_and_cross_review(self):
        self.save(permission_mode="read-only",agent_preset="ptc")
        call=self.start(False)
        job=call("dsh_delegate",goal="analyse",**self.sel)["jobs"][0]
        self.assertEqual(job["text"], "dsh result")
        self.assertFalse((self.base/"reviews").exists())
        self.assertFalse(call("dsh_delegate",goal="review",continue_from=job["job_id"],**self.request)["ok"])
        review=call("dsh_delegate",goal="review "+job["text"],request_id="review1",**self.request)
        self.assertEqual(review["outcome"],"completed")
        self.assertEqual(review["jobs"][0]["executor"],"codex")
        self.assertEqual((self.base/"reviews").read_text().splitlines(),["codex"])

    def test_modes_and_hot_reload(self):
        policy_path=self.home/"mcp-bridge-policy.json"
        raw=json.loads(policy_path.read_text())
        raw.update(max_permission="workspace-write", memory_isolation="compat")
        policy_path.write_text(json.dumps(raw))
        # Record only the test command's tool choice, never its configuration.
        self.dsh.write_text(self.dsh.read_text().replace('"private-dsh"', '"session-"+mode').replace('goal=sys.stdin.read()', """
args=sys.argv
patch=Path(args[args.index('--patch')+1]).read_text(encoding='utf8')
mode=args[args.index('--permission-mode')+1]
import yaml
flags={item["id"]:item.get("disabled") for item in yaml.safe_load(patch)}
assert flags['tool-registry-native'] != flags['tool-registry-ptc']
Path('mode').write_text(mode+' '+str(not flags['tool-registry-ptc']))
goal=sys.stdin.read()
"""))
        self.save(permission_mode="danger-full-access",superagent=True,agent_preset="ptc")
        call=self.start(False)
        ready=call("dsh_ready",**self.sel)
        self.assertFalse(ready['superagent'])
        self.assertEqual(ready['effective_permission'],'workspace-write')
        first=call("dsh_delegate",goal="write",write=True,**self.sel)
        self.assertEqual(first.get("outcome"),"completed",first)
        self.assertEqual((self.repo/"mode").read_text(),"workspace-write True")
        self.save(permission_mode="read-only",session_mode="strict",agent_preset="native")
        self.assertFalse(call("dsh_run",task="direct",intent="new",task_id="deny",permission_mode="workspace-write",**self.sel)["ok"])
        self.assertEqual(call("dsh_jobs",**self.sel)["reason"],"memory_isolation_denied")
        second=call("dsh_delegate",goal="inspect",**self.sel)
        self.assertEqual(second.get("outcome"),"completed",second)
        self.assertEqual((self.repo/"mode").read_text(),"read-only False")
        self.save(agent_preset="creator")
        self.assertEqual(call("dsh_ready",**self.sel)["reason"],"unsupported_preset")
        self.assertEqual(call("dsh_delegate",goal="unsupported",**self.sel)["reason"],"unsupported_preset")

    def test_superagent_does_not_start_a_second_assistant(self):
        path = self.home/"mcp-bridge-policy.json"
        rules = json.loads(path.read_text())
        rules["max_permission"] = "danger-full-access"
        path.write_text(json.dumps(rules))
        self.save(permission_mode="danger-full-access", superagent=True)
        self.dsh.write_text(self.dsh.read_text().replace('Path("dsh-called").touch()',
            'Path("dsh-called").write_text(sys.argv[sys.argv.index("--permission-mode")+1])'))
        call = self.start(False)
        self.assertTrue(call("dsh_ready", **self.sel)["superagent"])
        result = call("dsh_delegate", goal="authorized", write=True, **self.sel)
        self.assertEqual(result["outcome"], "completed")
        self.assertEqual((self.repo/"dsh-called").read_text(), "danger-full-access")
        self.assertFalse((self.base/"reviews").exists())

    def test_corrupt_config_fails_closed(self):
        runtime_config.config_path(self.home).write_text("{bad")
        active=runtime_config.live_policy(self.home)
        self.assertEqual(active.maximum,"read-only")
        self.assertEqual(active.memory_isolation,"strict")

    def test_manual_roots_and_policy_floors(self):
        original=policy.Policy((self.repo,),maximum="read-only",memory_isolation="strict",
                               context_compact_mode="require",context_compact_tokens=4096)
        active=runtime_config.effective_policy(original,dict(permission_mode="danger-full-access",
            session_mode="compat",context_compact_mode="auto",superagent=True))
        self.assertTrue(active.contains(self.repo))
        self.assertFalse(active.contains(self.base))
        self.assertEqual(active,original)

    def test_plugin_launch_requires_host_scope(self):
        from dsh_mcp import scope
        self.save(follow_host_cwd=True)
        data = self.base/"plugin-state"
        env = dict(PLUGIN_DATA=str(data), PLUGIN_ROOT=str(self.plugin))
        real_connect = test_m18.connect
        with patch.dict(os.environ, env):
            with patch.object(test_m18, "connect", side_effect=lambda cmd, cwd, e, caps:
                    real_connect(cmd, self.plugin, e, caps)):
                call = self.start(False)
            self.assertFalse(call("dsh_ready", **self.request)["ok"])
            event = dict(hook_event_name="UserPromptSubmit", session_id="root", cwd=str(self.repo))
            subprocess.run([sys.executable,str(self.plugin/"context.py")],
                           input=json.dumps(event).encode(),capture_output=True,check=True)
            self.assertTrue(call("dsh_ready", **self.request)["ok"])
            self.assertTrue(call("dsh_ready", **self.sel)["ok"])
            wrong = dict(self.request, scope_id=scope.scope_id("other",str(self.repo)))
            self.assertFalse(call("dsh_ready", **wrong)["ok"])
            outside = dict(cwd=str(self.base),scope_id=scope.scope_id("root",str(self.base)))
            self.assertFalse(call("dsh_ready", **outside)["ok"])
            result = call("dsh_delegate", goal="review", **self.request)
            self.assertEqual(result.get("outcome"), "completed", result)
            job = result["jobs"][0]
            view = self.rpc("tools/call",dict(name="dsh_panel",arguments=dict(self.sel,task_id=job["task_id"])),88)
            self.assertEqual(call("dsh_view",code=view["_meta"]["viewCode"])["jobs"][0]["executor"],"codex")
            proof, = data.rglob("*.bound")
            os.utime(proof,(1,1))
            self.assertFalse(call("dsh_ready", **self.request)["ok"])
