from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest

from dsh_mcp import dashboard as dash, scheduler, sessions, scope
from dsh_mcp.policy import Policy, Denied
from ops import release


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.rules = Policy((self.root,))
        self.store = self.root / "store"

    def seed(self):
        with scheduler.journal(self.store) as db:
            for i, task in enumerate(("alpha", "beta", "outside")):
                scheduler._save(db, dict(job_id=str(i), task_id=task, cwd=str(self.root),
                    roots=[str(self.root.parent)] if i == 2 else [],
                    session_id="private", text="private", started_at=12, finished_at=15,
                    status="completed", progress=dict(usage=dict(totalTokens=123, cacheReadTokens=23) if not i else {})))
        with sessions.index(self.store) as db:
            db.execute("INSERT INTO tasks(cwd,task_id,session_id,turns,archived,updated) VALUES(?,?,?,?,?,?)",
                       (str(self.root), "alpha", "private", 2, 0, 15))

    def test_empty_does_not_create(self):
        self.assertEqual(dash.snapshot(self.store,self.rules)["jobs"], [])
        self.assertFalse(self.store.exists())

    def test_readonly_projection(self):
        self.seed()
        def files():
            return {p:p.read_bytes() for p in self.store.glob("*.sqlite")}
        before = files()
        data = dash.snapshot(self.store, self.rules)
        self.assertEqual(before, files())
        self.assertNotIn("private", json.dumps(data))
        self.assertEqual({x["task"]:x["net"] for x in data["jobs"]}, {"alpha":100,"beta":None})
        self.assertEqual(data["tasks"][0]["turns"], 2)

    def test_strict_and_scope(self):
        self.seed()
        strict = Policy((self.root,), memory_isolation="strict")
        with self.assertRaises(Denied):
            dash.snapshot(self.store, strict)
        data = dash.snapshot(self.store, strict, "alpha", self.root)
        self.assertNotIn("beta", json.dumps(data))
        self.assertEqual(len(data["jobs"]), 1)
        tag = scope.scope_id("root", str(self.root))
        self.assertFalse(dash.snapshot(self.store, strict, "alpha", self.root, tag)["jobs"])
        self.assertFalse(dash.snapshot(self.store, strict, "alpha", self.root.parent)["tasks"])

    def test_scope_before_limit_and_page(self):
        tag=scope.scope_id("a",str(self.root))
        with scheduler.journal(self.store) as db:
            for i in range(1004):
                task="one" if i<502 else "other"
                scheduler._save(db,dict(job_id=str(i),task_id=scope.key(tag,task),
                    scope_id=tag,cwd=str(self.root),progress={},started_at=i,
                    status="running" if i==0 else "completed"))
        args=dict(store=self.store,rules=self.rules,folder=self.root,tag=tag,task="one",plugin=True)
        card=dash.snapshot(**args,job="0")
        self.assertEqual([r["id"] for r in card["jobs"]],["0"])
        first=dash.snapshot(**args)
        self.assertEqual(first["jobs"][0]["id"],"0")
        self.assertTrue(first["more"]["jobs"])
        second=dash.snapshot(**args,page=1)
        self.assertEqual(len(first["jobs"]+second["jobs"]),502)
        self.assertEqual(len({r["id"] for r in first["jobs"]+second["jobs"]}),502)
        self.assertFalse(second["more"]["jobs"])
        with self.assertRaises(ValueError):
            dash.snapshot(**args,page=-1)

    def test_local_http(self):
        http,url = dash.server(lambda: {"jobs":[]})
        self.enterContext(http)
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(http.shutdown)
        auth = {"Authorization":"Bearer "+url.split("#")[1]}
        def get(path="/data", **headers):
            conn = HTTPConnection(*http.server_address, timeout=3)
            try:
                conn.request("GET", path, headers=headers)
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()
        self.assertEqual(http.server_address[0], "127.0.0.1")
        self.assertNotIn(auth["Authorization"].encode(), get("/")[1])
        self.assertEqual(get()[0],403)
        self.assertEqual(get(Host="other.test",**auth)[0],403)
        self.assertEqual(get(Origin="https://other.test",**auth)[0],403)
        self.assertEqual(get(**auth),(200,b'{"jobs": []}'))

    def test_release(self):
        for filename in ("dsh_mcp/dashboard.py","dsh_mcp/dashboard_ui.py","tests/test_m8.py"):
            self.assertIn(filename,release.FILES)
