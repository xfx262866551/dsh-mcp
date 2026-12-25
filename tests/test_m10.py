import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import yaml
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from dsh_mcp import scope,sessions
from ops.m0_package import build
from ops.m0_probe import connect, TOOLS, PLUGIN_TOOLS
from ops.m7_trial import caller,make_home


class Goals(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        plugin=self.root/"plugin"
        build(plugin,self.root/"no-registration")
        self.cmd=[sys.executable,str(plugin/"serve.py")]
        self.home=make_home(self.root,"home",self.root,1,dict(memory_isolation="strict"))
        stub=self.root/"offline.py"
        stub.write_text("""import json,sys,uuid,time
from pathlib import Path
text=sys.stdin.read()
sid=sys.argv[sys.argv.index('--session-id')+1] if '--session-id' in sys.argv else uuid.uuid4().hex
with Path('calls').open('a') as f:
    print(sid,file=f)
print(json.dumps(dict(type='session',sessionId=sid)),flush=True)
time.sleep(.3)
print(json.dumps(dict(type='status',phase='step_end',usage=dict(inputTokens=12,outputTokens=4))))
print(json.dumps(dict(type='final',reason=dict(kind='completed'),sessionId=sid,text='done')))
""")
        self.env=dict({k:v for k,v in os.environ.items() if not k.startswith("DSH_")},
                      DSH_HOME=str(self.home),DSH_MCP_NODE=sys.executable,DSH_MCP_CLI_JS=str(stub))
        self.tag=scope.scope_id("chat",str(self.root))
        self.other=scope.scope_id("other",str(self.root))
        self.sel=dict(cwd=str(self.root),scope_id=self.tag)

    def test_discovery_and_legacy(self):
        skill=self.root/".agents/skills/example"
        skill.mkdir(parents=True)
        (skill/"SKILL.md").write_text("never expose instructions")
        with connect(self.cmd,self.root,dict(self.env,DSH_MCP_CAPABILITIES="1")) as rpc:
            call=caller(rpc)
            ready=call("dsh_ready",**self.sel)
            self.assertTrue(ready.get("ok"),ready)
            self.assertIn("example",ready["skills"])
            self.assertNotIn("never expose",str(ready))
            self.assertEqual(ready["model_count"],1)
            self.assertFalse(call("dsh_ready",cwd=str(self.root),scope_id="bad")["ok"])
            self.assertFalse((self.root/"calls").exists())
        with connect(self.cmd,self.root,dict(self.env,DSH_MCP_DELEGATION="0")) as rpc:
            self.assertEqual({t["name"] for t in rpc("tools/list",{},2)["tools"]},TOOLS)

    def test_parallel_follow_and_replay(self):
        plan=dict(self.sel,goal="read sources",parallel_goals=["check tests","check docs"],
                  request_id="issue-1",token_budget=30001)
        with connect(self.cmd,self.root,self.env) as rpc:
            call=caller(rpc)
            self.assertEqual({t["name"] for t in rpc("tools/list",{},2)["tools"]},PLUGIN_TOOLS)
            result=call("dsh_delegate",**plan,wait_seconds=0)
            self.assertTrue(result["pending"],result)
            run=result["run_id"]
            self.assertEqual(call("dsh_follow",scope_id=self.other,run_id=run)["reason"],"unknown_run")
            self.assertEqual(call("dsh_delegate",**dict(plan,goal="changed"))["reason"],"request_conflict")
            replay=call("dsh_delegate",**plan)
            self.assertEqual(replay["outcome"],"completed",replay)
            self.assertEqual(sum(j["budget"] for j in replay["jobs"]),30001)
            self.assertEqual(len({j["task_id"] for j in replay["jobs"]}),3)
            self.assertEqual(replay["reported_non_cached_tokens"],48)
            self.assertNotIn("session_id",json.dumps(replay))
            self.assertTrue(all(j["text"]=="done" for j in replay["jobs"]))
            first=replay["jobs"][0]
            args=dict(self.sel,continue_from=first["job_id"],goal="follow up",verify_files=["offline.py"])
            self.assertFalse(call("dsh_delegate",**dict(args,scope_id=self.other))["ok"])
            last=call("dsh_delegate",**args)["jobs"][0]
            self.assertEqual(last["turns"],2)
            self.assertEqual(last["verification"],"passed")
            self.assertEqual(last["task_id"],first["task_id"])
            self.assertEqual(call("dsh_delegate",**dict(args,goal="stale"))["reason"],"conflict")
        with connect(self.cmd,self.root,self.env) as rpc:
            replay=caller(rpc)("dsh_delegate",**plan)
            self.assertEqual(replay["run_id"],run)
            self.assertFalse(replay["jobs"][0]["result_available"])
            self.assertEqual(replay["jobs"][0]["next"],"inspect_artifacts")
        ids=(self.root/"calls").read_text().splitlines()
        self.assertEqual(len(ids),4)
        self.assertEqual(len(set(ids)),3)
        for path in self.home.rglob("jobs.sqlite"):
            self.assertNotIn(b"read sources",path.read_bytes())

    def test_policy_and_failed_verification(self):
        with connect(self.cmd,self.root,self.env) as rpc:
            call=caller(rpc)
            for bad in (dict(write=True),dict(parallel_goals=["x","y","z"]),dict(token_budget=-1),
                        dict(wait_seconds=-1),dict(max_repairs=1),dict(strategy="unsupported"),
                        dict(parallel_goals=["dup","dup"]),dict(scope_id="bad")):
                res=call("dsh_delegate",goal="check",**dict(self.sel,**bad))
                self.assertFalse(res["ok"],res)
            self.assertFalse((self.root/"calls").exists())
            result=call("dsh_delegate",goal="check",verify_files=["missing.py"],**self.sel)
            self.assertEqual(result["outcome"],"needs_review",result)
            self.assertEqual(result["jobs"][0]["verification"],"failed")
            self.assertEqual(result["jobs"][0]["next"],"review_checks")

    def test_economy_and_authorized_edits(self):
        patch=self.home/"profiles/desktop/cordis.patch.yml"
        entries=yaml.safe_load(patch.read_text())
        providers=entries[0]["config"]["providers"]
        providers["local"]["models"].append(dict(id="light",name="light"))
        providers["elsewhere"]=dict(models=[dict(id="other")])
        patch.write_text(yaml.safe_dump(entries))
        policy=self.home/"mcp-bridge-policy.json"
        policy.write_text(json.dumps(dict(roots=[str(self.root)],max_permission="workspace-write",
            providers=["local","elsewhere"])))
        prices=[dict(provider=p,model=m,input_per_million=cost,output_per_million=cost)
                for p,m,cost in (("local","local",3),("local","light",1),("elsewhere","other",0))]
        (self.home/"mcp-prices.json").write_text(json.dumps(dict(currency="USD",models=prices)))
        with connect(self.cmd,self.root,self.env) as rpc:
            call=caller(rpc)
            cheap=call("dsh_delegate",goal="review",**self.sel)["jobs"][0]
            self.assertEqual(cheap["model"],"light")
            self.assertEqual(cheap["routing"]["selection"],"lowest_estimated_cost")
            edited=call("dsh_delegate",goal="edit",write=True,verify_files=["offline.py"],**self.sel)["jobs"][0]
            self.assertEqual(edited["model"],"local")
            self.assertEqual(edited["verification"],"passed")
            self.assertEqual(edited["attempts"],1)

    def test_concurrent_first_session(self):
        gate=Barrier(4)
        def open_first(i):
            gate.wait()
            with sessions.index(self.root/"store") as db:
                db.execute("SELECT session_root FROM tasks")
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(open_first,range(4)))
