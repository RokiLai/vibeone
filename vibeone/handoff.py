"""Explicit cross-profile and cross-engine session handoff orchestration."""

import asyncio
import os
import time
import uuid
from typing import Any, Dict, Optional, Tuple

from . import config
from .handoff_context import (
    DEFAULT_HANDOFF_MAX_CHARS,
    MAX_HANDOFF_CHARS,
    MIN_HANDOFF_CHARS,
    build_handoff_context,
    collect_git_context,
    group_items_into_turns,
    profile_backend,
    strip_handoff_wrapper,
    wrap_prompt_with_handoff,
)

logger = config.logger

PENDING_HANDOFFS_META_KEY = "pending_handoffs"
_MAX_PENDING_HANDOFFS = 100

__all__ = [
    "DEFAULT_HANDOFF_MAX_CHARS",
    "MAX_HANDOFF_CHARS",
    "MIN_HANDOFF_CHARS",
    "PENDING_HANDOFFS_META_KEY",
    "build_handoff_context",
    "collect_git_context",
    "consume_pending_handoff_for_prompt",
    "delete_pending_handoff",
    "execute_session_handoff",
    "get_pending_handoff",
    "pop_pending_handoff",
    "preview_session_handoff",
    "save_pending_handoff",
    "strip_handoff_wrapper",
    "wrap_prompt_with_handoff",
]


def get_pending_handoff(store: Any, sid: Optional[str]) -> Optional[Dict[str, Any]]:
    if not sid or store is None:
        return None
    raw = store.get_meta(PENDING_HANDOFFS_META_KEY, {})
    if not isinstance(raw, dict):
        return None
    entry = raw.get(str(sid))
    return dict(entry) if isinstance(entry, dict) else None


def save_pending_handoff(store: Any, sid: str, entry: Dict[str, Any]) -> None:
    if not sid or store is None or not isinstance(entry, dict):
        return
    raw = store.get_meta(PENDING_HANDOFFS_META_KEY, {})
    if not isinstance(raw, dict):
        raw = {}
    raw.pop(str(sid), None)
    raw[str(sid)] = dict(entry)
    if len(raw) > _MAX_PENDING_HANDOFFS:
        for old_key in list(raw.keys())[:-_MAX_PENDING_HANDOFFS]:
            raw.pop(old_key, None)
    store.set_meta(PENDING_HANDOFFS_META_KEY, raw)


def pop_pending_handoff(store: Any, sid: Optional[str]) -> Optional[Dict[str, Any]]:
    if not sid or store is None:
        return None
    raw = store.get_meta(PENDING_HANDOFFS_META_KEY, {})
    if not isinstance(raw, dict) or str(sid) not in raw:
        return None
    entry = raw.pop(str(sid), None)
    store.set_meta(PENDING_HANDOFFS_META_KEY, raw)
    return dict(entry) if isinstance(entry, dict) else None


def delete_pending_handoff(store: Any, sid: Optional[str]) -> None:
    pop_pending_handoff(store, sid)


