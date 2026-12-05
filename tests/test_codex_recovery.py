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
from vibeone.engines.acp import AgyACPManager, SessionRuntime
from vibeone.engines.acp_parts import recovery as recovery_mod
from vibeone.engines.codex import CodexAppServerManager
from vibeone.engines.pool import ProfileManagerPool
from vibeone.store import SessionStore


def _make_executable(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class _DummyStdin:
    def write(self, data: bytes) -> None:
        pass

    async def drain(self) -> None:
        pass


class _DummyStream:
    async def readline(self) -> bytes:
        return b""


class _DummyProc:
    def __init__(self) -> None:
        self.returncode = None
        self.stdin = _DummyStdin()
        self.stdout = _DummyStream()
        self.stderr = _DummyStream()

    def terminate(self) -> None:
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class CodexRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workdir = self._tmp.name
        self.store = SessionStore(Path(self.workdir) / "test.db")
        self.bin_path = Path(self.workdir) / "codex"
        self.agy_bin_path = Path(self.workdir) / "agy"
        _make_executable(self.bin_path, "#!/bin/sh\necho codex-v1\n")
        _make_executable(self.agy_bin_path, "#!/bin/sh\necho agy-v1\n")

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._tmp.cleanup()

    def _new_manager(self, profile: str = "codex") -> CodexAppServerManager:
        mgr = CodexAppServerManager(self.workdir, self.store, profile=profile)
        mgr.connected = True
        mgr.broadcast = AsyncMock()
        mgr._write_json = AsyncMock()
        mgr._record_spawned_binary(str(self.bin_path))
        mgr._stop_unlocked = AsyncMock()
        mgr._spawn_and_initialize = AsyncMock(
            side_effect=lambda: mgr._record_spawned_binary(str(self.bin_path))
        )
        return mgr

    def _new_agy_manager(self, profile: str = "agy") -> AgyACPManager:
        mgr = AgyACPManager(self.workdir, self.store, profile=profile)
        mgr.connected = True
        mgr.broadcast = AsyncMock()
        mgr._record_spawned_binary(str(self.agy_bin_path))
        mgr._stop_unlocked = AsyncMock()
        mgr._spawn_and_initialize = AsyncMock(
            side_effect=lambda: mgr._record_spawned_binary(str(self.agy_bin_path))
        )
        return mgr

    @staticmethod
    def _replace_atomically(path: Path, body: str) -> None:
        tmp_new = path.parent / f"{path.name}.new"
        _make_executable(tmp_new, body)
        os.replace(tmp_new, path)

    async def test_codex_binary_update_reloads_before_thread_start_when_idle(self) -> None:
        mgr = self._new_manager()
        self.assertFalse(mgr.is_binary_updated())

        async def _respawn_with_new_default() -> None:
            mgr._default_model_id = "gpt-5.4-reloaded"
            mgr._record_spawned_binary(str(self.bin_path))

        mgr._spawn_and_initialize = AsyncMock(side_effect=_respawn_with_new_default)
        self._replace_atomically(self.bin_path, "#!/bin/sh\necho codex-v2\n")
        self.assertTrue(mgr.is_binary_updated())

        notified = []
        mgr._on_binary_updated = lambda prof: notified.append(prof)
        mgr._send_request = AsyncMock(return_value={"thread": {"id": "thr-new-1"}})

        res = await mgr._send_new_session_with_recovery(self.workdir)
        self.assertEqual(res["thread"]["id"], "thr-new-1")
        self.assertEqual(notified, ["codex"])
        mgr._stop_unlocked.assert_awaited_once()
        mgr._spawn_and_initialize.assert_awaited_once()
        self.assertFalse(mgr.is_binary_updated())
        method, params = mgr._send_request.call_args[0]
        self.assertEqual(method, "thread/start")
        self.assertEqual(params["model"], "gpt-5.4-reloaded")

    async def test_codex_resolver_detects_binary_path_switch_and_handles_missing_gap(self) -> None:
        bin_v1 = Path(self.workdir) / "codex-v1"
        bin_v2 = Path(self.workdir) / "codex-v2"
        _make_executable(bin_v1, "#!/bin/sh\necho v1\n")
        _make_executable(bin_v2, "#!/bin/sh\necho v2\n")

        current_bin = [str(bin_v1)]
        mgr = self._new_manager()
        with patch.object(config, "resolve_codex_binary", side_effect=lambda: current_bin[0]):
            mgr._record_spawned_binary(str(bin_v1), via_resolver=True)
            self.assertFalse(mgr.is_binary_updated())

            # Mid-upgrade gap where resolver temporarily sees None should NOT trigger reload
            current_bin[0] = None
            self.assertFalse(mgr.is_binary_updated())

            # Resolver points to a new versioned binary path while old binary still exists
            current_bin[0] = str(bin_v2)
            self.assertTrue(mgr.is_binary_updated())

            # Still detected if old binary was removed
            bin_v1.unlink()
            self.assertTrue(mgr.is_binary_updated())

    async def test_codex_binary_update_defers_reload_when_live_busy_or_pending_permission(self) -> None:
        mgr = self._new_manager()
        rt = SessionRuntime("thr-live", self.workdir, "Live")
        rt.is_busy = True
        rt.last_activity_ts = 0.0
        mgr._runtimes["thr-live"] = rt

        await mgr._handle_codex_notification(
            "item/agentMessage/delta",
            {"threadId": "thr-live", "itemId": "m1", "delta": "working"},
        )
        self.assertGreater(rt.last_activity_ts, 0.0)

        self._replace_atomically(self.bin_path, "#!/bin/sh\necho codex-v2\n")
        reloaded = await mgr.maybe_reload_if_binary_updated(notify_siblings=False)
        self.assertFalse(reloaded)
        mgr._spawn_and_initialize.assert_not_awaited()

        # Pending user permission must still block auto-reload even when activity is stale
        await mgr._handle_server_request(
            77,
            "item/commandExecution/requestApproval",
            {"threadId": "thr-live", "itemId": "cmd1", "command": "ls"},
        )
        rt.last_activity_ts = time.time() - (recovery_mod.ACP_BINARY_IDLE_STALE_SECONDS + 30.0)
        reloaded = await mgr.maybe_reload_if_binary_updated(notify_siblings=False)
        self.assertFalse(reloaded)
        mgr._spawn_and_initialize.assert_not_awaited()

        # Resolving permission refreshes last_activity_ts so active turn isn't killed immediately
        ok = await mgr.respond_permission("77", "accept")
        self.assertTrue(ok)
        self.assertGreater(rt.last_activity_ts, time.time() - 5.0)
        reloaded = await mgr.maybe_reload_if_binary_updated(notify_siblings=False)
        self.assertFalse(reloaded)
        mgr._spawn_and_initialize.assert_not_awaited()

    async def test_codex_thread_start_timeout_reloads_stale_zombie_busy_and_retries_once(self) -> None:
        mgr = self._new_manager()
        rt = SessionRuntime("thr-zombie", self.workdir, "Zombie")
        rt.is_busy = True
        rt.loaded_in_acp = True
        rt.last_activity_ts = time.time() - (recovery_mod.ACP_TIMEOUT_STALE_SECONDS + 10.0)
        cancelled = asyncio.Event()

        async def _hung_prompt() -> None:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        rt.prompt_task = asyncio.create_task(_hung_prompt())
        await asyncio.sleep(0)
        mgr._runtimes["thr-zombie"] = rt

        calls = []

        async def _fake_send(method, params, timeout=None):
            calls.append(method)
            if len(calls) == 1:
                raise asyncio.TimeoutError()
            return {"thread": {"id": "thr-recovered"}}

        mgr._send_request = AsyncMock(side_effect=_fake_send)
        res = await mgr._send_new_session_with_recovery(self.workdir)

        self.assertEqual(res["thread"]["id"], "thr-recovered")
        self.assertEqual(calls, ["thread/start", "thread/start"])
        mgr._spawn_and_initialize.assert_awaited_once()
        await asyncio.wait_for(cancelled.wait(), timeout=1.0)
        self.assertFalse(rt.is_busy)
        self.assertFalse(rt.loaded_in_acp)
        self.assertTrue(
            any(
                it.get("kind") == "codex_restarted" and "Codex" in str(it.get("text") or "")
                for it in rt.items
            )
        )

    async def test_codex_thread_start_timeout_respects_cooldown_and_live_busy(self) -> None:
        mgr = self._new_manager()
        mgr._last_auto_reload_ts = time.time()
        mgr._send_request = AsyncMock(side_effect=asyncio.TimeoutError())

        with self.assertRaises(asyncio.TimeoutError):
            await mgr._send_new_session_with_recovery(self.workdir)
        mgr._spawn_and_initialize.assert_not_awaited()

        mgr._last_auto_reload_ts = 0.0
        rt = SessionRuntime("thr-live", self.workdir, "Live")
        rt.is_busy = True
        rt.last_activity_ts = time.time()
        mgr._runtimes["thr-live"] = rt

        with self.assertRaises(asyncio.TimeoutError):
            await mgr._send_new_session_with_recovery(self.workdir)
        mgr._spawn_and_initialize.assert_not_awaited()

    async def test_codex_spawn_and_initialize_records_binary_and_disables_nested_recovery(self) -> None:
        mgr = CodexAppServerManager(self.workdir, self.store, profile="codex")
        mgr.broadcast = AsyncMock()
        codex_home = Path(self.workdir) / ".codex-home"
        codex_home.mkdir()
        proc = _DummyProc()

        async def _fake_req(method, params=None, timeout=None):
            if method == "initialize":
                return {"userAgent": "codex-cli/test"}
            if method == "model/list":
                return {"data": []}
            if method == "account/read":
                return {"account": {}}
            return {}

        mgr._send_request = AsyncMock(side_effect=_fake_req)
        mgr._send_notification = AsyncMock()
        mgr._refresh_codex_skills = AsyncMock()
        mgr._create_new_session = AsyncMock()

        with patch.object(config, "resolve_codex_binary", return_value=str(self.bin_path)), \
             patch.object(config, "ensure_codex_home", return_value=codex_home), \
             patch("asyncio.create_subprocess_exec", AsyncMock(return_value=proc)):
            await mgr._spawn_and_initialize()
            try:
                self.assertEqual(mgr._spawned_bin_path, str(self.bin_path))
                self.assertTrue(mgr._spawned_bin_via_resolver)
                self.assertIsNotNone(mgr._spawned_bin_sig)
                mgr._create_new_session.assert_awaited_once_with(clear_history=True, allow_recovery=False)
            finally:
                await mgr._stop_unlocked()

    async def test_pool_codex_sibling_reload_skips_active_and_agy(self) -> None:
        codex_profiles_dir = Path(self.workdir) / "codex_profiles"
        (codex_profiles_dir / "codex_work").mkdir(parents=True)
        (codex_profiles_dir / "codex_busy").mkdir(parents=True)
        agy_profiles_dir = Path(self.workdir) / "agy_profiles"
        (agy_profiles_dir / "agy").mkdir(parents=True)

        orig_codex_dir = config.CODEX_PROFILES_DIR
        orig_agy_dir = config.AGY_PROFILES_DIR
        config.CODEX_PROFILES_DIR = codex_profiles_dir
        config.AGY_PROFILES_DIR = agy_profiles_dir
        try:
            pool = ProfileManagerPool(self.workdir, self.store)
            self.assertEqual(pool._create_manager("codex_work")._on_binary_updated, pool._schedule_sibling_codex_reloads)
            self.assertEqual(pool._create_manager("agy")._on_binary_updated, pool._schedule_sibling_agy_reloads)

            codex_idle = self._new_manager("codex_work")
            codex_busy = self._new_manager("codex_busy")
            agy_idle = self._new_agy_manager("agy")
            for m in (codex_idle, codex_busy, agy_idle):
                m.proc = type("P", (), {"returncode": None})()

            rt_live = SessionRuntime("thr-busy", self.workdir, "Busy")
            rt_live.is_busy = True
            rt_live.last_activity_ts = time.time()
            codex_busy._runtimes["thr-busy"] = rt_live

            pool._managers["codex_work"] = codex_idle
            pool._managers["codex_busy"] = codex_busy
            pool._managers["agy"] = agy_idle

            self._replace_atomically(self.bin_path, "#!/bin/sh\necho codex-v2\n")
            self._replace_atomically(self.agy_bin_path, "#!/bin/sh\necho agy-v2\n")

            pool._schedule_sibling_codex_reloads("codex")
            await asyncio.sleep(0.05)

            codex_idle._spawn_and_initialize.assert_awaited_once()
            codex_busy._spawn_and_initialize.assert_not_awaited()
            agy_idle._spawn_and_initialize.assert_not_awaited()

            pool._schedule_sibling_agy_reloads("agy2")
            await asyncio.sleep(0.05)

            agy_idle._spawn_and_initialize.assert_awaited_once()
            codex_busy._spawn_and_initialize.assert_not_awaited()
        finally:
            config.CODEX_PROFILES_DIR = orig_codex_dir
            config.AGY_PROFILES_DIR = orig_agy_dir

    async def test_reset_session_reloads_updated_codex_binary_when_empty(self) -> None:
        mgr = self._new_manager()
        mgr.proc = _DummyProc()
        mgr.session_id = "thr-empty"
        mgr._get_or_create_runtime("thr-empty", workdir=self.workdir, title="新会话")
        mgr._mark_session_empty("thr-empty")
        mgr._send_request = AsyncMock(
            return_value={"thread": {"id": "thr-fresh", "name": "新会话"}}
        )

        self._replace_atomically(self.bin_path, "#!/bin/sh\necho codex-v2\n")
        new_sid = await mgr.reset_session()

        self.assertEqual(new_sid, "thr-fresh")
        mgr._stop_unlocked.assert_awaited_once()
        mgr._spawn_and_initialize.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
