"""Host-side HTTP routes for E2EE Relay status, pairing refresh, and client revocation."""

from typing import Any, Callable, Dict, Optional, Tuple

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel

from relay.qr import render_qr_svg

from .. import config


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

    return router, {
        "relay_status": relay_status,
        "list_relay_clients": list_relay_clients,
        "purge_revoked_relay_clients": purge_revoked_relay_clients,
        "revoke_relay_client": revoke_relay_client,
        "grant_relay_passkey": grant_relay_passkey,
        "approve_relay_client": approve_relay_client,
    }
