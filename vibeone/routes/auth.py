"""Authentication, login/logout, and WebAuthn passkey HTTP routes."""

import inspect
import json
import secrets
import time
from typing import Any, Callable, Dict, Optional, Tuple

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import auth_http, config, passkey
from ..qr import render_qr_svg
from ..qr_auth import DirectQrLoginStore
from ..schemas import (
    AuthRequest,
    PasskeyLoginVerifyRequest,
    PasskeyRegisterVerifyRequest,
)


class DirectPasskeyBindQrRequest(BaseModel):
    public_url: str


class DirectPasskeyRegOptionsRequest(BaseModel):
    bind_token: str = ""


class DirectQrCreateRequest(BaseModel):
    label: str = ""


class DirectQrClaimRequest(BaseModel):
    poll_secret: str


_PASSKEY_CHALLENGES: Dict[str, Dict[str, Any]] = {}
_PASSKEY_CHALLENGE_TTL = 300.0
_DIRECT_BIND_TOKENS: Dict[str, float] = {}
_DIRECT_QR_STORE = DirectQrLoginStore()


def _prune_bind_tokens() -> None:
    now = time.time()
    for tok in [k for k, exp in _DIRECT_BIND_TOKENS.items() if exp <= now]:
        _DIRECT_BIND_TOKENS.pop(tok, None)


def _peek_bind_token(token: str) -> bool:
    _prune_bind_tokens()
    return str(token or "").strip() in _DIRECT_BIND_TOKENS


def _consume_bind_token(token: str) -> bool:
    _prune_bind_tokens()
    return _DIRECT_BIND_TOKENS.pop(str(token or "").strip(), None) is not None


