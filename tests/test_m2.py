"""Local safety policy, cleanup, reporting and permission regression tests."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml
from dsh_mcp import server as b
from dsh_mcp.policy import Policy, Denied, scrub, add_usage, progress


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(b, "_preflight"))  # Isolated executor fixtures
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.enterContext(patch.object(b, "DSH_HOME", self.base/"home"))
        self.cwd=self.base/"project"
        self.cwd.mkdir()
        self.cfg=self.base/"profile.yml"
        self.fake="sk-"+"syntheticFakeValue"*2
        self.entries=[dict(id="agent-default-model",config={"provider":"chosen","model":"a"}),
                      dict(id="llm-pi-ai",config={"providers":{
                          name:dict(models=[dict(id="a")],apiKeyEnv="M2_FAKE_API_KEY")
                          for name in ("chosen","other","denied")}})]
        self.save()
        self.script=self.base/"fixture.py"
        self.script.write_text("raise SystemExit(1)")
        self.policy=Policy((self.cwd,))
        for name,value in [("POLICY",self.policy),("_STORE",self.base/"state"),
                           ("DESKTOP_PATCH",self.cfg),("FALLBACKS_FILE",self.base/"none"),
                           ("DSH_CLI_JS",self.script),("_resolve_node",lambda:sys.executable),
                           ("_COOLDOWN",{})]:
            obj=patch.object(b,name,value)
            obj.start()
            self.addCleanup(obj.stop)
        env=patch.dict(os.environ,{"M2_FAKE_API_KEY":self.fake})
        env.start()
        self.addCleanup(env.stop)

    def save(self):
        self.cfg.write_text(yaml.safe_dump(self.entries))

    def call(self,**opts):
        return json.loads(b.dsh_run(**({"task":"test","cwd":str(self.cwd)}|opts)))

    def test_file_policy(self):
        cfg=self.base/"config.json"
        with patch.dict(os.environ,{"DSH_MCP_POLICY":str(cfg)}):
            for bad in ["invalid","{}",'{"roots":["."]}', '{"roots":[],"roots":[]}',json.dumps(
                    {"roots":[str(self.cwd)],"allow_desktop":"true"})]:
                cfg.write_text(bad)
                with self.assertRaises(Denied):
                    Policy.load(self.base)
            cfg.write_text(json.dumps(dict(roots=[str(self.cwd)],providers=["chosen"],
                    max_permission="danger-full-access",allow_desktop=True,verify_suites=["unittest"])))
            policy=Policy.load(self.base)
            with patch.object(b,"POLICY",policy),patch.object(b,"_execute_dsh",return_value={"ok":True}) as run:
                self.assertTrue(self.call(permission_mode="danger-full-access",enable_windows_mcp=True)["ok"])
                self.assertFalse(self.call(permission_mode="danger-full-access",verify_suite="pytest")["ok"])
                self.assertEqual(run.call_count,1)

    def test_denied_before_launch(self):
        sibling=self.base/"project-other"
        sibling.mkdir()
        with patch.object(b,"_execute_dsh") as run,patch.object(b,"_acceptance") as suite:
            for bad in [dict(permission_mode="workspace-write"),dict(permission_mode="danger-full-access"),
                        dict(cwd=str(sibling)),dict(add_dirs=[str(self.cwd/"..")]),
                        dict(enable_windows_mcp=True),dict(verify_suite="unittest"),
                        dict(verify_suite="cmd"),dict(enable_plugin_manager=True),
                        dict(provider="other"),dict(verify_files=["../profile.yml"])]:
                self.assertFalse(self.call(**bad)["ok"],bad)
            self.assertFalse(json.loads(b.dsh_start_task("bad",cwd=str(sibling)))["ok"])
            self.assertFalse(json.loads(b.dsh_sessions(str(sibling)))["ok"])
            self.assertFalse(json.loads(b.dsh_jobs(str(sibling)))["ok"])
            run.assert_not_called()
            suite.assert_not_called()

    def test_restricted_fallback(self):
        policy=Policy((self.cwd,),providers=("chosen","other"))
        with patch.object(b,"POLICY",policy),patch.object(b,"_run_once",return_value={
                "ok":False,"error":"HTTP 429","reason":"error"}) as run:
            result=self.call()
            self.assertEqual([x["provider"] for x in result["attempts"]],["chosen","other"])
            self.assertEqual(run.call_count,2)
            self.assertNotIn("denied",b.dsh_list_models())
        with patch.object(b,"POLICY",Policy((self.cwd,),providers=("other",))):
            self.assertEqual(self.call()["reason"],"policy_denied")

    def test_patch_excludes_secrets(self):
        self.entries[1]["config"]["providers"]["other"]["apiKey"]=self.fake
        self.save()
        path,_=b._build_temp_patch(provider="chosen")
        try:
            content=Path(path).read_text(encoding="utf8")
            self.assertNotIn(self.fake,content)
            self.assertNotIn("other",content)
            self.assertIn("apiKeyEnv",content)
        finally:
            Path(path).unlink()
        self.entries[1]["config"]["providers"]["chosen"]["apiKey"]=self.fake
        self.save()
        with patch.object(b.tempfile,"mkstemp") as create:
            with self.assertRaises(Denied):
                b._build_temp_patch(provider="chosen")
            create.assert_not_called()
        self.cfg.write_text("bad: [ "+self.fake)
        self.assertNotIn(self.fake,b.dsh_list_models())

    def test_diagnostics_and_failure(self):
        self.script.write_text("""import sys,json,os
