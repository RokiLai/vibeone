import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-token")

from vibeone.engines.acp import AgyACPManager
from vibeone.engines.codex import CodexAppServerManager
from vibeone.store import SessionStore


class BackendPerformanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = SessionStore(self.root / "test.db")
        self.addCleanup(self.store._conn.close)

    def test_summary_matches_exact_counts_and_stops_at_first_item(self):
        store = self.store
        for ts, sid in enumerate(("full", "empty", "other"), start=1):
            store.upsert_session(sid, str(self.root), sid, updated_at=ts,
                                 profile="b" if sid == "other" else "a")
        store.upsert_items([("full", {"id": str(i), "type": "user"}) for i in range(1000)])
        self.assertEqual([r["item_count"] for r in store.list_sessions()], [0, 0, 1000])
        self.assertEqual([r["item_count"] for r in store.list_sessions(profile="a")], [0, 1000])
        self.assertEqual(store._list_session_summaries(1, None)[0]["session_id"], "other")
        self.assertEqual(store._list_session_summaries(1, "a")[0]["session_id"], "empty")
        # With a covering index the query needs far fewer steps than scanning 1000 entries.
        store._conn.set_progress_handler(lambda: 1, 500)
        try:
            rows = store._list_session_summaries(200, "a")
        finally:
            store._conn.set_progress_handler(None, 0)
        self.assertEqual([(r["session_id"], r["has_local_history"]) for r in rows],
                         [("empty", False), ("full", True)])
        store.clear_session("full")
        self.assertFalse(store._list_session_summaries(200, "a")[1]["has_local_history"])

    async def test_workdir_resolution_is_shared_only_within_one_listing(self):
        link = self.root / "link"
        for name in ("first", "second"):
            (self.root / name).mkdir()
        for engine in (AgyACPManager, CodexAppServerManager):
            with self.subTest(engine=engine.__name__):
                mgr = engine(str(self.root), self.store)
                mgr.start = AsyncMock()
                mgr._thread_list_cache = []
                mgr._fetch_cached_threads = AsyncMock(return_value=[])
                mgr._fetch_cached_acp_sessions = AsyncMock(return_value=[])
                for sid in ("one", "two", "empty"):
                    self.store.upsert_session(sid, str(link), sid, profile=mgr.current_profile)
                    if sid != "empty":
                        self.store.upsert_item(sid, {"id": sid, "type": "user"})
                with patch.object(mgr, "_canonical_workdir", wraps=mgr._canonical_workdir) as resolve:
                    for name in ("first", "second"):
                        link.symlink_to(self.root / name)
                        resolve.reset_mock()
                        rows = await mgr.list_sessions()
                        self.assertEqual({r["session_id"] for r in rows}, {"one", "two"})
                        self.assertTrue(all(r["has_local_history"] for r in rows))
                        self.assertEqual({r["cwd"] for r in rows}, {str((self.root / name).resolve())})
                        self.assertEqual(sum(c.args == (str(link),) for c in resolve.call_args_list), 1)
                        self.assertIsNone(self.store.get_session("empty"))
                        link.unlink()
