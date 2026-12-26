"""Packaged MCP integration with offline executables. Never call an account."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from dsh_mcp import codex_worker, dashboard, policy, scheduler, scope
from ops.m0_package import build
from ops.m0_probe import connect
from ops.m7_trial import caller, make_home
from tests.test_m9 import CAPS


FAKE = r"""
import json,os,sys,time
from pathlib import Path
log = Path(__file__).with_name("reviews")
request = json.loads(sys.stdin.buffer.read().decode().split("\n",1)[1])
assert not Path("evidence.txt").exists()
assert "DSH_HOME" not in os.environ
assert "BRIDGE_TEST_SECRET" not in os.environ
assert "--ephemeral" in sys.argv and "read-only" in sys.argv and "--ignore-user-config" in sys.argv
assert "--no-subagents" in sys.argv and "shell_tool" in sys.argv and "hooks" in sys.argv
with log.open("a") as stream: print("codex",file=stream)
def send(**kw): print(json.dumps(kw),flush=True)
goal=request["goal"]
send(type="thread.started",thread_id="never-publish-thread")
send(type="turn.started")
if goal=="hang": time.sleep(30)
if goal=="bad": print("raw-untrusted-text");sys.exit()
if goal=="fail": send(type="turn.failed",error={"message":"hidden-output"});sys.exit()
if goal=="no-output": send(type="turn.completed");sys.exit()
if goal=="evidence": assert request["files"]==[dict(name="evidence.txt",text="合成内容")]
send(type="item.completed",item=dict(type="agent_message",text="codex result"))
if goal=="partial": sys.exit()
send(type="turn.completed",usage=dict(input_tokens=30,cached_input_tokens=12,output_tokens=5))
if goal=="exit": sys.exit(9)
"""

# Intercept only the foreign executable at the packaged server boundary.
LAUNCH = """
import sys,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
os.environ["DSH_MCP_PLUGIN_MODE"]="1"
from dsh_mcp import codex_worker
cmd=codex_worker.command
codex_worker.executable=lambda: Path(sys.argv[2]) if Path(sys.argv[2]).exists() else None
codex_worker.command=lambda path,folder: [sys.executable,str(path),*cmd(path,folder)[1:]]
from dsh_mcp.server import mcp
mcp.run(transport="stdio")
"""


class DualAssistants(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.base/"project"
        self.repo.mkdir()
        self.plugin = self.base/"plugin"
        build(self.plugin, self.base/"empty")
        self.home = make_home(self.base,"home",self.repo,1,dict(memory_isolation="strict"))
        self.fake = self.base/"fake.py"
        self.fake.write_text(FAKE,encoding="utf8")
        self.dsh = self.base/"dsh.py"
        self.dsh.write_text("""import sys,json,time
