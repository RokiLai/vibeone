import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
from pydantic import ValidationError

from vibeone import config, resident_workdirs, session_auto_archive as archive
from vibeone.engines.acp import AgyACPManager
from vibeone.engines.codex import CodexAppServerManager
from vibeone.routes.sessions import build_sessions_router
from vibeone.schemas import ResidentWorkdirRequest
from vibeone.store import SessionStore


class ResidentWorkdirsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "project"
        self.path.mkdir()
        self.store = SessionStore(self.root / "db")
        self.addCleanup(self.store._conn.close)
        self.mgr = AgyACPManager(str(self.root), self.store, profile="agy2")
        self.mgr.broadcast = AsyncMock()
        self.mgr.list_sessions = AsyncMock(return_value=[])
        self.pool = SimpleNamespace(get_manager=Mock(return_value=self.mgr), store=self.store,
                                    _managers={"agy2": self.mgr})
        _, self.routes = build_sessions_router(lambda: "test", lambda: self.pool)

    def add(self, sid, path, profile="agy2"):
        self.store.upsert_session(sid, str(path), sid, updated_at=time.time() - 864000,
                                  touch=True, profile=profile)
        self.store.upsert_item(sid, {"id": sid, "type": "user", "text": "keep"})

    async def set_pin(self, enabled, path=None, profile="agy2"):
        body = ResidentWorkdirRequest(profile=profile, workdir=str(self.path if path is None else path),
                                      resident=enabled)
        return await self.routes["set_resident_workdir"](body, _token="test")

    async def test_alias_profile_persistence_future_sessions_and_manual_archive(self):
        alias = self.root / "alias"
        alias.symlink_to(self.path)
        self.add("first", alias)
        response = await self.set_pin(True, alias)
        self.assertEqual(response, {"current_profile": "agy2", "resident_workdirs": [str(self.path)]})
        self.assertEqual(await self.set_pin(True), response)
        self.mgr.broadcast.assert_awaited_once_with({"type": "sessions_changed"})
        listing = await self.routes["get_sessions"](profile="agy2", _token="test")
        self.assertEqual(listing["resident_workdirs"], [str(self.path)])
        self.add("second", self.path)
        self.add("other", self.path, "codex")
        self.add("normal", self.root / "normal")
        reopened = SessionStore(self.store.db_path)
        self.addCleanup(reopened._conn.close)
        mgr = AgyACPManager(str(self.root), reopened, profile="agy2")
        other = CodexAppServerManager(str(self.root), reopened, profile="codex")
        self.assertEqual(resident_workdirs.paths(mgr), {str(self.path)})
        self.assertFalse(resident_workdirs.paths(other))
        await archive.archive_due(mgr)
        await archive.archive_due(other)
        self.assertEqual(set(mgr._get_archived_sessions()), {"normal", "other"})
        await mgr.archive_sessions(["first"])
        self.assertIn("first", mgr._get_archived_sessions())
        self.assertNotIn("second", mgr._get_archived_sessions())
        self.assertEqual(reopened.count_items("first"), 1)
        self.assertTrue(alias.is_symlink())

    async def test_unpin_wakes_idle_scheduler_and_respects_other_protections(self):
        self.add("old", self.path)
        self.add("active", self.root)
        await self.set_pin(True)
        async with archive.auto_archive(self.pool) as scheduler:
            await asyncio.sleep(0.02)
            self.assertFalse(self.mgr._get_archived_sessions())
            self.assertIsNone(scheduler.timer)
            self.assertEqual((await self.set_pin(False))["resident_workdirs"], [])
            for _ in range(100):
                if self.mgr._get_archived_sessions():
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(set(self.mgr._get_archived_sessions()), {"old"})

    async def test_cross_profile_child_exempt_from_automatic_cascade(self):
        self.add("parent", self.root / "parent")
        self.add("child", self.path, "codex")
        self.add("sibling", self.root / "elsewhere", "codex")
        with self.store._conn as db:
            db.execute("CREATE TABLE collaboration_tasks(parent,child,status)")
            db.executemany("INSERT INTO collaboration_tasks VALUES('parent',?,'completed')",
                           [("child",), ("sibling",)])
        other = CodexAppServerManager(str(self.root), self.store, profile="codex")
        await resident_workdirs.configure(other, str(self.path), True)
        await archive.archive_due(self.mgr)
        self.assertEqual(set(self.mgr._get_archived_sessions()), {"parent", "sibling"})
        self.assertEqual(set(self.store.get_meta("collab_auto_archived")), {"sibling"})
        await archive.archive_due(other)
        self.assertNotIn("child", self.mgr._get_archived_sessions())

    async def test_invalid_settings_never_change_metadata(self):
        for profile, path in [("", self.path), ("agy2", ""), ("agy2", "relative"),
                              ("agy2", config.VIBEONE_GENERAL_WORKDIR), ("agy2", "/bad\0")]:
            with self.assertRaises(HTTPException) as ctx:
                await self.set_pin(True, path, profile)
            self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(ValidationError):
            await self.set_pin("false")
        self.assertIsNone(self.store.get_meta(resident_workdirs.KEY))
        self.mgr.broadcast.assert_not_awaited()
