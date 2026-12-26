"""Session history integration against temporary bridge stores only."""
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from dsh_mcp import dashboard, events, history, interactions, panel, panel_ui, scheduler, scope, server as b, sessions
from dsh_mcp.policy import Policy


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.root / "store"
        self.cwd = str(self.root)
        self.policy = Policy((self.root,))
        for key, value in {"_STORE": self.store, "DSH_HOME": self.root, "POLICY": self.policy,
                           "DESKTOP_PATCH": self.root/"fake.yml", "FALLBACKS_FILE": self.root/"fake.json",
                           "DSH_CLI_JS": Path(__file__)}.items():
            self.enterContext(patch.object(b, key, value))
        self.enterContext(patch.object(b, "_preflight"))
        self.execute = self.enterContext(patch.object(b, "_execute_dsh"))
        self.execute.return_value = {"ok": True, "session_id": "first"}
        self.job = self.run_task(task_id="example")["job_id"]

    def run_task(self, **kwargs):
        return json.loads(b.dsh_run("mock", cwd=self.cwd, **kwargs))

    def rows(self):
        return dashboard.snapshot(self.store, self.policy)["tasks"]

    def change(self, action, rows=None, **extra):
        body = dict(action=action, confirmed=True, phrase="永久删除",
                    refs=[r["ref"] for r in (self.rows() if rows is None else rows)])
        body.update(extra)
        return history.apply(self.store, self.policy, body)

    def logfile(self, sid="first"):
        path = self.store/"sessions"/history._project(self.cwd)/sid/"session.v4.jsonl.zstd"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"mock")
        return path

    def test_trash_blocks_restore_and_resume(self):
        original = self.rows()
        self.assertTrue(self.change("trash")["ok"])
        self.assertEqual(self.change("trash", original)["errors"], ["stale"])
        self.assertEqual(self.rows()[0]["status"], "trashed")
        for action in ["list", "archived"]:
            self.assertFalse(json.loads(b.dsh_sessions(self.cwd, action))["tasks"])
        self.assertFalse(json.loads(b.dsh_sessions(self.cwd, "restore", "example"))["ok"])
        for kw in [dict(task_id="example"), dict(session_id="first"), dict(resume_job_id=self.job)]:
            self.assertEqual(self.run_task(**kw)["reason"], "session_removed")
        self.assertEqual(self.execute.call_count, 1)
        self.assertTrue(self.change("recover")["ok"])
        self.assertEqual(self.rows()[0]["status"], "archived")
        self.assertTrue(self.change("restore")["ok"])
        self.assertTrue(self.run_task(task_id="example")["ok"])

    def test_confirm_and_protect(self):
        with self.assertRaises(ValueError):
            self.change("trash", confirmed=False)
        self.assertEqual(self.change("purge")["errors"], ["protected"])
        with sessions.exclusive(self.store, "task:" + self.cwd + "\0example"):
            self.assertEqual(self.change("trash")["errors"], ["busy"])
        with scheduler.journal(self.store) as db:
            job = scheduler._read(db, self.job)
            job.update(status="queued", owner=scheduler._OWNER)
            scheduler._save(db, job)
        self.assertEqual(self.change("trash")["errors"], ["busy"])

    def test_rotated_purge_preserves_sibling_and_native(self):
        old = self.logfile()
        native = self.root/"sessions"/"native"
        native.parent.mkdir()
        native.write_bytes(b"native")
        self.execute.return_value = {"ok": True, "session_id": "second"}
        newer = self.run_task(task_id="example", handoff_summary="rotate")
        other = self.logfile("second")
        self.assertTrue(self.change("trash", [r for r in self.rows() if r["status"] == "archived"])["ok"])
        trash = [r for r in self.rows() if r["status"] == "trashed"]
        with self.assertRaises(ValueError):
            self.change("purge", trash, phrase="")
        self.assertEqual(self.change("purge", trash)["deleted_bytes"], 4)
        self.assertFalse(old.exists())
        self.assertEqual(other.read_bytes(), b"mock")
        self.assertEqual(native.read_bytes(), b"native")
        self.assertEqual(self.run_task(session_id="first")["reason"], "session_removed")
        self.assertEqual(json.loads(b.dsh_get_task(self.job))["reason"], "unknown_job")
        self.assertEqual(json.loads(b.dsh_get_task(newer["job_id"]))["status"], "completed")
        with sessions.index(self.store) as db:
            for table in ["tasks", "bindings", "task_context"]:
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 1)
            self.assertFalse(db.execute("SELECT 1 FROM events WHERE job_id=?", (self.job,)).fetchone())
        self.assertEqual(events.append_event(self.store, job_id=self.job)["reason"], "session_removed")

    def test_busy_interaction_and_cleanup(self):
        with sessions.index(self.store) as db:
            db.execute("""INSERT INTO interactions(interaction_id,kind,status,scope_id,cwd,job_id,task_id,
                       created_at,expires_at) VALUES('ask','approval','pending','',?,?,'example',0,?)""",
                       (self.cwd, self.job, time.time()+100))
        self.assertEqual(self.change("trash")["errors"], ["busy"])
        with sessions.index(self.store) as db:
            db.execute("UPDATE interactions SET status='denied'")
        self.assertTrue(self.change("trash")["ok"])
        self.assertTrue(self.change("purge")["ok"])
        with sessions.index(self.store) as db:
            self.assertFalse(db.execute("SELECT * FROM interactions").fetchall())

    def test_expired_jobs_keep_exact_event_ownership(self):
        with scheduler.journal(self.store) as queue:
            history.expire_jobs(queue, time.time()+1)
        with sessions.index(self.store) as db:
            self.assertTrue(db.execute("SELECT 1 FROM events WHERE job_id=?", (self.job,)).fetchone())
        self.assertTrue(self.change("trash")["ok"])
        self.assertTrue(self.change("purge")["ok"])
        with sessions.index(self.store) as db:
            self.assertFalse(db.execute("SELECT 1 FROM events WHERE job_id=?", (self.job,)).fetchone())

    def test_file_error_and_retry(self):
        path = self.logfile()
        unknown = path.with_name("notes.md")
        unknown.touch()
        self.change("trash")
        self.assertEqual(self.change("purge")["errors"], ["unknown_file"])
        unknown.unlink()
        with patch.object(Path, "unlink", side_effect=PermissionError):
            self.assertEqual(self.change("purge")["errors"], ["unavailable"])
        self.assertEqual(self.rows()[0]["status"], "purging")
        self.assertFalse(self.change("recover")["ok"])
        self.assertTrue(self.change("purge")["ok"])
        self.assertFalse(path.exists())
        self.assertFalse(self.rows())
        late = interactions.create_interaction(self.store, "approval", "", self.cwd, self.job, "example", "late")
        self.assertFalse(late["ok"])

    def test_unsafe_root_and_external_binding(self):
        with sessions.index(self.store) as db:
            db.execute("UPDATE tasks SET managed=0")
        self.assertNotIn("ref", self.rows()[0])
        with sessions.index(self.store) as db:
            db.execute("UPDATE tasks SET managed=1, session_root=?", (str(self.root/"sessions"),))
        self.assertTrue(self.change("trash")["ok"])
        self.assertEqual(self.change("purge")["errors"], ["unsafe_path"])

    def test_cross_scope_records_are_protected(self):
        events.append_event(self.store, job_id=self.job, scope_id="different", kind="interaction_pending")
        self.assertTrue(self.change("trash")["ok"])
        self.assertEqual(self.change("purge")["errors"], ["protected"])

    def test_batch_policy_and_link(self):
        path = self.logfile()
        os.link(path, self.root/"linked")
        self.execute.return_value = {"ok": True, "session_id": "second"}
        self.run_task(task_id="second")
        self.assertEqual(self.change("trash")["changed"], 2)
        self.assertEqual(self.change("purge"), dict(ok=False, changed=1, errors=["unsafe_path"], deleted_bytes=0))
        self.assertTrue(path.exists())
        stale = self.rows()
        self.policy = Policy((self.root/"elsewhere",))
        self.assertEqual(self.change("purge", stale)["errors"], ["stale"])

    def test_plugin_history_transport(self):
        from tests.test_m9 import PluginApps, connect, CAPS
        host = PluginApps()
        self.addCleanup(host.doCleanups)
        host.setUp()
        with connect(host.cmd, host.root, host.env, CAPS) as rpc:
            def call(name, **args):
                return rpc("tools/call", dict(name=name, arguments=args), 6)
            def data(name, **args):
                return json.loads(call(name, **args)["content"][0]["text"])
            code = call("dsh_panel", **host.sel)["_meta"]["viewCode"]
            self.assertTrue(data("dsh_run", **host.sel, task="mock", intent="new")["ok"])
            for action in ("trash", "recover", "trash", "purge"):
                ref = data("dsh_view", code=code)["tasks"][0]["ref"]
                body = dict(action=action, refs=[ref], confirmed=True, phrase="永久删除")
                out = data("dsh_control", code=code, job_id="", action="history",
                           instructions=json.dumps(body), confirmed=True)
                self.assertTrue(out["ok"], out)
            self.assertEqual(data("dsh_view", code=code)["tasks"], [])

    def test_views_bound_to_scope(self):
        tag = scope.scope_id("one", self.cwd)
        self.execute.return_value = {"ok": True, "session_id": "scoped"}
        self.assertTrue(self.run_task(scope_id=tag, task_id="example", intent="new")["ok"])
        views = panel.Views(b)
        code = views.create(self.cwd, tag, "example")
        second = views.create(self.cwd, scope.scope_id("two", self.cwd), "example")
        ref = views.read(code)["tasks"][0]["ref"]
        body = dict(action="trash", confirmed=True, refs=[ref])
        self.assertFalse(views.history_change(second, body)["ok"])
        self.assertFalse(views.history_change("", body)["ok"])
        self.assertTrue(views.history_change(code, body)["ok"])
        self.assertEqual(views.read(code)["tasks"][0]["status"], "trashed")
        self.assertNotIn("fetch(", panel_ui.render(False))
        with patch.object(b, "POLICY", replace(self.policy, memory_isolation="strict")):
            with self.assertRaises(b.guard.Denied):
                views.history_change("", body)
