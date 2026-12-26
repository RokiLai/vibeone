"""Muse v1 reverse-pull HTTP/SSE API routes (/api/muse/v1/*)."""

import asyncio
import json
from typing import Any, Callable, Dict, Optional, Tuple

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .. import config
from ..muse_outbound import MuseValidationError, parse_outbound_payload
from ..muse_store import (
    DEFAULT_LEASE_SECONDS,
    MAX_CLAIM_LIMIT,
    MAX_PROGRESS_CONTENT_CHARS,
    MAX_REPLY_CONTENT_CHARS,
    MuseConflictError,
    MuseNotFoundError,
)

logger = config.logger
SSE_HEARTBEAT_SECONDS = 25.0


def muse_error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def _extract_bearer(request: Request) -> str:
    raw = str(request.headers.get("authorization") or "").strip()
    parts = raw.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


def _resolve_muse_base_url(request: Request) -> str:
    hdr_base = str(request.headers.get("x-muse-base-url") or "").strip().rstrip("/")
    if hdr_base.startswith(("https://", "http://")):
        return hdr_base
    if config.VIBEONE_MUSE_PUBLIC_BASE_URL:
        return config.VIBEONE_MUSE_PUBLIC_BASE_URL.rstrip("/")
    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    host = fwd_host or (request.headers.get("host") or "").split(",")[0].strip()
    if host and not host.startswith(("127.0.0.1", "localhost", "[::1]")):
        proto = (
            (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
            or request.url.scheme
            or "https"
        )
        return f"{proto}://{host}/api/muse/v1"
    if config.VIBEONE_RELAY_PUBLIC_URL:
        return f"{config.VIBEONE_RELAY_PUBLIC_URL.rstrip('/')}/api/muse/v1"
    return f"{str(request.base_url).rstrip('/')}/api/muse/v1"


async def _parse_json_body(request: Request) -> Tuple[Optional[Dict[str, Any]], Optional[JSONResponse]]:
    raw = await request.body()
    if not raw.strip():
        return {}, None
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None, muse_error(422, "validation", "request body must be valid UTF-8 JSON")
    if not isinstance(data, dict):
        return None, muse_error(422, "validation", "request body must be a JSON object")
    return data, None


def build_muse_router(
    *,
    get_muse_manager: Callable[[], Any],
    sse_heartbeat_seconds: float = SSE_HEARTBEAT_SECONDS,
) -> Tuple[APIRouter, Dict[str, Any]]:
    router = APIRouter(prefix="/api/muse/v1", tags=["muse"])

    def _verify_auth(request: Request) -> Optional[JSONResponse]:
        mgr = get_muse_manager()
        token = _extract_bearer(request)
        if not mgr.muse_store.verify_api_key(token):
            return muse_error(401, "unauthorized", "invalid api key")
        return None

    @router.get("/health")
    async def muse_health():
        mgr = get_muse_manager()
        return {"ok": True, "version": mgr.get_signal_version()}

    @router.get("/signal")
    async def muse_signal_poll():
        mgr = get_muse_manager()
        return {"version": mgr.get_signal_version()}

    @router.get("/signal/stream")
    async def muse_signal_stream(request: Request):
        mgr = get_muse_manager()
        q = mgr.subscribe_signal()

        async def _event_gen():
            try:
                cur_ver = mgr.get_signal_version()
                yield f"event: signal\ndata: {json.dumps({'version': cur_ver})}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        new_ver = await asyncio.wait_for(q.get(), timeout=sse_heartbeat_seconds)
                        if new_ver != cur_ver:
                            cur_ver = new_ver
                            yield f"event: signal\ndata: {json.dumps({'version': cur_ver})}\n\n"
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
            finally:
                mgr.unsubscribe_signal(q)

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/pending/claim")
    async def muse_claim_pending(request: Request):
        auth_err = _verify_auth(request)
        if auth_err is not None:
            return auth_err
        body, parse_err = await _parse_json_body(request)
        if parse_err is not None:
            return parse_err
        assert body is not None

        raw_limit = body.get("limit", 1)
        if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
            return muse_error(422, "validation", "limit must be an integer between 1 and 5")
        if raw_limit < 1 or raw_limit > MAX_CLAIM_LIMIT:
            return muse_error(422, "validation", f"limit must be between 1 and {MAX_CLAIM_LIMIT}")

        mgr = get_muse_manager()
        base_url = _resolve_muse_base_url(request)
        messages = mgr.muse_store.claim_pending(
            limit=raw_limit,
            lease_seconds=DEFAULT_LEASE_SECONDS,
            base_url=base_url,
            history_loader=mgr.build_thread_history,
        )
        if messages:
            await mgr.on_messages_claimed(messages)
        return {"messages": messages}

    @router.post("/messages/{msg_id}/reply")
    async def muse_reply(msg_id: str, request: Request):
        auth_err = _verify_auth(request)
        if auth_err is not None:
            return auth_err
        body, parse_err = await _parse_json_body(request)
        if parse_err is not None:
            return parse_err
        assert body is not None

        claim_id = str(body.get("claim_id") or "").strip()
        status = str(body.get("status") or "").strip()
        content = body.get("content")
        error_detail = body.get("error")
        raw_title = body.get("title")
        clean_title: Optional[str] = None
        if raw_title is not None:
            if not isinstance(raw_title, str):
                return muse_error(422, "validation", "title must be a string")
            clean_title = " ".join(raw_title.split()).strip()[:80] or None

        if not claim_id:
            return muse_error(422, "validation", "claim_id is required")
        if status not in ("done", "failed"):
            return muse_error(422, "validation", "status must be 'done' or 'failed'")
        if not isinstance(content, str) or (status == "done" and not content.strip()):
            return muse_error(422, "validation", "content must be a non-empty string")
        if len(content) > MAX_REPLY_CONTENT_CHARS:
            return muse_error(
                422,
                "validation",
                f"content exceeds maximum length of {MAX_REPLY_CONTENT_CHARS} chars",
            )
        if error_detail is not None and not isinstance(error_detail, str):
            error_detail = json.dumps(error_detail, ensure_ascii=False)

        mgr = get_muse_manager()
        try:
            await mgr.handle_muse_reply(
                msg_id=msg_id,
                claim_id=claim_id,
                status=status,
                content=content,
                error=error_detail,
                title=clean_title,
            )
        except MuseNotFoundError as exc:
            return muse_error(404, "not_found", str(exc))
        except MuseConflictError as exc:
            return muse_error(409, "conflict", str(exc))
        return {"ok": True}

    @router.post("/messages/{msg_id}/typing")
    async def muse_typing(msg_id: str, request: Request):
        auth_err = _verify_auth(request)
        if auth_err is not None:
            return auth_err
        body, parse_err = await _parse_json_body(request)
        if parse_err is not None:
            return parse_err
        assert body is not None

        claim_id = str(body.get("claim_id") or "").strip()
        raw_content = body.get("content")
        if not claim_id:
            return muse_error(422, "validation", "claim_id is required")
        clean_content: Optional[str] = None
        if raw_content is not None:
            if not isinstance(raw_content, str):
                return muse_error(422, "validation", "content must be a string")
            clean_content = " ".join(raw_content.split()).strip()[:200] or None

        mgr = get_muse_manager()
        try:
            await mgr.handle_muse_typing(msg_id=msg_id, claim_id=claim_id, content=clean_content)
        except MuseNotFoundError as exc:
            return muse_error(404, "not_found", str(exc))
        except MuseConflictError as exc:
            return muse_error(409, "conflict", str(exc))
        return {"ok": True}

    @router.post("/messages/{msg_id}/progress")
    async def muse_progress(msg_id: str, request: Request):
        auth_err = _verify_auth(request)
        if auth_err is not None:
            return auth_err
        body, parse_err = await _parse_json_body(request)
        if parse_err is not None:
            return parse_err
        assert body is not None

        claim_id = str(body.get("claim_id") or "").strip()
        content = body.get("content")
        if not claim_id:
            return muse_error(422, "validation", "claim_id is required")
        if not isinstance(content, str) or not content.strip():
            return muse_error(422, "validation", "content must be a non-empty string")
        if len(content) > MAX_PROGRESS_CONTENT_CHARS:
            return muse_error(
                422,
                "validation",
                f"content exceeds maximum length of {MAX_PROGRESS_CONTENT_CHARS} chars",
            )

        mgr = get_muse_manager()
        try:
            await mgr.handle_muse_progress(msg_id=msg_id, claim_id=claim_id, content=content.strip())
        except MuseNotFoundError as exc:
            return muse_error(404, "not_found", str(exc))
        except MuseConflictError as exc:
            return muse_error(409, "conflict", str(exc))
        return {"ok": True}

    @router.post("/messages/{msg_id}/typing")
    async def muse_typing(msg_id: str, request: Request):
        auth_err = _verify_auth(request)
        if auth_err is not None:
            return auth_err
        body, parse_err = await _parse_json_body(request)
        if parse_err is not None:
            return parse_err
        assert body is not None

        claim_id = str(body.get("claim_id") or "").strip()
        raw_content = body.get("content")
        if not claim_id:
            return muse_error(422, "validation", "claim_id is required")
        clean_content: Optional[str] = None
        if raw_content is not None:
            if not isinstance(raw_content, str):
                return muse_error(422, "validation", "content must be a string")
            clean_content = " ".join(raw_content.split()).strip()[:200] or None

        mgr = get_muse_manager()
        try:
            await mgr.handle_muse_typing(msg_id=msg_id, claim_id=claim_id, content=clean_content)
        except MuseNotFoundError as exc:
            return muse_error(404, "not_found", str(exc))
        except MuseConflictError as exc:
            return muse_error(409, "conflict", str(exc))
        return {"ok": True}

    @router.post("/outbound")
    async def muse_outbound(request: Request):
        auth_err = _verify_auth(request)
        if auth_err is not None:
            return auth_err
        body, parse_err = await _parse_json_body(request)
        if parse_err is not None:
            return parse_err
        assert body is not None

        try:
            parsed = parse_outbound_payload(body)
        except MuseValidationError as exc:
            return muse_error(422, "validation", str(exc))

        mgr = get_muse_manager()
        try:
            payload, deduplicated = await mgr.handle_muse_outbound(parsed)
        except MuseNotFoundError as exc:
            return muse_error(404, "not_found", str(exc))
        except MuseConflictError as exc:
            return muse_error(409, "conflict", str(exc))
        return JSONResponse(status_code=200 if deduplicated else 201, content=payload)

    @router.get("/attachments/{att_id}")
    async def muse_download_attachment(att_id: str, request: Request):
        auth_err = _verify_auth(request)
        if auth_err is not None:
            return auth_err
        mgr = get_muse_manager()
        att = mgr.muse_store.get_attachment(att_id)
        if not att:
            return muse_error(404, "not_found", f"attachment not found: {att_id}")

        storage_name = str(att.get("storage_name") or "").strip()
        if not storage_name or "/" in storage_name or "\\" in storage_name or ".." in storage_name:
            return muse_error(404, "not_found", "invalid attachment storage path")
        uploads_root = config.UPLOADS_DIR.resolve()
        file_path = (uploads_root / storage_name).resolve()
        if file_path.parent != uploads_root or not file_path.is_file():
            return muse_error(404, "not_found", "attachment file missing")

        return FileResponse(
            path=str(file_path),
            media_type=str(att.get("mime_type") or "application/octet-stream"),
            filename=str(att.get("filename") or storage_name),
        )

    return router, {
        "muse_health": muse_health,
        "muse_signal_poll": muse_signal_poll,
        "muse_signal_stream": muse_signal_stream,
        "muse_claim_pending": muse_claim_pending,
        "muse_reply": muse_reply,
        "muse_progress": muse_progress,
        "muse_typing": muse_typing,
        "muse_outbound": muse_outbound,
        "muse_download_attachment": muse_download_attachment,
    }
