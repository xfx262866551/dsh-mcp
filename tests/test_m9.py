import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from dsh_mcp import panel, scope
from dsh_mcp.panel_ui import render
from ops.m0_package import build
from ops.m0_probe import connect, TOOLS

CAPS = {"extensions":{"io.modelcontextprotocol/ui":{"mimeTypes":["text/html;profile=mcp-app"]},
                      "com.google.antigravity/ui":{"entrypoints":["aux_pane","global"]}}}


class PluginApps(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        plugin = self.root/"plugin"
        build(plugin,self.root/"none")
        self.cmd = [sys.executable,str(plugin/"serve.py")]
        stub = self.root/"offline.py"
        stub.write_text("""import json,sys,time
text=sys.stdin.read()
sid="test-only-session"
print(json.dumps(dict(type="session",sessionId=sid)),flush=True)
if "slow-job" in text:
    time.sleep(15)
print(json.dumps(dict(type="final",reason=dict(kind="completed"),sessionId=sid,text="hidden-output")))
""")
        cfg = self.root/"policy.json"
        cfg.write_text(json.dumps(dict(roots=[str(self.root)],memory_isolation="strict")))
        self.env = dict(os.environ,DSH_MCP_POLICY=str(cfg),DSH_HOME=str(self.root/"home"),
                        DSH_MCP_NODE=sys.executable,DSH_MCP_CLI_JS=str(stub))
        self.sel = dict(cwd=str(self.root),scope_id=scope.scope_id("a",str(self.root)),task_id="one")

    def test_ui_negotiation_and_resources(self):
        with connect(self.cmd,self.root,self.env,CAPS) as rpc:
            tools = {t["name"]:t for t in rpc("tools/list",{},2)["tools"]}
            self.assertTrue((TOOLS | panel.TOOLS).issubset(tools))
            meta = tools["dsh_panel"]["_meta"]
            self.assertEqual(meta["ui"]["resourceUri"],panel.BOARD)
            self.assertEqual([e["type"] for e in meta["com.google.antigravity/ui"]["entrypoints"]],
                             ["aux_pane","global"])
            self.assertEqual(tools["dsh_control"]["_meta"]["ui"]["visibility"],["app"])
            self.assertNotIn("com.google.antigravity/ui",tools["dsh_progress"]["_meta"])
            for uri in (panel.BOARD,panel.CARD):
                res = rpc("resources/read",dict(uri=uri),3)["contents"][0]
                self.assertEqual(res["mimeType"],"text/html;profile=mcp-app")
                self.assertIn("ui/initialize",res["text"])
                self.assertNotIn("fetch(",res["text"])
                self.assertNotIn("sessionStorage",res["text"])
            manual=rpc("tools/call",dict(name="dsh_panel",arguments={}),4)
            self.assertNotIn("viewCode",manual.get("_meta",{}))

    def test_scoped_actions(self):
        with connect(self.cmd,self.root,self.env,CAPS) as rpc:
            def raw(name,**args):
                return rpc("tools/call",dict(name=name,arguments=args),5)
            def call(name,**args):
                return json.loads(raw(name,**args)["content"][0]["text"])
            def view(code):
                return call("dsh_view",code=code)
            def wait(jid, statuses):
                for _ in range(100):
                    job=call("dsh_get_task",job_id=jid,task_id="one",scope_id=self.sel["scope_id"])
                    if job.get("status") in statuses:
                        return job
                    time.sleep(.05)
                self.fail("Job did not reach expected state")
            self.assertTrue(raw("dsh_panel",**dict(self.sel,task_id=""))["_meta"]["denied"])
            self.assertTrue(raw("dsh_panel",**dict(self.sel,scope_id="invalid"))["_meta"]["denied"])
            self.assertFalse(view("expired")["ok"])
            code=raw("dsh_panel",**self.sel)["_meta"]["viewCode"]
            other=raw("dsh_panel",**dict(self.sel,scope_id=scope.scope_id("b",str(self.root))))["_meta"]["viewCode"]
            job=call("dsh_run",**self.sel,task="synthetic",intent="new")
            self.assertTrue(job.get("ok"),job)
            jid=job["job_id"]
            card=raw("dsh_progress",**self.sel,job_id=jid)["_meta"]["viewCode"]
            data=view(card)
            self.assertEqual(data["jobs"][0]["actions"],["continue"])
            self.assertEqual(data["tasks"],[])
            for value in ("hidden-output","test-only-session","synthetic",str(self.root)):
                self.assertNotIn(value,str(data))
            self.assertEqual(view(other)["jobs"],[])
            self.assertEqual(view(other)["tasks"],[])
            args=dict(job_id=jid,action="continue",instructions="slow-job",code=code,confirmed=True)
            for update in (dict(code=other),dict(confirmed=False),dict(instructions=""),dict(action="retry")):
                self.assertFalse(call("dsh_control",**dict(args,**update))["ok"])
            result=call("dsh_control",**args)
            self.assertTrue(result.get("ok"),result)
            next_id=result["job_id"]
            wait(next_id,{"running"})
            self.assertFalse(call("dsh_control",**args)["ok"])
            self.assertEqual(len(view(card)["jobs"]),1)
            self.assertEqual(view(card)["jobs"][0]["actions"],[])
            self.assertFalse(call("dsh_control",code=card,job_id=next_id,action="cancel",confirmed=True)["ok"])
            time.sleep(.45)
            self.assertTrue(call("dsh_control",code=code,job_id=next_id,action="cancel",confirmed=True)["ok"])
            wait(next_id,{"cancelled"})
            again=call("dsh_control",code=code,job_id=next_id,action="retry",confirmed=True,instructions="inspect")
            self.assertTrue(again["ok"],again)
            wait(again["job_id"],{"completed"})
            self.assertFalse(call("dsh_control",code=code,job_id=next_id,action="retry",confirmed=True,instructions="inspect")["ok"])

    def test_strict_temporary_poll_and_cancel(self):
        with connect(self.cmd,self.root,self.env,CAPS) as rpc:
            def call(name,**args):
                args.setdefault("scope_id", self.sel["scope_id"])
                res=rpc("tools/call",dict(name=name,arguments=args),8)
                return json.loads(res["content"][0]["text"])
            result=call("dsh_start_task",cwd=str(self.root),temporary=True,task="slow-job")
            jid=result["job_id"]
            self.assertEqual(result["task_id"],jid)
            for wrong in ("", "other"):
                self.assertEqual(call("dsh_get_task",job_id=jid,task_id=wrong,cancel=True)["reason"],
                                 "memory_isolation_denied")
            self.assertEqual(call("dsh_get_task",job_id=jid,task_id=jid,
                scope_id=scope.scope_id("b",str(self.root)))["reason"],"unknown_job")
            self.assertEqual(call("dsh_jobs",task_id=jid)["jobs"][0]["task_id"],jid)
            poll=dict(job_id=jid,task_id=jid)
            self.assertIn(call("dsh_get_task",**poll)["status"],("running","queued"))
            call("dsh_get_task",**poll,cancel=True)
            for _ in range(100):
                snap=call("dsh_get_task",**poll)
                if snap["status"]=="cancelled":
                    break
                time.sleep(.05)
            self.assertEqual(snap["status"],"cancelled")
            self.assertNotIn("session_id",json.dumps(snap))
            self.assertEqual(call("dsh_sessions",cwd=str(self.root))["tasks"],[])

    def test_short_path_scope(self):
        with connect(self.cmd,self.root,self.env,CAPS) as rpc:
            short=str(Path(tempfile.gettempdir())/self.root.name)
            sel=dict(self.sel,cwd=short,scope_id=scope.scope_id("a",short))
            code=rpc("tools/call",dict(name="dsh_panel",arguments=sel),6)["_meta"]["viewCode"]
            msg=rpc("tools/call",dict(name="dsh_view",arguments=dict(code=code)),7)
            self.assertEqual(json.loads(msg["content"][0]["text"])["jobs"],[])

    def test_guardrails(self):
        base=dict(status="completed",session_id="x",permission="read-only",approval="never")
        for extra in (dict(permission="workspace-write"),dict(desktop=True),dict(temporary=True),
                      dict(worktree=True),dict(session_id=None),dict(capabilities={"plugins":["demo"]})):
            self.assertEqual(panel.actions(dict(base,**extra)),[])
        views=panel.Views(None)
        with patch.object(views,"check"):
            views.keys["old"]=(0,None,None,None,None)
            with self.assertRaises(ValueError):
                views.lookup("old")
