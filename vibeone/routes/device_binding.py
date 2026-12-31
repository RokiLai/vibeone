"""Local settings for the account binding of this Host."""
import asyncio
import json
import re
import threading
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .. import config
from ..auth_http import is_direct_loopback_request
from ..device_binding import BindingError, HostDeviceBinder, normalize_relay_http_url
from ..qr import render_qr_svg


def binding_router(auth, get_bridge, factory=HostDeviceBinder, interval=2):
    router = APIRouter(prefix="/api/relay/binding", dependencies=[Depends(auth)])
    lock = threading.Lock()
    worker = None

    def binder():
        bridge = get_bridge()
        if not bridge or not bridge.relay_url:
            raise HTTPException(409, "relay_disabled")
        return factory(bridge.relay_url, identity=bridge.identity)

    def poll():
        with lock:
            service = binder()
            pending = service.status()["pending_request"]
            if not pending:
                return False
            try:
                return service.poll_bind()["status"] == "pending"
            except BindingError:
                return time.time() < pending["expires_at"] + 30

    async def watch():
        # Claim the one-time device token even when the settings tab is closed.
        while True:
            await asyncio.sleep(interval)
            if not await asyncio.to_thread(poll):
                return

    def update(action, target):
        with lock:
            service = binder()
            current = service.status()
            pending = current["pending_request"]
            if action in ("cancel", "start"):
                if (pending or {}).get("request_id", "") != target or current["bound"]:
                    raise HTTPException(409, "stale")
                if pending:
                    # The phone may already have claimed this code.
                    if service.poll_bind()["status"] == "pending":
                        service.cancel_bind()
                if action == "start" and not service.status()["bound"]:
                    service.start_bind()
            elif action in ("unbind", "trust"):
                if not current["bound"] or not target:
                    raise HTTPException(409, "stale")
                if action == "unbind":
                    if target != current["binding_id"]:
                        raise HTTPException(409, "stale")
                    if not service.unbind_local()["relay_notified"]:
                        return {"unbound_locally": True}
                else:
                    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", target):
                        raise HTTPException(400, "invalid_session")
                    service.trust_client(target)
            elif action != "status":
                raise HTTPException(404, "unknown_action")
            status = service.status()
            result = {"connected": bool(get_bridge().connected), "bound": status["bound"],
                      "binding_id": status["binding_id"], "email": status["account_email"]}
            pending = status["pending_request"]
            if pending:
                result.update(request_id=pending["request_id"], code=pending["code"],
                              expires_at=pending["expires_at"])
                if action == "status" and target == pending["request_id"]:
                    return result
                data = json.loads(pending["qr_payload"])
                data.pop("name", None)
                if urlsplit(service.relay_url).hostname in ("localhost", "127.0.0.1", "::1"):
                    data["relay"] = normalize_relay_http_url(config.VIBEONE_RELAY_PUBLIC_URL or service.relay_url)
                try:
                    result["svg"] = render_qr_svg(json.dumps(data, separators=(",", ":")), quiet_zone=4)
                except ValueError:
                    pass  # The manual code still works for very long origins.
            return result

    @router.post("/{action}")
    async def binding(action: str, request: Request, response: Response, body: dict):
        nonlocal worker
        response.headers["Cache-Control"] = "no-store"
        peer = request.client
        # The in-process Relay ASGI bridge uses a synthetic loopback peer with port zero.
        if (not peer or peer.port <= 0 or not is_direct_loopback_request(peer.host, dict(request.headers))
                or request.headers.get("origin") != f"{request.url.scheme}://{request.headers['host']}"
                or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
                or request.headers.get("content-type", "").split(";")[0] != "application/json"):
            raise HTTPException(403, "local_only")
        try:
            result = await asyncio.to_thread(update, action, str(body.get("target", "")))
        except (BindingError, OSError, ValueError):
            raise HTTPException(502, "binding_unavailable") from None
        if result.get("request_id") and (worker is None or worker.done()):
            worker = asyncio.create_task(watch())
        return result

    return router
