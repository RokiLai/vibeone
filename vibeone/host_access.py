"""Host network access boundary: local loopback or the in-process Relay bridge only."""

import base64
import json
from typing import Any, Dict, Mapping, Optional
from urllib.parse import parse_qs, urlparse

ACCESS_LOOPBACK = "loopback"
ACCESS_RELAY = "relay"
ACCESS_EXTERNAL = "external"
RELAY_SCOPE_KEY = "vibeone.relay_internal"
DIRECT_ACCESS_DISABLED = "Direct remote access is disabled; use the local loopback address or Relay."
LOCAL_MUSE_DISABLED = "Local Muse is disabled; Muse is served by Relay."

_LOOPBACK_IPS = {"127.0.0.1", "::1"}
_LOOPBACK_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}
_PROXY_FORWARD_HEADERS = (
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-forwarded-port",
    "x-real-ip",
    "forwarded",
    "cf-connecting-ip",
)


def is_direct_loopback_request(peer_host: str, headers: Mapping[str, str]) -> bool:
    """Return True ONLY for direct 127.0.0.1/::1 requests with no proxy headers and loopback Host."""
    if str(peer_host or "").strip() not in _LOOPBACK_IPS:
        return False
    lower_headers = {str(k).lower(): str(v).strip() for k, v in (headers or {}).items()}
    if any(lower_headers.get(h) for h in _PROXY_FORWARD_HEADERS):
        return False
    raw_host = lower_headers.get("host", "")
    if not raw_host:
        return False
    try:
        parsed = urlparse("http://" + raw_host)
        return (not parsed.username and not parsed.path and not parsed.query and not parsed.fragment
                and "," not in raw_host and parsed.hostname in _LOOPBACK_HOSTNAMES
                and (parsed.port is None or parsed.port > 0))
    except ValueError:
        return False


def mark_relay_scope(scope: Dict[str, Any]) -> Dict[str, Any]:
    """Tag an in-memory ASGI scope created by the Relay bridge (network servers never set it)."""
    extensions = scope.setdefault("extensions", {})
    extensions[RELAY_SCOPE_KEY] = True
    return scope


def is_relay_scope(scope: Any) -> bool:
    extensions = scope.get("extensions") if isinstance(scope, dict) else None
    return isinstance(extensions, dict) and extensions.get(RELAY_SCOPE_KEY) is True


def _scope_headers(scope: Mapping[str, Any]) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    for key, value in scope.get("headers") or []:
        name = key.decode("latin-1").lower() if isinstance(key, bytes) else str(key).lower()
        text = value.decode("latin-1") if isinstance(value, bytes) else str(value)
        headers.setdefault(name, text)
    return headers


def classify_scope(scope: Any) -> str:
    if not isinstance(scope, dict):
        return ACCESS_EXTERNAL
    if is_relay_scope(scope):
        return ACCESS_RELAY
    client = scope.get("client") or ("", 0)
    peer = str(client[0] if client else "")
    if is_direct_loopback_request(peer, _scope_headers(scope)):
        return ACCESS_LOOPBACK
    return ACCESS_EXTERNAL


def is_external_scope(scope: Any) -> bool:
    return classify_scope(scope) == ACCESS_EXTERNAL


def _host_key(netloc: str, scheme: str) -> str:
    parsed = urlparse(f"{scheme}://{netloc.strip().lower()}")
    try:
        port = parsed.port
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if not host:
        return ""
    if port is None:
        port = 443 if scheme in ("https", "wss") else 80
    return f"{host}:{port}"


def is_cross_origin_http(scope: Mapping[str, Any]) -> bool:
    """Same-origin guard for loopback HTTP: reject browser requests sent by another origin."""
    headers = _scope_headers(scope)
    if headers.get("sec-fetch-site", "").strip().lower() == "cross-site":
        return True
    origin = headers.get("origin", "").strip()
    if not origin:
        return False
    parsed = urlparse(origin)
    scheme = (parsed.scheme or "").lower()
    expected = "https" if scope.get("scheme") in ("https", "wss") else "http"
    if scheme != expected or not parsed.netloc or parsed.username or parsed.path or parsed.query or parsed.fragment:
        return True
    host = headers.get("host", "")
    return not host or _host_key(parsed.netloc, scheme) != _host_key(host, scheme)


async def _send_forbidden(send, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": 403,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("latin-1")),
            (b"cache-control", b"no-store"),
        ],
    })
    await send({"type": "http.response.body", "body": body})


class HostAccessMiddleware:
    """Reject public, LAN, and reverse-proxied HTTP/WS; allow loopback and Relay-bridged scopes."""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        kind = scope.get("type")
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        access = classify_scope(scope)
        try:
            denied = access == ACCESS_EXTERNAL or (access == ACCESS_LOOPBACK and is_cross_origin_http(scope))
        except ValueError:
            denied = True
        if denied:
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 4403, "reason": "direct access disabled"})
            else:
                await _send_forbidden(send, DIRECT_ACCESS_DISABLED)
            return
        if scope.get("path", "").startswith(("/api/", "/ws")):
            query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            if any(p.strip() == "muse" for p in query.get("profile", [])):
                if kind == "websocket":
                    await send({"type": "websocket.close", "code": 4403, "reason": LOCAL_MUSE_DISABLED})
                else:
                    await _send_forbidden(send, LOCAL_MUSE_DISABLED)
                return
        await self.app(scope, receive, send)


def muse_disabled_reply(msg: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """Relay `muse_http_resp` answering legacy local-Muse proxy calls with 410 Gone."""
    req_id = str(msg.get("req_id") or "").strip()
    if not req_id:
        return None
    body = json.dumps({"error": {"code": "muse_disabled", "message": LOCAL_MUSE_DISABLED}}).encode("utf-8")
    return {
        "type": "muse_http_resp",
        "req_id": req_id,
        "status": 410,
        "headers": {"content-type": "application/json"},
        "body_b64": base64.b64encode(body).decode("ascii"),
    }
