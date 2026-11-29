import asyncio
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from vibeone.engines.acp import AgyACPManager, SessionRuntime
from vibeone.engines.acp_parts import recovery as recovery_mod
from vibeone.engines.pool import ProfileManagerPool
from vibeone.store import SessionStore


def _make_executable(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class ACPRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.workdir = self._tmp.name
        self.store = SessionStore(Path(self.workdir) / "test.db")
        self.bin_path = Path(self.workdir) / "agy"
        _make_executable(self.bin_path, "#!/bin/sh\necho v1\n")

    async def asyncTearDown(self):
        self._tmp.cleanup()

    def _new_manager(self, profile: str = "agy2") -> AgyACPManager:
        mgr = AgyACPManager(self.workdir, self.store, profile=profile)
        mgr.connected = True
        mgr._record_spawned_binary(str(self.bin_path))
        mgr._stop_unlocked = AsyncMock()
        mgr._spawn_and_initialize = AsyncMock(side_effect=lambda: mgr._record_spawned_binary(str(self.bin_path)))
        return mgr

    def _replace_binary_atomically(self) -> None:
        tmp_new = Path(self.workdir) / "agy.new"
        _make_executable(tmp_new, "#!/bin/sh\necho v2\n")
        os.replace(tmp_new, self.bin_path)

    async def test_binary_update_reloads_before_session_new_when_idle(self):
        mgr = self._new_manager()
        self.assertFalse(mgr.is_binary_updated())

        self._replace_binary_atomically()
        self.assertTrue(mgr.is_binary_updated())

        notified = []
        mgr._on_binary_updated = lambda prof: notified.append(prof)
        mgr._send_request = AsyncMock(return_value={"sessionId": "s-new-1"})

        res = await mgr._send_new_session_with_recovery(self.workdir)
        self.assertEqual(res["sessionId"], "s-new-1")
        self.assertEqual(notified, ["agy2"])
        mgr._stop_unlocked.assert_awaited_once()
        mgr._spawn_and_initialize.assert_awaited_once()
        self.assertFalse(mgr.is_binary_updated())

    async def test_binary_update_defers_reload_when_live_busy_or_pending_permission(self):
        mgr = self._new_manager()
        rt = SessionRuntime("s-live", self.workdir, "Live")
        rt.is_busy = True
        rt.last_activity_ts = time.time()
        mgr._runtimes["s-live"] = rt

        self._replace_binary_atomically()
        reloaded = await mgr.maybe_reload_if_binary_updated(notify_siblings=False)
        self.assertFalse(reloaded)
        mgr._spawn_and_initialize.assert_not_awaited()

        # Even if stale, pending user permission must still block auto-reload.
        rt.last_activity_ts = time.time() - (recovery_mod.ACP_BINARY_IDLE_STALE_SECONDS + 30.0)
        rt.pending_permissions["p1"] = {"request_id": 1}
        reloaded = await mgr.maybe_reload_if_binary_updated(notify_siblings=False)
        self.assertFalse(reloaded)
        mgr._spawn_and_initialize.assert_not_awaited()

    async def test_session_new_timeout_reloads_stale_zombie_busy_and_retries_once(self):
        mgr = self._new_manager()
        rt = SessionRuntime("s-zombie", self.workdir, "Zombie")
        rt.is_busy = True
        rt.loaded_in_acp = True
        rt.last_activity_ts = time.time() - (recovery_mod.ACP_TIMEOUT_STALE_SECONDS + 10.0)
        cancelled = asyncio.Event()

        async def _hung_prompt():
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        rt.prompt_task = asyncio.create_task(_hung_prompt())
        await asyncio.sleep(0)
        mgr._runtimes["s-zombie"] = rt

        calls = []

        async def _fake_send(method, params, timeout=None):
            calls.append(method)
            if len(calls) == 1:
                raise asyncio.TimeoutError()
            return {"sessionId": "s-recovered"}

        mgr._send_request = AsyncMock(side_effect=_fake_send)
        res = await mgr._send_new_session_with_recovery(self.workdir)

        self.assertEqual(res["sessionId"], "s-recovered")
        self.assertEqual(calls, ["session/new", "session/new"])
        mgr._spawn_and_initialize.assert_awaited_once()
        await asyncio.wait_for(cancelled.wait(), timeout=1.0)
        self.assertFalse(rt.is_busy)
        self.assertFalse(rt.loaded_in_acp)
        self.assertTrue(any(it.get("kind") == "acp_restarted" for it in rt.items))

    async def test_session_new_timeout_respects_cooldown_and_live_busy(self):
        mgr = self._new_manager()
        mgr._last_auto_reload_ts = time.time()
        mgr._send_request = AsyncMock(side_effect=asyncio.TimeoutError())

        with self.assertRaises(asyncio.TimeoutError):
            await mgr._send_new_session_with_recovery(self.workdir)
        mgr._spawn_and_initialize.assert_not_awaited()

        # Clear cooldown, add a live busy session -> must NOT kill it.
        mgr._last_auto_reload_ts = 0.0
        rt = SessionRuntime("s-live", self.workdir, "Live")
        rt.is_busy = True
        rt.last_activity_ts = time.time()
        mgr._runtimes["s-live"] = rt

        with self.assertRaises(asyncio.TimeoutError):
            await mgr._send_new_session_with_recovery(self.workdir)
        mgr._spawn_and_initialize.assert_not_awaited()

    async def test_pool_sibling_reload_skips_active_and_codex(self):
        pool = ProfileManagerPool(self.workdir, self.store)
        agy_idle = self._new_manager("agy")
        agy_busy = self._new_manager("agy_busy")
        agy_idle.proc = type("P", (), {"returncode": None})()
        agy_busy.proc = type("P", (), {"returncode": None})()

        rt_live = SessionRuntime("s-busy", self.workdir, "Busy")
        rt_live.is_busy = True
        rt_live.last_activity_ts = time.time()
        agy_busy._runtimes["s-busy"] = rt_live

        pool._managers["agy"] = agy_idle
        pool._managers["agy_busy"] = agy_busy

        self._replace_binary_atomically()
        pool._schedule_sibling_agy_reloads("agy2")
        await asyncio.sleep(0.05)

        agy_idle._spawn_and_initialize.assert_awaited_once()
        agy_busy._spawn_and_initialize.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