from pathlib import Path
goal=sys.stdin.read()
Path("dsh-called").touch()
if "slow" in goal: time.sleep(2)
print(json.dumps(dict(type="session",sessionId="private-dsh")))
print(json.dumps(dict(type="final",reason=dict(kind="completed"),sessionId="private-dsh",text="dsh result")))
""")
        self.sel = dict(cwd=str(self.repo), scope_id=scope.scope_id("root",str(self.repo)))
        self.request = dict(self.sel, executor="codex")

    def start(self, offline=True):
        env = {k:v for k,v in os.environ.items() if not k.startswith("DSH_")}
        env.update(DSH_HOME=str(self.home), DSH_MCP_NODE=sys.executable,
                   DSH_MCP_CLI_JS=str(self.base/"absent" if offline else self.dsh),
                   BRIDGE_TEST_SECRET="not-for-the-child")
        cmd = [sys.executable,"-c", LAUNCH,str(self.plugin),str(self.fake)]
        self.rpc = self.enterContext(connect(cmd,self.repo,env,CAPS))
        return caller(self.rpc)

    def test_direct_without_dsh_and_panel(self):
        (self.home/"profiles/desktop/cordis.patch.yml").unlink()
        (self.repo/"evidence.txt").write_text("合成内容",encoding="utf8")
        call = self.start()
        self.assertTrue(call("dsh_ready",**self.request)["ok"])
        self.assertFalse(call("dsh_ready",**self.sel)["ok"])
        plan = dict(self.request,goal="evidence",review_files=["evidence.txt"],verify_files=["evidence.txt"],
                    request_id="stable",token_budget=20)
        result = call("dsh_delegate",**plan)
        self.assertEqual(result.get("outcome"),"completed",result)
        job = result["jobs"][0]
        self.assertEqual(job["executor"],"codex")
        self.assertEqual(job["verification"],"passed")
        self.assertEqual(job["attempts"],1)
        self.assertEqual(job["tokens"],23)
        self.assertTrue(job["budget_exceeded"])
        self.assertEqual(job["text"],"codex result")
        self.assertNotIn("never-publish-thread",str(result))
        self.assertEqual(call("dsh_delegate",**plan)["run_id"],result["run_id"])
        self.assertEqual(call("dsh_delegate",**dict(plan,goal="changed"))["reason"],"request_conflict")
        self.assertEqual((self.base/"reviews").read_text().splitlines(),["codex"])
        self.assertFalse((self.repo/"dsh-called").exists())
        self.assertFalse(call("dsh_sessions",**self.sel)["tasks"])
        view = self.rpc("tools/call", dict(name="dsh_panel",arguments=dict(self.sel,task_id=job["task_id"])),80)
        data = call("dsh_view",code=view["_meta"]["viewCode"])
        self.assertEqual(data["jobs"][0]["executor"],"codex")
        self.assertEqual(data["jobs"][0]["result_summary"], "")
        with scheduler.journal(next(self.home.rglob("jobs.sqlite")).parent) as db:
            row = json.loads(db.execute("SELECT data FROM jobs").fetchone()[0])
            self.assertNotIn("result_summary", row)
        self.assertFalse(data["tasks"])
        page = call("dsh_read_events",**self.sel, run_id=result["run_id"])
        self.assertIn("progress", [e["kind"] for e in page["events"]])
        self.assertNotIn("codex result",str(page))
        self.assertFalse(call("dsh_follow",run_id=result["run_id"],scope_id=scope.scope_id("other",str(self.repo)))["ok"])

    def test_codex_summary_only_in_originating_compatible_panel(self):
        path = self.home / "mcp-bridge-policy.json"
        rules = json.loads(path.read_text())
        rules["memory_isolation"] = "compat"
        path.write_text(json.dumps(rules))
        call = self.start()
        job = call("dsh_delegate", goal="review", **self.request)["jobs"][0]

        def panel_summary():
            view = self.rpc("tools/call", dict(name="dsh_panel", arguments=dict(
                self.sel, task_id=job["task_id"])), 80)
            data = call("dsh_view", code=view["_meta"]["viewCode"])
            return data["jobs"][0]["result_summary"]

        self.assertEqual(panel_summary(), "codex result")
        store = next(self.home.rglob("jobs.sqlite")).parent
        with scheduler.journal(store) as db:
            row = json.loads(db.execute("SELECT data FROM jobs").fetchone()[0])
            self.assertNotIn("result_summary", row)
            self.assertNotIn("codex result", str(row))
            row["result_summary"] = "legacy summary"
            scheduler._save(db, row)
        standalone = dashboard.snapshot(store, policy.Policy.load(self.home), job["task_id"],
                                        self.repo, self.sel["scope_id"])
        self.assertEqual(standalone["jobs"][0]["result_summary"], "")
        self.assertEqual(panel_summary(), "codex result")
        call = self.start()
        self.assertEqual(panel_summary(), "")

    def test_dsh_without_codex(self):
        self.fake.unlink()
        call = self.start(False)
        self.assertEqual(call("dsh_ready",**self.request)["reason"],"codex_unavailable")
        self.assertFalse(call("dsh_delegate",goal="review",**self.request)["ok"])
        self.assertFalse((self.repo/"dsh-called").exists())
        result = call("dsh_delegate",goal="review",**self.sel)
        self.assertEqual(result["jobs"][0]["text"],"dsh result")
        self.assertEqual(result["executor"],"dsh")

    def test_queue_isolation_and_continuation(self):
        path = self.home/"mcp-bridge-policy.json"
        rules = json.loads(path.read_text())
        rules["max_permission"] = "workspace-write"
        path.write_text(json.dumps(rules))
        call = self.start(False)
        first = call("dsh_delegate",goal="slow",write=True,request_id="both",wait_seconds=0,**self.sel)
        self.assertTrue(first.get("pending"), first)
        second = call("dsh_delegate",goal="slow",request_id="both",wait_seconds=0,**self.request)
        self.assertNotEqual(first["run_id"],second["run_id"])
        self.assertEqual(second["jobs"][0]["status"],"queued")
        self.assertFalse((self.base/"reviews").exists())
        job = call("dsh_follow",run_id=second["run_id"],scope_id=self.sel["scope_id"])["jobs"][0]
        self.assertEqual(job["status"],"completed")
        self.assertFalse(call("dsh_delegate",goal="again",continue_from=job["job_id"],**self.sel)["ok"])
        self.assertFalse(call("dsh_delegate",goal="again",continue_from=first["jobs"][0]["job_id"],**self.request)["ok"])
        self.assertEqual(len(call("dsh_sessions",**self.sel)["tasks"]),1)
        view = self.rpc("tools/call", dict(name="dsh_panel", arguments=dict(self.sel, task_id=first["jobs"][0]["task_id"])), 10)
        code = view["_meta"]["viewCode"]
        for action in ("trash", "purge"):
            ref = call("dsh_view", code=code)["tasks"][0]["ref"]
            body = dict(action=action, refs=[ref], confirmed=True, phrase="永久删除")
            response = call("dsh_control", code=code, job_id="", action="history",
                            instructions=json.dumps(body), confirmed=True)
            self.assertTrue(response["ok"], response)
        self.assertFalse(call("dsh_sessions", **self.sel)["tasks"])
        remaining = call("dsh_follow", run_id=second["run_id"], scope_id=self.sel["scope_id"])
        self.assertEqual(remaining["jobs"][0]["text"], "codex result")

    def test_unsupported_and_scope_fail_closed(self):
        call = self.start()
        for arg in (dict(write=True),dict(max_repairs=1),dict(strategy="economy"),dict(executor="other"),
                    dict(scope_id="bad"),dict(cwd=str(self.base),scope_id=scope.scope_id("root",str(self.base)))):
            self.assertFalse(call("dsh_delegate",goal="read",**dict(self.request,**arg))["ok"])
        for name in ["../fake.py",".env",str(self.fake),"missing"]:
            reply = call("dsh_delegate",goal="inspect",review_files=[name],**self.request)
            self.assertEqual(reply["jobs"][0]["reason"],"codex_input_denied")
        self.assertFalse((self.base/"reviews").exists())

    def test_failure_never_falls_back(self):
        call = self.start(False)
        for goal,reason in [("bad","codex_stream_error"),("fail","codex_turn_failed"),("exit","codex_exit_error"),
                            ("partial","codex_incomplete"),("no-output","codex_incomplete")]:
            result = call("dsh_delegate",goal=goal,**self.request)
            self.assertEqual(result["jobs"][0]["reason"],reason,result)
            self.assertEqual(result["outcome"],"needs_review")
            self.assertNotIn("hidden-output",str(result))
        self.assertFalse((self.repo/"dsh-called").exists())

    def test_cancel_and_follow(self):
        call = self.start()
        reply = call("dsh_delegate",goal="hang",wait_seconds=1,**self.request)
        job = reply["jobs"][0]
        self.assertEqual(job["status"],"running")
        call("dsh_get_task",job_id=job["job_id"],task_id=job["task_id"],scope_id=self.sel["scope_id"],cancel=True)
        final = call("dsh_follow",run_id=reply["run_id"],scope_id=self.sel["scope_id"])
        self.assertEqual(final["jobs"][0]["status"],"cancelled")

    def test_restricted_provider_requires_local_opt_in(self):
        path = self.home/"mcp-bridge-policy.json"
        rules = json.loads(path.read_text())
        rules["providers"] = ["only-dsh"]
        path.write_text(json.dumps(rules))
        call = self.start()
        self.assertEqual(call("dsh_ready", **self.request)["reason"], "codex_requires_local_opt_in")
        self.assertFalse(call("dsh_delegate", goal="review", **self.request)["ok"])
        self.assertFalse((self.base/"reviews").exists())

    def test_file_boundaries(self):
        for filename, data in [("large", b"x"*(codex_worker.MAX_INPUT+1)),
                               ("binary", b"abc\x00"), ("config", b"Bearer "+b"a"*18)]:
            (self.repo/filename).write_bytes(data)
            with self.assertRaises(policy.Denied):
                codex_worker.prompt(str(self.repo), "review", [filename])

    def test_codex_result_is_ephemeral_after_restart(self):
        call = self.start()
        first = call("dsh_delegate",goal="ephemeral",**self.request)
        self.assertEqual(first["outcome"],"completed")
        other = self.start()
        after = other("dsh_follow",scope_id=self.sel["scope_id"],run_id=first["run_id"])
        self.assertEqual(after["outcome"],"needs_review")
        self.assertFalse(after["jobs"][0]["result_available"])
        self.assertEqual((self.base/"reviews").read_text().splitlines(),["codex"])

    def test_timeout(self):
        command = codex_worker.command
        with patch.object(codex_worker, "executable", return_value=self.fake), patch.object(
                codex_worker, "command", side_effect=lambda p,d:[sys.executable,str(p),*command(p,d)[1:]]):
            result = codex_worker.run(self.fake, str(self.repo), "hang", [], policy.progress(),
                                      lambda p:None, lambda p:None, lambda:False, time.monotonic()+.7,0)
        self.assertEqual(result["reason"],"timeout")
