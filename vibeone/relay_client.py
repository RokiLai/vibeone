"""Host-side outbound E2EE Relay bridge with chunked RPC and client revocation."""

import asyncio
import base64
import json
import secrets
import socket
import sqlite3
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import websockets

from . import config
from .account_channel import AccountChannel, load_bound_device_token
from .host_access import muse_disabled_reply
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
        access_key: str = "",
        pair_code: str = "",
        client_store: Optional[RelayClientStore] = None,
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    ):
        self.app = app
        self.relay_url = normalize_relay_host_ws_url(relay_url)
        self.identity_path = identity_path or config.RELAY_IDENTITY_PATH
        self.identity = RelayIdentity.load_or_create(
            self.identity_path,
            device_id=device_id,
            pair_code=pair_code or config.VIBEONE_RELAY_PAIR_CODE,
        )
        self.auth_token = auth_token or config.VIBEONE_WEB_TOKEN
        self.access_key = access_key.strip() if access_key else config.VIBEONE_RELAY_ACCESS_KEY
        self.client_store = client_store or RelayClientStore(config.DB_PATH)
        self.chunk_bytes = max(1024, int(chunk_bytes))

        self.connected = False
        self.pair_code = self.identity.pair_code
        self.pair_expires_at = 0

        self._client_keys: Dict[str, bytes] = {}
        self._client_seq: Dict[str, int] = {}
        self._ws_streams: Dict[Tuple[str, str], AsgiWebSocketBridge] = {}
        self._rpc_assembler = RpcRequestAssembler()
        self._accounts = AccountChannel(self)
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

    async def revoke_all_clients(self) -> int:
        revoked_count = self.client_store.revoke_all_clients()
        active_cids = list(self._client_keys.keys())
        self._client_keys.clear()
        for cid in active_cids:
            self._rpc_assembler.clear_client(cid)
            if self._active_ws is not None and self.connected:
                try:
                    await self._active_ws.send(json.dumps({
                        "type": "client_rejected",
                        "client_id": cid,
                        "reason": "pair_code_changed",
                    }))
                except Exception:
                    pass
        await self._close_all_streams()
        return revoked_count

    async def set_pair_code(self, new_code: Optional[str] = None) -> Tuple[bool, str, int]:
        if new_code is not None and str(new_code).strip():
            code = self.identity.set_pair_code(self.identity_path, str(new_code))
        else:
            code = self.identity.rotate_pair_code(self.identity_path)
        self.pair_code = code
        self.pair_expires_at = 0
        revoked_count = await self.revoke_all_clients()
        if self._active_ws is None or not self.connected:
            return True, code, revoked_count
        try:
            await self._active_ws.send(json.dumps({
                "type": "request_pair_code",
                "pair_code": code,
            }))
            return True, code, revoked_count
        except Exception:
            return False, code, revoked_count

    async def request_new_pair_code(self) -> bool:
        ok, _, _ = await self.set_pair_code(None)
        return ok

    async def issue_passkey_grant(self) -> Optional[Dict[str, Any]]:
        if self._active_ws is None or not self.connected:
            return None
        grant_token = f"pkg_{secrets.token_urlsafe(24)}"
        try:
            await self._active_ws.send(json.dumps({
                "type": "register_passkey_grant",
                "grant_token": grant_token,
                "ttl": 120,
            }))
        except Exception:
            return None
        return {
            "grant_token": grant_token,
            "device_id": self.identity.device_id,
            "relay_url": self.relay_url,
        }

    def _load_host_passkeys(self) -> List[Dict[str, Any]]:
        try:
            conn = sqlite3.connect(str(self.client_store.db_path), timeout=5.0)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT credential_id, public_key_pem, alg, sign_count, label FROM passkeys ORDER BY created_at ASC"
            ).fetchall()
            conn.close()
            return [
                {
                    "credential_id": str(r["credential_id"]),
                    "public_key_pem": str(r["public_key_pem"]),
                    "alg": int(r["alg"]),
                    "sign_count": int(r["sign_count"]),
                    "label": str(r["label"] or ""),
                }
                for r in rows
            ]
        except Exception:
            return []

    async def sync_passkeys(self) -> bool:
        if self._active_ws is None or not self.connected:
            return False
        try:
            await self._active_ws.send(json.dumps({
                "type": "sync_passkeys",
                "passkeys": self._load_host_passkeys(),
            }))
            return True
        except Exception:
            return False

    def approve_client(self, client_id: str, public_key_b64: str, label: str = "") -> bool:
        return self.client_store.authorize_or_check(
            client_id,
            public_key_b64,
            label=label,
            allow_new=True,
        )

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
        if not key or not self._accounts.allowed(client_id):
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
        if mtype == "account_join":
            return await self._accounts.join(msg, send_fn)
        if mtype == "collab":
            await self.app.state.collaboration.remote.transport.receive(msg)
            return
        if mtype == "host_ready":
            self.connected = True
            self.pair_code = str(msg.get("pair_code") or "")
            self.pair_expires_at = int(msg.get("expires_at") or 0)
            from .relay_push import schedule_relay_device_summary; schedule_relay_device_summary(force=True)
            logger.info("Relay connected (device_id=%s)", self.identity.device_id)
            return
        if mtype == "pair_code":
            self.pair_code = str(msg.get("pair_code") or "")
            self.pair_expires_at = int(msg.get("expires_at") or 0)
            return
        if mtype == "client_joined":
            cid = str(msg.get("client_id") or "").strip()
            pub_b64 = str(msg.get("public_key_b64") or "").strip()
            paired = bool(msg.get("paired"))
            label = str(msg.get("label") or "").strip()[:80]
            if cid and pub_b64 and not cid.startswith("acct_"):
                if not self.client_store.authorize_or_check(cid, pub_b64, label=label, allow_new=paired):
                    logger.warning("Rejected unauthorized/revoked relay client: %s (paired=%s)", cid, paired)
                    self._client_keys.pop(cid, None)
                    await send_fn({
                        "type": "client_rejected",
                        "client_id": cid,
                        "reason": "unauthorized_or_revoked",
                    })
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
                self._accounts.forget(cid)
                await self._close_all_streams(client_id=cid)
            return
        if mtype == "muse_http_req":  # Local Muse is disabled; answer 410 instead of proxying.
            reply = muse_disabled_reply(msg)
            return await send_fn(reply) if reply else None
        if mtype != "frame":
            return

        cid = str(msg.get("client_id") or "").strip()
        key = self._client_keys.get(cid)
        if not cid:
            return
        if not key or not self._accounts.allowed(cid):
            await send_fn({
                "type": "client_rejected",
                "client_id": cid,
                "reason": "session_not_authorized",
            })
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
                relay_internal=True,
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
            device_token = load_bound_device_token(self.identity.device_id)
            if not device_token and not self.access_key:
                await asyncio.sleep(2.0)
                continue
            try:
                async with websockets.connect(
                    self.relay_url, ping_interval=25, ping_timeout=25, max_size=32 * 1024 * 1024,
                ) as ws:
                    self._active_ws = ws
                    backoff = 1.0
                    async def send_json(obj: Dict[str, Any]) -> None:
                        await ws.send(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))
                    await send_json({
                        "type": "host_hello",
                        "device_id": self.identity.device_id,
                        "device_name": socket.gethostname()[:80],
                        "public_key_b64": self.identity.public_key_b64,
                        "host_secret": self.identity.host_secret,
                        "access_key": self.access_key,
                        "device_token": device_token,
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
                self._accounts.clear()
                self.connected = False
                await self._close_all_streams()

            if self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(15.0, backoff * 1.8)