def consume_pending_handoff_for_prompt(
    mgr: Any, sid: str, clean_text: str
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Consume pending handoff on a session's first eligible prompt and mark its card injected."""
    pending = get_pending_handoff(getattr(mgr, "store", None), sid)
    if not pending:
        return clean_text, None
    wrapped, consumed = wrap_prompt_with_handoff(clean_text, pending)
    if not consumed:
        return clean_text, None

    pop_pending_handoff(mgr.store, sid)
    card_id = str(pending.get("handoff_item_id") or "").strip()
    updated_card: Optional[Dict[str, Any]] = None
    if card_id:
        rt = mgr._runtimes.get(sid) if hasattr(mgr, "_runtimes") else None
        existing = rt.items_by_id.get(card_id) if rt and hasattr(rt, "items_by_id") else None
        if existing is None and hasattr(mgr, "store"):
            existing = mgr.store.get_item(card_id)
        if isinstance(existing, dict):
            updated_card = dict(existing)
            updated_card["status"] = "injected"
            updated_card["injected_at"] = time.time()
            mgr._add_or_update_item(updated_card, sid=sid)
    logger.info("Injected pending handoff context into session %s", sid[:8])
    return wrapped, updated_card


def _resolve_source_session_data(
    pool: Any,
    source_profile: Optional[str],
    source_session_id: Optional[str],
) -> Dict[str, Any]:
    src_prof = str(source_profile or "").strip()
    source_mgr = pool.get_manager(src_prof or None)
    resolved_prof = str(source_mgr.current_profile or src_prof)
    sid = str(source_session_id or "").strip() or str(source_mgr.session_id or "").strip()
    if not sid:
        raise ValueError("未找到可交接的源会话")

    if hasattr(source_mgr, "_flush_pending_items"):
        source_mgr._flush_pending_items(sid)

    rt = source_mgr._runtimes.get(sid) if hasattr(source_mgr, "_runtimes") else None
    stored = pool.store.get_session(sid)
    items = list(rt.items) if (rt and rt.items) else pool.store.load_items(sid)

    workdir = ""
    for cand in (
        rt.workdir if rt else "",
        stored.get("workdir") if stored else "",
        getattr(source_mgr, "workdir", ""),
        config.VIBEONE_WORKDIR,
    ):
        clean_dir = str(cand or "").strip()
        if clean_dir and os.path.isdir(clean_dir):
            workdir = source_mgr._canonical_workdir(clean_dir) if hasattr(source_mgr, "_canonical_workdir") else clean_dir
            break
    if not workdir:
        workdir = str(getattr(source_mgr, "workdir", "") or config.VIBEONE_WORKDIR)

    generic_titles = {"", "会话", "新会话", "Agy Remote", "VibeOne", "Codex"}
    title = ""
    for cand in (
        rt.title if rt else "",
        stored.get("title") if stored else "",
    ):
        clean_t = str(cand or "").strip()
        if clean_t and clean_t not in generic_titles:
            title = clean_t
            break
    if not title:
        title = str((rt.title if rt else "") or (stored.get("title") if stored else "") or "会话").strip()

    return {
        "mgr": source_mgr,
        "profile": resolved_prof,
        "session_id": sid,
        "workdir": workdir,
        "title": title,
        "items": items,
    }


def _strip_handoff_title_suffix(title: str) -> str:
    clean = str(title or "").strip()
    while clean.endswith(" (交接)"):
        clean = clean[: -len(" (交接)")].strip()
    return clean


async def preview_session_handoff(
    pool: Any,
    *,
    source_profile: Optional[str] = None,
    source_session_id: Optional[str] = None,
    note: str = "",
    max_chars: int = DEFAULT_HANDOFF_MAX_CHARS,
) -> Dict[str, Any]:
    """Generate a live structured handoff preview without creating a target session."""
    src = _resolve_source_session_data(pool, source_profile, source_session_id)
    turns, _ = group_items_into_turns(src["items"])
    if not turns:
        raise ValueError("当前会话暂无可交接的对话内容")

    git_ctx = await asyncio.to_thread(collect_git_context, src["workdir"])
    built = build_handoff_context(
        src["items"],
        source_profile=src["profile"],
        source_session_id=src["session_id"],
        source_title=src["title"],
        workdir=src["workdir"],
        note=note,
        max_chars=max_chars,
        git_context=git_ctx,
    )
    return {
        "ok": True,
        "source_profile": src["profile"],
        "source_session_id": src["session_id"],
        "source_title": src["title"],
        "workdir": src["workdir"],
        **built,
    }


async def execute_session_handoff(
    pool: Any,
    *,
    source_profile: Optional[str] = None,
    source_session_id: Optional[str] = None,
    target_profile: str,
    note: str = "",
    context_override: Optional[str] = None,
    max_chars: int = DEFAULT_HANDOFF_MAX_CHARS,
    archive_source: bool = False,
) -> Dict[str, Any]:
    """Create a fresh target session with a pending handoff card and optional source archive."""
    tgt_prof = str(target_profile or "").strip()
    if not tgt_prof:
        raise ValueError("请选择目标账号")

    src = _resolve_source_session_data(pool, source_profile, source_session_id)
    turns, _ = group_items_into_turns(src["items"])
    if not turns:
        raise ValueError("当前会话暂无可交接的对话内容")

    git_ctx = await asyncio.to_thread(collect_git_context, src["workdir"])
    built = build_handoff_context(
        src["items"],
        source_profile=src["profile"],
        source_session_id=src["session_id"],
        source_title=src["title"],
        workdir=src["workdir"],
        note=note,
        max_chars=max_chars,
        git_context=git_ctx,
    )
    override_text = str(context_override or "").strip()
    final_context = override_text[:MAX_HANDOFF_CHARS] if override_text else built["summary_markdown"]
    final_chars = len(final_context)

    target_mgr, _ = await pool.ensure_profile_ready(tgt_prof)
    src_prof = src["profile"]
    src_sid = src["session_id"]
    src_workdir = src["workdir"]
    src_title = src["title"]

    base_title = _strip_handoff_title_suffix(src_title)
    if not base_title or base_title in ("会话", "新会话", "Agy Remote", "VibeOne", "Codex"):
        base_title = "交接会话"
    handoff_title = f"{base_title} (交接)"

    now_ts = time.time()
    handoff_item = {
        "id": f"handoff_{uuid.uuid4().hex[:12]}",
        "type": "handoff",
        "status": "pending",
        "source_profile": src_prof,
        "source_backend": profile_backend(src_prof),
        "source_session_id": src_sid,
        "source_title": src_title,
        "target_profile": tgt_prof,
        "target_backend": profile_backend(tgt_prof),
        "workdir": src_workdir,
        "note": str(note or "").strip(),
        "turn_count": built["turn_count"],
        "chars": final_chars,
        "truncated": bool(built["truncated"]) if not override_text else False,
        "text": final_context,
        "ts": now_ts,
    }

    async with target_mgr._session_lock:
        await target_mgr.start()
        await target_mgr._create_new_session(clear_history=True, workdir=src_workdir)
        new_sid = str(target_mgr.session_id or "").strip()
        if not new_sid:
            raise RuntimeError("目标账号创建新会话失败")

        rt = target_mgr._get_or_create_runtime(new_sid, workdir=src_workdir, title=handoff_title)
        rt.title = handoff_title
        target_mgr._unmark_session_empty(new_sid)
        target_mgr._add_or_update_item(handoff_item, sid=new_sid)
        target_mgr._flush_pending_items(new_sid)
        pool.store.upsert_session(new_sid, src_workdir, handoff_title, touch=True, profile=tgt_prof)

        if hasattr(target_mgr, "_upsert_thread_cache"):
            target_mgr._upsert_thread_cache(
                {
                    "id": new_sid,
                    "cwd": src_workdir,
                    "name": handoff_title,
                    "createdAt": now_ts,
                    "updatedAt": now_ts,
                }
            )
        elif hasattr(target_mgr, "_upsert_acp_session_list_cache"):
            target_mgr._upsert_acp_session_list_cache(
                {
                    "sessionId": new_sid,
                    "cwd": src_workdir,
                    "title": handoff_title,
                    "updatedAt": now_ts,
                }
            )

        save_pending_handoff(
            pool.store,
            new_sid,
            {
                "handoff_item_id": handoff_item["id"],
                "source_profile": src_prof,
                "source_session_id": src_sid,
                "source_title": src_title,
                "workdir": src_workdir,
                "context": final_context,
                "created_at": now_ts,
            },
        )

    await target_mgr.broadcast({"type": "sessions_changed"})

    archived_ok = False
    if archive_source:
        src_mgr = src["mgr"]
        src_rt = src_mgr._runtimes.get(src_sid) if hasattr(src_mgr, "_runtimes") else None
        if not (src_rt and src_rt.is_busy):
            try:
                await src_mgr.archive_sessions([src_sid])
                archived_ok = True
            except Exception as exc:
                logger.warning("Failed archiving source session %s after handoff: %s", src_sid[:8], exc)

    logger.info(
        "Created handoff session %s:%s -> %s:%s (turns=%d, chars=%d, archived=%s)",
        src_prof,
        src_sid[:8],
        tgt_prof,
        new_sid[:8],
        built["turn_count"],
        final_chars,
        archived_ok,
    )
    return {
        "ok": True,
        "source_profile": src_prof,
        "source_session_id": src_sid,
        "target_profile": tgt_prof,
        "target_session_id": new_sid,
        "target_email": target_mgr._current_profile_email(),
        "workdir": src_workdir,
        "title": handoff_title,
        "handoff_item": handoff_item,
        "turn_count": built["turn_count"],
        "chars": final_chars,
        "truncated": handoff_item["truncated"],
        "archived_source": archived_ok,
    }
