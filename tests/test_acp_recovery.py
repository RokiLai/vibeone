import asyncio
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from vibeone import config
from vibeone.engines import binary_watch
from vibeone.engines.acp import AgyACPManager, SessionRuntime
from vibeone.engines.acp_parts import recovery as recovery_mod
from vibeone.engines.codex import CodexAppServerManager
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
        self.store._conn.close()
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

    async def test_start_shielded_survives_caller_cancel_and_stop_cancels_inflight(self):
        mgr = AgyACPManager(self.workdir, self.store, profile="agy2")
        started = asyncio.Event()
        allow_finish = asyncio.Event()

        async def _slow_spawn():
            started.set()
            await allow_finish.wait()
            mgr.proc = type("P", (), {"returncode": None})()
            mgr.connected = True

        mgr._spawn_and_initialize = _slow_spawn
        caller = asyncio.create_task(mgr.start())
        await started.wait()
        caller.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await caller

        allow_finish.set()
        await asyncio.sleep(0.05)
        self.assertTrue(mgr.connected)
        self.assertEqual(len(mgr._start_tasks), 0)

        mgr.connected = False
        mgr.proc = None
        started2 = asyncio.Event()
        cancelled_in_spawn = asyncio.Event()

        async def _hung_spawn():
            started2.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled_in_spawn.set()
                raise

        mgr._spawn_and_initialize = _hung_spawn
        caller2 = asyncio.create_task(mgr.start())
        await started2.wait()
        await mgr.stop()
        await asyncio.sleep(0.02)
        self.assertTrue(cancelled_in_spawn.is_set())
        with self.assertRaises(asyncio.CancelledError):
            await caller2

    async def test_run_prompt_turn_auto_resumes_unloaded_session_and_preserves_items(self):
        mgr = self._new_manager()
        mgr.broadcast = AsyncMock()
        mgr.broadcast_status = AsyncMock()
        mgr.available_modes = [{"id": "auto", "name": "Auto"}, {"id": "plan", "name": "Plan"}]
        mgr.available_models = [
            {"modelId": "gemini-4-neon-high", "name": "High"},
            {"modelId": "gemini-4-neon-medium", "name": "Med"},
        ]
        rt = mgr._get_or_create_runtime("s-unloaded", workdir=self.workdir, title="Saved")
        rt.loaded_in_acp = False
        rt.current_mode = "plan"
        rt.current_model = "gemini-4-neon-medium"
        local_item = {"id": "user_keep_1", "type": "user", "text": "local msg", "ts": 1.0}
        rt.items = [local_item]
        rt.items_by_id = {local_item["id"]: local_item}
        self.store.upsert_session("s-unloaded", self.workdir, "Saved", profile="agy2")
        self.store.upsert_item("s-unloaded", local_item)

        mgr._load_or_resume_session = AsyncMock(
            return_value=(
                {
                    "sessionId": "s-unloaded",
                    "modes": {"currentModeId": "auto", "availableModes": mgr.available_modes},
                    "models": {"currentModelId": "gemini-4-neon-high", "availableModels": mgr.available_models},
                },
                [{"id": "replayed_1", "type": "assistant", "text": "do not overwrite"}],
            )
        )
        sent = []

        async def _fake_req(method, params, timeout=None):
            sent.append((method, params))
            return {"stopReason": "end_turn"} if method == "session/prompt" else {}

        mgr._send_request = AsyncMock(side_effect=_fake_req)
        await mgr._run_prompt_turn("s-unloaded", "continue")

        mgr._load_or_resume_session.assert_awaited_once_with("s-unloaded", mgr.workdir)
        self.assertTrue(rt.loaded_in_acp)
        self.assertEqual([m for m, _ in sent], ["session/set_mode", "session/set_model", "session/prompt"])
        self.assertEqual(rt.items[0]["text"], "local msg")

    async def test_set_mode_and_set_model_auto_resume_unloaded_session(self):
        mgr = self._new_manager()
        mgr.broadcast = AsyncMock()
        mgr.broadcast_status = AsyncMock()
        mgr.session_id = "s-idle"
        mgr.available_models = [{"modelId": "m1", "name": "M1"}, {"modelId": "m2", "name": "M2"}]
        rt = mgr._get_or_create_runtime("s-idle", workdir=self.workdir, title="Idle")
        rt.loaded_in_acp = False
        mgr._load_or_resume_session = AsyncMock(
            return_value=({"sessionId": "s-idle", "models": {"currentModelId": "m1", "availableModels": mgr.available_models}}, None)
        )
        mgr._send_request = AsyncMock(return_value={})

        await mgr.set_mode("plan", sid="s-idle")
        self.assertTrue(rt.loaded_in_acp)
        mgr._load_or_resume_session.assert_awaited_once()
        mgr._send_request.assert_any_await("session/set_mode", {"sessionId": "s-idle", "modeId": "plan"}, timeout=10.0)

        rt.loaded_in_acp = False
        mgr._load_or_resume_session.reset_mock()
        mgr._send_request.reset_mock()
        await mgr.set_model("m2", sid="s-idle")
        self.assertTrue(rt.loaded_in_acp)
        mgr._load_or_resume_session.assert_awaited_once()
        mgr._send_request.assert_any_await("session/set_model", {"sessionId": "s-idle", "modelId": "m2"}, timeout=10.0)

    def _new_codex_manager(self, codex_bin: Path) -> CodexAppServerManager:
        mgr = CodexAppServerManager(self.workdir, self.store, profile="codex")
        mgr.connected = True
        mgr.broadcast = AsyncMock()
        mgr._record_spawned_binary(str(codex_bin))
        mgr._stop_unlocked = AsyncMock()
        mgr._spawn_and_initialize = AsyncMock(side_effect=lambda: mgr._record_spawned_binary(str(codex_bin)))
        return mgr

    async def test_pool_check_binary_updates_once_reloads_and_skips_cold_or_locked(self):
        codex_bin = Path(self.workdir) / "codex"
        _make_executable(codex_bin, "#!/bin/sh\necho cv1\n")
        pool = ProfileManagerPool(self.workdir, self.store)

        agy_warm = self._new_manager("agy2")
        agy_cold = self._new_manager("agy_cold")
        agy_cold.connected = False
        agy_locked = self._new_manager("agy_locked")
        codex_warm = self._new_codex_manager(codex_bin)
        for m in (agy_warm, agy_locked, codex_warm):
            m.proc = type("P", (), {"returncode": None})()
        pool._managers = {"agy2": agy_warm, "agy_cold": agy_cold, "agy_locked": agy_locked, "codex": codex_warm}

        self._replace_binary_atomically()
        tmp_c = Path(self.workdir) / "codex.new"
        _make_executable(tmp_c, "#!/bin/sh\necho cv2\n")
        os.replace(tmp_c, codex_bin)

        async with agy_locked._session_lock:
            reloaded = await pool.check_binary_updates_once()

        self.assertEqual(sorted(reloaded), ["agy2", "codex"])
        agy_warm._spawn_and_initialize.assert_awaited_once()
        codex_warm._spawn_and_initialize.assert_awaited_once()
        agy_cold._spawn_and_initialize.assert_not_awaited()
        agy_locked._spawn_and_initialize.assert_not_awaited()

    async def test_pool_binary_check_strict_idle_defers_stale_busy_and_dedupes_logs(self):
        pool = ProfileManagerPool(self.workdir, self.store)
        agy_warm = self._new_manager("agy2")
        agy_warm.proc = type("P", (), {"returncode": None})()
        rt = SessionRuntime("s-long", self.workdir, "Long")
        rt.is_busy = True
        rt.last_activity_ts = time.time() - (recovery_mod.ACP_BINARY_IDLE_STALE_SECONDS + 120.0)
        agy_warm._runtimes["s-long"] = rt
        pool._managers = {"agy2": agy_warm}

        self._replace_binary_atomically()
        with self.assertLogs("vibeone", level="INFO") as logs:
            self.assertEqual(await pool.check_binary_updates_once(), [])
            self.assertEqual(await pool.check_binary_updates_once(), [])
        agy_warm._spawn_and_initialize.assert_not_awaited()
        info_hits = [ln for ln in logs.output if "Detected updated agy binary" in ln]
        self.assertEqual(len(info_hits), 1)

        rt.is_busy = False
        self.assertEqual(await pool.check_binary_updates_once(), ["agy2"])
        agy_warm._spawn_and_initialize.assert_awaited_once()

    async def test_pool_binary_watcher_env_and_background_loop(self):
        with patch.dict(os.environ, {"VIBEONE_BINARY_WATCH_INTERVAL": "0"}):
            self.assertIsNone(binary_watch.resolve_binary_watch_interval())
            pool_off = ProfileManagerPool(self.workdir, self.store)
            self.assertIsNone(pool_off.start_binary_watcher())
        with patch.dict(os.environ, {"VIBEONE_BINARY_WATCH_INTERVAL": "1"}):
            self.assertEqual(binary_watch.resolve_binary_watch_interval(), 5.0)
        with patch.dict(os.environ, {"VIBEONE_BINARY_WATCH_INTERVAL": "invalid"}):
            self.assertEqual(binary_watch.resolve_binary_watch_interval(), 30.0)

        pool = ProfileManagerPool(self.workdir, self.store)
        agy_warm = self._new_manager("agy2")
        agy_warm.proc = type("P", (), {"returncode": None})()
        pool._managers = {"agy2": agy_warm}
        self._replace_binary_atomically()

        task = pool.start_binary_watcher(interval=0.02)
        self.assertIsNotNone(task)
        try:
            for _ in range(25):
                if agy_warm._spawn_and_initialize.await_count >= 1:
                    break
                await asyncio.sleep(0.02)
            agy_warm._spawn_and_initialize.assert_awaited_once()
        finally:
            await pool.stop_binary_watcher()
        self.assertIsNone(pool._binary_watch_task)


if __name__ == "__main__":
    unittest.main()
