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

        def _current_view():
            prof, sid = manager.get_client_view(ws)
            try:
                mgr = manager.get_manager(prof)
            except Exception:
                mgr = manager.active
            return mgr, (sid or mgr.session_id)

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
            expected_view_seq: int,
        ) -> None:
            nonlocal previous_view
            if action == "switch_profile":
                target_profile = str(msg.get("profile") or "").strip()
                target_sid = str(msg.get("session_id") or "").strip() or None
                if target_profile:
                    try:
                        target_mgr, _ = await manager.ensure_profile_ready(target_profile)
                        if ws_closed or expected_view_seq != view_seq:
                            return
                        if target_sid:
                            try:
                                target_sid = await target_mgr.switch_session(
                                    target_sid,
                                    broadcast_all=False,
                                    current_sid=None,
                                    exclude_ws=ws,
                                )
                            except Exception:
                                target_sid = target_mgr.session_id
                        else:
                            target_sid = target_mgr.session_id
                        if ws_closed or expected_view_seq != view_seq:
                            return
                        manager.set_client_view(ws, target_mgr.current_profile, target_sid)
                        await _mark_read_if_visible(target_mgr, target_sid)
                        if ws_closed or expected_view_seq != view_seq:
                            return
                        snapshot = target_mgr.get_snapshot(sid=target_sid)
                        previous_view = None
                        await _send_json({"type": "snapshot", "data": snapshot})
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
                        if not ws_closed and expected_view_seq == view_seq:
                            if previous_view is not None:
                                manager.set_client_view(ws, *previous_view)
                                previous_view = None
                            await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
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
                workdir = config.ensure_general_workdir() if is_general_req else msg.get("workdir")
                if workdir and config.is_general_workdir(workdir):
                    workdir = config.ensure_general_workdir()
                try:
                    new_sid = await mgr.reset_session(
                        workdir=workdir,
                        broadcast_all=False,
                        current_sid=cur_sid,
                        exclude_ws=ws,
                    )
                    if ws_closed or expected_view_seq != view_seq:
                        return
                    manager.set_client_view(ws, mgr.current_profile, new_sid)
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
                    if not ws_closed and expected_view_seq == view_seq:
                        await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "switch_session":
                sid = str(msg.get("session_id", "")).strip()
                workdir = msg.get("workdir")
                title = msg.get("title")
                req_profile = str(msg.get("profile") or "").strip()
                if sid:
                    try:
                        store_obj = getattr(manager, "store", None)
                        stored_row = store_obj.get_session(sid) if store_obj is not None else None
                        owner_profile = str((stored_row or {}).get("profile") or "").strip()
                        target_profile = owner_profile or req_profile
                        if target_profile and target_profile != mgr.current_profile:
                            target_mgr, _ = await manager.ensure_profile_ready(target_profile)
                            if ws_closed or expected_view_seq != view_seq:
                                return
                            mgr = target_mgr
                            cur_sid = None
                        if hasattr(mgr, "can_fast_switch_local") and mgr.can_fast_switch_local(sid):
                            mgr._get_or_create_runtime(sid, workdir=workdir, title=title)
                            if ws_closed or expected_view_seq != view_seq:
                                return
                            manager.set_client_view(ws, mgr.current_profile, sid)
                            await _mark_read_if_visible(mgr, sid)
                            await _send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=sid)})
                            mgr.schedule_background_resume(
                                sid,
                                workdir=workdir,
                                title=title,
                                current_sid=cur_sid,
                                exclude_ws=ws,
                            )
                        else:
                            # Immediately detach this WS from the previous streaming session
                            # so in-flight deltas from the old session stop arriving while loading.
                            prev_prof_view, prev_sid_view = manager.get_client_view(ws)
                            manager.set_client_view(ws, mgr.current_profile, sid)
                            try:
                                loaded_sid = await mgr.switch_session(
                                    sid,
                                    workdir=workdir,
                                    title=title,
                                    broadcast_all=False,
                                    current_sid=cur_sid,
                                    exclude_ws=ws,
                                )
                            except Exception:
                                if not ws_closed and expected_view_seq == view_seq:
                                    manager.set_client_view(ws, prev_prof_view, prev_sid_view)
                                raise
                            if ws_closed or expected_view_seq != view_seq:
                                return
                            manager.set_client_view(ws, mgr.current_profile, loaded_sid)
                            await _mark_read_if_visible(mgr, loaded_sid)
                            await _send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=loaded_sid)})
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
                        if not ws_closed and expected_view_seq == view_seq:
                            await _send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            elif action == "remove_session":
                sid = str(msg.get("session_id", "")).strip()
                if sid:
                    try:
                        await mgr.remove_session(sid)
                        await _send_json({"type": "toast", "data": {"level": "info", "message": "已从侧边栏移除该会话"}})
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
            elif action == "remove_workdir":
                workdir = str(msg.get("workdir", "")).strip()
                if workdir:
                    try:
                        res = await mgr.remove_workdir(workdir)
                        dir_name = Path(workdir).name or workdir
                        await _send_json(
                            {
                                "type": "toast",
                                "data": {"level": "info", "message": f"已移除目录「{dir_name}」（共 {res['removed_count']} 条会话）"},
                            }
                        )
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

        try:
            init_profile = str(ws.query_params.get("profile") or "").strip()
            init_session = str(ws.query_params.get("session") or "").strip() or None
            client_cid = sanitize_trace_token(ws.query_params.get("cid")) or "-"
            client_page = sanitize_trace_token(ws.query_params.get("page_id")) or "-"
            mgr = manager.active
            if init_profile and init_profile != mgr.current_profile:
                try:
                    mgr, _ = await manager.ensure_profile_ready(init_profile)
                except Exception as exc:
                    logger.warning("WS init profile %s failed (%s), falling back to %s", init_profile, exc, manager.current_profile)
                    mgr = manager.active
            view_sid = mgr.session_id
            if init_session:
                if init_session == mgr.session_id:
                    view_sid = init_session
                else:
                    try:
                        view_sid = await mgr.switch_session(
                            init_session,
                            broadcast_all=False,
                            current_sid=None,
                            exclude_ws=ws,
                        )
                    except Exception as exc:
                        logger.warning("WS init session %s failed (%s), falling back to %s", init_session, exc, mgr.session_id)
                        view_sid = mgr.session_id
            manager.set_client_view(ws, mgr.current_profile, view_sid)
            await _mark_read_if_visible(mgr, view_sid)

            if not await _send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=view_sid)}):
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
                if action in ("switch_profile", "reset", "new_session", "switch_session"):
                    view_seq += 1
                    # Supersede a pending switch without adopting its temporary view.
                    if previous_view is not None:
                        manager.set_client_view(ws, *previous_view)
                        previous_view = None
                mgr, cur_sid = _current_view()
                if action == "ping":
                    manager.clients.add(ws)
                    if not await _send_json({"type": "pong"}):
                        break
                elif action == "client_visibility":
                    manager.clients.add(ws)
                    is_vis = bool(msg.get("visible", True))
                    manager._client_visible[ws] = is_vis
                    if is_vis:
                        await _mark_read_if_visible(mgr, cur_sid)
                elif action == "request_snapshot":
                    manager.clients.add(ws)
                    if not await _send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=cur_sid)}):
                        break
                elif action:
                    if action == "switch_profile":
                        profile = str(msg.get("profile") or "").strip()
                        if profile:
                            # Stop old-session broadcasts before the readiness task runs.
                            previous_view = manager.get_client_view(ws)
                            manager.set_client_view(ws, profile, None)
                    _spawn_action(
                        _handle_action(
                            action=str(action),
                            msg=msg,
                            trace_id=trace_id,
                            action_started=action_started,
                            mgr=mgr,
                            cur_sid=cur_sid,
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
