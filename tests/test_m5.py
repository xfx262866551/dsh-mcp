"""Use disposable real repositories. Never operate on the checkout under test."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from dsh_mcp import server as bridge, worktrees as wt
from dsh_mcp.policy import Policy, Denied


class WorktreeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.repo = self.base/"项目 root"
        self.repo.mkdir()
        self.pool = self.base/"trees"
        self.pool.mkdir()
        self.git("init","-q")
        (self.repo/"shared.txt").write_text("base\n")
        self.git("add","shared.txt")
        self.git("commit","-qm","base")
        self.policy = Policy((self.repo,),"workspace-write", worktree_root=self.pool)
        for key,value in dict(POLICY=self.policy,_STORE=self.base/"store",DSH_HOME=self.base/"home",
                              _PLUGIN=False,DESKTOP_PATCH=self.base/"none").items():
            self.enterContext(patch.object(bridge,key,value))
        self.enterContext(patch.object(bridge,"_preflight"))
        self.run_dsh = self.enterContext(patch.object(bridge,"_execute_dsh",side_effect=self.write))

    def git(self,*args):
        return subprocess.check_output(["git","-c","user.email=test@example.invalid","-c","user.name=test",
            "-c","commit.gpgsign=false","-c","core.hooksPath=NUL",*args],cwd=self.repo,env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')})

    def write(self,**kw):
        root = Path(kw["cwd"])
        self.assertEqual(root.parent,self.pool)
        (root/"shared.txt").write_text(kw["task"]+"\n")
        (root/"new.txt").write_text("added\n")
        return dict(ok=True,session_id=kw["session_id"] or uuid.uuid4().hex)

    def job(self,key="one",**kw):
        opts = dict(task=key,cwd=str(self.repo),task_id=key,permission_mode="workspace-write",
                    worktree=True,verify_files=["new.txt"])
        return json.loads(bridge.dsh_run(**(opts|kw)))

    def test_parallel_and_reuse(self):
        gate = threading.Barrier(2,timeout=10)
        def simultaneous(**kw):
            gate.wait()
            return self.write(**kw)
        self.run_dsh.side_effect = simultaneous
        with ThreadPoolExecutor(max_workers=2) as executor:
            first,second = list(executor.map(self.job,["left","right"]))
        self.assertTrue(first["ok"] and second["ok"],(first,second))
        self.assertNotEqual(first["worktree"]["path"],second["worktree"]["path"])
        self.assertEqual((self.repo/"shared.txt").read_text(),"base\n")
        self.assertFalse((self.repo/"new.txt").exists())
        self.run_dsh.side_effect = self.write
        follow = self.job("left")
        self.assertEqual(first["session_id"],follow["session_id"])
        self.assertEqual(first["worktree"]["path"],follow["worktree"]["path"])
        self.assertFalse(self.job("left",worktree=False)["ok"])


    def review(self,job,approval=None):
        return wt.review(bridge._STORE,self.policy,job["job_id"],approval)

    def test_review_apply_conflict(self):
        left,right = self.job("left"),self.job("right")
        before = self.git("status","--porcelain")
        info,patch_bytes,approval = self.review(left)
        self.assertTrue(info["can_apply"],info)
        self.assertIn(b"+added",patch_bytes)
        self.assertIn(b"+left",patch_bytes)
        self.assertEqual(self.git("status","--porcelain"),before)
        self.assertEqual(self.git("diff","--cached"),b"")
        self.review(left,approval)
        with self.assertRaisesRegex(wt.TreeError,"already applied"):
            self.review(left,approval)
        self.assertEqual((self.repo/"shared.txt").read_text(),"left\n")
        self.assertEqual((self.repo/"new.txt").read_text(),"added\n")
        self.assertEqual(self.git("diff","--cached"),b"")
        self.assertTrue(self.review(right)[0]["conflict"])
        with self.assertRaises(wt.TreeError):
            self.review(right,self.review(right)[2])
        self.assertTrue(Path(right["worktree"]["path"]).is_dir())
        self.assertFalse(self.job("left")["ok"])

    def test_reject_stale_review_and_missing_tree(self):
        first=self.job()
        approval=self.review(first)[2]
        path=Path(first["worktree"]["path"])
        (path/"new.txt").write_text("changed\n")
        with self.assertRaises(wt.TreeError):
            self.review(first,approval)
        (path/".git").rename(path/"lost-link")
        follow=self.job()
        self.assertFalse(follow["ok"])
        self.assertEqual(self.run_dsh.call_count,1)
        self.assertEqual((path/"new.txt").read_text(),"changed\n")

    def test_denied_modes(self):
        for opts in (dict(permission_mode="read-only"),dict(temporary=True),dict(task_id=""),
                     dict(add_dirs=[str(self.repo)]),dict(session_id="raw"),dict(permission_mode="danger-full-access")):
            self.assertFalse(self.job(**opts)["ok"])
        with patch.object(bridge,"POLICY",Policy((self.repo,),"workspace-write")):
            self.assertFalse(self.job()["ok"])
        self.assertEqual(list(self.pool.iterdir()),[])
        self.run_dsh.assert_not_called()

    def test_failure_retains_files_and_no_apply(self):
        def fail(**kw):
            return self.write(**kw)|dict(ok=False,reason="error")
        self.run_dsh.side_effect=fail
        result=self.job()
        self.assertFalse(result["ok"])
        self.assertTrue((Path(result["worktree"]["path"])/"new.txt").exists())
        info,delta,key=self.review(result)
        self.assertFalse(info["can_apply"])
        with self.assertRaises(wt.TreeError):
            self.review(result,key)
        self.run_dsh.side_effect=self.write
        follow=self.job()
        self.assertTrue(follow["ok"])
        self.assertEqual(result["worktree"],follow["worktree"])
        with self.assertRaises(wt.TreeError):
            self.review(result)

    def test_policy_root(self):
        policy=self.base/"policy.json"
        with patch.dict(os.environ,DSH_MCP_POLICY=str(policy)):
            for pool in (self.repo,self.base,self.base/"missing",self.pool):
                policy.write_text(json.dumps(dict(roots=[str(self.repo)],max_permission="workspace-write",
                                                  worktree_root=str(pool))))
                if pool==self.pool:
                    self.assertEqual(Policy.load(self.base/"home"),self.policy)
                else:
                    with self.assertRaises(Denied):
                        Policy.load(self.base/"home")


    def test_scoped_mcp_restart_cancel_and_local_review(self):
        import sys
        import time
        from ops.m0_package import build
        from ops.m0_probe import connect, hook_scope, ROOT
        home = self.base/"home"
        home.mkdir()
        policy = home/"mcp-bridge-policy.json"
        policy.write_text(json.dumps(dict(roots=[str(self.repo)],max_permission="workspace-write",
                                          worktree_root=str(self.pool))))
        plugin=self.base/"plugin"
        build(plugin,self.base/"empty-config")
        tag=hook_scope(plugin,self.repo,"trial")
        stub=self.base/"offline.py"
        stub.write_text("""import json,sys,time
