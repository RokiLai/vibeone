"""ACP subprocess self-healing: binary update detection and timeout recovery."""

import asyncio
import os
import shutil
import time
import uuid
from typing import Any, Dict, Optional, Set, Tuple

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

    def _recovery_engine_meta(self) -> Tuple[str, str, str]:
        if getattr(self, "backend", "agy") == "codex":
            return ("Codex", "codex", "codex_restarted")
        return ("ACP", "agy", "acp_restarted")

    def _resolve_current_binary(self) -> Optional[str]:
        try:
            return config.resolve_agy_binary(for_profile=self.current_profile)
        except Exception:
            return None

    def _record_spawned_binary(self, bin_path: str, *, via_resolver: bool = False) -> None:
        self._spawned_bin_path = str(bin_path or "")
        self._spawned_bin_sig = self._stat_binary_signature(self._spawned_bin_path)
        self._spawned_bin_via_resolver = bool(via_resolver)
        self._deferred_binary_log_sig = None

    def _current_binary_marker(self) -> Optional[Tuple[str, Tuple[int, int]]]:
        bin_path = getattr(self, "_spawned_bin_path", None)
        if not bin_path:
            return None
        target_path = bin_path
        if getattr(self, "_spawned_bin_via_resolver", False):
            resolved = self._resolve_current_binary()
            if not resolved:
                return None
            target_path = resolved
        cur_sig = self._stat_binary_signature(target_path)
        if cur_sig is None:
            return None
        return (target_path, cur_sig)

    def is_binary_updated(self) -> bool:
        bin_path = getattr(self, "_spawned_bin_path", None)
        old_sig = getattr(self, "_spawned_bin_sig", None)
        if not bin_path or old_sig is None:
            return False
        marker = self._current_binary_marker()
        if marker is None:
            return False
        target_path, cur_sig = marker
        if cur_sig != old_sig:
            return True
        if target_path != bin_path:
            try:
                return os.path.realpath(target_path) != os.path.realpath(bin_path)
            except OSError:
                return True
        return False

    def _has_any_active_session(self) -> bool:
        if getattr(self, "_fallback_permissions", None):
            return True
        return any(rt.is_busy or rt.pending_permissions for rt in self._runtimes.values())

    def _has_live_busy_session(self, stale_after: float) -> bool:
        if getattr(self, "_fallback_permissions", None):
            return True
        now = time.time()
        for rt in self._runtimes.values():
            if rt.pending_permissions:
                return True
            if rt.is_busy:
                last_act = float(getattr(rt, "last_activity_ts", 0.0) or 0.0)
                if last_act <= 0.0 or (now - last_act) < stale_after:
                    return True
        return False

    def _can_auto_reload_now(self, stale_after: float, *, strict_idle: bool = False) -> bool:
        now = time.time()
        last_reload = float(getattr(self, "_last_auto_reload_ts", 0.0) or 0.0)
        if last_reload > 0.0 and (now - last_reload) < ACP_AUTO_RELOAD_COOLDOWN_SECONDS:
            return False
        if strict_idle:
            return not self._has_any_active_session()
        return not self._has_live_busy_session(stale_after)

    async def _run_start_shielded(self, *, stop_first: bool = False) -> None:
        if not stop_first and self.proc and self.proc.returncode is None and self.connected:
            return

        async def _inner() -> None:
            async with self._start_lock:
                if not stop_first and self.proc and self.proc.returncode is None and self.connected:
                    return
                if stop_first:
                    await self._stop_unlocked()
                await self._spawn_and_initialize()

        start_tasks: Optional[Set[asyncio.Task]] = getattr(self, "_start_tasks", None)
        if start_tasks is None:
            start_tasks = set()
            self._start_tasks = start_tasks
        task = asyncio.create_task(_inner())
        start_tasks.add(task)
        task.add_done_callback(start_tasks.discard)
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            def _consume_detached(done_task: asyncio.Task) -> None:
                if done_task.cancelled():
                    return
                exc = done_task.exception()
                if exc is not None:
                    logger.warning(
                        "Detached engine startup failed (profile=%s): %s",
                        getattr(self, "current_profile", "-"),
                        exc,
                    )

            if task.done():
                _consume_detached(task)
            else:
                task.add_done_callback(_consume_detached)
            raise

    async def _reload_acp_subprocess_unlocked(self, reason: str) -> None:
        self._last_auto_reload_ts = time.time()
        engine_label, _, restart_kind = self._recovery_engine_meta()
        logger.warning(
            "Auto-reloading %s subprocess (profile=%s, reason=%s)",
            engine_label,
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
                    "kind": restart_kind,
                    "text": f"检测到 {engine_label} 进程无响应或已更新，已自动重启恢复，可点击「继续」接续执行。",
                    "ts": time.time(),
                }
                self._add_or_update_item(notice, sid=sid)

        await self._run_start_shielded(stop_first=True)

        for sid in stale_sids:
            await self.broadcast({"type": "snapshot", "data": self.get_snapshot(sid=sid)}, sid=sid)
        await self.broadcast_status()
        await self.broadcast({"type": "sessions_changed"})

    async def maybe_reload_if_binary_updated(
        self,
        *,
        notify_siblings: bool = True,
        require_strict_idle: bool = False,
    ) -> bool:
        if not self.connected or not self.is_binary_updated():
            return False
        engine_label, bin_label, _ = self._recovery_engine_meta()
        if notify_siblings:
            cb = getattr(self, "_on_binary_updated", None)
            if callable(cb):
                try:
                    cb(self.current_profile)
                except Exception as exc:
                    logger.warning("Sibling %s reload callback failed: %s", engine_label, exc)
        if not self._can_auto_reload_now(ACP_BINARY_IDLE_STALE_SECONDS, strict_idle=require_strict_idle):
            marker = self._current_binary_marker()
            prev_marker = getattr(self, "_deferred_binary_log_sig", None)
            if marker is None or marker != prev_marker:
                self._deferred_binary_log_sig = marker
                logger.info(
                    "Detected updated %s binary for profile=%s, deferring reload while session is active",
                    bin_label,
                    self.current_profile,
                )
            else:
                logger.debug(
                    "Deferred %s binary reload still waiting for active session (profile=%s)",
                    bin_label,
                    self.current_profile,
                )
            return False
        await self._reload_acp_subprocess_unlocked("binary_updated")
        return True

    async def _ensure_session_loaded(
        self,
        sid: str,
        *,
        restore_mode: bool = True,
        restore_model: bool = True,
    ) -> None:
        clean_sid = str(sid or "").strip()
        if not clean_sid:
            return
        if not self.connected:
            await self.start()
        rt = self._get_or_create_runtime(clean_sid)
        if rt.loaded_in_acp and self.connected:
            return
        async with self._session_lock:
            if not self.connected:
                await self.start()
            rt = self._get_or_create_runtime(clean_sid)
            if rt.loaded_in_acp and self.connected:
                return
            target_cwd = rt.workdir if (rt.workdir and os.path.isdir(rt.workdir)) else self.workdir
            desired_mode = rt.current_mode
            desired_model = rt.current_model
            load_res, _ = await self._load_or_resume_session(clean_sid, target_cwd)
            rt.loaded_in_acp = True
            if getattr(self, "backend", "agy") == "codex":
                if not desired_mode or not desired_model:
                    self._apply_codex_session_meta(load_res, rt=rt)
                if desired_mode:
                    rt.current_mode = desired_mode
                if desired_model:
                    rt.current_model = desired_model
            else:
                self._apply_session_meta(load_res, rt=rt)
                if restore_mode:
                    target_mode = desired_mode or self._resolve_default_mode_id()
                    if target_mode and rt.current_mode != target_mode:
                        try:
                            await self._send_request(
                                "session/set_mode",
                                {"sessionId": clean_sid, "modeId": target_mode},
                                timeout=10.0,
                            )
                            rt.current_mode = target_mode
                        except Exception as exc:
                            logger.warning(
                                "Could not restore ACP mode %s for %s: %s",
                                target_mode,
                                clean_sid[:8],
                                exc,
                            )
                if restore_model:
                    target_model = desired_model or self._get_preferred_model()
                    valid_ids = self._get_available_model_ids()
                    if (
                        target_model
                        and rt.current_model != target_model
                        and (not valid_ids or target_model in valid_ids)
                    ):
                        try:
                            await self._send_request(
                                "session/set_model",
                                {"sessionId": clean_sid, "modelId": target_model},
                                timeout=10.0,
                            )
                            rt.current_model = target_model
                        except Exception as exc:
                            logger.warning(
                                "Could not restore ACP model %s for %s: %s",
                                target_model,
                                clean_sid[:8],
                                exc,
                            )
            engine_label, _, _ = self._recovery_engine_meta()
            logger.info(
                "Auto-resumed unloaded %s session %s before request (cwd=%s)",
                engine_label,
                clean_sid[:8],
                target_cwd,
            )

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