def build_auth_router(
    require_http_auth: Callable[..., Any],
    get_store: Callable[[], Any],
    legacy_direct_login: bool = False,
) -> Tuple[APIRouter, Dict[str, Any]]:
    """Build Host auth routes; direct token/Passkey/QR login mounts only for legacy fixtures."""
    router = APIRouter()

    def _issue_auth_cookie(request: Request, response: Response) -> None:
        is_https = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "").lower() == "https"
        )
        session_token = get_store().create_auth_session(ttl_seconds=60 * 60 * 24 * 30)
        response.set_cookie(
            key=config.AUTH_COOKIE_NAME,
            value=session_token,
            httponly=True,
            samesite="lax",
            secure=is_https,
            max_age=60 * 60 * 24 * 30,
            path="/",
        )

    def _create_passkey_challenge(kind: str, request: Request) -> Tuple[str, str, str]:
        now = time.time()
        expired = [k for k, v in _PASSKEY_CHALLENGES.items() if v["expires_at"] <= now]
        for k in expired:
            _PASSKEY_CHALLENGES.pop(k, None)
        challenge = passkey.b64url_encode(secrets.token_bytes(32))
        rp_id, origin = passkey.resolve_rp_and_origin(request)
        _PASSKEY_CHALLENGES[challenge] = {
            "kind": kind,
            "rp_id": rp_id,
            "origin": origin,
            "expires_at": now + _PASSKEY_CHALLENGE_TTL,
        }
        return challenge, rp_id, origin

    def _pop_passkey_challenge(client_data_json_b64: str, expected_kind: str) -> Tuple[str, str, str]:
        try:
            client_data = json.loads(passkey.b64url_decode(client_data_json_b64).decode("utf-8"))
            challenge = str(client_data.get("challenge", ""))
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid clientDataJSON") from exc
        entry = _PASSKEY_CHALLENGES.pop(challenge, None)
        if not entry or entry["expires_at"] <= time.time() or entry["kind"] != expected_kind:
            raise HTTPException(status_code=400, detail="Passkey challenge expired or invalid")
        return challenge, entry["rp_id"], entry["origin"]

    async def login(body: AuthRequest, request: Request, response: Response):
        client_ip = auth_http._get_client_ip(request)
        auth_http._check_auth_rate_limit(client_ip)
        if not auth_http._tokens_match(body.token):
            auth_http._record_auth_failure(client_ip)
            raise HTTPException(status_code=401, detail="Invalid token")
        auth_http._clear_auth_failures(client_ip)
        _issue_auth_cookie(request, response)
        return {"ok": True}

    async def passkey_status():
        st = get_store()
        return {"enabled": st.count_passkeys() > 0, "count": st.count_passkeys()}

    async def passkey_login_options(request: Request):
        client_ip = auth_http._get_client_ip(request)
        auth_http._check_auth_rate_limit(client_ip)
        creds = get_store().list_passkeys()
        if not creds:
            raise HTTPException(status_code=404, detail="No passkeys registered")
        challenge, rp_id, _ = _create_passkey_challenge("login", request)
        return {
            "challenge": challenge,
            "rpId": rp_id,
            "timeout": 60000,
            "userVerification": "preferred",
            "allowCredentials": [{"type": "public-key", "id": c["credential_id"]} for c in creds],
        }

    async def passkey_login_verify(body: PasskeyLoginVerifyRequest, request: Request, response: Response):
        client_ip = auth_http._get_client_ip(request)
        auth_http._check_auth_rate_limit(client_ip)
        challenge, rp_id, origin = _pop_passkey_challenge(body.clientDataJSON, "login")
        st = get_store()
        cred = st.get_passkey(body.id)
        if not cred:
            auth_http._record_auth_failure(client_ip)
            raise HTTPException(status_code=401, detail="Unknown passkey")
        try:
            new_count = passkey.verify_authentication(
                authenticator_data_b64=body.authenticatorData,
                client_data_json_b64=body.clientDataJSON,
                signature_b64=body.signature,
                expected_challenge=challenge,
                expected_rp_id=rp_id,
                expected_origin=origin,
                public_key_pem=cred["public_key_pem"],
                alg=cred["alg"],
                stored_sign_count=cred["sign_count"],
            )
        except Exception as exc:
            auth_http._record_auth_failure(client_ip)
            raise HTTPException(status_code=401, detail=f"Passkey verification failed: {exc}") from exc
        auth_http._clear_auth_failures(client_ip)
        st.update_passkey_usage(body.id, new_count)
        _issue_auth_cookie(request, response)
        return {"ok": True}

    async def passkey_bind_qr(body: DirectPasskeyBindQrRequest, _token: str = Depends(require_http_auth)):
        pub = str(body.public_url or "").strip().rstrip("/")
        if not pub.startswith("https://") and not pub.startswith("http://"):
            raise HTTPException(status_code=400, detail="请输入完整的公网地址（以 https:// 开头）")
        _prune_bind_tokens()
        tok = f"dbk_{secrets.token_urlsafe(24)}"
        _DIRECT_BIND_TOKENS[tok] = time.time() + 120.0
        bind_url = f"{pub}/?direct_bind={tok}"
        return {"ok": True, "bind_token": tok, "bind_url": bind_url, "svg": render_qr_svg(bind_url)}

    async def passkey_register_options(
        request: Request,
        body: Optional[DirectPasskeyRegOptionsRequest] = Body(default=None),
        _token: str = "",
    ):
        bind_tok = str(getattr(body, "bind_token", "") or "").strip()
        if bind_tok:
            if not _peek_bind_token(bind_tok):
                raise HTTPException(status_code=403, detail="绑定二维码已过期，请在本机重新生成")
        elif not _token:
            await require_http_auth(
                request=request,
                authorization=request.headers.get("authorization"),
                x_vibeone_token=request.headers.get("x-vibeone-token"),
                x_agy_token=request.headers.get("x-agy-token"),
                vibeone_token=request.cookies.get(config.AUTH_COOKIE_NAME),
                legacy_cookie_token=request.cookies.get(config.LEGACY_AUTH_COOKIE_NAME),
            )
        challenge, rp_id, _ = _create_passkey_challenge("register", request)
        creds = get_store().list_passkeys()
        return {
            "challenge": challenge,
            "rp": {"name": "VibeOne", "id": rp_id},
            "user": {
                "id": passkey.b64url_encode(b"vibeone-owner"),
                "name": "vibeone",
                "displayName": "VibeOne",
            },
            "pubKeyCredParams": [
                {"type": "public-key", "alg": -7},
                {"type": "public-key", "alg": -257},
            ],
            "timeout": 60000,
            "attestation": "none",
            "authenticatorSelection": {
                "residentKey": "preferred",
                "userVerification": "preferred",
            },
            "excludeCredentials": [{"type": "public-key", "id": c["credential_id"]} for c in creds],
        }

    async def passkey_register_verify(
        body: PasskeyRegisterVerifyRequest,
        request: Request,
        response: Response = None,
        _token: str = "",
    ):
        bind_tok = str(getattr(body, "bind_token", "") or "").strip()
        via_bind = False
        if bind_tok:
            if not _consume_bind_token(bind_tok):
                raise HTTPException(status_code=403, detail="绑定二维码已过期，请在本机重新生成")
            via_bind = True
        elif not _token:
            await require_http_auth(
                request=request,
                authorization=request.headers.get("authorization"),
                x_vibeone_token=request.headers.get("x-vibeone-token"),
                x_agy_token=request.headers.get("x-agy-token"),
                vibeone_token=request.cookies.get(config.AUTH_COOKIE_NAME),
                legacy_cookie_token=request.cookies.get(config.LEGACY_AUTH_COOKIE_NAME),
            )
        challenge, rp_id, origin = _pop_passkey_challenge(body.clientDataJSON, "register")
        try:
            verified = passkey.verify_registration(
                attestation_object_b64=body.attestationObject,
                client_data_json_b64=body.clientDataJSON,
                expected_challenge=challenge,
                expected_rp_id=rp_id,
                expected_origin=origin,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Passkey registration failed: {exc}") from exc
        st = get_store()
        st.add_passkey(
            credential_id=verified["credential_id"],
            public_key_pem=verified["public_key_pem"],
            alg=verified["alg"],
            sign_count=verified["sign_count"],
            label=body.label or "iCloud / Device Passkey",
        )
        if via_bind and response is not None:
            _issue_auth_cookie(request, response)
        bridge = getattr(getattr(request, "app", None), "state", None)
        relay_bridge = getattr(bridge, "relay_bridge", None)
        sync_fn = getattr(relay_bridge, "sync_passkeys", None)
        if inspect.iscoroutinefunction(sync_fn):
            await sync_fn()
        return {"ok": True, "count": st.count_passkeys()}

    async def list_passkeys_api(_token: str = Depends(require_http_auth)):
        return {"passkeys": get_store().list_passkeys()}

    async def delete_passkey_api(credential_id: str, _token: str = Depends(require_http_auth)):
        st = get_store()
        deleted = st.delete_passkey(credential_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Passkey not found")
        return {"ok": True, "count": st.count_passkeys()}

    @router.get("/api/auth/check")
    async def auth_check(_token: str = Depends(require_http_auth)):
        return {"ok": True}

    async def get_auth_token(_token: str = Depends(require_http_auth)):
        return JSONResponse(
            content={"token": config.VIBEONE_WEB_TOKEN},
            headers={"Cache-Control": "no-store"},
        )

    async def logout(request: Request, response: Response):
        cookie_token = request.cookies.get(config.AUTH_COOKIE_NAME) or request.cookies.get(config.LEGACY_AUTH_COOKIE_NAME)
        if cookie_token:
            get_store().revoke_auth_session(cookie_token)
        response.delete_cookie(config.AUTH_COOKIE_NAME, path="/")
        response.delete_cookie(config.LEGACY_AUTH_COOKIE_NAME, path="/")
        return {"ok": True}

    async def create_direct_qr_session(
        request: Request,
        body: Optional[DirectQrCreateRequest] = Body(default=None),
    ):
        client_ip = auth_http._get_client_ip(request)
        auth_http._check_auth_rate_limit(client_ip)
        _DIRECT_QR_STORE.check_create_rate_limit(client_ip)
        label = getattr(body, "label", "") if body else ""
        sess = _DIRECT_QR_STORE.create_session(label=label, client_ip=client_ip)
        _, origin = passkey.resolve_rp_and_origin(request)
        login_url = f"{origin.rstrip('/')}/?direct_login={sess.token}"
        return {
            "ok": True,
            "qr_token": sess.token,
            "poll_secret": sess.poll_secret,
            "login_url": login_url,
            "svg": render_qr_svg(login_url),
            "expires_at": int(sess.expires_at),
        }

    async def get_direct_qr_session(qr_token: str, _token: str = Depends(require_http_auth)):
        sess = _DIRECT_QR_STORE.get_session(qr_token)
        if not sess:
            return {"status": "expired"}
        return {
            "status": sess.status,
            "label": sess.label,
            "client_ip": sess.client_ip,
            "expires_at": int(sess.expires_at),
        }

    async def approve_direct_qr_session(qr_token: str, _token: str = Depends(require_http_auth)):
        sess = _DIRECT_QR_STORE.approve_session(qr_token)
        if not sess:
            raise HTTPException(status_code=404, detail="扫码登录请求已过期或已处理")
        return {"ok": True, "status": "approved"}

    async def claim_direct_qr_session(
        qr_token: str,
        body: DirectQrClaimRequest,
        request: Request,
        response: Response,
    ):
        client_ip = auth_http._get_client_ip(request)
        auth_http._check_auth_rate_limit(client_ip)
        _DIRECT_QR_STORE.check_claim_rate_limit(client_ip)
        status, _sess = _DIRECT_QR_STORE.claim_session(qr_token, body.poll_secret)
        if status == "expired":
            return {"ok": False, "status": "expired"}
        if status == "forbidden":
            auth_http._record_auth_failure(client_ip)
            raise HTTPException(status_code=403, detail="Invalid poll secret")
        if status == "pending":
            return {"ok": False, "status": "pending"}
        auth_http._clear_auth_failures(client_ip)
        _issue_auth_cookie(request, response)
        return {"ok": True, "status": "approved"}

    async def revoke_other_sessions_api(request: Request, _token: str = Depends(require_http_auth)):
        cookie_token = (
            request.cookies.get(config.AUTH_COOKIE_NAME)
            or request.cookies.get(config.LEGACY_AUTH_COOKIE_NAME)
        )
        st = get_store()
        revoked = st.revoke_other_auth_sessions(keep_raw_token=cookie_token)
        return {"ok": True, "revoked": revoked, "remaining": st.count_auth_sessions()}

    async def passkey_status_disabled():
        return {"enabled": False, "count": 0, "direct_login": False}

    _legacy_routes = (
        ("/api/auth/token", get_auth_token, "GET"),
        ("/api/logout", logout, "POST"),
        ("/api/auth/sessions/revoke-others", revoke_other_sessions_api, "POST"),
        ("/api/auth", login, "POST"),
        ("/api/auth/passkey/login/options", passkey_login_options, "POST"),
        ("/api/auth/passkey/login/verify", passkey_login_verify, "POST"),
        ("/api/auth/passkey/bind-qr", passkey_bind_qr, "POST"),
        ("/api/auth/passkey/register/options", passkey_register_options, "POST"),
        ("/api/auth/passkey/register/verify", passkey_register_verify, "POST"),
        ("/api/auth/passkeys", list_passkeys_api, "GET"),
        ("/api/auth/passkeys/{credential_id}", delete_passkey_api, "DELETE"),
        ("/api/auth/qr/session", create_direct_qr_session, "POST"),
        ("/api/auth/qr/session/{qr_token}", get_direct_qr_session, "GET"),
        ("/api/auth/qr/session/{qr_token}/approve", approve_direct_qr_session, "POST"),
        ("/api/auth/qr/session/{qr_token}/claim", claim_direct_qr_session, "POST"),
    )
    # Production Host: only loopback/Relay reach it, so direct login entries stay unmounted.
    router.add_api_route(
        "/api/auth/passkey/status",
        passkey_status if legacy_direct_login else passkey_status_disabled,
        methods=["GET"],
    )
    if legacy_direct_login:
        for path, endpoint, method in _legacy_routes:
            router.add_api_route(path, endpoint, methods=[method])

    return router, {
        "_issue_auth_cookie": _issue_auth_cookie,
        "_create_passkey_challenge": _create_passkey_challenge,
        "_pop_passkey_challenge": _pop_passkey_challenge,
        "login": login,
        "passkey_status": passkey_status,
        "passkey_login_options": passkey_login_options,
        "passkey_login_verify": passkey_login_verify,
        "passkey_register_options": passkey_register_options,
        "passkey_register_verify": passkey_register_verify,
        "list_passkeys_api": list_passkeys_api,
        "delete_passkey_api": delete_passkey_api,
        "auth_check": auth_check,
        "get_auth_token": get_auth_token,
        "logout": logout,
        "create_direct_qr_session": create_direct_qr_session,
        "get_direct_qr_session": get_direct_qr_session,
        "approve_direct_qr_session": approve_direct_qr_session,
        "claim_direct_qr_session": claim_direct_qr_session,
        "revoke_other_sessions_api": revoke_other_sessions_api,
    }
