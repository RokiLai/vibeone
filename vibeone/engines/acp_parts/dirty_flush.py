"""Dirty-item batching and off-loop SQLite flush helpers for engine managers."""

import asyncio
import copy
from typing import Any, Dict, List, Optional

from ... import config

logger = config.logger


class DirtyFlushMixin:
    """Coalesce streaming item writes and offload timer flushes off the event loop."""

    def _cancel_dirty_flush_handle(self) -> None:
        handle = getattr(self, "_dirty_flush_handle", None)
        if handle is not None and not handle.cancelled():
            handle.cancel()
        self._dirty_flush_handle = None

    def _mark_item_dirty(self, sid: str, item_id: str, stored_item: Dict[str, Any]) -> None:
        dirty = getattr(self, "_dirty_items", None)
        if dirty is None:
            return
        key = (sid, item_id)
        dirty[key] = stored_item
        revs = getattr(self, "_dirty_item_revs", None)
        if revs is None:
            revs = {}
            self._dirty_item_revs = revs
        seq = int(getattr(self, "_dirty_rev_seq", 0)) + 1
        self._dirty_rev_seq = seq
        revs[key] = seq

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
            task = getattr(self, "_dirty_flush_task", None)
            if task is not None and not task.done():
                return
            db_path = str(getattr(getattr(self, "store", None), "db_path", ":memory:"))
            if db_path != ":memory:":
                self._dirty_flush_task = loop.create_task(self._flush_pending_items_async())
            else:
                self._flush_pending_items(_from_timer=True)

        self._dirty_flush_handle = loop.call_later(interval, _on_flush_timer)

    async def _flush_pending_items_async(self) -> bool:
        dirty = getattr(self, "_dirty_items", None)
        if not dirty:
            self._cancel_dirty_flush_handle()
            self._dirty_flush_failures = 0
            return True
        revs = getattr(self, "_dirty_item_revs", None) or {}
        keys = list(dirty.keys())
        snapshot = [(k, dirty[k], revs.get(k), copy.deepcopy(dirty[k])) for k in keys]
        entries = [(k[0], item_copy) for k, _, _, item_copy in snapshot]
        succeeded = False
        try:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self.store.upsert_items, entries)
            succeeded = True
        except Exception as exc:
            failures = int(getattr(self, "_dirty_flush_failures", 0)) + 1
            self._dirty_flush_failures = failures
            base = max(0.05, float(getattr(self, "_dirty_flush_interval", 0.5)))
            retry_delay = min(base * (2 ** min(failures - 1, 5)), 15.0)
            logger.warning(
                "Failed to flush %d dirty item(s) async (attempt=%d, retry_in=%.2fs): %s",
                len(entries),
                failures,
                retry_delay,
                exc,
            )
            self._schedule_dirty_flush(delay=retry_delay)
            return False
        finally:
            self._dirty_flush_task = None
            if succeeded:
                cur_revs = getattr(self, "_dirty_item_revs", None)
                for k, item_ref, rev, _ in snapshot:
                    if dirty.get(k) is item_ref and (cur_revs is None or cur_revs.get(k) == rev):
                        dirty.pop(k, None)
                        if cur_revs is not None:
                            cur_revs.pop(k, None)
                self._dirty_flush_failures = 0
                if dirty:
                    self._schedule_dirty_flush()
                else:
                    self._cancel_dirty_flush_handle()
        return True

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
        revs = getattr(self, "_dirty_item_revs", None)
        snapshot = [(k, dirty[k], revs.get(k) if revs is not None else None) for k in keys]
        entries = [(k[0], item) for k, item, _ in snapshot]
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

        for k, item, rev in snapshot:
            if dirty.get(k) is item and (revs is None or revs.get(k) == rev):
                dirty.pop(k, None)
                if revs is not None:
                    revs.pop(k, None)
        self._dirty_flush_failures = 0
        if not dirty:
            self._cancel_dirty_flush_handle()
        return True
