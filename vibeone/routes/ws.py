"""WebSocket endpoint for real-time chat, streaming, and session control."""

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set, Tuple

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from .. import config
from ..approval_sync import sync_duplicate_permission
from ..home_view import (
    HOME_BLOCKED_WS_ACTIONS,
    HOME_TOAST_WS_ACTIONS,
    NAV_WS_ACTIONS,
    VIEW_HOME,
    VIEW_SESSION,
    build_view_state,
    get_ws_view,
    handle_ws_switch_profile,
    handle_ws_switch_session,
    normalize_view_mode,
    resolve_ws_initial_view,
    set_ws_view,
)
from .telemetry import sanitize_trace_token

logger = config.logger
telemetry_logger = logging.getLogger("vibeone.telemetry")


def build_ws_router(
    get_manager: Callable[[], Any],
    verify_ws_origin_fn: Callable[[WebSocket], bool],
    verify_ws_auth_fn: Callable[[WebSocket], bool],
) -> Tuple[APIRouter, Dict[str, Any]]:
    router = APIRouter()

    @router.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        if not verify_ws_origin_fn(ws):
            await ws.close(code=4403, reason="Forbidden origin")
            return
        if not verify_ws_auth_fn(ws):
            await ws.close(code=4401, reason="Unauthorized")
            return

        manager = get_manager()
        await ws.accept()
        manager.clients.add(ws)
        manager._client_visible[ws] = True

        init_view_mode = normalize_view_mode(ws.query_params.get("view"))
        is_new_ui = bool(init_view_mode)

        def _current_view():
            prof, sid, mode = get_ws_view(manager, ws)
            try:
                mgr = manager.get_manager(prof)
            except Exception:
                mgr = manager.active
            if mode == VIEW_HOME or is_new_ui:
                return mgr, (None if mode == VIEW_HOME else sid), mode
            return mgr, (sid or mgr.session_id), VIEW_SESSION

        async def _send_json(payload_obj: Dict[str, Any]) -> bool:
            if getattr(ws, "client_state", WebSocketState.CONNECTED) != WebSocketState.CONNECTED or ws not in manager.clients:
                return False
            return await manager.send_ws_text(ws, json.dumps(payload_obj, ensure_ascii=False))

        async def _mark_read_if_visible(target_mgr: Any, target_sid: Optional[str]) -> None:
            if not target_sid or not manager._client_visible.get(ws, True):
                return
            if hasattr(target_mgr, "mark_session_read") and target_mgr.mark_session_read(target_sid):
                await target_mgr.broadcast_unread_update()
                await target_mgr.broadcast({"type": "sessions_changed"})

        pending_tasks: Set[asyncio.Task] = set()
        view_seq = 0
        previous_view = None
        ws_closed = False

        def _spawn_action(coro) -> None:
            task = asyncio.create_task(coro)
            pending_tasks.add(task)

            def _on_done(done_task: asyncio.Task) -> None:
                pending_tasks.discard(done_task)
                if done_task.cancelled():
                    return
                exc = done_task.exception()
                if exc is not None:
                    logger.warning("WS background action failed: %s", exc, exc_info=exc)

            task.add_done_callback(_on_done)

        async def _handle_action(
            action: str,
            msg: Dict[str, Any],
            trace_id: str,
            action_started: float,
            mgr: Any,
            cur_sid: Any,
            cur_mode: str,
            expected_view_seq: int,
        ) -> None:
            nonlocal previous_view

            def _is_stale() -> bool:
                return ws_closed or expected_view_seq != view_seq

            def _log_err(exc: Exception) -> None:
                telemetry_logger.warning(
                    "ws_action_error action=%s trace=%s cid=%s page=%s sid=%s err=%s",
                    action,
                    trace_id,
                    client_cid,
                    client_page,
                    cur_sid or "-",
                    exc,
                )

            if action in HOME_BLOCKED_WS_ACTIONS and (cur_mode == VIEW_HOME or (is_new_ui and not cur_sid)):
                if action in HOME_TOAST_WS_ACTIONS and not ws_closed:
                    await _send_json(
                        {"type": "toast", "data": {"level": "error", "message": "当前未打开会话，请先选择或新建会话"}}
                    )
                return

            if action == "go_home":
                target_profile = str(msg.get("profile") or "").strip() or mgr.current_profile
                try:
                    target_mgr, _ = await manager.ensure_profile_ready(target_profile)
                    if _is_stale():
                        return
                    set_ws_view(manager, ws, target_mgr.current_profile, None, mode=VIEW_HOME)
                    previous_view = None
                    await _send_json(build_view_state(target_mgr.current_profile, reason="", mgr=target_mgr))
                except Exception as exc:
                    _log_err(exc)
                    if not _is_stale():
                        if previous_view is not None:
                            set_ws_view(manager, ws, *previous_view)
                            previous_view = None
                        await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "switch_profile":
                await handle_ws_switch_profile(
                    manager,
                    ws,
                    msg,
                    send_json=_send_json,
                    mark_read_fn=_mark_read_if_visible,
                    is_stale=_is_stale,
                    get_previous_view=lambda: previous_view,
                    clear_previous_view=lambda: _clear_previous_view(),
                    on_error_log=_log_err,
                )
            elif action == "prompt":
                prompt_text = str(msg.get("text", "")).strip()
                display_text = msg.get("display_text")
                images = msg.get("images") or []
                quote = msg.get("quote") if isinstance(msg.get("quote"), dict) else None
                if not prompt_text and not images:
                    return
                await _mark_read_if_visible(mgr, cur_sid)
                try:
                    if config.is_codex_profile(mgr.current_profile):
                        res = await mgr.send_prompt(
                            text=prompt_text,
                            display_text=display_text,
                            images=images,
                            quote=quote,
                            sid=cur_sid,
                            origin_ws=ws,
                        )
                    else:
                        res = await mgr.send_prompt(
                            text=prompt_text,
                            display_text=display_text,
                            images=images,
                            quote=quote,
                            sid=cur_sid,
                        )
                    if res.get("queued"):
                        await _send_json(
                            {
                                "type": "toast",
                                "data": {"level": "info", "message": f"已加入待发送队列（第 {res.get('queue_len', 1)} 条）"},
                            }
                        )
                except Exception as exc:
                    await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "queue_remove":
                qid = str(msg.get("queue_id", "")).strip()
                if qid:
                    await mgr.remove_queued_prompt(qid, sid=cur_sid)
            elif action == "queue_clear":
                await mgr.clear_queued_prompts(sid=cur_sid)
            elif action == "queue_run_next":
                await mgr.run_next_queued_prompt(sid=cur_sid)
            elif action == "queue_steer":
                qid = str(msg.get("queue_id", "")).strip()
                if qid:
                    ok = await mgr.steer_queued_prompt(qid, sid=cur_sid)
                    if ok:
                        await _send_json({"type": "toast", "data": {"level": "info", "message": "⚡ 正在插队立即发送..."}})
            elif action == "permission_response":
                key = str(msg.get("key", ""))
                option_id = msg.get("option_id")
                cancelled = bool(msg.get("cancelled", False))
                resolved = await mgr.respond_permission(key, option_id, cancelled=cancelled)
                if not resolved and key:
                    await sync_duplicate_permission(mgr, key, _send_json)
            elif action == "cancel":
                await mgr.cancel_current_turn(sid=cur_sid)
            elif action == "btw_prompt":
                question = str(msg.get("question", "")).strip()
                btw_id = str(msg.get("btw_id", "")).strip() or None
                if not question:
                    return
                try:
                    await mgr.send_btw_prompt(
                        question=question,
                        btw_id=btw_id,
                        sid=cur_sid,
                        origin_ws=ws,
                    )
                except Exception as exc:
                    await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "btw_cancel":
                btw_id = str(msg.get("btw_id", "")).strip()
                if btw_id:
                    await mgr.cancel_btw(btw_id)
            elif action in ("reset", "new_session"):
                is_general_req = bool(msg.get("general"))
                req_profile = str(msg.get("profile") or "").strip()
                workdir = config.ensure_general_workdir() if is_general_req else msg.get("workdir")
                if workdir and config.is_general_workdir(workdir):
                    workdir = config.ensure_general_workdir()
                try:
                    if req_profile and req_profile != mgr.current_profile:
                        target_mgr, _ = await manager.ensure_profile_ready(req_profile)
                        if _is_stale():
                            return
                        mgr = target_mgr
                        cur_sid = None
                    new_sid = await mgr.reset_session(
                        workdir=workdir,
                        broadcast_all=False,
                        current_sid=cur_sid,
                        exclude_ws=ws,
                    )
                    if _is_stale():
                        return
                    set_ws_view(manager, ws, mgr.current_profile, new_sid, mode=VIEW_SESSION)
                    rt = mgr._runtimes.get(new_sid) if new_sid else None
                    dir_path = rt.workdir if rt else mgr.workdir
                    dir_name = Path(dir_path).name or dir_path
                    await _send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=new_sid)})
                    toast_msg = (
                        "已创建新的通用对话"
                        if config.is_general_workdir(dir_path)
                        else f"已在 {dir_name} 创建新会话"
                    )
                    await _send_json({"type": "toast", "data": {"level": "info", "message": toast_msg}})
                except Exception as exc:
                    if not _is_stale():
                        await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "switch_session":
                await handle_ws_switch_session(
                    manager,
                    ws,
                    mgr,
                    cur_sid,
                    msg,
                    send_json=_send_json,
                    mark_read_fn=_mark_read_if_visible,
                    is_stale=_is_stale,
                    on_error_log=_log_err,
                )
            elif action == "remove_session":
                sid = str(msg.get("session_id", "")).strip()
                req_profile = str(msg.get("profile") or "").strip()
                if sid:
                    try:
                        target_mgr = manager.get_manager(req_profile) if req_profile else mgr
                        await target_mgr.remove_session(sid)
                        await _send_json({"type": "toast", "data": {"level": "info", "message": "已从侧边栏移除该会话"}})
                    except Exception as exc:
                        _log_err(exc)
                        await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "remove_workdir":
                workdir = str(msg.get("workdir", "")).strip()
                req_profile = str(msg.get("profile") or "").strip()
                if workdir:
                    try:
                        target_mgr = manager.get_manager(req_profile) if req_profile else mgr
                        res = await target_mgr.remove_workdir(workdir)
                        dir_name = Path(workdir).name or workdir
                        await _send_json(
                            {
                                "type": "toast",
                                "data": {"level": "info", "message": f"已移除目录「{dir_name}」（共 {res['removed_count']} 条会话）"},
                            }
                        )
                    except Exception as exc:
                        _log_err(exc)
                        await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "set_mode":
                mode_id = str(msg.get("mode_id", "")).strip()
                if mode_id:
                    try:
                        await mgr.set_mode(mode_id, sid=cur_sid)
                    except Exception as exc:
                        telemetry_logger.warning(
                            "ws_action_error action=%s trace=%s cid=%s page=%s sid=%s err=%s",
                            action,
                            trace_id,
                            client_cid,
                            client_page,
                            cur_sid or "-",
                            exc,
                        )
                        await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "set_model":
                model_id = str(msg.get("model_id", "")).strip()
                if model_id:
                    try:
                        await mgr.set_model(model_id, sid=cur_sid)
                        label = mgr.get_model_display_name(model_id)
                        await _send_json({"type": "toast", "data": {"level": "info", "message": f"已切换模型: {label}"}})
                    except Exception as exc:
                        telemetry_logger.warning(
                            "ws_action_error action=%s trace=%s cid=%s page=%s sid=%s err=%s",
                            action,
                            trace_id,
                            client_cid,
                            client_page,
                            cur_sid or "-",
                            exc,
                        )
                        await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            if action != "ping":
                dur_ms = (time.perf_counter() - action_started) * 1000.0
                if dur_ms >= 400.0:
                    telemetry_logger.info(
                        "ws_action_slow action=%s trace=%s cid=%s page=%s sid=%s dur_ms=%.1f",
                        action,
                        trace_id,
                        client_cid,
                        client_page,
                        cur_sid or "-",
                        dur_ms,
                    )

        def _clear_previous_view() -> None:
            nonlocal previous_view
            previous_view = None

        try:
            init_profile = str(ws.query_params.get("profile") or "").strip()
            init_session = str(ws.query_params.get("session") or "").strip() or None
            client_cid = sanitize_trace_token(ws.query_params.get("cid")) or "-"
            client_page = sanitize_trace_token(ws.query_params.get("page_id")) or "-"
            if not await resolve_ws_initial_view(
                manager,
                ws,
                init_profile=init_profile,
                init_session=init_session,
                init_view=init_view_mode,
                send_json=_send_json,
                mark_read_fn=_mark_read_if_visible,
            ):
                return

            while True:
                if getattr(ws, "client_state", WebSocketState.CONNECTED) != WebSocketState.CONNECTED or ws not in manager.clients:
                    break
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                # Reject before a switch can change the active client view.
                if config.is_muse_profile(msg.get("profile")):
                    await _send_json({"type": "error", "data": {"code": "profile_unavailable"}})
                    continue
                action = msg.get("type")
                trace_id = sanitize_trace_token(msg.get("trace_id")) or "-"
                action_started = time.perf_counter()
                if action in NAV_WS_ACTIONS:
                    view_seq += 1
                    # Supersede a pending switch without adopting its temporary view.
                    if previous_view is not None:
                        set_ws_view(manager, ws, *previous_view)
                        previous_view = None
                mgr, cur_sid, cur_mode = _current_view()
                if action == "ping":
                    manager.clients.add(ws)
                    if not await _send_json({"type": "pong"}):
                        break
                elif action == "client_visibility":
                    manager.clients.add(ws)
                    is_vis = bool(msg.get("visible", True))
                    manager._client_visible[ws] = is_vis
                    if is_vis and cur_mode != VIEW_HOME and cur_sid:
                        await _mark_read_if_visible(mgr, cur_sid)
                elif action == "request_snapshot":
                    manager.clients.add(ws)
                    if cur_mode == VIEW_HOME:
                        if not await _send_json(build_view_state(mgr.current_profile, reason="", mgr=mgr)):
                            break
                    elif is_new_ui and not cur_sid:
                        if not await _send_json(build_view_state(mgr.current_profile, reason="invalid", mgr=mgr)):
                            break
                    elif not await _send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=cur_sid)}):
                        break
                elif action == "go_home":
                    manager.clients.add(ws)
                    req_profile = str(msg.get("profile") or "").strip()
                    if not req_profile or req_profile == mgr.current_profile:
                        set_ws_view(manager, ws, mgr.current_profile, None, mode=VIEW_HOME)
                        if not await _send_json(build_view_state(mgr.current_profile, reason="", mgr=mgr)):
                            break
                    else:
                        previous_view = get_ws_view(manager, ws)
                        set_ws_view(manager, ws, req_profile, None, mode=VIEW_HOME)
                        _spawn_action(
                            _handle_action(
                                action="go_home",
                                msg=msg,
                                trace_id=trace_id,
                                action_started=action_started,
                                mgr=mgr,
                                cur_sid=None,
                                cur_mode=VIEW_HOME,
                                expected_view_seq=view_seq,
                            )
                        )
                elif action:
                    if action == "switch_profile":
                        profile = str(msg.get("profile") or "").strip()
                        req_view = normalize_view_mode(msg.get("view"))
                        if profile:
                            # Stop old-session broadcasts before the readiness task runs.
                            previous_view = get_ws_view(manager, ws)
                            set_ws_view(
                                manager,
                                ws,
                                profile,
                                None,
                                mode=(VIEW_HOME if req_view == VIEW_HOME else VIEW_SESSION),
                            )
                    _spawn_action(
                        _handle_action(
                            action=str(action),
                            msg=msg,
                            trace_id=trace_id,
                            action_started=action_started,
                            mgr=mgr,
                            cur_sid=cur_sid,
                            cur_mode=cur_mode,
                            expected_view_seq=view_seq,
                        )
                    )
        except WebSocketDisconnect:
            pass
        except RuntimeError as exc:
            err_msg = str(exc)
            if "not connected" not in err_msg and 'Cannot call "receive"' not in err_msg:
                raise
        finally:
            ws_closed = True
            for task in list(pending_tasks):
                if not task.done():
                    task.cancel()
            pending_tasks.clear()
            manager.remove_client(ws)

    return router, {"websocket_endpoint": websocket_endpoint}