from pathlib import Path
task=sys.stdin.read()
Path('result.txt').write_text(task)
print(json.dumps(dict(type="session",sessionId="test-"+Path.cwd().name)),flush=True)
if task=="pause": time.sleep(30)
print(json.dumps(dict(type="final",reason=dict(kind="completed"),text="ok")))
""")
        env={k:v for k,v in os.environ.items() if not k.startswith(("DSH_","GIT_"))}
        env.update(DSH_HOME=str(home),DSH_MCP_NODE=sys.executable,DSH_MCP_CLI_JS=str(stub))
        cmd=[sys.executable,str(plugin/"serve.py")]
        def call(rpc,name,**args):
            msg=rpc("tools/call",dict(name=name,arguments=dict(scope_id=tag,**args)),3)
            return json.loads(msg["content"][0]["text"])
        opts=dict(cwd=str(self.repo),worktree=True,permission_mode="workspace-write",intent="new")
        with connect(cmd,self.repo,env) as rpc:
            job=call(rpc,"dsh_start_task",task_id="slow",task="pause",**opts)
            for _ in range(100):
                row=call(rpc,"dsh_get_task",job_id=job["job_id"])
                target=Path(row["worktree"]["path"])/"result.txt"
                if target.is_file():
                    break
                time.sleep(.1)
            self.assertTrue(target.is_file(),row)
            call(rpc,"dsh_get_task",job_id=job["job_id"],cancel=True)
            for _ in range(100):
                row=call(rpc,"dsh_get_task",job_id=job["job_id"])
                if row["status"]=="cancelled":
                    break
                time.sleep(.1)
            self.assertEqual(row["status"],"cancelled")
            self.assertEqual(target.read_text(),"pause")
            result=call(rpc,"dsh_run",task_id="edit",task="first",**opts)
            self.assertTrue(result["ok"],result)
        with connect(cmd,self.repo,env) as rpc:
            follow=call(rpc,"dsh_run",task_id="edit",task="second",**(opts|dict(intent="continue")))
            self.assertTrue(follow["ok"],follow)
            self.assertEqual(result["session_id"],follow["session_id"])
            self.assertEqual(result["worktree"],follow["worktree"])
        cli=[sys.executable,"-m","dsh_mcp","worktree"]
        preview=subprocess.check_output([*cli,"review",follow["job_id"]],env=env,cwd=ROOT)
        self.assertIn(b"+second",preview)
        self.assertFalse((self.repo/"result.txt").exists())
        token=preview.decode().split("Review digest ")[1].strip()
        subprocess.check_output([*cli,"apply",follow["job_id"],"--approve",token],env=env,cwd=ROOT)
        self.assertEqual((self.repo/"result.txt").read_text(),"second")


    def test_dirty_source_and_deleted_file(self):
        (self.repo/"shared.txt").write_text("unsaved\n")
        result=self.job()
        self.assertTrue(result["review"]["tracked_changes"])
        self.assertFalse(result["review"]["can_apply"])
        self.assertEqual((self.repo/"shared.txt").read_text(),"unsaved\n")
        source = Path(result["worktree"]["path"])
        (source/"shared.txt").unlink()
        (source/"binary.bin").write_bytes(b"\x00\x01\x02")
        info,delta,key=self.review(result)
        self.assertIn(b"deleted file mode",delta)
        self.assertIn(b"GIT binary patch",delta)
        with self.assertRaises(wt.TreeError):
            self.review(result,key)

    def test_same_task_cannot_race(self):
        entered = threading.Event()
        release = threading.Event()
        def hold(**kw):
            entered.set()
            release.wait(10)
            return self.write(**kw)
        self.run_dsh.side_effect=hold
        with ThreadPoolExecutor(1) as executor:
            job=executor.submit(self.job)
            try:
                self.assertTrue(entered.wait(8))
                self.assertFalse(self.job()["ok"])
            finally:
                release.set()
            self.assertTrue(job.result()["ok"])
        self.assertEqual(self.run_dsh.call_count,1)

