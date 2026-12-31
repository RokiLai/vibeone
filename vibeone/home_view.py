"""Shared helpers for unbound Home view state, WS navigation, and removal notices."""

import asyncio
import os
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from fastapi import WebSocket

from . import config

VIEW_HOME = "home"
VIEW_SESSION = "session"

SESSION_BOUND_EVENTS: Set[str] = {
    "snapshot", "status", "item_upsert", "text_delta", "thought_delta",
    "turn_end", "usage", "queue_update", "permission_request",
    "permission_resolved", "btw_delta", "btw_done",
}
NAV_WS_ACTIONS: Set[str] = {"go_home", "switch_profile", "reset", "new_session", "switch_session"}
HOME_BLOCKED_WS_ACTIONS: Set[str] = {
    "prompt", "queue_remove", "queue_clear", "queue_run_next", "queue_steer",
    "permission_response", "cancel", "btw_prompt", "btw_cancel", "set_mode", "set_model",
}
HOME_TOAST_WS_ACTIONS: Set[str] = {"prompt", "btw_prompt", "set_mode", "set_model"}

_TRANSIENT_KEYWORDS = (
    "timeout", "timed out", "temporar", "unavailable", "connection", "disconnected",
    "broken pipe", "eof", "process exited", "not running", "not connected",
    "failed to start", "authentication required", "rate limit", "429", "502", "503",
    "504", "overloaded", "database is locked", "切换到账号", "初始化失败", "启动失败",
)
_REMOVED_KEYWORDS = ("removed", "deleted", "已移除")
_INVALID_KEYWORDS = (
    "not found", "does not exist", "no such session", "no such thread",
    "unknown session", "unknown thread", "invalid session", "invalid thread",
    "session_not_found", "thread_not_found", "会话不存在", "未找到会话",
    "session_id 不能为空", "不能在",
)
_INVALID_PROFILE_KEYWORDS = ("未找到账号配置", "账号已从列表移除", "无效", "disabled")


