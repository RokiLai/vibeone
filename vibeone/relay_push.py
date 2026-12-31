"""Forward zero-content Host push & summary events over the outbound Relay WebSocket."""

import asyncio
import json
from typing import Any, Awaitable, Callable, Optional, Tuple

from . import config

logger = config.logger
ALLOWED_PUSH_KINDS = {"turn_end", "permission", "activity"}

_summary_bridge: Any = None
_summary_get_manager: Optional[Callable[[], Any]] = None
_last_sent_summary: Optional[Tuple[int, int]] = None


def make_relay_push_notifier(bridge: Any) -> Callable[..., Awaitable[bool]]:
    """Return an async notifier that sends zero-content push triggers through Relay."""

    async def notify_push(kind: str = "activity", profile: str = "", session_id: str = "") -> bool:
        ws = getattr(bridge, "_active_ws", None)
        if not getattr(bridge, "connected", False) or ws is None:
            return False
        safe_kind = kind if kind in ALLOWED_PUSH_KINDS else "activity"
        payload = {
            "type": "push_notify",
            "kind": safe_kind,
            "profile": str(profile or "")[:60],
            "session_id": str(session_id or "")[:120],
        }
        try:
            await ws.send(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
            return True
        except Exception as exc:
            logger.debug("Relay push_notify send skipped: %s", exc)
            return False

    return notify_push


def register_relay_summary_reporter(bridge: Any, get_manager: Callable[[], Any]) -> None:
    global _summary_bridge, _summary_get_manager, _last_sent_summary
    _summary_bridge = bridge
    _summary_get_manager = get_manager
    _last_sent_summary = None


def _compute_device_summary(manager: Any) -> Tuple[int, int]:
    unread = 0
    busy = 0
    try:
        active = getattr(manager, "active", manager)
        summary = active.get_total_unread_summary()
        by_prof = summary.get("by_profile") or {}
        if isinstance(by_prof, dict):
            unread = sum(
                max(0, int(v or 0))
                for k, v in by_prof.items()
                if not config.is_muse_profile(k)
            )
        else:
            unread = max(0, int(summary.get("total_unread") or 0))
    except Exception:
        unread = 0
    try:
        mgrs = getattr(manager, "_managers", None)
        if isinstance(mgrs, dict):
            busy = sum(
                1
                for prof, mgr in mgrs.items()
                if not config.is_muse_profile(prof)
                for rt in getattr(mgr, "_runtimes", {}).values()
                if getattr(rt, "is_busy", False)
            )
    except Exception:
        busy = 0
    return unread, busy


async def emit_relay_device_summary(*, force: bool = False) -> bool:
    global _last_sent_summary
    bridge = _summary_bridge
    get_manager = _summary_get_manager
    if bridge is None or get_manager is None:
        return False
    ws = getattr(bridge, "_active_ws", None)
    if not getattr(bridge, "connected", False) or ws is None:
        _last_sent_summary = None
        return False
    unread, busy = _compute_device_summary(get_manager())
    cur = (unread, busy)
    if not force and _last_sent_summary == cur:
        return False
    try:
        await ws.send(
            json.dumps(
                {"type": "device_summary", "unread": unread, "busy": busy},
                separators=(",", ":"),
            )
        )
        _last_sent_summary = cur
        return True
    except Exception:
        return False


def schedule_relay_device_summary(*, force: bool = False) -> None:
    if _summary_bridge is None or _summary_get_manager is None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(emit_relay_device_summary(force=force))
