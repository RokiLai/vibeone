"""In-memory ASGI HTTP and WebSocket adapters for local VibeOne Relay bridge."""

import asyncio
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit

from . import config
from .host_access import mark_relay_scope

logger = config.logger


async def invoke_asgi_http(
    app: Any,
    method: str,
    path: str,
    headers: Optional[Dict[str, str]] = None,
    body: bytes = b"",
    auth_token: str = "",
    relay_internal: bool = False,
) -> Tuple[int, Dict[str, str], bytes]:
    """Invoke a local ASGI HTTP route in-memory; `relay_internal` tags encrypted Relay RPC."""
    split = urlsplit(path or "/")
    raw_path = split.path or "/"
    query_bytes = (split.query or "").encode("latin-1")

    req_headers = []
    has_host = False
    has_auth = False
    for k, v in (headers or {}).items():
        lk = str(k).lower()
        if lk in ("content-length", "connection", "transfer-encoding"):
            continue
        if lk == "host":
            has_host = True
        if lk == "authorization":
            has_auth = True
        req_headers.append((lk.encode("latin-1"), str(v).encode("latin-1")))
    if not has_host:
        req_headers.append((b"host", b"127.0.0.1"))
    if auth_token and not has_auth:
        req_headers.append((b"authorization", f"Bearer {auth_token}".encode("latin-1")))
    req_headers.append((b"content-length", str(len(body)).encode("latin-1")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": (method or "GET").upper(),
        "scheme": "http",
        "path": raw_path,
        "raw_path": raw_path.encode("latin-1"),
        "query_string": query_bytes,
        "headers": req_headers,
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 8765),
    }
    if relay_internal:
        mark_relay_scope(scope)

    body_sent = False
    response_done = asyncio.Event()
    status_code = 500
    resp_headers: Dict[str, str] = {}
    chunks = []

    async def receive() -> Dict[str, Any]:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await response_done.wait()
        return {"type": "http.disconnect"}

    async def send(message: Dict[str, Any]) -> None:
        nonlocal status_code
        mtype = message.get("type")
        if mtype == "http.response.start":
            status_code = int(message.get("status", 200))
            for hk, hv in message.get("headers") or []:
                resp_headers[hk.decode("latin-1").lower()] = hv.decode("latin-1")
        elif mtype == "http.response.body":
            chunk = message.get("body") or b""
            if chunk:
                chunks.append(chunk)
            if not message.get("more_body", False):
                response_done.set()

    try:
        await app(scope, receive, send)
    finally:
        response_done.set()
    return status_code, resp_headers, b"".join(chunks)


class AsgiWebSocketBridge:
    """Bridges a virtual encrypted WS stream directly onto a local FastAPI ASGI WebSocket route."""

    def __init__(
        self,
        app: Any,
        path: str,
        auth_token: str,
        on_opened: Callable[[], Awaitable[None]],
        on_text: Callable[[str], Awaitable[None]],
        on_closed: Callable[[int, str], Awaitable[None]],
    ):
        self.app = app
        self.path = path or "/ws"
        self.auth_token = auth_token
        self.on_opened = on_opened
        self.on_text = on_text
        self.on_closed = on_closed
        self._recv_q: asyncio.Queue = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None
        self._closed = False

    def start(self) -> None:
        self._recv_q.put_nowait({"type": "websocket.connect"})
        self._task = asyncio.create_task(self._run())

    async def push_client_text(self, text: str) -> None:
        if not self._closed:
            await self._recv_q.put({"type": "websocket.receive", "text": str(text)})

    async def close(self, code: int = 1000) -> None:
        if not self._closed:
            self._closed = True
            await self._recv_q.put({"type": "websocket.disconnect", "code": int(code)})
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    async def _run(self) -> None:
        split = urlsplit(self.path)
        raw_path = split.path or "/ws"
        query_bytes = (split.query or "").encode("latin-1")
        headers = [
            (b"host", b"127.0.0.1"),
            (b"origin", b"http://127.0.0.1"),
        ]
        if self.auth_token:
            headers.append((b"authorization", f"Bearer {self.auth_token}".encode("latin-1")))

        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": raw_path,
            "raw_path": raw_path.encode("latin-1"),
            "query_string": query_bytes,
            "headers": headers,
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 8765),
            "subprotocols": [],
        }
        mark_relay_scope(scope)

        async def receive() -> Dict[str, Any]:
            return await self._recv_q.get()

        async def send(message: Dict[str, Any]) -> None:
            mtype = message.get("type")
            if mtype == "websocket.accept":
                await self.on_opened()
            elif mtype == "websocket.send":
                text = message.get("text")
                if text is not None:
                    await self.on_text(text)
            elif mtype == "websocket.close":
                self._closed = True
                await self.on_closed(
                    int(message.get("code", 1000)),
                    str(message.get("reason") or ""),
                )

        try:
            await self.app(scope, receive, send)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Relay ASGI WS bridge error (%s): %s", self.path, exc)
            if not self._closed:
                self._closed = True
                await self.on_closed(1011, "internal error")