def normalize_view_mode(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    return val if val in (VIEW_HOME, VIEW_SESSION) else ""


def is_view_home(view: Optional[Dict[str, Any]]) -> bool:
    return isinstance(view, dict) and str(view.get("mode") or "").strip().lower() == VIEW_HOME


def is_session_bound_event(event_type: Any) -> bool:
    return str(event_type or "").strip() in SESSION_BOUND_EVENTS


def build_home_status_data(mgr: Any) -> Dict[str, Any]:
    bg_busy, bg_perm = 0, 0
    bg_fn = getattr(mgr, "_background_counts", None)
    if callable(bg_fn):
        try:
            bg_busy, bg_perm = bg_fn(exclude_sid="")
        except Exception:
            pass
    unread_fn = getattr(mgr, "get_total_unread_summary", None)
    email_fn = getattr(mgr, "_current_profile_email", None)
    return {
        "connected": bool(getattr(mgr, "connected", False)),
        "bg_busy_count": int(bg_busy or 0),
        "bg_perm_count": int(bg_perm or 0),
        "unread_summary": unread_fn() if callable(unread_fn) else {"total_unread": 0, "by_profile": {}},
        "backend": str(getattr(mgr, "backend", "agy") or "agy"),
        "current_profile": str(getattr(mgr, "current_profile", "") or ""),
        "current_profile_email": email_fn() if callable(email_fn) else None,
        "general_workdir": config.VIBEONE_GENERAL_WORKDIR,
        "last_error": getattr(mgr, "last_error", None),
    }


def build_home_status_payload(mgr: Any) -> Dict[str, Any]:
    return {"type": "status", "data": build_home_status_data(mgr)}


def build_view_state(profile: str, reason: str = "", mgr: Any = None) -> Dict[str, Any]:
    clean_reason = reason if reason in ("removed", "invalid", "") else ""
    data: Dict[str, Any] = build_home_status_data(mgr) if mgr is not None else {}
    data.update({"mode": VIEW_HOME, "current_profile": str(profile or ""), "reason": clean_reason})
    return {"type": "view_state", "data": data}


def get_ws_view(manager: Any, ws: WebSocket) -> Tuple[str, Optional[str], str]:
    views = getattr(manager, "_client_views", None)
    if isinstance(views, dict):
        raw = views.get(ws)
        if isinstance(raw, dict) and raw.get("profile"):
            prof = str(raw["profile"])
            if is_view_home(raw):
                return prof, None, VIEW_HOME
            sid = raw.get("session_id")
            return prof, (str(sid) if sid else None), VIEW_SESSION
    prof, sid = manager.get_client_view(ws)
    return str(prof), (str(sid) if sid else None), VIEW_SESSION


def set_ws_view(
    manager: Any, ws: WebSocket, profile: str, session_id: Optional[str], mode: str = VIEW_SESSION
) -> None:
    eff_mode = VIEW_HOME if mode == VIEW_HOME else VIEW_SESSION
    eff_sid = None if eff_mode == VIEW_HOME else (str(session_id).strip() or None if session_id else None)
    if eff_mode == VIEW_HOME:
        try:
            manager.set_client_view(ws, profile, None, mode=VIEW_HOME)
            return
        except TypeError:
            manager.set_client_view(ws, profile, None)
            views = getattr(manager, "_client_views", None)
            if isinstance(views, dict):
                views[ws] = {"profile": profile, "session_id": None, "mode": VIEW_HOME}
            return
    manager.set_client_view(ws, profile, eff_sid)


def is_session_hidden(mgr: Any, sid: Optional[str]) -> bool:
    clean = str(sid or "").strip()
    getter = getattr(mgr, "_get_hidden_sessions", None) if clean else None
    try:
        return bool(callable(getter) and clean in getter())
    except Exception:
        return False


def check_target_removed_reason(
    mgr: Any, sid: Optional[str], *, check_hidden_workdir: bool = False
) -> Optional[str]:
    clean = str(sid or "").strip()
    if not clean:
        return "invalid"
    if is_session_hidden(mgr, clean):
        return "removed"
    if check_hidden_workdir:
        rt = getattr(mgr, "_runtimes", {}).get(clean)
        if not (rt and (getattr(rt, "is_busy", False) or getattr(rt, "pending_permissions", None))):
            store = getattr(mgr, "store", None)
            cwd = (getattr(rt, "workdir", None) if rt else None) or (
                (store.get_session(clean) or {}).get("workdir") if store is not None else None
            )
            is_hidden_dir = getattr(mgr, "_is_workdir_hidden", None)
            if cwd and callable(is_hidden_dir):
                try:
                    if is_hidden_dir(cwd):
                        return "removed"
                except Exception:
                    pass
    return None


def classify_open_error(mgr: Any, sid: Optional[str], exc: BaseException) -> Optional[str]:
    if is_session_hidden(mgr, sid):
        return "removed"
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, BrokenPipeError, OSError)):
        return None
    low = str(exc or "").lower()
    if any(tok in low for tok in _TRANSIENT_KEYWORDS):
        return None
    if any(tok in low for tok in _REMOVED_KEYWORDS):
        return "removed"
    return "invalid" if isinstance(exc, (ValueError, KeyError, LookupError)) or any(tok in low for tok in _INVALID_KEYWORDS) else None


def classify_profile_error(exc: BaseException) -> Optional[str]:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, BrokenPipeError, OSError)):
        return None
    low = str(exc or "").lower()
    if any(tok in low for tok in _TRANSIENT_KEYWORDS):
        return None
    return "invalid" if isinstance(exc, (ValueError, KeyError)) or any(tok in low for tok in _INVALID_PROFILE_KEYWORDS) else None


def collect_affected_session_clients(
    mgr: Any, removed_sids: Iterable[str], *, removed_workdir: Optional[str] = None
) -> List[WebSocket]:
    views = getattr(mgr, "_client_views", None)
    if views is None:
        return []
    sid_set = {str(s or "").strip() for s in removed_sids if str(s or "").strip()}
    same_dir = getattr(mgr, "_same_dir", None)
    store = getattr(mgr, "store", None)
    affected: List[WebSocket] = []
    for cws in mgr._clients_for_profile():
        view = views.get(cws)
        if not isinstance(view, dict) or is_view_home(view):
            continue
        csid = str(view.get("session_id") or "").strip()
        if not csid:
            continue
        if csid in sid_set:
            affected.append(cws)
            continue
        if removed_workdir and callable(same_dir):
            rt = getattr(mgr, "_runtimes", {}).get(csid)
            cwd = (getattr(rt, "workdir", None) if rt else None) or (
                (store.get_session(csid) or {}).get("workdir") if store is not None else None
            )
            if cwd and same_dir(cwd, removed_workdir):
                affected.append(cws)
    return affected