sys.stdin.read()
secret=os.environ["M2_FAKE_API_KEY"]
print("Authorization: Bearer "+secret,file=sys.stderr)
print(json.dumps(dict(type="final",text=secret,reason=dict(kind="error",error=dict(message="API_KEY="+secret)))))
sys.exit(1)
""")
        with patch.object(b.tempfile,"tempdir",str(self.base)):
            res=self.call(task=self.fake,auto_fallback=False)
            self.assertFalse(res["ok"])
            self.assertNotIn(self.fake,json.dumps(res)+b.dsh_get_task(res["job_id"])+b.dsh_jobs())
            self.assertIn("[REDACTED]",res["diagnostics"])
            self.assertFalse(list(self.base.glob("dsh_mcp_patch_*")))
        self.assertNotIn("madeup1234",scrub('{"password":"madeup1234"}'))
        with patch.object(b,"_run_once",side_effect=ValueError(self.fake)):
            self.assertNotIn(self.fake,json.dumps(self.call()))

    def test_timeout_and_cancel_cleanup(self):
        self.script.write_text("""import sys,json,time,os
sys.stdin.read()
print(json.dumps(dict(type="text",text=os.environ["M2_FAKE_API_KEY"])),flush=True)
print(json.dumps(dict(type="tool_call",tool="waiting")),flush=True)
time.sleep(30)
""")
        original=b._stream
        def short(proc,task,timeout,provider,model):
            return original(proc,task,0.7,provider,model)
        with patch.object(b.tempfile,"tempdir",str(self.base)):
            with patch.object(b,"_stream",short):
                res=self.call()
                self.assertEqual(res["reason"],"timeout")
                self.assertNotIn(self.fake,json.dumps(res))
            self.assertFalse(list(self.base.glob("dsh_mcp_patch_*")))
            jid=json.loads(b.dsh_start_task(self.fake,cwd=str(self.cwd)))["job_id"]
            for _ in range(120):
                if "waiting" in b.dsh_get_task(jid):
                    break
                time.sleep(.03)
            self.assertIn("waiting",b.dsh_get_task(jid))
            self.assertTrue(list(self.base.glob("dsh_mcp_patch_*")))
            self.assertNotIn(self.fake,b.dsh_get_task(jid,True))
            for _ in range(160):
                final=json.loads(b.dsh_get_task(jid))
                if final["status"]=="cancelled":
                    break
                time.sleep(.03)
            self.assertEqual(final["status"],"cancelled")
            self.assertNotIn(self.fake,json.dumps(final))
            self.assertFalse(list(self.base.glob("dsh_mcp_patch_*")))

    def test_unregistered_credentials(self):
        for sample in ("Authorization: Bearer madeup1234", "Basic madeup1234",
                       "secret=madeup1234", "https://example.invalid/?key=madeup1234"):
            self.assertNotIn("madeup1234",scrub(sample))

    def test_usage(self):
        p=progress()
        add_usage(p,None)
        self.assertIsNone(p["usage"]["totalTokens"])
        self.assertEqual(p["usage_status"],"unknown")
        add_usage(p,{"inputTokens":2,"outputTokens":3})
        self.assertEqual(p["usage_status"],"partial")
        self.assertEqual(p["usage"]["totalTokens"],5)
        zero=progress()
        add_usage(zero,{"totalTokens":0})
        self.assertEqual(zero["usage_status"],"reported")
        self.assertEqual(zero["usage"]["totalTokens"],0)
        self.assertIsNone(zero["usage"]["inputTokens"])

    def test_project_suite_output(self):
        (self.cwd/"test_fake.py").write_text('import os\nraise RuntimeError(os.environ["M2_FAKE_API_KEY"])')
        with patch.object(b,"POLICY",Policy((self.cwd,),maximum="danger-full-access",suites=("unittest",))),patch.object(
                b,"_execute_dsh",return_value={"ok":True}):
            result=self.call(permission_mode="danger-full-access",verify_suite="unittest")
            self.assertEqual(result["reason"],"verification_failed")
            self.assertFalse(result["verification"][0]["ok"])
            self.assertNotIn(self.fake,json.dumps(result))
            self.assertIn("[REDACTED]",result["verification"][0]["tail"])

