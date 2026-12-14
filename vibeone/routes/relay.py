"""Host-side HTTP routes for E2EE Relay status, pairing refresh, and client revocation."""

import asyncio
import json
import re
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel

from .. import config
from ..qr import render_qr_svg

_RELAY_QR_TOKEN_RE = re.compile(r"^qr_[A-Za-z0-9_-]{8,128}$")


class ApproveRelayClientRequest(BaseModel):
    client_id: str
    public_key_b64: str
    label: str = ""


class GrantRelayPasskeyRequest(BaseModel):
    public_url: str = ""


def _normalize_public_relay_http(raw: str) -> str:
    s = str(raw or "").strip().rstrip("/")
    if not s:
        return ""
    if s.startswith("wss://"):
        s = "https://" + s[len("wss://"):]
    elif s.startswith("ws://"):
        s = "http://" + s[len("ws://"):]
    if s.endswith("/relay/host"):
        s = s[: -len("/relay/host")]
    return s.rstrip("/")


def _resolve_relay_http_base(bridge: Any) -> str:
    raw = (
        getattr(bridge, "relay_url", "")
        or config.VIBEONE_RELAY_URL
        or config.VIBEONE_RELAY_PUBLIC_URL
    )
    return _normalize_public_relay_http(raw)


def _relay_http_json(
    method: str,
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 8.0,
) -> Tuple[int, Dict[str, Any]]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Invalid relay URL")
    data_bytes = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data_bytes = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            err_data = json.loads(raw) if raw.strip() else {}
        except Exception:
            err_data = {"detail": raw or str(exc)}
        return int(exc.code), err_data