async def notify_clients_removed(
    mgr: Any, affected_clients: List[WebSocket], *, fallback_was_current: bool = False
) -> None:
    views = getattr(mgr, "_client_views", None)
    payload = build_view_state(mgr.current_profile, reason="removed", mgr=mgr)
    if views is not None:
        if not affected_clients:
            return
        for cws in affected_clients:
            views[cws] = {"profile": mgr.current_profile, "session_id": None, "mode": VIEW_HOME}
        await mgr.broadcast(payload, targets=affected_clients)
    elif fallback_was_current:
        await mgr.broadcast(payload)


def pick_fallback_workdir_after_remove(mgr: Any, removed_workdir: str) -> str:
    same_dir = getattr(mgr, "_same_dir", None)
    candidates = [getattr(mgr, "default_workdir", ""), getattr(config, "VIBEONE_WORKDIR", ""), os.path.expanduser("~")]
    for cand in candidates:
        if not cand or not os.path.isdir(cand):
            continue
        if callable(same_dir) and same_dir(cand, removed_workdir):
            continue
        canon = getattr(mgr, "_canonical_workdir", None)
        return canon(cand) if callable(canon) else os.path.abspath(cand)
    return os.path.expanduser("~")


async def _send_home_state(
    manager: Any, ws: WebSocket, profile: str, reason: str,
    send_json: Callable[[Dict[str, Any]], Any], mgr: Any = None,
) -> bool:
    set_ws_view(manager, ws, profile, None, mode=VIEW_HOME)
    target_mgr = mgr
    if target_mgr is None and hasattr(manager, "get_manager"):
        try:
            target_mgr = manager.get_manager(profile)
        except Exception:
            target_mgr = None
    return bool(await send_json(build_view_state(profile, reason=reason, mgr=target_mgr)))


async def open_explicit_session_target(
    manager: Any, ws: WebSocket, target_mgr: Any, target_sid: Optional[str], *,
    send_json: Callable[[Dict[str, Any]], Any], mark_read_fn: Callable[[Any, Optional[str]], Any],
    check_hidden_workdir: bool = False, is_stale: Optional[Callable[[], bool]] = None,
    retain_on_transient: bool = True,
    restore_view_on_transient: Optional[Tuple[str, Optional[str], str]] = None,
) -> bool:
    """Open an explicit session target without ever falling back to an unrelated session."""
    stale = is_stale or (lambda: False)
    clean_sid = str(target_sid or "").strip() or None
    reason = check_target_removed_reason(target_mgr, clean_sid, check_hidden_workdir=check_hidden_workdir)
    if reason is not None:
        return False if stale() else await _send_home_state(manager, ws, target_mgr.current_profile, reason, send_json, target_mgr)

    other_prof_fn = getattr(target_mgr, "_session_belongs_to_other_profile", None)
    if callable(other_prof_fn) and clean_sid and other_prof_fn(clean_sid):
        return False if stale() else await _send_home_state(manager, ws, target_mgr.current_profile, "invalid", send_json, target_mgr)

    assert clean_sid is not None
    try:
        has_local = clean_sid in getattr(target_mgr, "_runtimes", {}) or (
            getattr(target_mgr, "store", None) is not None and target_mgr.store.get_session(clean_sid) is not None
        )
        if clean_sid == getattr(target_mgr, "session_id", None) and has_local:
            loaded_sid = clean_sid
        else:
            loaded_sid = await target_mgr.switch_session(
                clean_sid, broadcast_all=False, current_sid=None, exclude_ws=ws
            )
    except Exception as exc:
        if stale():
            return False
        err_reason = classify_open_error(target_mgr, clean_sid, exc)
        if err_reason is not None:
            return await _send_home_state(manager, ws, target_mgr.current_profile, err_reason, send_json, target_mgr)
        if retain_on_transient:
            set_ws_view(manager, ws, target_mgr.current_profile, clean_sid, mode=VIEW_SESSION)
        elif restore_view_on_transient is not None:
            set_ws_view(manager, ws, *restore_view_on_transient)
        await send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
        return True

    if stale():
        return False
    if is_session_hidden(target_mgr, loaded_sid):
        return await _send_home_state(manager, ws, target_mgr.current_profile, "removed", send_json, target_mgr)

    set_ws_view(manager, ws, target_mgr.current_profile, loaded_sid, mode=VIEW_SESSION)
    await mark_read_fn(target_mgr, loaded_sid)
    if stale():
        return False
    return bool(await send_json({"type": "snapshot", "data": target_mgr.get_snapshot(sid=loaded_sid)}))


