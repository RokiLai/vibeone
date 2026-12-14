"""Host-side Muse HTTP/signal bridge over the existing VibeOne Relay tunnel."""

import base64
import json
from typing import Any, Awaitable, Callable, Dict

from . import config
from .relay_asgi import invoke_asgi_http

logger = config.logger
SendRelayFn = Callable[[Dict[str, Any]], Awaitable[None]]


def build_muse_hello_fields(app: Any) -> Dict[str, Any]:
    """Return optional host_hello fields advertising Muse support and current version."""
    mgr = getattr(getattr(app, "state", None), "muse_manager", None)
    if mgr is None:
        return {}
    try:
        return {
            "muse_enabled": True,
            "muse_version": int(mgr.get_signal_version()),
        }
    except Exception:
        return {}


async def handle_muse_http_request(
    app: Any,
    msg: Dict[str, Any],
    send_fn: SendRelayFn,
) -> None:
    """Bridge a proxied /api/muse/v1/* HTTP request from vibeone-relay to local FastAPI."""
    req_id = str(msg.get("req_id") or "").strip()
    if not req_id:
        return
    method = str(msg.get("method") or "GET").upper()
    path = str(msg.get("path") or "")
    if not path.startswith("/api/muse/v1"):
        body = json.dumps(
            {"error": {"code": "not_found", "message": "invalid muse proxy path"}}
        ).encode("utf-8")
        await send_fn(
            {
                "type": "muse_http_resp",
                "req_id": req_id,
                "status": 404,
                "headers": {"content-type": "application/json"},
                "body_b64": base64.b64encode(body).decode("ascii"),
            }
        )
        return

    raw_headers = msg.get("headers") if isinstance(msg.get("headers"), dict) else {}
    body_b64 = str(msg.get("body_b64") or "")
    try:
        body_bytes = base64.b64decode(body_b64) if body_b64 else b""
    except Exception:
        body_bytes = b""

    try:
        # IMPORTANT: pass auth_token="" so local VibeOne internal token is NEVER injected.
        status, resp_headers, resp_body = await invoke_asgi_http(
            app,
            method=method,
            path=path,
            headers=raw_headers,
            body=body_bytes,
            auth_token="",
        )
    except Exception as exc:
        logger.warning("Muse relay HTTP bridge failed (%s %s): %s", method, path, exc)
        err_body = json.dumps(
            {"error": {"code": "internal_error", "message": "local bridge error"}}
        ).encode("utf-8")
        status = 500
        resp_headers = {"content-type": "application/json"}
        resp_body = err_body

    await send_fn(
        {
            "type": "muse_http_resp",
            "req_id": req_id,
            "status": int(status),
            "headers": resp_headers,
            "body_b64": base64.b64encode(resp_body).decode("ascii"),
        }
    )


async def send_muse_signal_to_relay(relay_bridge: Any, version: int) -> bool:
    """Push a new monotonic Muse signal version over the active Relay host WebSocket."""
    if relay_bridge is None or not getattr(relay_bridge, "connected", False):
        return False
    ws = getattr(relay_bridge, "_active_ws", None)
    if ws is None:
        return False
    try:
        await ws.send(
            json.dumps(
                {"type": "muse_signal", "version": int(version)},
                separators=(",", ":"),
            )
        )
        return True
    except Exception as exc:
        logger.warning("Failed pushing Muse signal v%s to relay: %s", version, exc)
        return False
