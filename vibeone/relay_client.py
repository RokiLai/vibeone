"""Host-side outbound E2EE Relay bridge with chunked RPC and client revocation."""

import asyncio
import base64
import json
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import websockets

from . import config
from .relay_asgi import AsgiWebSocketBridge, invoke_asgi_http
from .relay_chunks import DEFAULT_CHUNK_BYTES, RpcRequestAssembler, split_rpc_response_frames
from .relay_crypto import RelayIdentity, decrypt_frame, derive_session_key, encrypt_frame
from .relay_store import RelayClientStore

logger = config.logger
SendRelayFn = Callable[[Dict[str, Any]], Awaitable[None]]


def normalize_relay_host_ws_url(raw_url: str) -> str:
    s = str(raw_url or "").strip().rstrip("/")
    if not s:
        return ""
    if s.startswith("https://"):
        s = "wss://" + s[len("https://"):]
    elif s.startswith("http://"):
        s = "ws://" + s[len("http://"):]
    if not s.endswith("/relay/host"):
        s = f"{s}/relay/host"
    return s


class RelayBridgeClient:
    """Maintains outbound WSS to Relay, decrypts client frames, and bridges to local FastAPI app."""

    def __init__(
        self,
        app: Any,
        relay_url: str,
        identity_path: Optional[Path] = None,
        device_id: str = "",
        auth_token: str = "",
        client_store: Optional[RelayClientStore] = None,
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    ):
        self.app = app
        self.relay_url = normalize_relay_host_ws_url(relay_url)
        self.identity_path = identity_path or config.RELAY_IDENTITY_PATH
        self.identity = RelayIdentity.load_or_create(self.identity_path, device_id=device_id)
        self.auth_token = auth_token or config.VIBEONE_WEB_TOKEN
        self.client_store = client_store or RelayClientStore(config.DB_PATH)
        self.chunk_bytes = max(1024, int(chunk_bytes))

        self.connected = False
        self.pair_code = ""
        self.pair_expires_at = 0

        self._client_keys: Dict[str, bytes] = {}
        self._client_seq: Dict[str, int] = {}
        self._ws_streams: Dict[Tuple[str, str], AsgiWebSocketBridge] = {}
        self._rpc_assembler = RpcRequestAssembler()
        self._stop_event = asyncio.Event()
        self._runner_task: Optional[asyncio.Task] = None
        self._active_ws: Any = None

    def status(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self.relay_url),
            "connected": self.connected,
            "relay_url": self.relay_url,
            "device_id": self.identity.device_id,
            "public_key_b64": self.identity.public_key_b64,
            "pair_code": self.pair_code,
            "pair_expires_at": self.pair_expires_at,
            "active_clients": len(self._client_keys),
        }

    def list_clients(self) -> List[Dict[str, Any]]:
        rows = self.client_store.list_clients()
        for row in rows:
            row["online"] = row["client_id"] in self._client_keys
        return rows

    async def revoke_client(self, client_id: str) -> bool:
        cid = str(client_id or "").strip()
        if not cid:
            return False
        revoked = self.client_store.revoke_client(cid)
        self._client_keys.pop(cid, None)
        self._rpc_assembler.clear_client(cid)
        await self._close_all_streams(client_id=cid)
        return revoked

    async def request_new_pair_code(self) -> bool:
        if self._active_ws is None or not self.connected:
            return False
        try:
            await self._active_ws.send(json.dumps({"type": "request_pair_code"}))
            return True
        except Exception:
            return False

    def start(self) -> None:
        if not self.relay_url or self._runner_task is not None:
            return
        self._stop_event.clear()
        self._runner_task = asyncio.create_task(self._connect_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._active_ws is not None:
            try:
                await self._active_ws.close()
            except Exception:
                pass
        if self._runner_task is not None:
            self._runner_task.cancel()
            try:
                await self._runner_task
            except (asyncio.CancelledError, Exception):
                pass
            self._runner_task = None
        await self._close_all_streams()
        self.connected = False

    async def _close_all_streams(self, client_id: Optional[str] = None) -> None:
        keys = [
            k for k in list(self._ws_streams.keys())
            if client_id is None or k[0] == client_id
        ]
        for key in keys:
            bridge = self._ws_streams.pop(key, None)
            if bridge:
                await bridge.close(1001)

    def _next_seq(self, client_id: str) -> int:
        nxt = self._client_seq.get(client_id, 0) + 1
        self._client_seq[client_id] = nxt
        return nxt

    async def _send_encrypted(
        self,
        send_fn: SendRelayFn,
        client_id: str,
        payload: Dict[str, Any],
    ) -> None:
        key = self._client_keys.get(client_id)
        if not key:
            return
        env = encrypt_frame(
            key,
            payload,
            device_id=self.identity.device_id,
            client_id=client_id,
            seq=self._next_seq(client_id),
        )
        await send_fn(env)

    async def handle_relay_message(self, msg: Dict[str, Any], send_fn: SendRelayFn) -> None:
        mtype = msg.get("type")
        if mtype == "host_ready":
            self.connected = True
            self.pair_code = str(msg.get("pair_code") or "")
            self.pair_expires_at = int(msg.get("expires_at") or 0)
            logger.info(
                "Relay connected (device_id=%s, pair_code=%s)",
                self.identity.device_id,
                self.pair_code,
            )
            return
        if mtype == "pair_code":
            self.pair_code = str(msg.get("pair_code") or "")
            self.pair_expires_at = int(msg.get("expires_at") or 0)
            return
        if mtype == "client_joined":
            cid = str(msg.get("client_id") or "").strip()
            pub_b64 = str(msg.get("public_key_b64") or "").strip()
            if cid and pub_b64:
                if not self.client_store.authorize_or_check(cid, pub_b64):
                    logger.warning("Rejected revoked or mismatched relay client: %s", cid)
                    self._client_keys.pop(cid, None)
                    return
                self._client_keys[cid] = derive_session_key(
                    self.identity.private_key,
                    pub_b64,
                    self.identity.device_id,
                )
            return
        if mtype == "client_left":
            cid = str(msg.get("client_id") or "").strip()
            if cid:
                self._client_keys.pop(cid, None)
                self._rpc_assembler.clear_client(cid)
                await self._close_all_streams(client_id=cid)
            return
        if mtype != "frame":
            return

        cid = str(msg.get("client_id") or "").strip()
        key = self._client_keys.get(cid)
        if not cid or not key:
            return
        try:
            inner = decrypt_frame(key, msg)
        except Exception as exc:
            logger.warning("Failed to decrypt relay frame from client %s: %s", cid, exc)
            return

        ch = inner.get("ch")
        if ch == "rpc_req":
            asyncio.create_task(self._handle_rpc(cid, inner, send_fn))
        elif ch == "rpc_req_start":
            try:
                self._rpc_assembler.start(cid, inner)
            except ValueError as exc:
                await self._send_rpc_error(cid, str(inner.get("id") or ""), 413, str(exc), send_fn)
        elif ch == "rpc_req_chunk":
            try:
                self._rpc_assembler.add_chunk(cid, inner)
            except ValueError as exc:
                await self._send_rpc_error(cid, str(inner.get("id") or ""), 413, str(exc), send_fn)
        elif ch == "rpc_req_end":
            assembled = self._rpc_assembler.finish(cid, inner)
            if assembled:
                asyncio.create_task(self._handle_rpc(cid, assembled, send_fn))
        elif ch == "ws_open":
            await self._handle_ws_open(cid, inner, send_fn)
        elif ch == "ws_msg":
            sid = str(inner.get("sid") or "")
            bridge = self._ws_streams.get((cid, sid))
            if bridge:
                await bridge.push_client_text(str(inner.get("data") or ""))
        elif ch == "ws_close":
            sid = str(inner.get("sid") or "")
            bridge = self._ws_streams.pop((cid, sid), None)
            if bridge:
                await bridge.close(int(inner.get("code") or 1000))

    async def _send_rpc_error(
        self,
        client_id: str,
        req_id: str,
        status: int,
        detail: str,
        send_fn: SendRelayFn,
    ) -> None:
        err_body = json.dumps({"detail": detail}).encode("utf-8")
        await self._send_encrypted(
            send_fn,
            client_id,
            {
                "ch": "rpc_res",
                "id": req_id,
                "status": status,
                "headers": {"content-type": "application/json"},
                "body_b64": base64.b64encode(err_body).decode("ascii"),
            },
        )

    async def _handle_rpc(self, client_id: str, req: Dict[str, Any], send_fn: SendRelayFn) -> None:
        req_id = str(req.get("id") or "")
        method = str(req.get("method") or "GET").upper()
        path = str(req.get("path") or "/")
        headers = req.get("headers") if isinstance(req.get("headers"), dict) else {}
        if "body_bytes" in req:
            body = req["body_bytes"]
        else:
            body_b64 = str(req.get("body_b64") or "")
            body = base64.b64decode(body_b64) if body_b64 else b""
        try:
            status, resp_headers, resp_body = await invoke_asgi_http(
                self.app,
                method=method,
                path=path,
                headers=headers,
                body=body,
                auth_token=self.auth_token,
            )
            frames = split_rpc_response_frames(
                req_id,
                status,
                resp_headers,
                resp_body,
                chunk_size=self.chunk_bytes,
            )
            for frame in frames:
                await self._send_encrypted(send_fn, client_id, frame)
        except Exception as exc:
            await self._send_rpc_error(client_id, req_id, 502, f"Relay bridge error: {exc}", send_fn)

    async def _handle_ws_open(self, client_id: str, req: Dict[str, Any], send_fn: SendRelayFn) -> None:
        sid = str(req.get("sid") or "").strip()
        path = str(req.get("path") or "/ws")
        if not sid:
            return
        key = (client_id, sid)
        existing = self._ws_streams.pop(key, None)
        if existing:
            await existing.close(1000)

        async def on_opened() -> None:
            await self._send_encrypted(send_fn, client_id, {"ch": "ws_opened", "sid": sid})

        async def on_text(data: str) -> None:
            await self._send_encrypted(send_fn, client_id, {"ch": "ws_msg", "sid": sid, "data": data})

        async def on_closed(code: int, reason: str) -> None:
            self._ws_streams.pop(key, None)
            await self._send_encrypted(
                send_fn,
                client_id,
                {"ch": "ws_close", "sid": sid, "code": code, "reason": reason},
            )

        bridge = AsgiWebSocketBridge(
            self.app,
            path=path,
            auth_token=self.auth_token,
            on_opened=on_opened,
            on_text=on_text,
            on_closed=on_closed,
        )
        self._ws_streams[key] = bridge
        bridge.start()

    async def _connect_loop(self) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    self.relay_url,
                    ping_interval=25,
                    ping_timeout=25,
                    max_size=16 * 1024 * 1024,
                ) as ws:
                    self._active_ws = ws
                    backoff = 1.0

                    async def send_json(obj: Dict[str, Any]) -> None:
                        await ws.send(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))

                    await send_json({
                        "type": "host_hello",
                        "device_id": self.identity.device_id,
                        "public_key_b64": self.identity.public_key_b64,
                        "host_secret": self.identity.host_secret,
                    })

                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        try:
                            msg = json.loads(raw)
                        except Exception:
                            continue
                        if isinstance(msg, dict):
                            await self.handle_relay_message(msg, send_json)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Relay connection error (%s), retrying in %.1fs", exc, backoff)
            finally:
                self._active_ws = None
                self.connected = False
                await self._close_all_streams()

            if self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(15.0, backoff * 1.8)
