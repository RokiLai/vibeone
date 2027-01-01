import asyncio
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from vibeone import config, session_auto_archive as archive
from vibeone.engines.acp import AgyACPManager
from vibeone.engines.codex import CodexAppServerManager
from vibeone.store import SessionStore


class ArchiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = SessionStore(self.root / "test.db")
        self.db = self.store._conn
        self.addCleanup(self.db.close)
        self.mgr = AgyACPManager(str(self.root), self.store)
        self.mgr.broadcast = AsyncMock()
        self.profile = self.mgr.current_profile
        self.now = time.time()
        today = datetime.fromtimestamp(self.now).replace(hour=0, minute=0, second=0, microsecond=0)
        self.first_kept = (today - timedelta(days=2)).timestamp()
        self.old = self.first_kept - 1
        self.restore_expiry = (today + timedelta(days=3)).timestamp()
        self.pool = SimpleNamespace(store=self.store, _managers={self.profile: self.mgr}, _prewarm_tasks={})

    def add(self, sid, folder, ts=None, profile=None):
        self.store.upsert_session(sid, str(self.root / folder), sid, touch=True,
                                  updated_at=self.old if ts is None else ts, profile=profile or self.profile)
        self.store.upsert_item(sid, {"id": sid, "type": "user", "text": "preserved"})

    def test_backfill_once_and_index_maintenance(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE sessions(session_id,profile,workdir,updated_at,created_at)")
            db.executemany("INSERT INTO sessions VALUES(?,?,?,?,?)",
                           [("a", "p", "/a", 20, 1), ("b", "p", "/a", 0, 30)])
            db.commit()
            archive.initialize(db)
            def latest():
                return db.execute("SELECT latest FROM archive_dirs WHERE workdir='/a'").fetchone()[0]
            self.assertEqual(latest(), 30)
            db.execute("UPDATE sessions SET workdir='/b' WHERE session_id='b'")
            self.assertEqual(latest(), 20)
            db.execute("DELETE FROM sessions WHERE workdir='/a'")
            self.assertEqual(latest(), 0)
            archive.initialize(db)
            self.assertEqual(latest(), 0)

    async def test_boundary_activity_aliases_and_no_repeat_scan(self):
        self.add("one", "a")
        self.add("two", "a")
        self.add("recent", "b", self.first_kept)
        self.add("old", "b")
        self.add("other", "a", profile="other")
        self.add("new", "zero", 0)
        (self.root / "alias").symlink_to(self.root / "b")
        self.add("alias", "alias")
        with patch.object(archive.time, "time", return_value=self.now):
            await archive.archive_due(self.mgr)
            self.assertEqual(set(self.mgr._get_archived_sessions()), {"one", "two", "old", "alias"})
            self.mgr.broadcast.assert_awaited_once_with({"type": "sessions_changed"})
            statements = []
            self.db.set_trace_callback(statements.append)
            await archive.archive_due(self.mgr)
            self.db.set_trace_callback(None)
            self.assertFalse(any("FROM sessions " in sql for sql in statements))
            self.add("later", "a")
            self.store.touch_session("later", self.now)
            await archive.archive_due(self.mgr)
            self.assertNotIn("later", self.mgr._get_archived_sessions())
        self.assertEqual(self.store.count_items("one"), 1)
        self.assertTrue((self.root / "alias").is_symlink())

    async def test_protect_only_affected_sessions_and_recheck_after_lock(self):
        m = self.mgr
        for sid in ("busy", "pending", "queue", "unread", "viewed", "hidden", "collab", "race"):
            self.add(sid, sid)
            self.add(sid + "-sibling", sid)
        self.add("current", ".")
        self.add("general", config.VIBEONE_GENERAL_WORKDIR)
        for sid in ("busy", "pending", "queue"):
            m._get_or_create_runtime(sid, workdir=str(self.root / sid))
        m._runtimes["busy"].is_busy = True
        m._runtimes["pending"].pending_permissions["req"] = {}
        m._runtimes["queue"].queued_prompts.append({"id": "item"})
        m.increment_unread("unread")
        m._add_hidden_workdir(str(self.root / "hidden"))
        self.db.execute("CREATE TABLE collaboration_tasks(parent,child,status)")
        self.db.execute("INSERT INTO collaboration_tasks VALUES('collab','child','running')")
        self.db.commit()
        with patch.object(m, "_viewed_session_ids", return_value={"viewed"}):
            async with m._session_lock:
                task = asyncio.create_task(archive.archive_due(m))
                await asyncio.sleep(0)
                self.store.touch_session("race")
            await task
        siblings = {sid + "-sibling" for sid in
                    ("busy", "pending", "queue", "unread", "viewed", "collab", "race")}
        self.assertEqual(set(m._get_archived_sessions()), siblings)
        self.assertTrue(m._runtimes["busy"].is_busy)
        self.assertEqual(m.get_unread_count("unread"), 1)
        m._runtimes["busy"].is_busy = False
        m._close_background_session = AsyncMock()
        await archive.archive_due(m)
        m._close_background_session.assert_awaited_once_with("busy")
        self.assertIn("busy-sibling", m._get_archived_sessions())

    async def test_restore_beyond_limit_in_both_engines(self):
        self.add("first", "inactive")
        for n in range(205):
            self.add(str(n), "active", self.now)
        for engine in (AgyACPManager, CodexAppServerManager):
            mgr = engine(str(self.root), self.store, profile=self.profile)
            mgr.start = AsyncMock()
            mgr._thread_list_cache = []
            mgr._fetch_cached_threads = AsyncMock(return_value=[])
            mgr._fetch_cached_acp_sessions = AsyncMock(return_value=[])
            mgr.broadcast = AsyncMock()
            with patch.object(archive.time, "time", return_value=self.now):
                await archive.archive_due(mgr)
                rows = await mgr.list_sessions(include_archived=True)
                self.assertEqual([r["session_id"] for r in rows if r["is_archived"]], ["first"])
                self.assertNotIn("first", {r["session_id"] for r in await mgr.list_sessions()})
                await mgr.unarchive_sessions(["first"])
                await archive.archive_due(mgr)
                self.assertIn("first", {r["session_id"] for r in await mgr.list_sessions()})
                self.assertEqual(self.store.get_session("first")["updated_at"], self.old)
            with patch.object(archive.time, "time", return_value=self.restore_expiry):
                await archive.archive_due(mgr)
                self.assertIn("first", mgr._get_archived_sessions())
            await mgr.unarchive_sessions([str(n) for n in range(205)])

    async def test_remote_updates_and_remote_only_restore(self):
        self.add("local", "shared")
        for engine in (AgyACPManager, CodexAppServerManager):
            m = engine(str(self.root), self.store, profile=self.profile)
            m.start = AsyncMock()
            m.broadcast = AsyncMock()
            sid = engine.__name__
            data = [{"id": sid, "sessionId": sid, "cwd": str(self.root / sid),
                     "updatedAt": "2020-01-02T00:00:00Z"},
                    {"id": "new", "sessionId": "new", "cwd": str(self.root / "shared"),
                     "updatedAt": self.now}, {}, {"id": "bad", "updatedAt": "oops"},
                    None, {"id": "zero", "updatedAt": -1}]
            m._send_request = AsyncMock(return_value={"data": data, "sessions": data})
            if engine is AgyACPManager:
                await m._fetch_cached_acp_sessions(force_refresh=True)
            else:
                await m._fetch_cached_threads(force_refresh=True)
            archive.observe_remote(m, data)
            await archive.archive_due(m)
            self.assertIn(sid, m._get_archived_sessions())
            self.assertIn("local", m._get_archived_sessions())
            self.assertNotIn("new", m._get_archived_sessions())
            await m.unarchive_sessions([sid])
            await archive.archive_due(m)
            self.assertNotIn(sid, m._get_archived_sessions())
            self.assertIn(sid, {r[0] for r in archive.extra_history(m, {}, set(), lambda _: False)})

    async def test_unchanged_active_directory_uses_summary_only(self):
        archive.observe_remote(self.mgr, [{"id": "unknown", "cwd": "/missing"}])
        self.assertFalse(self.db.execute("SELECT 1 FROM archive_remote").fetchone())
        with self.db:
            self.db.executemany("INSERT INTO sessions VALUES(?,?,?,?,?,?)",
                                ((str(n), "/many", "title", self.old, self.old, self.profile)
                                 for n in range(10000)))
        self.store.touch_session("9999", self.now)
        await archive.archive_due(self.mgr)
        expected = {str(n) for n in range(9999)}
        self.assertEqual(set(self.mgr._get_archived_sessions()), expected)
        # Scanning even the session index would exceed this VM instruction budget.
        self.db.set_progress_handler(lambda: 1, 500)
        try:
            await archive.archive_due(self.mgr)
        finally:
            self.db.set_progress_handler(None, 0)
        self.assertEqual(set(self.mgr._get_archived_sessions()), expected)

    async def test_conflicting_paths_and_history_cache(self):
        self.add("moved", "local")
        archive.observe_remote(self.mgr, [{"id": "moved", "updatedAt": self.now, "cwd": "/remote"}])
        self.add("old", "quiet")
        await archive.archive_due(self.mgr)
        self.assertEqual(set(self.mgr._get_archived_sessions()), {"old"})
        statements = []
        self.db.set_trace_callback(statements.append)
        self.assertEqual(list(archive.extra_history(self.mgr, {"old": {}}, set(), lambda _: False)), [])
        self.assertEqual(statements, [])
        self.store.delete_session("old")
        self.assertNotIn("old", self.store._archive_history[self.profile])
        self.assertNotIn("old", archive.load_history(self.db)[self.profile])

    async def test_task_isolation_retry_and_shutdown(self):
        self.add("due", "inactive")
        pool = SimpleNamespace(store=self.store, _managers={"broken": SimpleNamespace(current_profile="bad"), "ok": self.mgr})
        with patch.object(config.logger, "exception") as log:
            async with archive.auto_archive(pool) as scheduler:
                await asyncio.sleep(0)
                log.assert_called_once()
                self.assertIn("due", self.mgr._get_archived_sessions())
                self.assertAlmostEqual(scheduler.timer.when() - scheduler.loop.time(), 60, delta=1)
        self.assertTrue(scheduler.timer.cancelled())
        self.assertFalse(any(t.get_name() == "session-auto-archive" for t in asyncio.all_tasks()))

    async def settle(self):
        for _ in range(6):
            await asyncio.sleep(0)

    async def test_midnight_across_year_and_leap_month(self):
        midnight = datetime(2027, 1, 1).timestamp()
        late = datetime(2026, 12, 29, 23, 59, 59).timestamp()
        kept = datetime(2026, 12, 30).timestamp()
        self.assertEqual(archive.expires_at(late), midnight)
        self.assertEqual(archive.expires_at(datetime(2024, 2, 27, 20).timestamp()),
                         datetime(2024, 3, 1).timestamp())
        self.add("late", "late", late)
        self.add("keep", "keep", kept)
        with patch.object(archive.time, "time", return_value=midnight - 0.01) as clock:
            async with archive.auto_archive(self.pool) as scheduler:
                await self.settle()
                self.assertEqual(self.mgr._get_archived_sessions(), {})
                self.assertIsNotNone(scheduler.timer)
                clock.return_value = midnight
                await asyncio.wait_for(self._wait_for_broadcast(), 1)
                self.assertEqual(set(self.mgr._get_archived_sessions()), {"late"})
                self.assertAlmostEqual(scheduler.timer.when() - scheduler.loop.time(),
                                       datetime(2027, 1, 2).timestamp() - midnight, delta=1)

    async def _wait_for_broadcast(self):
        while not self.mgr.broadcast.await_count:
            await asyncio.sleep(.005)

    async def test_prewarm_after_first_pass_and_empty_idle(self):
        self.pool._managers.clear()
        ready = asyncio.get_running_loop().create_future()
        async with archive.auto_archive(self.pool) as scheduler:
            self.pool._prewarm_tasks[self.profile] = ready
            await self.settle()
            self.assertIsNone(scheduler.timer)
            self.pool._managers[self.profile] = self.mgr
            self.add("cold", "cold")
            await self.settle()
            self.assertFalse(self.mgr._get_archived_sessions())
            ready.set_result(True)
            await self.settle()
            self.assertIn("cold", self.mgr._get_archived_sessions())
            self.assertIsNone(scheduler.timer)
            self.assertFalse(scheduler.watched)
        self.assertIsNone(self.store._wake_archive)

    async def test_events_reschedule_cancel_and_restore(self):
        with patch.object(archive.time, "time", return_value=self.now):
            async with archive.auto_archive(self.pool) as scheduler:
                await self.settle()
                self.assertIsNone(scheduler.timer)
                self.add("recent", "folder", self.first_kept)
                await self.settle()
                first = scheduler.timer
                self.store.touch_session("recent", self.now)
                await self.settle()
                self.assertTrue(first.cancelled())
                self.assertGreater(scheduler.timer.when(), first.when())
                self.store.delete_session("recent")
                await self.settle()
                self.assertIsNone(scheduler.timer)
                self.add("unread", "old")
                self.mgr.increment_unread("unread")
                await self.settle()
                self.assertFalse(self.mgr._get_archived_sessions())
                self.assertIsNone(scheduler.timer)
                self.mgr.clear_sessions_unread({"unread"})
                await self.settle()
                self.assertIn("unread", self.mgr._get_archived_sessions())
                await self.mgr.unarchive_sessions(["unread"])
                await self.settle()
                self.assertAlmostEqual(scheduler.timer.when() - scheduler.loop.time(),
                                       self.restore_expiry - self.now, delta=1)
                self.assertFalse(self.mgr._get_archived_sessions())

    async def test_completion_wakes_and_shutdown_detaches_callbacks(self):
        m = self.mgr
        self.add("busy", "project")
        rt = m._get_or_create_runtime("busy", workdir=str(self.root / "project"))
        rt.prompt_task = asyncio.get_running_loop().create_future()
        resume = asyncio.get_running_loop().create_future()
        m._pending_resume_tasks["another"] = resume
        m._close_background_session = AsyncMock()
        async with archive.auto_archive(self.pool) as scheduler:
            await self.settle()
            self.assertIsNone(scheduler.timer)
            self.assertEqual(len(scheduler.watched), 2)
            rt.prompt_task.set_result(None)
            await self.settle()
            self.assertIn("busy", m._get_archived_sessions())
        resume.set_result(None)
        await self.settle()
        self.assertFalse(scheduler.event.is_set())

    async def test_remote_event_and_cold_profile_first_listing(self):
        self.pool._managers.clear()
        self.add("cold", "inactive")
        async with archive.auto_archive(self.pool):
            await self.settle()
            self.pool._managers[self.profile] = self.mgr
            self.mgr.start = AsyncMock()
            self.mgr._fetch_cached_acp_sessions = AsyncMock(return_value=[])
            await self.mgr.list_sessions()
            await self.settle()
            self.assertIn("cold", self.mgr._get_archived_sessions())
            archive.observe_remote(self.mgr, [{"sessionId": "remote", "cwd": "/other", "updatedAt": self.old}])
            await self.settle()
            self.assertIn("remote", self.mgr._get_archived_sessions())

    async def test_projects_archived_conflict_does_not_block_visible_five(self):
        m = self.mgr
        project = self.root / "Projects"
        target = project / "vibeone"
        target.mkdir(parents=True)
        m.workdir = str(target)
        self.add("archived", "Projects")
        archive.observe_remote(m, [{"sessionId": "archived", "cwd": str(target), "updatedAt": self.old}])
        m._add_archived_sessions({"archived"})
        before = m._get_archived_sessions()["archived"]
        visible = {f"p{i}" for i in range(5)}
        for sid in visible:
            self.add(sid, "Projects")
        self.add("active", "Projects/vibeone", self.now)
        await archive.archive_due(m)
        self.assertEqual(set(m._get_archived_sessions()), visible | {"archived"})
        self.assertEqual(m._get_archived_sessions()["archived"], before)
        self.assertEqual(set(self.store._archive_history[self.profile]), visible)

    async def test_recent_hidden_and_archived_rows_do_not_extend_deadline(self):
        self.add("old", "folder")
        self.add("hidden", "folder", self.now)
        self.add("archived", "folder", self.now)
        self.mgr._add_hidden_sessions({"hidden"})
        self.mgr.increment_unread("hidden")
        async with archive.auto_archive(self.pool) as scheduler:
            await self.settle()
            self.assertIsNotNone(scheduler.timer)
            await self.mgr.archive_sessions(["archived"])
            await self.settle()
            self.assertEqual(set(self.mgr._get_archived_sessions()), {"old", "archived"})
            self.assertIsNone(scheduler.timer)
            self.assertEqual(self.mgr.get_unread_count("hidden"), 1)

    async def test_visible_moved_session_follows_sidebar_in_both_engines(self):
        for engine in (AgyACPManager, CodexAppServerManager):
            label = engine.__name__
            m = engine(str(self.root), self.store, profile=label)
            m.start = AsyncMock()
            m.broadcast = AsyncMock()
            destination = self.root / label
            destination.mkdir()
            self.add(label, "old", self.now, label)
            self.add(label + "-sibling", "old", self.old, label)
            self.add(label + "-destination", label, self.old, label)
            rows = [{"id": label, "sessionId": label, "cwd": str(destination), "updatedAt": self.old}]
            archive.observe_remote(m, rows)
            m._thread_list_cache = rows
            m._fetch_cached_threads = AsyncMock(return_value=rows)
            m._fetch_cached_acp_sessions = AsyncMock(return_value=rows)
            listed = {r["session_id"]: r for r in await m.list_sessions()}
            self.assertEqual(listed[label]["cwd"], str(destination))
            self.assertEqual(listed[label]["updated_at"], self.now)
            deadline = await archive.archive_due(m)
            self.assertEqual(deadline, self.restore_expiry)
            self.assertIn(label + "-sibling", m._get_archived_sessions())
            self.assertNotIn(label, m._get_archived_sessions())
            self.assertIn(label + "-destination", m._get_archived_sessions())

    async def test_restore_does_not_extend_stale_local_path(self):
        destination = self.root / "dest"
        destination.mkdir()
        self.add("moved", "stale")
        self.add("left", "stale")
        archive.observe_remote(self.mgr, [{"sessionId": "moved", "cwd": str(destination),
                                           "updatedAt": self.old}])
        self.mgr._add_archived_sessions({"moved"})
        await self.mgr.unarchive_sessions(["moved"])
        await archive.archive_due(self.mgr)
        self.assertEqual(set(self.mgr._get_archived_sessions()), {"left"})

    async def test_foreign_remote_id_cannot_archive_another_profile(self):
        self.add("foreign", "other", profile="other")
        self.add("mine", "local")
        archive.observe_remote(self.mgr, [{"id": "foreign", "cwd": str(self.root / "local"),
                                           "updatedAt": self.now}])
        await archive.archive_due(self.mgr)
        self.assertEqual(set(self.mgr._get_archived_sessions()), {"mine"})

    async def test_restoring_an_already_visible_session_does_not_delay_archive(self):
        self.add("visible", "dormant")
        await self.mgr.unarchive_sessions(["visible"])
        await archive.archive_due(self.mgr)
        self.assertIn("visible", self.mgr._get_archived_sessions())
