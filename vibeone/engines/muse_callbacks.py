"""Muse v1 inbound callback handlers (claim/typing/progress/reply) and thread history."""

import asyncio
import time
import uuid
from typing import Any, Dict, List, Optional

from .. import config
from ..muse_store import MAX_HISTORY_ITEMS, format_iso_utc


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

    def _has_visible_viewer(self, sid: str) -> bool:
        for ws in list(self.clients):
            if not self._client_visible.get(ws, False):
                continue
            view = self._client_views.get(ws) if self._client_views else None
            if view and view.get("profile") == self.current_profile:
                if not view.get("session_id") or view.get("session_id") == sid:
                    return True
        return False