async def resolve_ws_initial_view(
    manager: Any, ws: WebSocket, *, init_profile: str, init_session: Optional[str],
    init_view: str, send_json: Callable[[Dict[str, Any]], Any],
    mark_read_fn: Callable[[Any, Optional[str]], Any],
) -> bool:
    """Bind initial WebSocket view for legacy, home, or explicit session connections."""
    mgr = manager.active
    mode = normalize_view_mode(init_view)
    if not mode:
        if init_profile and init_profile != mgr.current_profile:
            try:
                mgr, _ = await manager.ensure_profile_ready(init_profile)
            except Exception:
                mgr = manager.active
        view_sid = mgr.session_id
        if init_session and init_session != mgr.session_id:
            try:
                view_sid = await mgr.switch_session(
                    init_session, broadcast_all=False, current_sid=None, exclude_ws=ws
                )
            except Exception:
                view_sid = mgr.session_id
        set_ws_view(manager, ws, mgr.current_profile, view_sid, mode=VIEW_SESSION)
        await mark_read_fn(mgr, view_sid)
        return bool(await send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=view_sid)}))

    req_profile = init_profile
    if not req_profile and mode == VIEW_SESSION and init_session:
        store_obj = getattr(manager, "store", None)
        stored = store_obj.get_session(init_session) if store_obj is not None else None
        req_profile = str((stored or {}).get("profile") or "").strip()
    if req_profile and config.is_muse_profile(req_profile):
        return await _send_home_state(manager, ws, mgr.current_profile, "invalid", send_json, mgr)

    if mode == VIEW_HOME:
        target_mgr, target_profile, reason = mgr, mgr.current_profile, ""
        if req_profile and req_profile != mgr.current_profile:
            try:
                target_mgr, _ = await manager.ensure_profile_ready(req_profile)
                target_profile = target_mgr.current_profile
            except Exception as exc:
                if classify_profile_error(exc) == "invalid":
                    reason = "invalid"
                else:
                    try:
                        target_mgr = manager.get_manager(req_profile)
                        target_profile = target_mgr.current_profile
                    except Exception:
                        reason = "invalid"
        return await _send_home_state(manager, ws, target_profile, reason, send_json, target_mgr)
    if not init_session:
        target_mgr = mgr
        if req_profile and req_profile != mgr.current_profile:
            try:
                target_mgr, _ = await manager.ensure_profile_ready(req_profile)
            except Exception:
                pass
        return await _send_home_state(manager, ws, target_mgr.current_profile, "invalid", send_json, target_mgr)
    if req_profile and req_profile != mgr.current_profile:
        try:
            mgr, _ = await manager.ensure_profile_ready(req_profile)
        except Exception as exc:
            if classify_profile_error(exc) == "invalid":
                return await _send_home_state(manager, ws, mgr.current_profile, "invalid", send_json, mgr)
            set_ws_view(manager, ws, req_profile, init_session, mode=VIEW_SESSION)
            await send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
            return True
    return await open_explicit_session_target(
        manager, ws, mgr, init_session, send_json=send_json, mark_read_fn=mark_read_fn,
        check_hidden_workdir=True, retain_on_transient=True,
    )


