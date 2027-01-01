"""Per-session retention, including mixed-age directories and collaboration children."""
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from vibeone import session_auto_archive as archive
from vibeone.engines.acp import AgyACPManager
from vibeone.engines.codex import CodexAppServerManager
from vibeone.routes.sessions import build_sessions_router
from vibeone.schemas import ArchiveSessionsRequest
from vibeone.store import SessionStore


class IndividualArchiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.path = self.home / "project"
        self.path.mkdir()
        self.store = SessionStore(self.home / "db")
        self.db = self.store._conn
        self.addCleanup(self.db.close)
        self.m = AgyACPManager(str(self.home), self.store, profile="agy")
        self.m.broadcast = AsyncMock()
        self.now = time.time()
        self.today = datetime.fromtimestamp(self.now).replace(hour=0, minute=0, second=0, microsecond=0)
        self.old = (self.today - timedelta(days=5)).timestamp()
        self.first = (self.today - timedelta(days=2)).timestamp()
        self.pool = SimpleNamespace(get_manager=lambda profile: self.m, store=self.store,
                                    _managers={"agy": self.m})
        _, self.routes = build_sessions_router(lambda: "ok", lambda: self.pool)

    def add(self, sid, stamp=None, profile="agy"):
        self.store.upsert_session(sid, str(self.path), sid, profile=profile, touch=True,
                                  updated_at=self.old if stamp is None else stamp)
        self.store.upsert_item(sid, {"id": sid, "type": "user", "text": "keep"})

    async def test_failed_archive_write_retries_before_next_fresh_deadline(self):
        self.add("expired")
        self.add("recent", self.now)
        scheduler = archive._Scheduler(self.pool)
        with patch.object(self.m, "_add_archived_sessions", side_effect=OSError("write failed")), \
                patch.object(archive.config.logger, "exception") as logged:
            self.assertLess(await scheduler.check(), self.now + archive.RETRY_DELAY + 5)
            logged.assert_called_once()
        self.assertFalse(self.m._get_archived_sessions())
        self.assertEqual(await scheduler.check(), archive.expires_at(self.now))
        self.assertEqual(set(self.m._get_archived_sessions()), {"expired"})

    async def test_two_engines_directory_disappears_and_returns_without_file_changes(self):
        sample = self.path / "keep.txt"
        sample.write_text("untouched")
        for cls, profile in ((AgyACPManager, "agy"), (CodexAppServerManager, "codex")):
            with self.subTest(profile=profile):
                self.m = cls(str(self.home), self.store, profile=profile)
                self.m.start = AsyncMock()
                self.m.broadcast = AsyncMock()
                self.m._thread_list_cache = []
                self.m._fetch_cached_threads = AsyncMock(return_value=[])
                self.m._fetch_cached_acp_sessions = AsyncMock(return_value=[])
                first, last = profile + "-first", profile + "-last"
                self.add(first, profile=profile)
                self.add(last, self.first, profile)

                async def visible():
                    data = await self.routes["get_sessions"](profile=profile, view="home")
                    self.assertEqual({s["session_id"] for s in data["sessions"] + data["archived_sessions"]},
                                     {first, last})
                    return {s["session_id"]: s["cwd"] for s in data["sessions"]}

                with patch.object(archive.time, "time", return_value=self.now) as clock:
                    self.assertEqual(await archive.archive_due(self.m), archive.expires_at(self.first))
                    self.assertEqual(await visible(), {last: str(self.path)})
                    clock.return_value = archive.expires_at(self.first)
                    await archive.archive_due(self.m)
                    self.assertEqual(await visible(), {})
                    req = ArchiveSessionsRequest(profile=profile, session_ids=[first])
                    await self.routes["unarchive_sessions_api"](req)
                    await archive.archive_due(self.m)
                    self.assertEqual(await visible(), {first: str(self.path)})
                    self.assertEqual(self.store.count_items(first), 1)
                    self.assertEqual(self.store.count_items(last), 1)
                    self.assertEqual(sample.read_text(), "untouched")

    async def test_restore_grace_survives_restart_and_does_not_delay_neighbors(self):
        self.add("restored")
        self.add("tomorrow", self.first)
        self.add("new", self.now)
        self.m._add_archived_sessions({"restored"})
        await self.m.unarchive_sessions(["restored"])
        self.add("overdue")
        reopened = SessionStore(self.store.db_path)
        self.addCleanup(reopened._conn.close)
        mgr = AgyACPManager(str(self.home), reopened, profile="agy")
        mgr.broadcast = AsyncMock()
        self.assertEqual(await archive.archive_due(mgr), archive.expires_at(self.first))
        self.assertEqual(set(mgr._get_archived_sessions()), {"overdue"})
        with patch.object(archive.time, "time", return_value=archive.expires_at(self.first)):
            self.assertEqual(await archive.archive_due(mgr), archive.expires_at(self.now))
            self.assertEqual(set(mgr._get_archived_sessions()), {"overdue", "tomorrow"})
        self.assertEqual(reopened.get_session("restored")["updated_at"], self.old)

    async def test_current_directory_does_not_block_siblings(self):
        self.m.workdir = str(self.path)
        self.m.session_id = "current"
        for sid in ["current", "idle", "queued", "resume", "done", "pending"]:
            self.add(sid)
        self.store.set_meta("session_queues", {"queued": [{"id": "q"}]})
        self.m._pending_resume_tasks["resume"] = object()
        with self.db:
            self.db.execute("CREATE TABLE collaboration_tasks(parent,child,status)")
            self.db.executemany("INSERT INTO collaboration_tasks VALUES('current',?,?)",
                                [("done", "completed"), ("pending", "submitted")])
        await archive.archive_due(self.m)
        self.assertEqual(set(self.m._get_archived_sessions()), {"idle", "done"})
        self.assertEqual(self.m.session_id, "current")
        with self.db:
            self.db.execute("UPDATE collaboration_tasks SET status='completed'")
        await archive.archive_due(self.m)
        self.assertEqual(set(self.m._get_archived_sessions()), {"idle", "done", "pending"})

    async def test_cold_child_expiry_and_loaded_profile_protection(self):
        self.add("parent")
        for sid in ["fresh", "unread", "expired", "restored"]:
            self.add(sid, self.now if sid == "fresh" else self.old, "codex")
        self.add("loaded", self.old, "agy2")
        self.store.set_meta("unread_sessions_by_profile", {"codex": {"unread": 1}})
        self.store._archive_managers = {"agy2": object()}
        with self.db:
            self.db.execute("CREATE TABLE collaboration_tasks(parent,child,status)")
            self.db.executemany("INSERT INTO collaboration_tasks VALUES('parent',?,'completed')",
                                [(sid,) for sid in ["fresh", "unread", "expired", "restored", "loaded"]])
            self.db.execute("INSERT INTO archive_restores VALUES('codex','restored',?)", (self.now,))
        await archive.archive_due(self.m)
        self.assertEqual(set(self.m._get_archived_sessions()), {"parent", "expired"})
        req = ArchiveSessionsRequest(profile="agy", session_ids=["parent"])
        await self.routes["unarchive_sessions_api"](req)
        child_mgr = CodexAppServerManager(str(self.home), self.store, profile="codex")
        child_mgr.broadcast = AsyncMock()
        await archive.archive_due(child_mgr)
        self.assertFalse(child_mgr._get_archived_sessions())

    async def test_source_timestamp_and_grace_do_not_mask_earlier_deadline(self):
        self.add("dual", self.first)
        self.add("next", self.first + 86400)
        archive.observe_remote(self.m, [{"id": "dual", "updatedAt": self.now, "cwd": str(self.path)}])
        self.assertEqual(await archive.archive_due(self.m), archive.expires_at(self.first + 86400))
        self.assertFalse(self.m._get_archived_sessions())

    async def test_migration_grace_does_not_cover_new_rows(self):
        self.add("legacy")
        archive.observe_remote(self.m, [{"id": "legacy", "updatedAt": self.old, "cwd": str(self.path)}])
        with self.db:
            self.db.execute("DROP TABLE archive_restores")
            self.db.execute("UPDATE archive_dirs SET parked=1,restored=?", (self.now,))
        archive.initialize(self.db)
        self.add("after-upgrade")
        archive.initialize(self.db)
        await archive.archive_due(self.m)
        self.assertEqual(set(self.m._get_archived_sessions()), {"after-upgrade"})
        self.store.delete_session("legacy")
        self.assertIsNone(self.db.execute("SELECT * FROM archive_restores").fetchone())

    async def test_recent_directory_never_scans_ten_thousand_rows(self):
        with self.db:
            self.db.executemany("INSERT INTO sessions VALUES(?,?,?,?,?,?)",
                                ((str(n), "/many", "title", self.old, self.now, "agy")
                                 for n in range(10000)))
        self.db.set_progress_handler(lambda: 1, 500)
        try:
            self.assertEqual(await archive.archive_due(self.m), archive.expires_at(self.now))
        finally:
            self.db.set_progress_handler(None, 0)
        self.assertFalse(self.m._get_archived_sessions())
