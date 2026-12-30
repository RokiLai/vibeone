"""Tests for per-profile, per-session unread message tracking."""

import tempfile
import unittest
from pathlib import Path

from vibeone.engines.acp import AgyACPManager
from vibeone.store import SessionStore


class DummyWS:
    pass


class UnreadTrackingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "vibeone.db"
        self.store = SessionStore(self.db_path)
        self.clients = set()
        self.client_visible = {}
        self.client_views = {}
        self.mgr = AgyACPManager(
            workdir=self._tmp.name,
            store=self.store,
            profile="agy",
            clients=self.clients,
            client_visible=self.client_visible,
            client_views=self.client_views,
        )

    def tearDown(self):
        self._tmp.cleanup()

    async def test_increment_read_and_summary_persists(self):
        self.assertEqual(self.mgr.get_unread_count("s1"), 0)
        self.assertEqual(self.mgr.increment_unread("s1"), 1)
        self.assertEqual(self.mgr.increment_unread("s1"), 2)
        self.assertEqual(self.mgr.increment_unread("s2", profile="muse"), 1)

        summary = self.mgr.get_total_unread_summary()
        self.assertEqual(summary["total_unread"], 3)
        self.assertEqual(summary["by_profile"], {"agy": 2, "muse": 1})

        # Reload store to verify SQLite persistence
        reloaded = SessionStore(self.db_path)
        mgr2 = AgyACPManager(workdir=self._tmp.name, store=reloaded, profile="agy")
        self.assertEqual(mgr2.get_unread_count("s1"), 2)
        self.assertEqual(mgr2.get_total_unread_summary()["total_unread"], 3)

        self.assertTrue(self.mgr.mark_session_read("s1"))
        self.assertFalse(self.mgr.mark_session_read("s1"))
        self.assertEqual(self.mgr.get_unread_count("s1"), 0)
        self.assertEqual(self.mgr.get_total_unread_summary(), {"total_unread": 1, "by_profile": {"muse": 1}})

    async def test_mark_unread_if_unseen_respects_visible_viewer(self):
        ws = DummyWS()
        self.clients.add(ws)
        self.client_views[ws] = {"profile": "agy", "session_id": "s-active"}
        self.client_visible[ws] = True

        # Active visible viewer -> should NOT mark unread
        self.assertFalse(self.mgr.mark_unread_if_unseen("s-active"))
        self.assertEqual(self.mgr.get_unread_count("s-active"), 0)

        # Different session -> SHOULD mark unread
        self.assertTrue(self.mgr.mark_unread_if_unseen("s-other"))
        self.assertEqual(self.mgr.get_unread_count("s-other"), 1)

        # Viewer goes to background -> SHOULD mark unread
        self.client_visible[ws] = False
        self.assertTrue(self.mgr.mark_unread_if_unseen("s-active"))
        self.assertEqual(self.mgr.get_unread_count("s-active"), 1)

    async def test_snapshot_and_status_include_unread_summary(self):
        self.mgr.increment_unread("s-bg")
        snap = self.mgr.get_snapshot(sid="s-cur")
        self.assertEqual(snap["unread_summary"]["total_unread"], 1)
        self.assertEqual(snap["unread_summary"]["by_profile"], {"agy": 1})

        status = self.mgr._build_status_payload(sid="s-cur")["data"]
        self.assertEqual(status["unread_summary"]["total_unread"], 1)

    async def test_clear_sessions_unread(self):
        self.mgr.increment_unread("s1")
        self.mgr.increment_unread("s2")
        self.mgr.increment_unread("s3")
        self.assertTrue(self.mgr.clear_sessions_unread(["s1", "s3"]))
        self.assertEqual(self.mgr.get_unread_map(), {"s2": 1})
        self.assertFalse(self.mgr.clear_sessions_unread(["s1", "missing"]))


if __name__ == "__main__":
    unittest.main()
