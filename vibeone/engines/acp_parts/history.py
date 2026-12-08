"""History replay merging, external CLI sync, and item upsert helpers."""

import asyncio
import base64
import difflib
import json
import mimetypes
import os
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import unquote, urlparse

from fastapi import WebSocket

from ... import config, quota
from ...handoff import strip_handoff_wrapper
from ..base import SessionRuntime

logger = config.logger


class ACPHistoryMixin:
    """History replay merging, external CLI sync, and item upsert helpers."""

    @staticmethod
    def _item_match_key(item: Dict[str, Any]) -> Tuple[str, str]:
        kind = str(item.get("type") or "")
        if kind == "tool":
            tc_id = str(item.get("toolCallId") or "").strip()
            if tc_id:
                return ("tool", tc_id)
            name = str(item.get("name") or "").strip()
            title = str(item.get("title") or "").strip()
            return ("tool", f"{name}:{title}")
        if item.get("kind") == "image_generation":
            return ("image_generation", str(item.get("id") or ""))
        text = " ".join(str(item.get("text") or "").split())
        return (kind, text)

    @staticmethod
    def _is_backfillable_media_item(item: Dict[str, Any]) -> bool:
        return item.get("kind") == "image_generation" or (
            item.get("type") == "assistant" and bool(item.get("images"))
        )

    @classmethod
    def _merge_replayed_items(
        cls, local_items: List[Dict[str, Any]], replayed_items: List[Dict[str, Any]]
    ) -> Tuple[List[Dict[str, Any]], int, bool]:
        """Losslessly merge replayed items with local history, backfilling missing media items."""
        if not local_items:
            return list(replayed_items), len(replayed_items), True
        if not replayed_items:
            return list(local_items), 0, False

        local_keys = [cls._item_match_key(it) for it in local_items]
        replay_keys = [cls._item_match_key(it) for it in replayed_items]
        opcodes = difflib.SequenceMatcher(None, local_keys, replay_keys, autojunk=False).get_opcodes()
        equal_blocks = [(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in opcodes if tag == "equal"]
        if not equal_blocks:
            return list(local_items), 0, False

        last_equal_replay_end = equal_blocks[-1][3]
        seen_ids = {str(it.get("id") or "") for it in local_items if it.get("id")}
        seen_tool_ids = {
            str(it.get("toolCallId") or "")
            for it in local_items
            if it.get("type") == "tool" and it.get("toolCallId")
        }

        def _can_insert(cand: Dict[str, Any]) -> bool:
            cid = str(cand.get("id") or "")
            tc_id = str(cand.get("toolCallId") or "") if cand.get("type") == "tool" else ""
            if (cid and cid in seen_ids) or (tc_id and tc_id in seen_tool_ids):
                return False
            if cid:
                seen_ids.add(cid)
            if tc_id:
                seen_tool_ids.add(tc_id)
            return True

        merged: List[Dict[str, Any]] = []
        change_count = 0
        needs_full_replace = False

        for tag, i1, i2, j1, j2 in opcodes:
            if tag == "equal":
                for li, rj in zip(local_items[i1:i2], replayed_items[j1:j2]):
                    item_copy = dict(li)
                    if li.get("type") == "user" and not li.get("images") and rj.get("images"):
                        item_copy["images"] = list(rj["images"])
                        change_count += 1
                        needs_full_replace = True
                    elif li.get("type") == "assistant" and not li.get("images") and rj.get("images"):
                        item_copy["images"] = list(rj["images"])
                        if rj.get("kind"):
                            item_copy["kind"] = rj["kind"]
                        if rj.get("status"):
                            item_copy["status"] = rj["status"]
                        change_count += 1
                        needs_full_replace = True
                    merged.append(item_copy)
            elif tag == "delete":
                merged.extend(dict(li) for li in local_items[i1:i2])
            elif tag in ("replace", "insert"):
                if tag == "replace":
                    merged.extend(dict(li) for li in local_items[i1:i2])
                is_tail = j1 >= last_equal_replay_end
                for rj in replayed_items[j1:j2]:
                    if not is_tail and not cls._is_backfillable_media_item(rj):
                        continue
                    if not _can_insert(rj):
                        continue
                    merged.append(dict(rj))
                    change_count += 1
                    if not is_tail:
                        needs_full_replace = True

        return merged, change_count, needs_full_replace

    @classmethod
    def _extract_new_replayed_tail(
        cls, local_items: List[Dict[str, Any]], replayed_items: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Find genuinely new tail items from ACP replay without ever dropping local items."""
        if not local_items:
            return list(replayed_items)
        if not replayed_items:
            return []

        local_keys = [cls._item_match_key(it) for it in local_items]
        replay_keys = [cls._item_match_key(it) for it in replayed_items]
        matcher = difflib.SequenceMatcher(None, local_keys, replay_keys, autojunk=False)
        blocks = [b for b in matcher.get_matching_blocks() if b.size > 0]
        if not blocks:
            return []

        last_block = blocks[-1]
        replay_end = last_block.b + last_block.size
        if replay_end >= len(replayed_items):
            return []

        local_ids = {str(it.get("id") or "") for it in local_items}
        local_tool_ids = {
            str(it.get("toolCallId") or "")
            for it in local_items
            if it.get("type") == "tool" and it.get("toolCallId")
        }
        tail: List[Dict[str, Any]] = []
        for it in replayed_items[replay_end:]:
            it_id = str(it.get("id") or "")
            tc_id = str(it.get("toolCallId") or "") if it.get("type") == "tool" else ""
            if (it_id and it_id in local_ids) or (tc_id and tc_id in local_tool_ids):
                continue
            tail.append(it)
        return tail

    def _apply_loaded_items(
        self, session_id: Optional[str], replayed_items: Optional[List[Dict[str, Any]]]
    ) -> int:
        if not session_id:
            return 0
        rt = self._get_or_create_runtime(session_id)
        local_items = self.store.load_items(session_id)
        if replayed_items:
            for rit in replayed_items:
                if isinstance(rit, dict) and rit.get("type") == "user" and isinstance(rit.get("text"), str):
                    rit["text"] = strip_handoff_wrapper(rit["text"])
            if not local_items:
                rt.items = list(replayed_items)
                rt.items_by_id = {it["id"]: it for it in rt.items}
                self.store.replace_session_items(session_id, rt.items)
                return len(rt.items)

            # Lossless merge: preserve all local SQLite items & uploaded image previews,
            # backfill missing mid-history media items, and append newer external tail items.
            merged, changed, needs_replace = self._merge_replayed_items(local_items, replayed_items)
            if not changed:
                rt.items = local_items
                rt.items_by_id = {it["id"]: it for it in rt.items}
                return 0

            base_ts = max(
                (float(it.get("ts") or 0.0) for it in local_items),
                default=0.0,
            )
            now = time.time()
            local_count = len(local_items)
            if needs_replace:
                rt.items = merged
                rt.items_by_id = {it["id"]: it for it in rt.items}
                self.store.replace_session_items(session_id, rt.items)
            else:
                tail_start = local_count
                for idx, item_copy in enumerate(merged[tail_start:]):
                    ts_val = float(item_copy.get("ts") or now)
                    if ts_val <= base_ts:
                        ts_val = base_ts + 0.001 * (idx + 1)
                    item_copy["ts"] = ts_val
                    self.store.upsert_item(session_id, item_copy)
                rt.items = merged
                rt.items_by_id = {it["id"]: it for it in rt.items}
            logger.info(
                "Merged %d replayed item change(s) into session %s (replace=%s, total=%d)",
                changed,
                session_id,
                needs_replace,
                len(rt.items),
            )
            return changed
        else:
            rt.items = local_items
            rt.items_by_id = {it["id"]: it for it in rt.items}
            return 0

    def _schedule_session_sync(self, sid: str) -> None:
        if not sid or sid in self._syncing_sessions:
            return
        self._syncing_sessions.add(sid)

        async def _runner() -> None:
            try:
                await self.sync_session_history(sid, force=False)
            except Exception as exc:
                logger.warning("Background session sync failed for %s: %s", sid, exc)
            finally:
                self._syncing_sessions.discard(sid)

        asyncio.create_task(_runner(), name=f"sync-session-{sid[:8]}")

    async def sync_session_history(
        self, session_id: Optional[str] = None, force: bool = True
    ) -> Dict[str, Any]:
        """Reload session history from ACP/engine and losslessly append any newer external turns."""
        sid = str(session_id or self.session_id or "").strip()
        if not sid:
            return {"ok": False, "synced": False, "added": 0, "reason": "no_session"}

        async with self._session_lock:
            self._flush_pending_items(sid)
            await self.start()
            rt = self._runtimes.get(sid)
            if rt and rt.is_busy:
                return {"ok": True, "synced": False, "added": 0, "session_id": sid, "reason": "busy"}

            if not force and not self._has_newer_remote_update(sid):
                return {"ok": True, "synced": False, "added": 0, "session_id": sid, "reason": "up_to_date"}

            local = self.store.get_session(sid)
            target_cwd = (
                (rt.workdir if rt and rt.workdir else None)
                or (self._canonical_workdir(local["workdir"]) if local and local.get("workdir") and os.path.isdir(local["workdir"]) else None)
                or self.workdir
            )
            load_res, replayed_items = await self._load_or_resume_session(sid, target_cwd, force_load=True)
            loaded_sid = str(
                load_res.get("sessionId")
                or (load_res.get("thread") or {}).get("id")
                or sid
            )
            rt = self._get_or_create_runtime(loaded_sid, workdir=target_cwd)
            rt.loaded_in_acp = True
            added = self._apply_loaded_items(loaded_sid, replayed_items)

            remote_ts = float(self._remote_updated_at.get(loaded_sid) or self._remote_updated_at.get(sid) or 0.0)
            local_ts = float(local.get("updated_at") or 0.0) if local else 0.0
            new_ts = max(local_ts, remote_ts)
            if added > 0 and new_ts <= local_ts:
                new_ts = time.time()
            if new_ts > local_ts:
                self.store.touch_session(loaded_sid, ts=new_ts)

            if added > 0:
                await self.broadcast(
                    {"type": "snapshot", "data": self.get_snapshot(sid=loaded_sid)},
                    sid=loaded_sid,
                )
                await self.broadcast({"type": "sessions_changed"})

            return {
                "ok": True,
                "synced": True,
                "added": added,
                "session_id": loaded_sid,
            }

    def _cancel_dirty_flush_handle(self) -> None:
        handle = getattr(self, "_dirty_flush_handle", None)
        if handle is not None and not handle.cancelled():
            handle.cancel()
        self._dirty_flush_handle = None

    def _schedule_dirty_flush(self, delay: Optional[float] = None) -> None:
        handle = getattr(self, "_dirty_flush_handle", None)
        if delay is None and handle is not None and not handle.cancelled():
            return
        if delay is not None:
            self._cancel_dirty_flush_handle()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            if delay is None:
                self._flush_pending_items()
            return
        interval = float(delay if delay is not None else getattr(self, "_dirty_flush_interval", 0.5))

        def _on_flush_timer() -> None:
            self._dirty_flush_handle = None
            self._flush_pending_items(_from_timer=True)

        self._dirty_flush_handle = loop.call_later(interval, _on_flush_timer)

    def _flush_pending_items(
        self, sid: Optional[str] = None, *, _from_timer: bool = False
    ) -> bool:
        dirty = getattr(self, "_dirty_items", None)
        if not dirty:
            if sid is None:
                self._cancel_dirty_flush_handle()
            self._dirty_flush_failures = 0
            return True
        if sid is None:
            keys = list(dirty.keys())
        else:
            keys = [k for k in dirty if k[0] == sid]
        if not keys:
            return True
        snapshot = [(k, dirty[k]) for k in keys]
        entries = [(k[0], item) for k, item in snapshot]
        try:
            self.store.upsert_items(entries)
        except Exception as exc:
            failures = int(getattr(self, "_dirty_flush_failures", 0)) + 1
            self._dirty_flush_failures = failures
            base = max(0.05, float(getattr(self, "_dirty_flush_interval", 0.5)))
            retry_delay = min(base * (2 ** min(failures - 1, 5)), 15.0)
            logger.warning(
                "Failed to flush %d dirty item(s) (attempt=%d, retry_in=%.2fs): %s",
                len(entries),
                failures,
                retry_delay,
                exc,
            )
            self._schedule_dirty_flush(delay=retry_delay)
            return False

        for k, item in snapshot:
            if dirty.get(k) is item:
                dirty.pop(k, None)
        self._dirty_flush_failures = 0
        if not dirty:
            self._cancel_dirty_flush_handle()
        return True

    def _add_or_update_item(
        self,
        item: Dict[str, Any],
        sid: Optional[str] = None,
        *,
        deferred: bool = False,
    ) -> None:
        target_sid = sid or self.session_id
        item_id = item["id"]
        if target_sid:
            rt = self._get_or_create_runtime(target_sid)
            if item_id in rt.items_by_id:
                rt.items_by_id[item_id].update(item)
            else:
                rt.items.append(item)
                rt.items_by_id[item_id] = item
            stored_item = rt.items_by_id[item_id]
            dirty = getattr(self, "_dirty_items", None)
            if dirty is not None:
                dirty[(target_sid, item_id)] = stored_item
                if deferred:
                    self._schedule_dirty_flush()
                else:
                    self._flush_pending_items(target_sid)
            else:
                self.store.upsert_item(target_sid, stored_item)
        else:
            if item_id in self._fallback_items_by_id:
                self._fallback_items_by_id[item_id].update(item)
            else:
                self._fallback_items.append(item)
                self._fallback_items_by_id[item_id] = item

    @staticmethod
    def _extract_content_text(content_obj: Any) -> str:
        if not content_obj:
            return ""
        if isinstance(content_obj, str):
            return content_obj
        if isinstance(content_obj, dict):
            if content_obj.get("type") == "text":
                return str(content_obj.get("text", ""))
            if content_obj.get("type") == "content" and isinstance(content_obj.get("content"), dict):
                return ACPHistoryMixin._extract_content_text(content_obj["content"])
            if "text" in content_obj:
                return str(content_obj["text"])
        if isinstance(content_obj, list):
            parts = [ACPHistoryMixin._extract_content_text(c) for c in content_obj]
            return "\n".join(p for p in parts if p)
        return ""

    def _append_replay_update(self, update: Dict[str, Any]) -> None:
        kind = update.get("sessionUpdate", "")
        now = time.time()

        if kind == "user_message_chunk":
            self._replay_assistant_id = None
            self._replay_thought_id = None
            text = self._extract_content_text(update.get("content"))
            if not text:
                return
            if not self._replay_user_id:
                item_id = f"user_{uuid.uuid4().hex[:12]}"
                self._replay_user_id = item_id
                item = {"id": item_id, "type": "user", "text": text, "images": [], "ts": now}
                self._replay_items.append(item)
                self._replay_by_id[item_id] = item
            else:
                self._replay_by_id[self._replay_user_id]["text"] += text

        elif kind == "agent_message_chunk":
            self._replay_user_id = None
            self._replay_thought_id = None
            text = self._extract_content_text(update.get("content"))
            if not text:
                return
            if not self._replay_assistant_id:
                item_id = f"asst_{uuid.uuid4().hex[:12]}"
                self._replay_assistant_id = item_id
                item = {"id": item_id, "type": "assistant", "text": text, "ts": now}
                self._replay_items.append(item)
                self._replay_by_id[item_id] = item
            else:
                self._replay_by_id[self._replay_assistant_id]["text"] += text

        elif kind == "agent_thought_chunk":
            self._replay_user_id = None
            self._replay_assistant_id = None
            text = self._extract_content_text(update.get("content"))
            if not text:
                return
            if not self._replay_thought_id:
                item_id = f"thought_{uuid.uuid4().hex[:12]}"
                self._replay_thought_id = item_id
                item = {"id": item_id, "type": "thought", "text": text, "ts": now}
                self._replay_items.append(item)
                self._replay_by_id[item_id] = item
            else:
                self._replay_by_id[self._replay_thought_id]["text"] += text

        elif kind in ("tool_call", "tool_call_update"):
            self._replay_user_id = None
            self._replay_assistant_id = None
            self._replay_thought_id = None
            tc_id = update.get("toolCallId") or f"tc_{uuid.uuid4().hex[:10]}"
            item_id = f"tool_{tc_id}"
            existing = self._replay_by_id.get(item_id)

            output_text = self._extract_content_text(update.get("content"))
            if not output_text and update.get("rawOutput") is not None:
                raw_out = update.get("rawOutput")
                if isinstance(raw_out, dict) and "output" in raw_out:
                    output_text = str(raw_out["output"])
                elif isinstance(raw_out, str):
                    output_text = raw_out
                else:
                    output_text = json.dumps(raw_out, ensure_ascii=False, indent=2)

            tool_item = {
                "id": item_id,
                "type": "tool",
                "toolCallId": tc_id,
                "name": update.get("name") or (existing.get("name") if existing else "tool"),
                "title": update.get("title") or (existing.get("title") if existing else ""),
                "kind": update.get("kind") or (existing.get("kind") if existing else "other"),
                "status": update.get("status") or (existing.get("status") if existing else "completed"),
                "args": update.get("args") or update.get("rawInput") or (existing.get("args") if existing else {}),
                "output": output_text or (existing.get("output") if existing else ""),
                "ts": existing["ts"] if existing else now,
            }
            if existing:
                existing.update(tool_item)
            else:
                self._replay_items.append(tool_item)
                self._replay_by_id[item_id] = tool_item
