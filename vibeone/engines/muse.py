"""Muse remote engine manager (reverse-pull protocol v1)."""

import asyncio
import mimetypes
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Set

from fastapi import WebSocket

from .. import config
from ..home_view import collect_affected_session_clients, notify_clients_removed
from ..muse_store import MAX_USER_CONTENT_CHARS, MuseStore
from ..push import WebPushManager
from ..store import SessionStore
from .acp import AgyACPManager
from .muse_callbacks import MuseCallbacksMixin
from .state_helpers import normalize_quote_meta

logger = config.logger


class MuseEngineManager(MuseCallbacksMixin, AgyACPManager):
    """Engine manager for Muse v1 reverse-pull conversations (default General Chat)."""

    def __init__(
        self,
        workdir: str,
        store: SessionStore,
        push: Optional[WebPushManager] = None,
        profile: Optional[str] = None,
        clients: Optional[Set[WebSocket]] = None,
        client_visible: Optional[Dict[WebSocket, bool]] = None,
        client_views: Optional[Dict[WebSocket, Dict[str, Optional[str]]]] = None,
        is_active_fn: Optional[Any] = None,
        muse_store: Optional[MuseStore] = None,
    ):
        general_dir = config.ensure_general_workdir()
        super().__init__(
            general_dir,
            store,
            push=push,
            profile=profile or config.MUSE_PROFILE_NAME,
            clients=clients,
            client_visible=client_visible,
            client_views=client_views,
            is_active_fn=is_active_fn,
        )
        self.backend = "muse"
        self.workdir = general_dir
        self.default_workdir = general_dir
        self.connected = True
        self.supports_image_prompt = True
        self.agent_info = {"name": "muse", "title": "Muse"}
        self.available_modes = []
        self._native_available_modes = []
        self.available_models = []
        self.available_commands = []
        self._fallback_mode = ""
        self._fallback_model = ""
        self.muse_store = muse_store or MuseStore(store.db_path)
        self._signal_subscribers: Set[asyncio.Queue] = set()
        self._signal_hooks: List[Callable[[int], Any]] = []
        self._typing_state: Dict[str, str] = {}

    def get_snapshot(self, item_limit: int = 60, sid: Optional[str] = None) -> Dict[str, Any]:
        snap = super().get_snapshot(item_limit=item_limit, sid=sid)
        target_sid = str(snap.get("session_id") or "")
        snap["typing_text"] = self._typing_state.get(target_sid, "") if snap.get("is_busy") else ""
        return snap

    def _build_status_payload(self, sid: Optional[str] = None) -> Dict[str, Any]:
        payload = super()._build_status_payload(sid=sid)
        data = payload.get("data")
        if isinstance(data, dict):
            target_sid = str(data.get("session_id") or "")
            data["typing_text"] = self._typing_state.get(target_sid, "") if data.get("is_busy") else ""
        return payload

    def _current_profile_email(self) -> Optional[str]:
        return "Muse"

    def register_signal_hook(self, hook: Callable[[int], Any]) -> None:
        if hook not in self._signal_hooks:
            self._signal_hooks.append(hook)

    def subscribe_signal(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=32)
        self._signal_subscribers.add(q)
        return q

    def unsubscribe_signal(self, q: asyncio.Queue) -> None:
        self._signal_subscribers.discard(q)

    def notify_signal(self, version: int) -> None:
        ver = int(version)
        for q in list(self._signal_subscribers):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait(ver)
            except Exception:
                pass
        for hook in list(self._signal_hooks):
            try:
                res = hook(ver)
                if asyncio.iscoroutine(res):
                    asyncio.create_task(res)
            except Exception as exc:
                logger.warning("Muse signal hook failed: %s", exc)

    def get_signal_version(self) -> int:
        return self.muse_store.get_signal_version()

    async def start(self) -> None:
        async with self._start_lock:
            self.connected = True
            self.last_error = None
            general_dir = config.ensure_general_workdir()
            self.workdir = general_dir
            self._set_profile_workdir(general_dir)

            # Restore busy flags for any threads with pending/processing Muse messages
            active_threads = self.muse_store.list_active_thread_ids()
            for tid in active_threads:
                rt = self._get_or_create_runtime(tid, workdir=general_dir)
                rt.is_busy = True
                rt.loaded_in_acp = True

            if not self.session_id:
                saved = self._get_profile_session_id()
                if saved and self.store.get_session(saved):
                    self.session_id = saved
                    rt = self._get_or_create_runtime(saved, workdir=general_dir)
                    rt.loaded_in_acp = True
                else:
                    existing = self.store.list_sessions(limit=1, profile=self.current_profile)
                    if existing:
                        self.session_id = str(existing[0]["session_id"])
                        rt = self._get_or_create_runtime(self.session_id, workdir=general_dir)
                        rt.loaded_in_acp = True
                        self._set_profile_session_id(self.session_id)
                    else:
                        await self.reset_session(workdir=general_dir, broadcast_all=False)

    async def stop(self) -> None:
        self._flush_dirty_items()
        self.connected = False

    def can_fast_switch_local(self, sid: str) -> bool:
        return False

    async def list_sessions(
        self,
        include_hidden: bool = False,
        active_session_id: Optional[str] = None,
        include_archived: bool = False,
        force_refresh: bool = False,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        rows = self.store.list_sessions(limit=limit, profile=self.current_profile)
        general_dir = config.ensure_general_workdir()
        cur_sid = str(active_session_id or "").strip() or self.session_id
        hidden = set() if include_hidden else self._get_hidden_sessions()
        hidden_dir = False if include_hidden else self._is_workdir_hidden(general_dir)
        viewed_sids = self._viewed_session_ids()
        if cur_sid:
            viewed_sids.add(cur_sid)
        archived_map = self._get_archived_sessions()
        unread_map = self.get_unread_map()
        out: List[Dict[str, Any]] = []
        for row in rows:
            sid = str(row["session_id"])
            is_arch = sid in archived_map
            if is_arch and not include_archived:
                continue
            rt = self._runtimes.get(sid)
            is_active_rt = bool(rt and (rt.is_busy or rt.pending_permissions))
            if not is_active_rt and sid not in viewed_sids and (sid in hidden or hidden_dir):
                continue
            item_count = int(row.get("item_count") or 0)
            entry: Dict[str, Any] = {
                "session_id": sid,
                "cwd": general_dir,
                "workdir": general_dir,
                "dir_name": "通用对话",
                "title": (rt.title if rt else None) or row.get("title") or "新会话",
                "updated_at": float(row.get("updated_at") or time.time()),
                "created_at": float(row.get("created_at") or time.time()),
                "profile": self.current_profile,
                "has_local_history": item_count > 0,
                "is_busy": bool(rt.is_busy) if rt else self.muse_store.has_active_messages(sid),
                "pending_permissions": 0,
                "is_current": sid == cur_sid,
                "is_general": True,
                "is_archived": is_arch,
                "unread_count": 0 if is_arch else int(unread_map.get(sid, 0)),
            }
            if is_arch:
                entry["archived_at"] = float(archived_map.get(sid) or 0.0)
            out.append(entry)
        return out

    async def reset_session(
        self,
        workdir: Optional[str] = None,
        *,
        broadcast_all: bool = True,
        current_sid: Optional[str] = None,
        exclude_ws: Optional[WebSocket] = None,
    ) -> str:
        general_dir = config.ensure_general_workdir()
        self._unhide_workdir(general_dir)
        new_sid = f"thread_{uuid.uuid4().hex[:16]}"
        rt = self._get_or_create_runtime(new_sid, workdir=general_dir, title="新会话")
        rt.loaded_in_acp = True
        rt.is_busy = False
        self.workdir = general_dir
        self.session_id = new_sid
        self._set_profile_workdir(general_dir)
        self._set_profile_session_id(new_sid)
        self.store.upsert_session(new_sid, general_dir, rt.title, touch=True, profile=self.current_profile)
        if broadcast_all:
            await self.broadcast({"type": "snapshot", "data": self.get_snapshot(sid=new_sid)})
        await self.broadcast({"type": "sessions_changed"})
        return new_sid

    async def switch_session(
        self,
        sid: str,
        workdir: Optional[str] = None,
        title: Optional[str] = None,
        *,
        broadcast_all: bool = True,
        current_sid: Optional[str] = None,
        exclude_ws: Optional[WebSocket] = None,
    ) -> str:
        clean_sid = str(sid or "").strip()
        if not clean_sid:
            raise ValueError("session_id 不能为空")
        if clean_sid in self._get_hidden_sessions():
            raise ValueError(f"session removed: {clean_sid}")
        if clean_sid not in self._runtimes and not self.store.get_session(clean_sid):
            raise ValueError(f"session not found: {clean_sid}")
        general_dir = config.ensure_general_workdir()
        self._unhide_workdir(general_dir)
        rt = self._get_or_create_runtime(clean_sid, workdir=general_dir, title=title)
        rt.loaded_in_acp = True
        rt.is_busy = self.muse_store.has_active_messages(clean_sid)
        self.session_id = clean_sid
        self.workdir = general_dir
        self._set_profile_session_id(clean_sid)
        self.store.upsert_session(clean_sid, general_dir, rt.title, profile=self.current_profile)
        if broadcast_all:
            await self.broadcast({"type": "snapshot", "data": self.get_snapshot(sid=clean_sid)})
        return clean_sid

    async def remove_session(self, sid: str) -> Dict[str, Any]:
        clean = str(sid or "").strip()
        if not clean:
            raise ValueError("session_id 不能为空")
        async with self._session_lock:
            was_current = clean == self.session_id
            self.muse_store.cancel_thread_messages(clean)
            self.muse_store.delete_thread_key_for_thread(clean)
            self._typing_state.pop(clean, None)
            self._runtimes.pop(clean, None)
            self._unmark_session_empty(clean)
            self._unarchive_sessions({clean})
            if self.clear_sessions_unread({clean}):
                await self.broadcast_unread_update()
            self._add_hidden_sessions({clean})
            self.store.delete_session(clean)
            if was_current:
                self.session_id = None
                self._set_profile_session_id(None)
            affected = collect_affected_session_clients(self, {clean})
            await notify_clients_removed(self, affected, fallback_was_current=was_current)
            await self.broadcast({"type": "sessions_changed"})
            return {
                "ok": True,
                "removed_session_id": clean,
                "was_current": was_current,
                "current_session_id": self.session_id,
                "current_workdir": self.workdir,
            }

    def _extract_attachments(self, images: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        atts: List[Dict[str, Any]] = []
        for im in images or []:
            path = self._resolve_upload_file(im)
            if not path or not path.is_file():
                continue
            mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            orig_name = str(im.get("orig_name") or im.get("filename") or path.name)
            atts.append(
                {
                    "id": f"att_{uuid.uuid4().hex[:16]}",
                    "filename": orig_name,
                    "storage_name": path.name,
                    "mime_type": mime,
                    "size": int(path.stat().st_size),
                }
            )
        return atts

    async def send_prompt(
        self,
        text: str,
        display_text: Optional[str] = None,
        images: Optional[List[Dict[str, Any]]] = None,
        quote: Optional[Dict[str, Any]] = None,
        sid: Optional[str] = None,
        origin_ws: Optional[WebSocket] = None,
    ) -> Dict[str, Any]:
        content = str(text or "").strip()
        attachments = self._extract_attachments(images)
        if not content and not attachments:
            return {"ok": False, "queued": False}
        if not content and attachments:
            content = "请查看附件并回复。"
        if len(content) > MAX_USER_CONTENT_CHARS:
            raise ValueError(f"消息内容过长（上限 {MAX_USER_CONTENT_CHARS} 字符）")

        target_sid = str(sid or self.session_id or "").strip()
        if not target_sid:
            target_sid = await self.reset_session(broadcast_all=False)

        general_dir = config.ensure_general_workdir()
        rt = self._get_or_create_runtime(target_sid, workdir=general_dir)
        rt.loaded_in_acp = True
        now = time.time()

        quote_meta = normalize_quote_meta(quote)
        shown_text = str(display_text if display_text is not None else content)
        user_item_id = f"user_{uuid.uuid4().hex[:12]}"
        user_item: Dict[str, Any] = {
            "id": user_item_id,
            "type": "user",
            "text": shown_text,
            "ts": now,
        }
        if quote_meta:
            user_item["quote"] = quote_meta
        if images:
            user_item["images"] = [
                {
                    "url": str(im.get("url") or f"/uploads/{im.get('filename', '')}"),
                    "filename": str(im.get("filename") or ""),
                    "orig_name": str(im.get("orig_name") or im.get("filename") or ""),
                }
                for im in images
                if isinstance(im, dict) and (im.get("url") or im.get("filename"))
            ]

        assistant_item_id = f"muse_{uuid.uuid4().hex[:12]}"
        rt.items.append(user_item)
        rt.items_by_id[user_item_id] = user_item
        self.store.upsert_item(target_sid, user_item)

        if rt.title in ("新会话", "会话", "VibeOne", "Muse", ""):
            title_src = shown_text or (quote_meta.get("text", "") if quote_meta else "")
            rt.title = title_src.replace("\n", " ").strip()[:36] or "新会话"
        self.store.upsert_session(target_sid, general_dir, rt.title, touch=True, profile=self.current_profile)

        record, new_version = self.muse_store.enqueue_message(
            thread_id=target_sid,
            user_item_id=user_item_id,
            assistant_item_id=assistant_item_id,
            content=content,
            context=None,
            attachments=attachments,
            now=now,
        )
        rt.is_busy = True
        self._typing_state[target_sid] = "等待 Muse 接收…"
        await self.broadcast({"type": "item_upsert", "data": user_item}, sid=target_sid)
        await self.broadcast(self._build_status_payload(target_sid), sid=target_sid)
        await self.broadcast({"type": "sessions_changed"})
        self.notify_signal(new_version)
        return {"ok": True, "queued": False, "message_id": record["id"], "version": new_version}

    async def cancel_current_turn(self, sid: Optional[str] = None) -> None:
        target_sid = str(sid or self.session_id or "").strip()
        if not target_sid:
            return
        self.muse_store.cancel_thread_messages(target_sid)
        self._typing_state.pop(target_sid, None)
        rt = self._runtimes.get(target_sid)
        if rt:
            rt.is_busy = False
        await self.broadcast(self._build_status_payload(target_sid), sid=target_sid)

    async def set_mode(self, mode_id: str, sid: Optional[str] = None) -> None:
        return None

    async def set_model(self, model_id: str, sid: Optional[str] = None) -> None:
        return None

    async def send_btw_prompt(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("Muse 模式暂不支持 /btw 侧栏提问")
