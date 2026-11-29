"""ACP subprocess self-healing: binary update detection and timeout recovery."""

import asyncio
import os
import shutil
import time
import uuid
from typing import Any, Dict, Optional, Tuple

from ... import config

logger = config.logger

ACP_NEW_SESSION_TIMEOUT_SECONDS = 15.0
ACP_BINARY_IDLE_STALE_SECONDS = 180.0
ACP_TIMEOUT_STALE_SECONDS = 30.0
ACP_AUTO_RELOAD_COOLDOWN_SECONDS = 60.0


class ACPRecoveryMixin:
    """Detects updated agy binaries and recovers stuck ACP subprocesses safely."""

    @staticmethod
    def _stat_binary_signature(bin_path: Optional[str]) -> Optional[Tuple[int, int]]:
        if not bin_path:
            return None
        resolved = bin_path
        if not os.path.isabs(resolved):
            found = shutil.which(resolved)
            if not found:
                return None
            resolved = found
        try:
            st = os.stat(resolved)
        except OSError:
            return None
        if not os.access(resolved, os.X_OK):
            return None
        return (int(st.st_ino), int(st.st_mtime_ns))

    def _record_spawned_binary(self, bin_path: str) -> None:
        self._spawned_bin_path = str(bin_path or "")
        self._spawned_bin_sig = self._stat_binary_signature(self._spawned_bin_path)

    def is_binary_updated(self) -> bool:
        bin_path = getattr(self, "_spawned_bin_path", None)
        old_sig = getattr(self, "_spawned_bin_sig", None)
        if not bin_path or old_sig is None:
            return False
        cur_sig = self._stat_binary_signature(bin_path)
        return cur_sig is not None and cur_sig != old_sig

    def _has_live_busy_session(self, stale_after: float) -> bool:
        now = time.time()
        for rt in self._runtimes.values():
            if rt.pending_permissions:
                return True
            if rt.is_busy:
                last_act = float(getattr(rt, "last_activity_ts", 0.0) or 0.0)
                if last_act <= 0.0 or (now - last_act) < stale_after:
                    return True
        return False

    def _can_auto_reload_now(self, stale_after: float) -> bool:
        now = time.time()
        last_reload = float(getattr(self, "_last_auto_reload_ts", 0.0) or 0.0)
        if last_reload > 0.0 and (now - last_reload) < ACP_AUTO_RELOAD_COOLDOWN_SECONDS:
            return False
        return not self._has_live_busy_session(stale_after)

    async def _reload_acp_subprocess_unlocked(self, reason: str) -> None:
        self._last_auto_reload_ts = time.time()
        logger.warning(
            "Auto-reloading ACP subprocess (profile=%s, reason=%s)",
            self.current_profile,
            reason,
        )
        stale_sids = []
        for sid, rt in list(self._runtimes.items()):
            rt.loaded_in_acp = False
            if rt.is_busy:
                stale_sids.append(sid)
                if rt.prompt_task and not rt.prompt_task.done():
                    rt.prompt_task.cancel()
                rt.prompt_task = None
                rt.is_busy = False
                rt.active_assistant_id = None
                rt.active_thought_id = None
                notice = {
                    "id": f"warn_{uuid.uuid4().hex[:12]}",
                    "type": "error",
                    "kind": "acp_restarted",
                    "text": "检测到 ACP 进程无响应或已更新，已自动重启恢复，可点击「继续」接续执行。",
                    "ts": time.time(),
                }
                self._add_or_update_item(notice, sid=sid)

        async with self._start_lock:
            await self._stop_unlocked()
            await self._spawn_and_initialize()

        for sid in stale_sids:
            await self.broadcast({"type": "snapshot", "data": self.get_snapshot(sid=sid)}, sid=sid)
        await self.broadcast_status()
        await self.broadcast({"type": "sessions_changed"})

    async def maybe_reload_if_binary_updated(self, *, notify_siblings: bool = True) -> bool:
        if not self.connected or not self.is_binary_updated():
            return False
        if notify_siblings:
            cb = getattr(self, "_on_binary_updated", None)
            if callable(cb):
                try:
                    cb(self.current_profile)
                except Exception as exc:
                    logger.warning("Sibling ACP reload callback failed: %s", exc)
        if not self._can_auto_reload_now(ACP_BINARY_IDLE_STALE_SECONDS):
            logger.info(
                "Detected updated agy binary for profile=%s, deferring reload while session is active",
                self.current_profile,
            )
            return False
        await self._reload_acp_subprocess_unlocked("binary_updated")
        return True

    async def _send_new_session_with_recovery(self, cwd: str, *, allow_recovery: bool = True) -> Dict[str, Any]:
        if allow_recovery:
            await self.maybe_reload_if_binary_updated(notify_siblings=True)
        try:
            return await self._send_request(
                "session/new",
                {"cwd": cwd, "mcpServers": []},
                timeout=ACP_NEW_SESSION_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            if not allow_recovery or not self._can_auto_reload_now(ACP_TIMEOUT_STALE_SECONDS):
                raise
            await self._reload_acp_subprocess_unlocked("session_new_timeout")
            return await self._send_request(
                "session/new",
                {"cwd": cwd, "mcpServers": []},
                timeout=ACP_NEW_SESSION_TIMEOUT_SECONDS,
            )
