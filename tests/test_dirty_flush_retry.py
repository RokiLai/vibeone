"""Regression tests for dirty item flush failure recovery and retry behavior."""

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Dict

from vibeone.engines.acp_parts.history import ACPHistoryMixin
from vibeone.engines.base import SessionRuntime
from vibeone.store import SessionStore


class _Harness(ACPHistoryMixin):
    def __init__(self, store: SessionStore, *, interval: float = 0.05) -> None:
        self.store = store
        self.session_id = "s1"
        self.workdir = "/tmp"
        self._runtimes: Dict[str, SessionRuntime] = {}
        self._dirty_items: Dict[tuple, dict] = {}
        self._dirty_flush_handle = None
        self._dirty_flush_interval = interval
        self._fallback_items = []
        self._fallback_items_by_id = {}

    def _get_or_create_runtime(self, sid: str, workdir=None, title=None) -> SessionRuntime:
        rt = self._runtimes.get(sid)
        if rt is None:
            rt = SessionRuntime(sid, workdir or self.workdir, title or "test")
            self._runtimes[sid] = rt
        return rt


class TestDirtyFlushRetry(unittest.TestCase):
    def test_failed_flush_keeps_dirty_item_merges_new_text_and_persists_on_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "sessions.db"
            store = SessionStore(db_path)
            store.upsert_session("s1", workdir=tmp, title="S1")
            harness = _Harness(store)

            real_upsert_items = store.upsert_items
            calls = {"n": 0, "fail": True}

            def flaky_upsert_items(entries):
                calls["n"] += 1
                if calls["fail"]:
                    raise sqlite3.OperationalError("database is locked")
                return real_upsert_items(entries)

            store.upsert_items = flaky_upsert_items  # type: ignore[method-assign]

            harness._add_or_update_item(
                {"id": "m1", "type": "assistant", "text": "part-1", "ts": 1.0},
                sid="s1",
                deferred=True,
            )
            # Without a running event loop, _schedule_dirty_flush attempts an immediate flush and fails.
            self.assertEqual(calls["n"], 1)
            self.assertIn(("s1", "m1"), harness._dirty_items)

            ok_first = harness._flush_pending_items("s1")
            self.assertFalse(ok_first)
            self.assertEqual(calls["n"], 2)
            self.assertIn(("s1", "m1"), harness._dirty_items)

            # New streaming text arrives for the same item before recovery.
            harness._add_or_update_item(
                {"id": "m1", "type": "assistant", "text": "part-1 + part-2", "ts": 1.0},
                sid="s1",
                deferred=True,
            )
            self.assertIn(("s1", "m1"), harness._dirty_items)

            calls["fail"] = False
            ok_second = harness._flush_pending_items("s1")
            self.assertTrue(ok_second)
            self.assertEqual(len(harness._dirty_items), 0)
            store._conn.close()

            # Reopen SQLite from disk and verify exact persisted content.
            reopened = SessionStore(db_path)
            try:
                items = reopened.load_items("s1")
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["id"], "m1")
                self.assertEqual(items[0]["text"], "part-1 + part-2")
            finally:
                reopened._conn.close()

    def test_immediate_write_failure_preserves_batch_and_retries(self) -> None:
        store = SessionStore(Path(":memory:"))
        try:
            store.upsert_session("s1", workdir="/tmp", title="S1")
            harness = _Harness(store)
            real_upsert_items = store.upsert_items
            state = {"fail": True}

            def flaky(entries):
                if state["fail"]:
                    raise sqlite3.OperationalError("busy")
                return real_upsert_items(entries)

            store.upsert_items = flaky  # type: ignore[method-assign]

            harness._add_or_update_item(
                {"id": "m1", "type": "assistant", "text": "draft", "ts": 1.0},
                sid="s1",
                deferred=True,
            )
            # Immediate write should include m1 and m2 and keep both on failure.
            harness._add_or_update_item(
                {"id": "m2", "type": "tool", "name": "bash", "status": "completed", "ts": 2.0},
                sid="s1",
                deferred=False,
            )
            self.assertIn(("s1", "m1"), harness._dirty_items)
            self.assertIn(("s1", "m2"), harness._dirty_items)

            state["fail"] = False
            self.assertTrue(harness._flush_pending_items("s1"))
            self.assertEqual(len(harness._dirty_items), 0)
            loaded_ids = [it["id"] for it in store.load_items("s1")]
            self.assertEqual(loaded_ids, ["m1", "m2"])
        finally:
            store._conn.close()

    def test_session_flush_failure_does_not_drop_other_session_dirty_items(self) -> None:
        store = SessionStore(Path(":memory:"))
        try:
            store.upsert_session("s1", workdir="/tmp", title="S1")
            store.upsert_session("s2", workdir="/tmp", title="S2")
            harness = _Harness(store)
            real_upsert_items = store.upsert_items

            def fail_only_s1(entries):
                if any(sid == "s1" for sid, _ in entries):
                    raise sqlite3.OperationalError("s1 locked")
                return real_upsert_items(entries)

            store.upsert_items = fail_only_s1  # type: ignore[method-assign]

            harness._add_or_update_item(
                {"id": "a1", "type": "assistant", "text": "s1-msg", "ts": 1.0},
                sid="s1",
                deferred=True,
            )
            harness._add_or_update_item(
                {"id": "b1", "type": "assistant", "text": "s2-msg", "ts": 2.0},
                sid="s2",
                deferred=True,
            )

            self.assertFalse(harness._flush_pending_items("s1"))
            self.assertIn(("s1", "a1"), harness._dirty_items)
            self.assertIn(("s2", "b1"), harness._dirty_items)

            self.assertTrue(harness._flush_pending_items("s2"))
            self.assertIn(("s1", "a1"), harness._dirty_items)
            self.assertNotIn(("s2", "b1"), harness._dirty_items)
            self.assertEqual([it["id"] for it in store.load_items("s2")], ["b1"])
            self.assertEqual(store.load_items("s1"), [])
        finally:
            store._conn.close()

    def test_async_retry_timer_recovers_after_transient_error(self) -> None:
        async def _run() -> None:
            store = SessionStore(Path(":memory:"))
            try:
                store.upsert_session("s1", workdir="/tmp", title="S1")
                harness = _Harness(store, interval=0.05)
                real_upsert_items = store.upsert_items
                attempts = {"n": 0}

                def fail_once(entries):
                    attempts["n"] += 1
                    if attempts["n"] == 1:
                        raise sqlite3.OperationalError("transient lock")
                    return real_upsert_items(entries)

                store.upsert_items = fail_once  # type: ignore[method-assign]
                harness._add_or_update_item(
                    {"id": "m1", "type": "assistant", "text": "eventual", "ts": 1.0},
                    sid="s1",
                    deferred=True,
                )
                self.assertFalse(harness._flush_pending_items("s1"))
                self.assertIsNotNone(harness._dirty_flush_handle)
                await asyncio.sleep(0.15)
                self.assertEqual(attempts["n"], 2)
                self.assertEqual(len(harness._dirty_items), 0)
                items = store.load_items("s1")
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["text"], "eventual")
            finally:
                harness._cancel_dirty_flush_handle()
                store._conn.close()

        asyncio.run(_run())

    def test_meta_cache_returns_isolated_copies_and_skips_unchanged_writes(self) -> None:
        store = SessionStore(Path(":memory:"))
        try:
            store.set_meta("hidden_sessions", ["a", "b"])
            first = store.get_meta("hidden_sessions", [])
            self.assertEqual(first, ["a", "b"])
            first.append("mutated")
            self.assertEqual(store.get_meta("hidden_sessions", []), ["a", "b"])

            # Writing identical value should be a no-op (no error even if we inspect DB directly).
            store.set_meta("hidden_sessions", ["a", "b"])
            self.assertEqual(store.get_meta("hidden_sessions", []), ["a", "b"])
            self.assertEqual(store.get_meta("missing_key", "fallback"), "fallback")
            self.assertEqual(store.get_meta("missing_key", "fallback2"), "fallback2")
        finally:
            store._conn.close()

    def test_file_backed_async_flush_runs_off_loop_and_preserves_mid_flight_mutations(self) -> None:
        import threading

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "sessions.db"
                store = SessionStore(db_path)
                store.upsert_session("s1", workdir=tmp, title="S1")
                harness = _Harness(store, interval=0.02)
                main_tid = threading.get_ident()
                worker_tids = []
                first_entered = threading.Event()
                allow_finish = threading.Event()
                real_upsert = store.upsert_items

                def slow_upsert(entries):
                    worker_tids.append(threading.get_ident())
                    if len(worker_tids) == 1:
                        first_entered.set()
                        allow_finish.wait(timeout=2.0)
                    return real_upsert(entries)

                store.upsert_items = slow_upsert  # type: ignore[method-assign]
                try:
                    harness._add_or_update_item(
                        {"id": "m1", "type": "assistant", "text": "v1", "ts": 1.0},
                        sid="s1",
                        deferred=True,
                    )
                    # Wait deterministically until worker thread is mid-flight in first flush.
                    deadline = asyncio.get_running_loop().time() + 1.0
                    while not first_entered.is_set() and asyncio.get_running_loop().time() < deadline:
                        await asyncio.sleep(0.005)
                    self.assertTrue(first_entered.is_set())

                    # Mutate the same item in-place while first flush is running.
                    harness._add_or_update_item(
                        {"id": "m1", "type": "assistant", "text": "v1+v2", "ts": 1.0},
                        sid="s1",
                        deferred=True,
                    )
                    allow_finish.set()

                    deadline = asyncio.get_running_loop().time() + 1.0
                    while (len(worker_tids) < 2 or harness._dirty_items) and asyncio.get_running_loop().time() < deadline:
                        await asyncio.sleep(0.01)

                    self.assertGreaterEqual(len(worker_tids), 2)
                    self.assertTrue(all(tid != main_tid for tid in worker_tids))
                    self.assertEqual(len(harness._dirty_items), 0)
                    items = store.load_items("s1")
                    self.assertEqual(len(items), 1)
                    self.assertEqual(items[0]["text"], "v1+v2")
                finally:
                    allow_finish.set()
                    harness._cancel_dirty_flush_handle()
                    store._conn.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
