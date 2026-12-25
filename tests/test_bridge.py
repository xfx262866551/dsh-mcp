"""本地回归测试。用 Antigravity 配置中的 Python 运行，不发起模型请求。"""
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from dsh_mcp import server as bridge


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(bridge, "_preflight"))  # Isolated executor fixtures
        import tempfile
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(bridge, "DSH_HOME", self.root/"home"))
        policy = bridge.guard.Policy((Path.cwd().resolve(), self.root.resolve()), maximum="danger-full-access",
                                     suites=("unittest",))
        for name, value in [("POLICY", policy), ("DESKTOP_PATCH", self.root/"mock.yml"), ("FALLBACKS_FILE", self.root/"mock.json"), ("_STORE", self.root / "state"), ("DSH_CLI_JS", Path(__file__))]:
            p = patch.object(bridge, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_mock(self, **kwargs):
        def fake(**kw):
            import uuid
            return {"ok":True, "session_id":kw["session_id"] or str(uuid.uuid4())}
        with patch.object(bridge, "_execute_dsh", side_effect=fake):
            return json.loads(bridge.dsh_run("mock",**kwargs))

    def test_reuse_and_isolation(self):
        first = self.run_mock(task_id="a")
        self.assertEqual(first["session_id"],self.run_mock(task_id="a")["session_id"])
        self.assertNotEqual(first["session_id"],self.run_mock(task_id="b")["session_id"])
        self.assertNotEqual(first["session_id"],self.run_mock(task_id="a",cwd=str(self.root))["session_id"])
        self.assertFalse(self.run_mock(task_id="b",session_id=first["session_id"])["ok"])
        self.assertEqual(self.run_mock(session_id=first["session_id"])["task_id"],"a")

    def test_archive(self):
        first=self.run_mock(task_id="a")
        with bridge._index() as db:
            db.execute("UPDATE tasks SET updated=0")
        self.assertFalse(json.loads(bridge.dsh_sessions())["tasks"])
        self.assertEqual(json.loads(bridge.dsh_sessions(action="archived"))["tasks"][0]["session_id"], first["session_id"])
        for action in ["restore","archive","restore"]:
            self.assertTrue(json.loads(bridge.dsh_sessions(action=action,task_id="a"))["ok"])
        self.assertEqual(self.run_mock(task_id="a")["session_id"],first["session_id"])

    def test_handoff(self):
        sid=self.run_mock(task_id="a")["session_id"]
        with patch.object(bridge,"_execute_dsh",return_value={"ok":False,"session_id":"bad"}):
            self.assertEqual(json.loads(bridge.dsh_run("next",task_id="a",handoff_summary="old"))["retained_session_id"],sid)
        new=self.run_mock(task_id="a",handoff_summary="old")
        self.assertNotEqual(new["session_id"],sid)
        self.assertEqual(self.run_mock(task_id=new["previous_task_id"])["session_id"],sid)

    def test_legacy_and_temporary(self):
        with patch.object(bridge,"_execute_dsh",side_effect=lambda **kw: {"ok":True,"session_id":"legacy","path":bridge._LOCAL.root}):
            self.assertIsNone(json.loads(bridge.dsh_run("mock",session_id="legacy"))["path"])
            t=json.loads(bridge.dsh_run("mock",temporary=True))
            self.assertFalse(Path(t["path"]).exists())
            self.assertFalse(t["session_id"])
            self.assertFalse(json.loads(bridge.dsh_run("mock",temporary=True,task_id="a"))["ok"])

    def test_busy(self):
        with bridge._exclusive("task:" + str(Path.cwd().resolve()) + "\0a"):
            self.assertEqual(self.run_mock(task_id="a")["reason"],"busy")


    def wait_job(self,jid):
        import time
        for _ in range(250):
            item=json.loads(bridge.dsh_get_task(jid))
            if item["status"] not in bridge._ACTIVE:
                return item
            time.sleep(.025)
        self.fail("job did not settle")

    def test_dependencies_and_validation(self):
        (self.root/"ok.py").write_text("x=1")
        (self.root/"bad.json").write_text("{")
        ok=self.run_mock(cwd=str(self.root),verify_files=["ok.py"])
        self.assertTrue(ok["ok"])
        bad=self.run_mock(cwd=str(self.root),depends_on=[ok["job_id"]],verify_files=["bad.json","missing"])
        self.assertEqual(bad["reason"],"verification_failed")
        self.assertEqual(self.run_mock(depends_on=[bad["job_id"]])["reason"],"dependency_failed")

    def test_queue_and_parallel_reads(self):
        gate=threading.Event()
        enter=threading.Event()
        def fake(**kw):
            enter.set()
            gate.wait(4)
            return dict(ok=True)
        with patch.object(bridge,"_execute_dsh",side_effect=fake):
            def start(mode):
                return json.loads(bridge.dsh_start_task("x",permission_mode=mode))["job_id"]
            first=start("read-only")
            self.assertTrue(enter.wait(2))
            enter.clear()
            other=start("read-only")
            self.assertTrue(enter.wait(2))
            third=start("danger-full-access")
            self.assertEqual(json.loads(bridge.dsh_get_task(third))["status"],"queued")
            bridge.dsh_get_task(third,cancel=True)
            gate.set()
            for j in (first,other):
                self.assertEqual(self.wait_job(j)["status"],"completed")
            self.assertEqual(self.wait_job(third)["status"],"cancelled")

    def test_restart(self):
        done=self.run_mock()
        jid=done["job_id"]
        with bridge._journal() as db:
            row=bridge._read(db,jid)
            row.update(owner=[99999999,0],status="running")
            bridge._save(db,row)
        bridge._JOBS.pop(jid,None)
        self.assertEqual(json.loads(bridge.dsh_get_task(jid))["status"],"interrupted")
        self.assertEqual(self.run_mock(resume_job_id=jid)["session_id"],done["session_id"])

    def test_stream_budget(self):
        import time
        script=self.root/"fake.py"
        script.write_text("""import sys,json,time
sys.stdin.read()
print(json.dumps(dict(type='session',sessionId='test')),flush=True)
print(json.dumps(dict(type='tool_call',tool='read_file')),flush=True)
time.sleep(0.65)
print(json.dumps(dict(type='status',phase='step_end',usage=dict(inputTokens=21,outputTokens=4))),flush=True)
time.sleep(12)
""")
        with patch.object(bridge,"_resolve_node",return_value=sys.executable),patch.object(bridge,"DSH_CLI_JS",script),patch.object(bridge,"_load_desktop_model_entries",return_value=([],{})):
            jid=json.loads(bridge.dsh_start_task("x",token_budget=10))["job_id"]
            for _ in range(100):
                snap=json.loads(bridge.dsh_get_task(jid))
                if snap["progress"].get("last_tool"):
                    break
                time.sleep(.025)
            self.assertEqual(snap["status"],"running")
            self.assertEqual(snap["progress"]["last_tool"],"read_file")
            result=self.wait_job(jid)["result"]
            self.assertEqual(result["reason"],"token_budget")
            self.assertEqual(result["total_usage"]["totalTokens"],25)


    def test_suite(self):
        self.assertEqual(self.run_mock(verify_suite="unittest",permission_mode="read-only")["reason"],"invalid_suite")
        self.assertFalse(self.run_mock(cwd=str(self.root),permission_mode="danger-full-access",verify_suite="unittest")["ok"])
        f=self.root/"test_example.py"
        f.write_text("import unittest\nclass Example(unittest.TestCase):\n    def test_ok(self): self.assertEqual(1,1)\n")
        self.assertTrue(self.run_mock(cwd=str(self.root),permission_mode="danger-full-access",verify_suite="unittest")["ok"])
        f.write_text("raise RuntimeError('test failed')")
        self.assertFalse(self.run_mock(cwd=str(self.root),permission_mode="danger-full-access",verify_suite="unittest")["ok"])

    def test_local_error(self):
        retry, *_ = bridge._classify_provider_error({"error": "insufficient disk space"})
        self.assertFalse(retry, "本地磁盘空间不足不应切换服务商")

    def test_cancel_before_bind(self):
        entered = threading.Event()
        release = threading.Event()
        killed = Mock()
        proc = Mock()
        proc.poll.return_value = None

        def simulate(**kwargs):
            entered.set()
            release.wait(3)
            kwargs["on_proc"](proc)
            return {"ok": True}

        candidate = dict(provider="test", model="mock", reasoningEffort="")
        with patch.object(bridge, "_run_once", simulate), patch.object(
            bridge, "_kill_process_tree", killed
        ), patch.object(bridge, "_build_candidates", return_value=([candidate], candidate)):
            start = set(threading.enumerate())
            job = json.loads(bridge.dsh_start_task("mock"))["job_id"]
            try:
                self.assertTrue(entered.wait(2))
                bridge.dsh_get_task(job, cancel=True)
            finally:
                release.set()
                for thread in set(threading.enumerate()) - start:
                    thread.join(3)
            self.assertTrue(killed.called or proc.kill.called or proc.terminate.called,
                            "取消后绑定的模拟进程没有被终止")

    def test_worker_error(self):
        done = threading.Event()
        original = threading.Thread.run

        def observe(thread):
            try:
                original(thread)
            finally:
                done.set()

        with patch.object(bridge, "_build_candidates", side_effect=ValueError("mock")), patch.object(
            threading.Thread, "run", observe
        ), patch.object(threading, "excepthook", lambda args: None):
            job = json.loads(bridge.dsh_start_task("mock"))["job_id"]
            self.assertTrue(done.wait(2))
            self.assertEqual(json.loads(bridge.dsh_get_task(job))["status"], "failed")


if __name__ == "__main__":
    unittest.main()
