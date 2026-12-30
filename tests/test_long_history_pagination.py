"""Regression tests for cursor pagination on sessions exceeding 2,000 items."""

import unittest
from pathlib import Path
from typing import Any, Dict, List

from vibeone.engines.acp_parts.snapshots import ACPSnapshotsMixin
from vibeone.engines.base import SessionRuntime
from vibeone.engines.unread import EngineUnreadMixin
from vibeone.store import SessionStore


class _SnapshotHarness(ACPSnapshotsMixin, EngineUnreadMixin):
    def __init__(self, store: SessionStore, sid: str = "s1") -> None:
        self.store = store
        self.session_id = sid
        self.workdir = "/tmp"
        self.connected = True
        self.backend = "agy"
        self.current_profile = "default"
        self.agent_info = {}
        self.available_modes = []
        self.available_models = []
        self.available_commands = []
        self.last_error = None
        self._runtimes: Dict[str, SessionRuntime] = {}
        self._fallback_items: List[Dict[str, Any]] = []
        self._fallback_title = "会话"
        self._fallback_mode = ""
        self._fallback_model = ""
        self._fallback_usage = None
        self._fallback_permissions: Dict[str, Any] = {}

    def _active_runtime(self):
        return self._runtimes.get(self.session_id)

    def _current_profile_email(self) -> str:
        return ""

    def _get_saved_usage(self, sid: str):
        return None

    def _get_saved_queue(self, sid: str):
        return []


def _seed_items(store: SessionStore, sid: str, count: int) -> None:
    store.upsert_session(sid, workdir="/tmp", title=f"Session {count}")
    entries = [
        (sid, {"id": f"m{i}", "type": "assistant", "text": f"msg-{i}", "ts": float(i)})
        for i in range(1, count + 1)
    ]
    store.upsert_items(entries)


def _walk_all_pages(harness: _SnapshotHarness, sid: str, page_size: int = 200) -> List[Dict[str, Any]]:
    snap = harness.get_snapshot(sid=sid)
    collected = list(snap["items"])
    has_more = bool(snap["has_more_items"])
    while has_more:
        first_id = collected[0]["id"]
        page = harness.get_items_page(session_id=sid, before_id=first_id, limit=page_size)
        older = page["items"]
        if not older:
            break
        collected = older + collected
        has_more = bool(page["has_more_items"])
    return collected


class TestLongHistoryPagination(unittest.TestCase):
    def test_boundaries_1999_2000_2001_cold_load(self) -> None:
        for count in (1999, 2000, 2001):
            with self.subTest(count=count):
                store = SessionStore(Path(":memory:"))
                try:
                    _seed_items(store, "s1", count)
                    harness = _SnapshotHarness(store, "s1")
                    snap = harness.get_snapshot(sid="s1")
                    self.assertEqual(snap["total_items"], count)
                    self.assertEqual(len(snap["items"]), 60)
                    self.assertEqual(snap["items_offset"], count - 60)
                    self.assertTrue(snap["has_more_items"])

                    all_items = _walk_all_pages(harness, "s1", page_size=200)
                    ids = [it["id"] for it in all_items]
                    self.assertEqual(len(ids), count)
                    self.assertEqual(len(set(ids)), count)
                    self.assertEqual(ids[0], "m1")
                    self.assertEqual(ids[-1], f"m{count}")
                    self.assertEqual(ids, [f"m{i}" for i in range(1, count + 1)])
                finally:
                    store._conn.close()

    def test_2105_cold_hot_and_append_during_pagination(self) -> None:
        store = SessionStore(Path(":memory:"))
        try:
            _seed_items(store, "s1", 2105)
            harness = _SnapshotHarness(store, "s1")

            # 1. Cold load reaches m1..m2105
            cold_items = _walk_all_pages(harness, "s1", page_size=200)
            self.assertEqual(len(cold_items), 2105)
            self.assertEqual(cold_items[0]["id"], "m1")
            self.assertEqual(cold_items[-1]["id"], "m2105")

            # 2. Hot runtime loaded with default 2,000-item window (m106..m2105)
            rt = SessionRuntime("s1", "/tmp", "Hot")
            rt.items = store.load_items("s1")
            rt.items_by_id = {it["id"]: it for it in rt.items}
            self.assertEqual(len(rt.items), 2000)
            self.assertEqual(rt.items[0]["id"], "m106")
            harness._runtimes["s1"] = rt

            hot_items = _walk_all_pages(harness, "s1", page_size=200)
            hot_ids = [it["id"] for it in hot_items]
            self.assertEqual(len(hot_ids), 2105)
            self.assertEqual(len(set(hot_ids)), 2105)
            self.assertEqual(hot_ids[0], "m1")
            self.assertEqual(hot_ids[-1], "m2105")

            # 3. Append unflushed tail messages during pagination
            snap = harness.get_snapshot(sid="s1")
            collected = list(snap["items"])
            # Append 3 unflushed messages only in rt.items (not yet in SQLite)
            for idx in range(2106, 2109):
                item = {"id": f"m{idx}", "type": "assistant", "text": f"msg-{idx}", "ts": float(idx)}
                rt.items.append(item)
                rt.items_by_id[item["id"]] = item

            has_more = bool(snap["has_more_items"])
            while has_more:
                page = harness.get_items_page(session_id="s1", before_id=collected[0]["id"], limit=200)
                self.assertEqual(page["total_items"], 2108)
                older = page["items"]
                if not older:
                    break
                collected = older + collected
                has_more = bool(page["has_more_items"])

            # Verify m1..m2105 walked cleanly without duplicates, and fresh snapshot sees m2108
            walked_ids = [it["id"] for it in collected]
            self.assertEqual(len(walked_ids), 2105)
            self.assertEqual(len(set(walked_ids)), 2105)
            self.assertEqual(walked_ids[0], "m1")
            self.assertEqual(walked_ids[-1], "m2105")

            latest_snap = harness.get_snapshot(sid="s1")
            self.assertEqual(latest_snap["total_items"], 2108)
            self.assertEqual(latest_snap["items"][-1]["id"], "m2108")
        finally:
            store._conn.close()


if __name__ == "__main__":
    unittest.main()