def build_relay_router(
    require_http_auth: Callable[..., Any],
    get_relay_bridge: Callable[[], Any],
) -> Tuple[APIRouter, Dict[str, Any]]:
    router = APIRouter()

    @router.get("/api/relay/status", dependencies=[Depends(require_http_auth)])
    async def relay_status():
        bridge = get_relay_bridge()
        if bridge is None:
            return {"enabled": False, "connected": False}
        st = bridge.status()
        st["public_url"] = _normalize_public_relay_http(config.VIBEONE_RELAY_PUBLIC_URL)
        return st

    @router.get("/api/relay/clients", dependencies=[Depends(require_http_auth)])
    async def list_relay_clients():
        bridge = get_relay_bridge()
        if bridge is None:
            return {"enabled": False, "clients": []}
        return {"enabled": True, "clients": bridge.list_clients()}

    @router.post("/api/relay/clients/purge-revoked", dependencies=[Depends(require_http_auth)])
    async def purge_revoked_relay_clients():
        bridge = get_relay_bridge()
        if bridge is None:
            raise HTTPException(status_code=400, detail="Relay is not enabled")
        deleted = bridge.client_store.purge_revoked_clients()
        return {"ok": True, "deleted": deleted}

    @router.post("/api/relay/clients/{client_id}/revoke", dependencies=[Depends(require_http_auth)])
    async def revoke_relay_client(client_id: str):
        bridge = get_relay_bridge()
        if bridge is None:
            raise HTTPException(status_code=400, detail="Relay is not enabled")
        revoked = await bridge.revoke_client(client_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="Relay client not found")
        return {"ok": True, "client_id": client_id}

    @router.post("/api/relay/muse-token", dependencies=[Depends(require_http_auth)])
    async def relay_muse_token():
        bridge = get_relay_bridge()
        if bridge is None or not bridge.connected:
            return {"ok": False, "enabled": False, "token": ""}
        base = _resolve_relay_http_base(bridge)
        if not base:
            return {"ok": False, "enabled": False, "token": ""}
        status, data = await asyncio.to_thread(
            _relay_http_json,
            "POST",
            f"{base}/relay/muse/session/from-host",
            {
                "device_id": bridge.identity.device_id,
                "host_secret": bridge.identity.host_secret,
            },
        )
        if status >= 400:
            return {"ok": False, "enabled": False, "token": ""}
        return data

    @router.post("/api/relay/passkey/grant", dependencies=[Depends(require_http_auth)])
    async def grant_relay_passkey(body: Optional[GrantRelayPasskeyRequest] = Body(default=None)):
        bridge = get_relay_bridge()
        if bridge is None or not bridge.connected:
            raise HTTPException(status_code=400, detail="Relay is not connected")
        grant = await bridge.issue_passkey_grant()
        if not grant:
            raise HTTPException(status_code=502, detail="Failed to issue passkey grant")
        public_base = _normalize_public_relay_http(config.VIBEONE_RELAY_PUBLIC_URL)
        bind_url = f"{public_base}/?relay_bind={grant['grant_token']}" if public_base else ""
        svg = render_qr_svg(bind_url) if bind_url else ""
        return {
            "ok": True,
            **grant,
            "public_url": public_base,
            "bind_url": bind_url,
            "svg": svg,
        }

    @router.post("/api/relay/clients/approve", dependencies=[Depends(require_http_auth)])
    async def approve_relay_client(body: ApproveRelayClientRequest):
        bridge = get_relay_bridge()
        if bridge is None:
            raise HTTPException(status_code=400, detail="Relay is not enabled")
        ok = bridge.approve_client(body.client_id, body.public_key_b64, label=body.label)
        if not ok:
            raise HTTPException(status_code=400, detail="Failed to approve relay client")
        return {
            "ok": True,
            "device_id": bridge.identity.device_id,
            "host_pub_b64": bridge.identity.public_key_b64,
        }

    @router.get("/api/relay/qr/session/{qr_token}", dependencies=[Depends(require_http_auth)])
    async def get_relay_qr_session(qr_token: str):
        tok = str(qr_token or "").strip()
        if not _RELAY_QR_TOKEN_RE.fullmatch(tok):
            raise HTTPException(status_code=400, detail="Invalid QR token")
        bridge = get_relay_bridge()
        if bridge is None:
            raise HTTPException(status_code=400, detail="Relay is not enabled")
        base = _resolve_relay_http_base(bridge)
        if not base:
            raise HTTPException(status_code=400, detail="Relay URL is not configured")
        try:
            status_code, data = await asyncio.to_thread(
                _relay_http_json,
                "GET",
                f"{base}/relay/qr/session/{tok}",
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"查询中继扫码会话失败: {exc}") from exc
        if status_code >= 400:
            raise HTTPException(status_code=502, detail=data.get("detail") or "查询中继扫码会话失败")
        return data

    @router.post("/api/relay/qr/session/{qr_token}/approve", dependencies=[Depends(require_http_auth)])
    async def approve_relay_qr_session(qr_token: str):
        tok = str(qr_token or "").strip()
        if not _RELAY_QR_TOKEN_RE.fullmatch(tok):
            raise HTTPException(status_code=400, detail="Invalid QR token")
        bridge = get_relay_bridge()
        if bridge is None:
            raise HTTPException(status_code=400, detail="Relay is not enabled")
        base = _resolve_relay_http_base(bridge)
        if not base:
            raise HTTPException(status_code=400, detail="Relay URL is not configured")
        try:
            status_code, info = await asyncio.to_thread(
                _relay_http_json,
                "GET",
                f"{base}/relay/qr/session/{tok}",
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"查询中继扫码会话失败: {exc}") from exc
        if (
            status_code >= 400
            or info.get("status") != "pending"
            or not info.get("client_id")
            or not info.get("public_key_b64")
        ):
            raise HTTPException(status_code=404, detail="扫码登录请求已过期或已处理")
        ok = bridge.approve_client(
            str(info["client_id"]),
            str(info["public_key_b64"]),
            label=str(info.get("label") or ""),
        )
        if not ok:
            raise HTTPException(status_code=400, detail="本机授权新设备失败")
        try:
            post_status, post_data = await asyncio.to_thread(
                _relay_http_json,
                "POST",
                f"{base}/relay/qr/session/{tok}/approve",
                {
                    "device_id": bridge.identity.device_id,
                    "host_pub_b64": bridge.identity.public_key_b64,
                },
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"通知新设备失败: {exc}") from exc
        if post_status >= 400:
            raise HTTPException(status_code=502, detail=post_data.get("detail") or "通知新设备失败")
        return {
            "ok": True,
            "status": "approved",
            "device_id": bridge.identity.device_id,
        }

    return router, {
        "relay_status": relay_status,
        "list_relay_clients": list_relay_clients,
        "purge_revoked_relay_clients": purge_revoked_relay_clients,
        "revoke_relay_client": revoke_relay_client,
        "grant_relay_passkey": grant_relay_passkey,
        "approve_relay_client": approve_relay_client,
        "get_relay_qr_session": get_relay_qr_session,
        "approve_relay_qr_session": approve_relay_qr_session,
    }
