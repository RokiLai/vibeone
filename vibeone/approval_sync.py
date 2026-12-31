"""Multi-client approval deduplication and convergence helpers."""

import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Dict, Optional

_MAX_RESOLVED_HISTORY = 200


def record_permission_resolved(
    mgr: Any,
    key: str,
    option_id: Optional[str],
    cancelled: bool,
) -> Dict[str, Any]:
    """Record a resolved permission key so concurrent clients receive deterministic feedback."""
    history = getattr(mgr, "_resolved_permissions", None)
    if not isinstance(history, OrderedDict):
        history = OrderedDict()
        setattr(mgr, "_resolved_permissions", history)
    entry = {
        "key": str(key),
        "option_id": option_id,
        "cancelled": bool(cancelled),
        "resolved_at": time.time(),
    }
    history[str(key)] = entry
    while len(history) > _MAX_RESOLVED_HISTORY:
        history.popitem(last=False)
    return entry


def get_resolved_permission(mgr: Any, key: str) -> Optional[Dict[str, Any]]:
    history = getattr(mgr, "_resolved_permissions", None)
    if isinstance(history, OrderedDict):
        return history.get(str(key))
    return None


async def sync_duplicate_permission(
    mgr: Any,
    key: str,
    send_json: Callable[[Dict[str, Any]], Awaitable[bool]],
) -> None:
    """Converge a late/duplicate approval click by clearing its card and notifying the caller."""
    skey = str(key)
    prev = get_resolved_permission(mgr, skey)
    await send_json(
        {
            "type": "permission_resolved",
            "data": {
                "key": skey,
                "option_id": prev.get("option_id") if prev else None,
                "cancelled": bool(prev.get("cancelled", True)) if prev else True,
                "already_resolved": True,
            },
        }
    )
    msg = "该权限请求已被其他设备处理" if prev else "该权限请求已过期或已处理"
    await send_json({"type": "toast", "data": {"level": "info", "message": msg}})
