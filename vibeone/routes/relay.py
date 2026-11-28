"""Host-side HTTP routes for E2EE Relay status, pairing refresh, and client revocation."""

from typing import Any, Callable, Dict, Tuple

from fastapi import APIRouter, Depends, HTTPException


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
        return bridge.status()

    @router.get("/api/relay/clients", dependencies=[Depends(require_http_auth)])
    async def list_relay_clients():
        bridge = get_relay_bridge()
        if bridge is None:
            return {"enabled": False, "clients": []}
        return {"enabled": True, "clients": bridge.list_clients()}

    @router.post("/api/relay/clients/{client_id}/revoke", dependencies=[Depends(require_http_auth)])
    async def revoke_relay_client(client_id: str):
        bridge = get_relay_bridge()
        if bridge is None:
            raise HTTPException(status_code=400, detail="Relay is not enabled")
        revoked = await bridge.revoke_client(client_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="Relay client not found")
        return {"ok": True, "client_id": client_id}

    @router.post("/api/relay/pair-code/refresh", dependencies=[Depends(require_http_auth)])
    async def refresh_relay_pair_code():
        bridge = get_relay_bridge()
        if bridge is None or not bridge.connected:
            raise HTTPException(status_code=400, detail="Relay is not connected")
        ok = await bridge.request_new_pair_code()
        if not ok:
            raise HTTPException(status_code=502, detail="Failed to request new pairing code")
        return {"ok": True}

    return router, {
        "relay_status": relay_status,
        "list_relay_clients": list_relay_clients,
        "revoke_relay_client": revoke_relay_client,
        "refresh_relay_pair_code": refresh_relay_pair_code,
    }
