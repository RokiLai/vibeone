import asyncio
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from typing import Optional
from unittest.mock import AsyncMock, patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-token")

from vibeone import config  # noqa: E402
from vibeone.engines.acp import AgyACPManager  # noqa: E402
from vibeone.engines.codex import CodexAppServerManager  # noqa: E402
from vibeone.store import SessionStore  # noqa: E402


class SessionListPerfAndCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.dir_a = self.root / "proj_a"
        self.dir_b = self.root / "proj_b"
        self.dir_a.mkdir()
        self.dir_b.mkdir()
        self.dir_a_link = self.root / "proj_a_link"
        self.dir_a_link.symlink_to(self.dir_a)
        self.store = SessionStore(self.root / "test.db")

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._tmp.cleanup()

    def test_store_sessions_with_items_cache_consistency(self) -> None:
        self.assertEqual(self.store.get_sessions_with_items(), set())

        self.store.upsert_session("s1", str(self.dir_a), "S1")
        self.store.upsert_session("s2", str(self.dir_a), "S2")
        self.store.upsert_session("s_empty", str(self.dir_a), "Empty")
        self.store.upsert_item("s1", {"id": "i1", "type": "user", "text": "hello", "ts": 1.0})
        self.assertEqual(self.store.get_sessions_with_items(), {"s1"})

        # Mutating returned set must not corrupt internal cache
        snap = self.store.get_sessions_with_items()
        snap.add("fake")
        self.assertEqual(self.store.get_sessions_with_items(), {"s1"})

        self.store.replace_session_items(
            "s2", [{"id": "i2", "type": "assistant", "text": "reply", "ts": 2.0}]
        )
        self.assertEqual(self.store.get_sessions_with_items(), {"s1", "s2"})

        # Deleting an empty session succeeds cleanly and preserves other sessions
        self.store.delete_session("s_empty")
        self.assertIsNone(self.store.get_session("s_empty"))
        self.assertEqual(self.store.get_sessions_with_items(), {"s1", "s2"})

        # Deleting a non-empty session removes it from cache and storage
        self.store.delete_session("s1")
        self.assertEqual(self.store.get_sessions_with_items(), {"s2"})

        # Clearing remaining session empties cache
        self.store.clear_session("s2")
        self.assertEqual(self.store.get_sessions_with_items(), set())

    def test_hidden_workdir_matcher_matches_symlinks_and_inodes(self) -> None:
        mgr = AgyACPManager(str(self.dir_b), self.store)
        matcher = mgr._build_hidden_workdir_matcher([str(self.dir_a)])
        self.assertTrue(matcher(str(self.dir_a)))
        self.assertTrue(matcher(str(self.dir_a_link)))
        st_a = os.stat(self.dir_a)
        self.assertTrue(matcher("/nonexistent/alias", (st_a.st_dev, st_a.st_ino)))
        self.assertFalse(matcher(str(self.dir_b)))

    async def test_acp_session_list_cache_swr_and_force_refresh(self) -> None:
        mgr = AgyACPManager(str(self.dir_a), self.store)
        mgr.connected = True
        mgr.session_id = "s1"
        mgr.start = AsyncMock()
        mgr.broadcast = AsyncMock()

        rpc_calls = 0
        remote_rows = [
            {"sessionId": "s1", "cwd": str(self.dir_a), "title": "S1", "updatedAt": 100.0},
        ]

        async def fake_rpc(method, params, timeout=None):
            nonlocal rpc_calls
            if method == "session/list":
                rpc_calls += 1
                return {"sessions": list(remote_rows)}
            if method == "session/new":
                return {"sessionId": "s_new"}
            return {}

        mgr._send_request = AsyncMock(side_effect=fake_rpc)

        # 1st call populates cache
        res1 = await mgr.list_sessions()
        self.assertEqual(rpc_calls, 1)
        self.assertEqual({s["session_id"] for s in res1}, {"s1"})

        # 2nd call within TTL hits cache without RPC
        res2 = await mgr.list_sessions()
        self.assertEqual(rpc_calls, 1)
        self.assertEqual({s["session_id"] for s in res2}, {"s1"})

        # Creating a new session updates cache incrementally
        await mgr._create_new_session(clear_history=True, workdir=str(self.dir_a))
        res3 = await mgr.list_sessions()
        self.assertEqual(rpc_calls, 1)
        self.assertIn("s_new", {s["session_id"] for s in res3})

        # Stale cache (>15s, <120s) returns immediately and triggers background refresh
        remote_rows.append(
            {"sessionId": "s_cli", "cwd": str(self.dir_a), "title": "CLI", "updatedAt": 200.0}
        )
        mgr._acp_session_list_cache_time = time.time() - 30.0
        res_stale = await mgr.list_sessions()
        self.assertNotIn("s_cli", {s["session_id"] for s in res_stale})
        self.assertIsNotNone(mgr._acp_session_list_bg_refresh)
        await mgr._acp_session_list_bg_refresh
        self.assertEqual(rpc_calls, 2)

        res_after_swr = await mgr.list_sessions()
        self.assertIn("s_cli", {s["session_id"] for s in res_after_swr})

        # force_refresh bypasses fresh cache
        await mgr.list_sessions(force_refresh=True)
        self.assertEqual(rpc_calls, 3)

    async def test_codex_thread_list_swr_and_incremental_remove(self) -> None:
        cmgr = CodexAppServerManager(str(self.dir_a), self.store)
        cmgr.connected = True
        cmgr.session_id = "th_1"
        cmgr.start = AsyncMock()
        cmgr.broadcast = AsyncMock()

        rpc_calls = 0
        remote_threads = [
            {"id": "th_1", "cwd": str(self.dir_a), "name": "T1", "updatedAt": 100.0},
            {"id": "th_2", "cwd": str(self.dir_a), "name": "T2", "updatedAt": 200.0},
        ]

        async def fake_rpc(method, params, timeout=None):
            nonlocal rpc_calls
            if method == "thread/list":
                rpc_calls += 1
                return {"data": list(remote_threads)}
            return {}

        cmgr._send_request = AsyncMock(side_effect=fake_rpc)

        # Populate cache
        res1 = await cmgr.list_sessions()
        self.assertEqual(rpc_calls, 1)
        self.assertEqual({s["session_id"] for s in res1}, {"th_1", "th_2"})

        # Removing th_2 updates cache incrementally instead of invalidating the whole cache
        await cmgr.remove_session("th_2")
        res2 = await cmgr.list_sessions()
        self.assertEqual(rpc_calls, 1)
        self.assertEqual({s["session_id"] for s in res2}, {"th_1"})

        # SWR refresh when cache is stale (>15s, <120s)
        remote_threads.append(
            {"id": "th_3", "cwd": str(self.dir_a), "name": "T3", "updatedAt": 300.0}
        )
        cmgr._thread_list_cache_time = time.time() - 30.0
        res_stale = await cmgr.list_sessions()
        self.assertNotIn("th_3", {s["session_id"] for s in res_stale})
        self.assertIsNotNone(cmgr._thread_list_bg_refresh)
        await cmgr._thread_list_bg_refresh
        self.assertEqual(rpc_calls, 2)

        res_refreshed = await cmgr.list_sessions()
        self.assertIn("th_3", {s["session_id"] for s in res_refreshed})

        # force_refresh forces an immediate RPC
        await cmgr.list_sessions(force_refresh=True)
        self.assertEqual(rpc_calls, 3)

    async def test_codex_turn_completed_and_fork_preserve_cache_for_non_blocking_swr(self) -> None:
        cmgr = CodexAppServerManager(str(self.dir_a), self.store)
        cmgr.connected = True
        cmgr.session_id = "th_1"
        rt = cmgr._get_or_create_runtime("th_1", workdir=str(self.dir_a), title="Updated Title")
        rt.loaded_in_acp = True
        cmgr.start = AsyncMock()
        cmgr.broadcast = AsyncMock()

        remote_threads = [
            {"id": "th_2", "cwd": str(self.dir_a), "name": "T2", "updatedAt": 200.0},
            {"id": "th_1", "cwd": str(self.dir_a), "name": "Old Title", "updatedAt": 100.0},
        ]
        gate: Optional[asyncio.Event] = None

        async def fake_rpc(method, params=None, timeout=None):
            if method == "thread/list":
                if gate is not None:
                    await gate.wait()
                return {"data": list(remote_threads)}
            if method == "thread/fork":
                return {"thread": {"id": "th_fork", "name": "Forked Title", "updatedAt": 500.0}}
            return {}

        cmgr._send_request = AsyncMock(side_effect=fake_rpc)
        await cmgr.list_sessions()

        # turn/completed touches entry & marks stale without wiping cache to None
        await cmgr._handle_codex_notification(
            "turn/completed", {"threadId": "th_1", "turn": {"status": "completed"}}
        )
        self.assertIsNotNone(cmgr._thread_list_cache)
        self.assertEqual(cmgr._thread_list_cache_time, 0.0)
        self.assertEqual(cmgr._thread_list_cache[0]["id"], "th_1")
        self.assertGreater(cmgr._thread_list_cache[0]["updatedAt"], 100.0)

        # list_sessions returns immediately even when thread/list RPC is slow; changed remote broadcasts once
        gate = asyncio.Event()
        remote_threads = [
            {"id": "th_1", "cwd": str(self.dir_a), "name": "Updated Title", "updatedAt": 300.0},
            {"id": "th_2", "cwd": str(self.dir_a), "name": "T2", "updatedAt": 200.0},
            {"id": "th_cli", "cwd": str(self.dir_a), "name": "CLI", "updatedAt": 250.0},
        ]
        res_fast = await asyncio.wait_for(cmgr.list_sessions(), timeout=0.5)
        self.assertIn("th_1", {s["session_id"] for s in res_fast})
        self.assertNotIn("th_cli", {s["session_id"] for s in res_fast})
        self.assertIsNotNone(cmgr._thread_list_bg_refresh)
        gate.set()
        await cmgr._thread_list_bg_refresh
        self.assertIn("th_cli", {t["id"] for t in cmgr._thread_list_cache})
        cmgr.broadcast.assert_any_await({"type": "sessions_changed"})

        # Unchanged stale refresh must NOT re-broadcast sessions_changed
        before_count = cmgr.broadcast.await_count
        cmgr._mark_thread_cache_stale()
        await cmgr.list_sessions()
        await cmgr._thread_list_bg_refresh
        self.assertEqual(cmgr.broadcast.await_count, before_count)

        # thread/fork preserves & updates cache and marks stale
        gate = None
        await cmgr._fork_current_session("th_1")
        self.assertIsNotNone(cmgr._thread_list_cache)
        self.assertEqual(cmgr._thread_list_cache_time, 0.0)
        self.assertIn("th_fork", {t["id"] for t in cmgr._thread_list_cache})

    async def test_codex_stale_over_120s_and_cold_local_fallback_non_blocking(self) -> None:
        cmgr = CodexAppServerManager(str(self.dir_a), self.store)
        cmgr.connected = True
        cmgr.session_id = "th_1"
        cmgr.start = AsyncMock()
        cmgr.broadcast = AsyncMock()
        cmgr._thread_list_cache = [
            {"id": "th_1", "cwd": str(self.dir_a), "name": "T1", "updatedAt": 100.0}
        ]
        cmgr._thread_list_cache_time = time.time() - 600.0

        gate = asyncio.Event()

        async def slow_rpc(method, params=None, timeout=None):
            if method == "thread/list":
                await gate.wait()
                return {
                    "data": [
                        {"id": "th_1", "cwd": str(self.dir_a), "name": "T1", "updatedAt": 100.0},
                        {"id": "th_new", "cwd": str(self.dir_a), "name": "New", "updatedAt": 200.0},
                    ]
                }
            return {}

        cmgr._send_request = AsyncMock(side_effect=slow_rpc)
        res = await asyncio.wait_for(cmgr.list_sessions(), timeout=0.5)
        self.assertEqual({s["session_id"] for s in res}, {"th_1"})
        gate.set()
        await cmgr._thread_list_bg_refresh
        cmgr.broadcast.assert_any_await({"type": "sessions_changed"})
        res_after = await cmgr.list_sessions()
        self.assertEqual({s["session_id"] for s in res_after}, {"th_1", "th_new"})

        # Cold cache with existing SQLite session returns local list immediately without blocking on start()
        cold_mgr = CodexAppServerManager(str(self.dir_a), self.store)
        cold_mgr.broadcast = AsyncMock()
        self.store.upsert_session(
            "th_local", str(self.dir_a), "Local Cached", updated_at=100.0, profile=cold_mgr.current_profile
        )
        self.store.upsert_item("th_local", {"id": "u1", "type": "user", "text": "hello", "ts": 1.0})

        cold_gate = asyncio.Event()

        async def gated_start() -> None:
            await cold_gate.wait()
            cold_mgr.connected = True

        async def cold_rpc(method, params=None, timeout=None):
            if method == "thread/list":
                return {"data": [{"id": "th_remote", "cwd": str(self.dir_a), "name": "Remote", "updatedAt": 200.0}]}
            return {}

        cold_mgr.start = AsyncMock(side_effect=gated_start)
        cold_mgr._send_request = AsyncMock(side_effect=cold_rpc)

        cold_res = await asyncio.wait_for(cold_mgr.list_sessions(), timeout=0.5)
        self.assertEqual({s["session_id"] for s in cold_res}, {"th_local"})
        self.assertFalse(cold_mgr.connected)
        self.assertEqual(cold_mgr._send_request.await_count, 0)
        self.assertIsNotNone(cold_mgr._thread_list_bg_refresh)

        cold_gate.set()
        await cold_mgr._thread_list_bg_refresh
        self.assertTrue(cold_mgr.connected)
        self.assertEqual(cold_mgr.start.await_count, 1)
        self.assertEqual(cold_mgr._send_request.await_count, 1)
        self.assertEqual([t["id"] for t in (cold_mgr._thread_list_cache or [])], ["th_remote"])
        cold_mgr.broadcast.assert_any_await({"type": "sessions_changed"})

        # Explicit force_refresh awaits start() and thread/list synchronously
        cold_mgr.connected = False
        forced = await cold_mgr.list_sessions(force_refresh=True)
        self.assertEqual(cold_mgr.start.await_count, 2)
        self.assertIn("th_remote", {s["session_id"] for s in forced})

    async def test_codex_spawn_and_initialize_prewarms_thread_list_cache(self) -> None:
        class _IdleStream:
            async def readline(self) -> bytes:
                await asyncio.Future()
                return b""

        class _IdleStdin:
            def write(self, data: bytes) -> None:
                pass

            async def drain(self) -> None:
                pass

        class _IdleProc:
            def __init__(self) -> None:
                self.returncode = None
                self.stdin = _IdleStdin()
                self.stdout = _IdleStream()
                self.stderr = _IdleStream()

            def terminate(self) -> None:
                self.returncode = 0

            def kill(self) -> None:
                self.returncode = -9

            async def wait(self) -> int:
                return 0 if self.returncode is None else self.returncode

        bin_path = self.root / "codex"
        bin_path.write_text("#!/bin/sh\necho codex\n", encoding="utf-8")
        bin_path.chmod(bin_path.stat().st_mode | stat.S_IXUSR)
        codex_home = self.root / ".codex-home"
        codex_home.mkdir()

        mgr = CodexAppServerManager(str(self.dir_a), self.store, profile="codex")
        mgr.broadcast = AsyncMock()
        mgr._send_notification = AsyncMock()
        mgr._refresh_codex_skills = AsyncMock()
        mgr._create_new_session = AsyncMock()

        async def _fake_req(method, params=None, timeout=None):
            if method == "initialize":
                return {"userAgent": "codex-cli/test"}
            if method in ("model/list", "thread/list"):
                return {
                    "data": [{"id": "th_prewarm", "cwd": str(self.dir_a), "name": "Prewarmed", "updatedAt": 123.0}]
                } if method == "thread/list" else {"data": []}
            return {"account": {}} if method == "account/read" else {}

        mgr._send_request = AsyncMock(side_effect=_fake_req)
        with patch.object(config, "resolve_codex_binary", return_value=str(bin_path)), \
             patch.object(config, "ensure_codex_home", return_value=codex_home), \
             patch("asyncio.create_subprocess_exec", AsyncMock(return_value=_IdleProc())):
            await mgr._spawn_and_initialize()
            try:
                self.assertIsNotNone(mgr._thread_list_bg_refresh)
                await mgr._thread_list_bg_refresh
                self.assertEqual([t["id"] for t in (mgr._thread_list_cache or [])], ["th_prewarm"])
                mgr.broadcast.assert_any_await({"type": "sessions_changed"})
            finally:
                await mgr._stop_unlocked()


if __name__ == "__main__":
    unittest.main()
