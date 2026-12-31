"""Muse v1 inbound callback handlers (claim/typing/progress/reply) and thread history."""

import asyncio
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .. import config
from ..home_view import is_view_home
from ..muse_outbound import resolve_inline_attachments, write_outbound_attachments
from ..muse_store import (
    MAX_HISTORY_ITEMS,
    MuseConflictError,
    MuseNotFoundError,
    format_iso_utc,
)


class MuseCallbacksMixin:
    """Mixin for MuseEngineManager inbound callbacks and typing indicator state."""

    def build_thread_history(
        self,
        thread_id: str,
        exclude_user_item_id: str,
        max_items: int = MAX_HISTORY_ITEMS,
    ) -> List[Dict[str, Any]]:
        rows = self.muse_store.list_completed_thread_messages(
            thread_id, exclude_user_item_id=exclude_user_item_id
        )
        history: List[Dict[str, Any]] = []
        for row in rows:
            user_text = str(row.get("content") or "").strip()
            reply_text = str(row.get("reply_content") or "").strip()
            if user_text:
                history.append(
                    {
                        "role": "user",
                        "content": user_text,
                        "created_at": format_iso_utc(float(row.get("created_at") or time.time())),
                    }
                )
            if reply_text:
                history.append(
                    {
                        "role": "assistant",
                        "content": reply_text,
                        "created_at": format_iso_utc(float(row.get("updated_at") or time.time())),
                    }
                )
        return history[-max_items:]

    async def on_messages_claimed(self, messages: List[Dict[str, Any]]) -> None:
        for msg in messages:
            tid = str(msg.get("thread_id") or "").strip()
            if not tid:
                continue
            self._typing_state[tid] = "Muse 正在思考中…"
            await self.broadcast(self._build_status_payload(tid), sid=tid)

    async def handle_muse_typing(
        self, msg_id: str, claim_id: str, content: Optional[str] = None
    ) -> None:
        row = self.muse_store.verify_active_claim(msg_id, claim_id)
        tid = str(row["thread_id"])
        self._typing_state[tid] = (content or "").strip() or "Muse 正在输入中…"
        await self.broadcast(self._build_status_payload(tid), sid=tid)

    async def handle_muse_progress(self, msg_id: str, claim_id: str, content: str) -> None:
        row = self.muse_store.record_progress(msg_id, claim_id, content)
        thread_id = str(row["thread_id"])
        general_dir = config.ensure_general_workdir()
        rt = self._get_or_create_runtime(thread_id, workdir=general_dir)
        now = time.time()

        item_id = f"muse_thought_{uuid.uuid4().hex[:12]}"
        item = {"id": item_id, "type": "thought", "text": content, "ts": now}
        rt.items.append(item)
        rt.items_by_id[item_id] = item
        self.store.upsert_item(thread_id, item)
        await self.broadcast({"type": "item_upsert", "data": item}, sid=thread_id)
        if not self._typing_state.get(thread_id):
            self._typing_state[thread_id] = "Muse 正在思考中…"
        await self.broadcast(self._build_status_payload(thread_id), sid=thread_id)

    async def handle_muse_reply(
        self,
        msg_id: str,
        claim_id: str,
        status: str,
        content: str,
        error: Optional[str] = None,
        title: Optional[str] = None,
    ) -> bool:
        row, already_completed = self.muse_store.complete_reply(
            msg_id, claim_id, status, content, error=error
        )
        if already_completed:
            return True

        thread_id = str(row["thread_id"])
        assistant_item_id = str(row["assistant_item_id"])
        general_dir = config.ensure_general_workdir()
        rt = self._get_or_create_runtime(thread_id, workdir=general_dir)
        now = time.time()

        final_text = content
        if status == "failed" and not final_text:
            final_text = "Muse 处理失败，请稍后重试。"

        item = rt.items_by_id.get(assistant_item_id)
        if item is None:
            item = {"id": assistant_item_id, "type": "assistant", "text": final_text, "ts": now}
            if status == "failed":
                item["error"] = True
            rt.items.append(item)
            rt.items_by_id[assistant_item_id] = item
            self.store.upsert_item(thread_id, item)
            await self.broadcast({"type": "item_upsert", "data": item}, sid=thread_id)
        else:
            item["text"] = final_text
            item["ts"] = now
            if status == "failed":
                item["error"] = True
            self.store.upsert_item(thread_id, item)
            await self.broadcast({"type": "item_upsert", "data": item}, sid=thread_id)

        rt.is_busy = self.muse_store.has_active_messages(thread_id)
        if not rt.is_busy:
            self._typing_state.pop(thread_id, None)
        else:
            self._typing_state[thread_id] = "等待 Muse 接收…"
        if status == "done" and title:
            clean_title = " ".join(str(title).split()).strip()[:80]
            if clean_title and self.muse_store.claim_thread_title_slot(thread_id):
                rt.title = clean_title
        self.store.upsert_session(thread_id, general_dir, rt.title, touch=True, profile=self.current_profile)
        if self.mark_unread_if_unseen(thread_id):
            await self.broadcast_unread_update()
        await self.broadcast(self._build_status_payload(thread_id), sid=thread_id)
        await self.broadcast({"type": "sessions_changed"})

        if self.push is not None and not self._has_visible_viewer(thread_id):
            preview = final_text.replace("\n", " ").strip()[:100]
            task = asyncio.create_task(
                self.push.send_notification(
                    title="Muse 回复" if status == "done" else "Muse 处理失败",
                    body=preview or "已收到 Muse 回复",
                    session_id=thread_id,
                    tag=f"muse-{thread_id}",
                )
            )
            self._push_tasks.add(task)
            task.add_done_callback(self._push_tasks.discard)
        return False

    async def handle_muse_outbound(self, parsed: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        """Handle Muse proactive outbound message (POST /api/muse/v1/outbound)."""
        idempotency_key = parsed["idempotency_key"]
        content_hash = parsed["content_hash"]
        req_thread_id = parsed["thread_id"]
        req_thread_key = parsed["thread_key"]
        req_title = parsed["title"]
        content = parsed["content"]
        parsed_atts = parsed["attachments"]
        metadata_json = parsed["metadata_json"]
        notify = bool(parsed["notify"])

        # Fast-path read check to avoid writing files on replay/conflict/404
        existing = self.muse_store.lookup_outbound_idempotency(idempotency_key)
        if existing is not None:
            if str(existing["content_hash"]) == content_hash:
                return (
                    {
                        "ok": True,
                        "message_id": str(existing["message_id"]),
                        "thread_id": str(existing["thread_id"]),
                        "created_at": format_iso_utc(float(existing["created_at"])),
                        "deduplicated": True,
                    },
                    True,
                )
            raise MuseConflictError("idempotency_key already exists with different content")

        def _session_exists(tid: str) -> bool:
            sess = self.store.get_session(tid)
            if not sess:
                return False
            prof = str(sess.get("profile") or "")
            return not prof or prof == self.current_profile

        if req_thread_id is not None and not _session_exists(req_thread_id):
            raise MuseNotFoundError(f"thread not found: {req_thread_id}")

        att_records, written_paths = write_outbound_attachments(config.UPLOADS_DIR, parsed_atts)
        assistant_item_id = f"muse_{uuid.uuid4().hex[:12]}"
        now = time.time()
        try:
            rec, deduplicated, created_thread = self.muse_store.record_outbound_message(
                idempotency_key=idempotency_key,
                content_hash=content_hash,
                thread_key=req_thread_key,
                thread_id=req_thread_id,
                content=content,
                assistant_item_id=assistant_item_id,
                attachments=att_records,
                metadata_json=metadata_json,
                session_exists=_session_exists,
                now=now,
            )
        except Exception:
            for p in written_paths:
                p.unlink(missing_ok=True)
            raise

        if deduplicated:
            for p in written_paths:
                p.unlink(missing_ok=True)
            return (
                {
                    "ok": True,
                    "message_id": rec["message_id"],
                    "thread_id": rec["thread_id"],
                    "created_at": format_iso_utc(float(rec["created_at"])),
                    "deduplicated": True,
                },
                True,
            )

        thread_id = rec["thread_id"]
        created_ts = float(rec["created_at"])
        general_dir = config.ensure_general_workdir()
        initial_title = req_title if (created_thread and req_title) else None
        rt = self._get_or_create_runtime(
            thread_id,
            workdir=general_dir,
            title=initial_title if created_thread else None,
        )
        rt.loaded_in_acp = True
        if created_thread:
            if req_title:
                rt.title = req_title
                self.muse_store.claim_thread_title_slot(thread_id)
            elif not rt.title:
                rt.title = "新会话"

        rendered_text, top_atts = resolve_inline_attachments(
            content, att_records, url_prefix="/uploads/"
        )
        item: Dict[str, Any] = {
            "id": assistant_item_id,
            "type": "assistant",
            "text": rendered_text,
            "ts": created_ts,
        }
        if top_atts:
            item["images"] = [
                {
                    "url": f"/uploads/{att['storage_name']}",
                    "filename": att["storage_name"],
                    "orig_name": att["filename"],
                    "alt": att["filename"],
                }
                for att in top_atts
            ]
        rt.items.append(item)
        rt.items_by_id[assistant_item_id] = item
        self.store.upsert_item(thread_id, item)
        self.store.upsert_session(
            thread_id, general_dir, rt.title, updated_at=created_ts, touch=True, profile=self.current_profile
        )
        if self.mark_unread_if_unseen(thread_id):
            await self.broadcast_unread_update()

        await self.broadcast({"type": "item_upsert", "data": item}, sid=thread_id)
        await self.broadcast({"type": "sessions_changed"})

        if notify and self.push is not None and not self._has_visible_viewer(thread_id):
            preview = content.replace("\n", " ").strip()[:100]
            push_title = rt.title if rt.title and rt.title != "新会话" else "Muse 消息"
            task = asyncio.create_task(
                self.push.send_notification(
                    title=push_title,
                    body=preview or "收到一条 Muse 新消息",
                    session_id=thread_id,
                    tag=f"muse-{thread_id}",
                )
            )
            self._push_tasks.add(task)
            task.add_done_callback(self._push_tasks.discard)

        return (
            {
                "ok": True,
                "message_id": rec["message_id"],
                "thread_id": thread_id,
                "created_at": format_iso_utc(created_ts),
                "deduplicated": False,
            },
            False,
        )

    def _has_visible_viewer(self, sid: str) -> bool:
        for ws in list(self.clients):
            if not self._client_visible.get(ws, False):
                continue
            view = self._client_views.get(ws) if self._client_views else None
            if view and view.get("profile") == self.current_profile:
                if is_view_home(view):
                    continue
                if not view.get("session_id") or view.get("session_id") == sid:
                    return True
        return False
