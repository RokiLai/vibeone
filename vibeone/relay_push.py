"""Forward zero-content Host push notifications over the outbound Relay WebSocket."""

import json
from typing import Any, Awaitable, Callable

from . import config

logger = config.logger
ALLOWED_PUSH_KINDS = {"turn_end", "permission", "activity"}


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
