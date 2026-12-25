"""M1 scope, concurrency, interruption and cancellation checks."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from dsh_mcp import server as bridge
from dsh_mcp.scope import scope_id
from ops.m0_probe import connect, hook_scope
from ops.m0_package import build


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(bridge, "_preflight"))  # Isolated executor fixtures
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.enterContext(patch.object(bridge, "DSH_HOME", self.root/"home"))
        self.cwd=str(self.root)
        self.tag=scope_id("root",self.cwd)
        self.other=scope_id("other",self.cwd)
        self.calls=[]
        for name,value in [("POLICY",bridge.guard.Policy((self.root.resolve(),))),("_STORE",self.root/"state"),("_PLUGIN",True),
                           ("_execute_dsh",self.execute)]:
            patcher=patch.object(bridge,name,value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def execute(self,**kw):
        self.calls.append(kw["session_id"])
        return dict(ok=True,session_id=kw["session_id"] or uuid.uuid4().hex)

    def send(self,key="api",intent="new",**extra):
        args=dict(task="synthetic",task_id=key,intent=intent,cwd=self.cwd,scope_id=self.tag)
        return json.loads(bridge.dsh_run(**(args|extra)))

    def test_binding_and_filters(self):
        first=self.send()
        for turn in [2,3]:
            result=self.send(intent="continue")
            self.assertEqual(result["session_id"],first["session_id"])
            self.assertEqual(result["turns"],turn)
        self.assertEqual(len(json.loads(bridge.dsh_jobs(scope_id=self.tag))["jobs"]),3)
        self.assertEqual(len({first["session_id"],self.send("web")["session_id"],
                              self.send(scope_id=self.other)["session_id"]}),3)
        sessions=json.loads(bridge.dsh_sessions(self.cwd,scope_id=self.tag))["tasks"]
        self.assertEqual({x["task_id"] for x in sessions},{"api","web"})
        self.assertFalse(json.loads(bridge.dsh_get_task(first["job_id"],True,scope_id=self.other))["ok"])
        self.assertEqual(len(json.loads(bridge.dsh_jobs(scope_id=self.other))["jobs"]),1)

    def test_refuse_ambiguous_or_mixed(self):
        first=self.send()
        for override in [dict(scope_id=""),dict(scope_id="malformed"),dict(cwd=str(self.root.parent)),
                         dict(key=""),dict(key="typo",intent="continue"),dict(intent=""),
                         dict(key="api"),dict(session_id=first["session_id"]),dict(temporary=True),
                         dict(scope_id=self.other,key="",intent="resume",resume_job_id=first["job_id"])]:
            self.assertFalse(self.send(**override)["ok"],override)
        self.assertEqual(self.calls,[""])
        self.assertFalse(json.loads(bridge.dsh_sessions(self.cwd))["ok"])
        self.assertFalse(json.loads(bridge.dsh_jobs())["ok"])

    def test_scoped_rotation_archive(self):
        old=self.send()
        rotated=self.send(intent="continue",handoff_summary="context")
        self.assertNotEqual(old["session_id"],rotated["session_id"])
        archived=json.loads(bridge.dsh_sessions(self.cwd,"archived",scope_id=self.tag))["tasks"]
        self.assertEqual([x["task_id"] for x in archived],[rotated["previous_task_id"]])
        key=archived[0]["task_id"]
        self.assertFalse(self.send(key,"continue")["ok"])
        self.assertTrue(json.loads(bridge.dsh_sessions(self.cwd,"restore",key,scope_id=self.tag))["ok"])
        self.assertEqual(self.send(key,"continue")["session_id"],old["session_id"])

    def test_temporary(self):
        for _ in range(10):
            self.assertFalse(self.send("","",temporary=True)["session_id"])
        self.assertFalse(json.loads(bridge.dsh_sessions(self.cwd,scope_id=self.tag))["tasks"])

    def test_cancel_and_duplicate(self):
        entered=threading.Event()
        release=threading.Event()
        def blocked(**kw):
            entered.set()
            release.wait(4)
            return self.execute(**kw)
        with patch.object(bridge,"_execute_dsh",blocked):
            jid=json.loads(bridge.dsh_start_task("first",cwd=self.cwd,task_id="api",
                                                 scope_id=self.tag,intent="new"))["job_id"]
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.send()["reason"],"busy")
                bridge.dsh_get_task(jid,True,scope_id=self.tag)
            finally:
                release.set()
            for _ in range(100):
                if json.loads(bridge.dsh_get_task(jid,scope_id=self.tag))["status"]=="cancelled":
                    break
                time.sleep(.03)
            self.assertEqual(json.loads(bridge.dsh_get_task(jid,scope_id=self.tag))["status"],"cancelled")
            self.assertEqual(len(self.calls),1)

    def test_real_process_interruption(self):
        plugin=self.root/"bundle"
        build(plugin,self.root/"new-config.json")
        scope=hook_scope(plugin,self.root,"restart")
        stub=self.root/"fixture.py"
        stub.write_text("""import sys,time,json
from pathlib import Path
instruction=sys.stdin.read().strip()
if "--session-id" not in sys.argv:
    Path("writes").open("a").write("one\\n")
    print(json.dumps(dict(type="session",sessionId="saved-session")),flush=True)
    time.sleep(1.5)
else:
    assert sys.argv[sys.argv.index("--session-id")+1]=="saved-session"
    assert "new-inspection" in instruction and "original-write" not in instruction
    print(json.dumps(dict(type="final",reason=dict(kind="completed"),sessionId="saved-session",text="ok")))
""")
        env=dict({k:v for k,v in os.environ.items() if k!="DSH_MCP_POLICY"},DSH_HOME=str(self.root/"home"),DSH_MCP_NODE=sys.executable,
                 DSH_MCP_CLI_JS=str(stub),DSH_MCP_FALLBACKS=str(self.root/"empty.json"))
        cmd=[sys.executable,str(plugin/"serve.py")]
        def call(rpc,name,**kwargs):
            msg=rpc("tools/call",dict(name=name,arguments=dict(scope_id=scope,**kwargs)),2)
            return json.loads(msg["content"][0]["text"])
        with connect(cmd,self.root,env) as rpc:
            jid=call(rpc,"dsh_start_task",cwd=self.cwd,task="original-write",task_id="work",intent="new")["job_id"]
            for _ in range(80):
                snap=call(rpc,"dsh_get_task",job_id=jid)
                if snap.get("session_id"):
                    break
                time.sleep(.025)
            self.assertEqual(snap["session_id"],"saved-session")
            self.assertEqual(snap["status"],"running")
            # Terminate only the isolated test server created by this context manager.
            rpc.process.kill()
            rpc.process.wait(timeout=5)
        with connect(cmd,self.root,env) as rpc:
            for _ in range(120):
                prior=call(rpc,"dsh_get_task",job_id=jid)
                if prior["status"]=="interrupted":
                    break
                time.sleep(.04)
            self.assertEqual(prior["status"],"interrupted")
            args=dict(cwd=self.cwd,task="new-inspection",resume_job_id=jid)
            self.assertEqual(call(rpc,"dsh_run",**args)["reason"],"confirmation_required")
            self.assertEqual(call(rpc,"dsh_run",cwd=self.cwd,task="next",task_id="work",
                                  intent="continue")["reason"],"confirmation_required")
            self.assertEqual((self.root/"writes").read_text(),"one\n")
            self.assertTrue(call(rpc,"dsh_run",intent="resume",**args)["ok"])
            self.assertFalse(call(rpc,"dsh_run",intent="resume",**args)["ok"])
            self.assertEqual((self.root/"writes").read_text(),"one\n")

