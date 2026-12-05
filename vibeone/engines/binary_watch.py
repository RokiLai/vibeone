"""Proactive background binary-update detection and safe idle reload mixin."""

import asyncio
import math
import os
from typing import List, Optional

from .. import config
from .acp import AgyACPManager
from .codex import CodexAppServerManager

logger = config.logger

DEFAULT_BINARY_WATCH_INTERVAL_SECONDS = 30.0
MIN_BINARY_WATCH_INTERVAL_SECONDS = 5.0


def resolve_binary_watch_interval() -> Optional[float]:
    raw = os.environ.get("VIBEONE_BINARY_WATCH_INTERVAL")
    if raw is None:
        return DEFAULT_BINARY_WATCH_INTERVAL_SECONDS
    cleaned = raw.strip().lower()
    if not cleaned:
        return DEFAULT_BINARY_WATCH_INTERVAL_SECONDS
    if cleaned in {"0", "off", "false", "none", "disabled"}:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        logger.warning(
            "Invalid VIBEONE_BINARY_WATCH_INTERVAL=%r; falling back to %.1fs",
            raw,
            DEFAULT_BINARY_WATCH_INTERVAL_SECONDS,
        )
        return DEFAULT_BINARY_WATCH_INTERVAL_SECONDS
    if not math.isfinite(val) or val < 0:
        logger.warning(
            "Invalid VIBEONE_BINARY_WATCH_INTERVAL=%r; falling back to %.1fs",
            raw,
            DEFAULT_BINARY_WATCH_INTERVAL_SECONDS,
        )
        return DEFAULT_BINARY_WATCH_INTERVAL_SECONDS
    if val == 0:
        return None
    return max(MIN_BINARY_WATCH_INTERVAL_SECONDS, val)


class PoolBinaryWatchMixin:
    """Sibling reload scheduling and periodic background binary update watcher."""

    def _schedule_sibling_reloads(self, trigger_profile: str, *, is_codex: bool) -> None:
        engine_label = "Codex" if is_codex else "ACP"
        for prof, mgr in list(self._managers.items()):
            mgr_is_codex = isinstance(mgr, CodexAppServerManager) or config.is_codex_profile(prof)
            if prof == trigger_profile or mgr_is_codex != is_codex:
                continue
            if not self._is_warm(mgr) or not getattr(mgr, "is_binary_updated", lambda: False)():
                continue

            async def _reload_one(target_prof: str, target_mgr: AgyACPManager) -> None:
                try:
                    async with target_mgr._session_lock:
                        await target_mgr.maybe_reload_if_binary_updated(notify_siblings=False)
                except Exception as exc:
                    logger.warning(
                        "Background sibling %s reload failed for %s: %s",
                        engine_label,
                        target_prof,
                        exc,
                    )

            try:
                asyncio.create_task(_reload_one(prof, mgr))
            except RuntimeError:
                pass

    def _schedule_sibling_agy_reloads(self, trigger_profile: str) -> None:
        self._schedule_sibling_reloads(trigger_profile, is_codex=False)

    def _schedule_sibling_codex_reloads(self, trigger_profile: str) -> None:
        self._schedule_sibling_reloads(trigger_profile, is_codex=True)

    async def check_binary_updates_once(self) -> List[str]:
        reloaded: List[str] = []
        for prof, mgr in list(self._managers.items()):
            if not self._is_warm(mgr) or not getattr(mgr, "is_binary_updated", lambda: False)():
                continue
            prof_lock = self._get_profile_lock(prof)
            if prof_lock.locked() or mgr._session_lock.locked():
                continue
            try:
                async with prof_lock:
                    async with mgr._session_lock:
                        if self._managers.get(prof) is not mgr or not self._is_warm(mgr):
                            continue
                        if await mgr.maybe_reload_if_binary_updated(
                            notify_siblings=False,
                            require_strict_idle=True,
                        ):
                            reloaded.append(prof)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Background binary check failed for %s: %s", prof, exc)
        return reloaded

    def start_binary_watcher(self, interval: Optional[float] = None) -> Optional[asyncio.Task]:
        existing = getattr(self, "_binary_watch_task", None)
        if existing is not None and not existing.done():
            return existing
        eff_interval = resolve_binary_watch_interval() if interval is None else float(interval)
        if eff_interval is None or eff_interval <= 0:
            return None

        async def _watch_loop() -> None:
            try:
                while True:
                    await asyncio.sleep(eff_interval)
                    try:
                        await self.check_binary_updates_once()
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        logger.warning("Background binary watcher iteration failed: %s", exc)
            except asyncio.CancelledError:
                return

        task = asyncio.create_task(_watch_loop(), name="engine-binary-watcher")
        self._binary_watch_task = task
        task.add_done_callback(
            lambda t: setattr(self, "_binary_watch_task", None)
            if getattr(self, "_binary_watch_task", None) is t
            else None
        )
        logger.info("Started background engine binary watcher (interval=%.1fs)", eff_interval)
        return task

    async def stop_binary_watcher(self) -> None:
        task = getattr(self, "_binary_watch_task", None)
        self._binary_watch_task = None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
