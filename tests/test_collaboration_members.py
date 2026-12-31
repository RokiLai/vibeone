import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi import HTTPException

from vibeone.collaboration.control import Selection, Settings
from vibeone.collaboration.members import workspace
from vibeone.collaboration.lifecycle import mark_children
from vibeone.collaboration.control import router
from vibeone.engines import AgyACPManager
from types import SimpleNamespace
from vibeone.collaboration.scheduling import Job, Schedule, write_roots
from vibeone.collaboration.store import TaskStore

if __package__:
    from . import test_collaboration_control as fixtures
else:
    import test_collaboration_control as fixtures


class Members(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.CollaborationControlTests.asyncSetUp

    async def test_projects_and_reuse(self):
        other = Path(self.directory.name) / "nested"
        other.mkdir()
        ref = Selection(profile="agy", session_id="root")
        settings = Settings(**ref.model_dump(), agents=["agy2"], mode="auto",
                            members={"agy2": dict(name="Jane", role="review", workdir=str(other))})
        await self.ctrl.configure(settings)
        d = self.ctrl.current(ref)
        self.assertEqual(d.agents()[0]["name"], "Jane")
        self.release.set()
        self.agy2_mgr._ensure_session_loaded = AsyncMock()
        body = dict(agent="local/agy2", title="check", instruction="read",
                    allowed_paths=[], acceptance_criteria=[], timeout_seconds=20)
        for key in ("one", "two"):
            task = d.submit(key, body.copy())
            tid = task["task_id"]
            await d.schedule.jobs[tid].worker
            self.assertEqual(d.get(tid)["session_id"], "child_1")
            if key == "one":
                body["depends_on"] = [tid]
                with self.assertRaises(HTTPException) as raised:
                    d.submit("two", body.copy())
                self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(d.accept(tid)["status"], "completed")
        self.assertEqual(self.store.get_session("child_1")["workdir"], str(other.resolve()))
        self.agy2_mgr._send_new_session_with_recovery.assert_awaited_once()
        self.agy2_mgr._ensure_session_loaded.assert_awaited_once_with("child_1")
        mark_children(self.store, ["root"], True)
        self.assertIn("child_1", self.store.get_meta("archived_sessions"))
        mark_children(self.store, ["root"], False)
        self.assertNotIn("child_1", self.store.get_meta("archived_sessions"))
        old = d.members["agy2"]["context"]
        settings.members["agy2"].reset = True
        await self.ctrl.configure(settings)
        self.assertNotEqual(old, d.members["agy2"]["context"])
        self.assertEqual(len(self.ctrl.view(ref)["tasks"]), 2)
        manager = AgyACPManager(self.directory.name, self.store, profile="agy2")
        manager._runtimes.update(self.agy2_mgr._runtimes)
        self.agy2_mgr.get_items_page = manager.get_items_page
        routes = {r.path.split("/")[-1]: r.endpoint for r in router(lambda: True).routes}
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(collaboration=self.ctrl)))
        template = await routes["template"](req, ref)
        self.assertNotIn("context", template["agy2"])
        self.assertEqual(self.ctrl.view(ref)["template"]["agy2"]["name"], "Jane")
        items = await routes["items"](req, tid, "agy", "root")
        self.assertEqual(items["items"][-1]["text"], "CONTROL_OK")
        self.assertEqual((await routes["detach"](req, tid, ref))["session_id"], "child_1")
        self.assertIsNone(d.get(tid)["session_id"])
        self.assertIsNotNone(self.store.get_session("child_1"))
        settings.members["agy2"].workdir = "relative"
        with self.assertRaises(HTTPException):
            await self.ctrl.configure(settings)

    def test_nested_workspace_writers(self):
        base = Path(self.directory.name)
        nested = base / "nested"
        nested.mkdir()
        s = Schedule()
        s.jobs["a"] = Job("a", write_roots(base, ["nested/file"]), workdir=str(base.resolve()))
        job = Job("b", write_roots(nested, ["file"]), workdir=str(nested.resolve()))
        self.assertFalse(s.eligible(job))
        job.device_id = "other"
        self.assertTrue(s.eligible(job))
        for path in ("missing", "/missing-directory-12345", "\0"):
            with self.assertRaises(HTTPException):
                workspace(path)

    def test_existing_store_migration(self):
        path = Path(self.directory.name) / "old.db"
        db = sqlite3.connect(path)
        db.execute("""CREATE TABLE collaboration_tasks(task_id TEXT PRIMARY KEY, parent TEXT,
            request_key TEXT,payload TEXT,agent TEXT, child TEXT UNIQUE,status TEXT,
            summary TEXT,truncated INTEGER,created REAL,updated REAL,UNIQUE(parent,request_key))""")
        db.execute("INSERT INTO collaboration_tasks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   ("a", "root", "k", '{"title":"old"}', "local/agy2", "child", "completed", "ok", 0, 1, 1))
        db.commit()
        db.close()
        task = TaskStore(path, "root")
        self.addCleanup(task.db.close)
        tid = task.create("k2", '{"title":"new"}', "local/agy2")
        task.update(tid, "running", child="child")
        self.assertEqual([r["title"] for r in task.read()], ["new", "old"])