async def handle_ws_switch_profile(
    manager: Any, ws: WebSocket, msg: Dict[str, Any], *,
    send_json: Callable[[Dict[str, Any]], Any], mark_read_fn: Callable[[Any, Optional[str]], Any],
    is_stale: Callable[[], bool], get_previous_view: Callable[[], Optional[Tuple[str, Optional[str], str]]],
    clear_previous_view: Callable[[], None], on_error_log: Callable[[Exception], None],
) -> None:
    target_profile = str(msg.get("profile") or "").strip()
    if not target_profile:
        return
    req_view, target_sid = normalize_view_mode(msg.get("view")), str(msg.get("session_id") or "").strip() or None
    try:
        target_mgr, _ = await manager.ensure_profile_ready(target_profile)
        if is_stale():
            return
        if req_view == VIEW_HOME:
            clear_previous_view()
            await _send_home_state(manager, ws, target_mgr.current_profile, "", send_json, target_mgr)
            return
        if req_view == VIEW_SESSION:
            clear_previous_view()
            await open_explicit_session_target(
                manager, ws, target_mgr, target_sid, send_json=send_json, mark_read_fn=mark_read_fn,
                check_hidden_workdir=True, is_stale=is_stale, retain_on_transient=True,
            )
            return
        if target_sid:
            try:
                target_sid = await target_mgr.switch_session(
                    target_sid, broadcast_all=False, current_sid=None, exclude_ws=ws
                )
            except Exception:
                target_sid = target_mgr.session_id
        else:
            target_sid = target_mgr.session_id
        if is_stale():
            return
        set_ws_view(manager, ws, target_mgr.current_profile, target_sid, mode=VIEW_SESSION)
        await mark_read_fn(target_mgr, target_sid)
        if not is_stale():
            snapshot = target_mgr.get_snapshot(sid=target_sid)
            clear_previous_view()
            await send_json({"type": "snapshot", "data": snapshot})
    except Exception as exc:
        on_error_log(exc)
        if is_stale():
            return
        if req_view == VIEW_SESSION and target_sid and classify_profile_error(exc) is None:
            set_ws_view(manager, ws, target_profile, target_sid, mode=VIEW_SESSION)
            clear_previous_view()
        else:
            prev = get_previous_view()
            if prev is not None:
                set_ws_view(manager, ws, *prev)
                clear_previous_view()
        await send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})


async def handle_ws_switch_session(
    manager: Any, ws: WebSocket, mgr: Any, cur_sid: Optional[str], msg: Dict[str, Any], *,
    send_json: Callable[[Dict[str, Any]], Any], mark_read_fn: Callable[[Any, Optional[str]], Any],
    is_stale: Callable[[], bool], on_error_log: Callable[[Exception], None],
) -> None:
    sid = str(msg.get("session_id", "")).strip()
    if not sid:
        return
    workdir, title = msg.get("workdir"), msg.get("title")
    req_profile = str(msg.get("profile") or "").strip()
    try:
        store_obj = getattr(manager, "store", None)
        stored_row = store_obj.get_session(sid) if store_obj is not None else None
        target_profile = str((stored_row or {}).get("profile") or "").strip() or req_profile
        if target_profile and target_profile != mgr.current_profile:
            target_mgr, _ = await manager.ensure_profile_ready(target_profile)
            if is_stale():
                return
            mgr, cur_sid = target_mgr, None
        if is_session_hidden(mgr, sid):
            if not is_stale():
                await _send_home_state(manager, ws, mgr.current_profile, "removed", send_json, mgr)
            return
        if hasattr(mgr, "can_fast_switch_local") and mgr.can_fast_switch_local(sid):
            mgr._get_or_create_runtime(sid, workdir=workdir, title=title)
            if is_stale():
                return
            set_ws_view(manager, ws, mgr.current_profile, sid, mode=VIEW_SESSION)
            await mark_read_fn(mgr, sid)
            if not is_stale():
                await send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=sid)})
                mgr.schedule_background_resume(sid, workdir=workdir, title=title, current_sid=cur_sid, exclude_ws=ws)
            return
        prev_view = get_ws_view(manager, ws)
        set_ws_view(manager, ws, mgr.current_profile, sid, mode=VIEW_SESSION)
        try:
            loaded_sid = await mgr.switch_session(
                sid, workdir=workdir, title=title, broadcast_all=False, current_sid=cur_sid, exclude_ws=ws
            )
        except Exception as exc:
            if is_stale():
                return
            err_reason = classify_open_error(mgr, sid, exc)
            if err_reason is not None:
                await _send_home_state(manager, ws, mgr.current_profile, err_reason, send_json, mgr)
                return
            set_ws_view(manager, ws, *prev_view)
            raise
        if is_stale():
            return
        if is_session_hidden(mgr, loaded_sid):
            await _send_home_state(manager, ws, mgr.current_profile, "removed", send_json, mgr)
            return
        set_ws_view(manager, ws, mgr.current_profile, loaded_sid, mode=VIEW_SESSION)
        await mark_read_fn(mgr, loaded_sid)
        if not is_stale():
            await send_json({"type": "snapshot", "data": mgr.get_snapshot(sid=loaded_sid)})
    except Exception as exc:
        on_error_log(exc)
        if not is_stale():
            await send_json({"type": "toast", "data": {"level": "error", "message": str(exc)}})
