"""Cursor-based SQLite item pagination mixin for SessionStore."""

import json
from typing import Any, Dict, List, Optional, Tuple


class StoreItemsPaginationMixin:
    """Provides total item counts and seq-cursor pagination for long sessions."""

    @staticmethod
    def _decode_payload_rows(rows: List[Tuple[Any, ...]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for (payload_str,) in rows:
            try:
                out.append(json.loads(payload_str))
            except Exception:
                continue
        return out

    def count_items(self, session_id: str) -> int:
        if not session_id:
            return 0
        row = self._conn.execute(
            "SELECT COUNT(*) FROM items WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return int(row[0]) if row else 0

    def count_items_before(self, session_id: str, item_id: str) -> int:
        if not session_id or not item_id:
            return 0
        anchor = self._conn.execute(
            "SELECT seq FROM items WHERE session_id = ? AND item_id = ?",
            (session_id, item_id),
        ).fetchone()
        if not anchor:
            return 0
        row = self._conn.execute(
            "SELECT COUNT(*) FROM items WHERE session_id = ? AND seq < ?",
            (session_id, int(anchor[0])),
        ).fetchone()
        return int(row[0]) if row else 0

    def load_items_page(
        self,
        session_id: str,
        *,
        before_id: Optional[str] = None,
        before_offset: Optional[int] = None,
        limit: int = 200,
    ) -> Tuple[List[Dict[str, Any]], int, int]:
        """Return (items_asc, total_items, items_offset) using SQLite seq cursor pagination."""
        total = self.count_items(session_id)
        if total <= 0 or limit <= 0:
            return [], total, 0

        if before_id:
            anchor = self._conn.execute(
                "SELECT seq FROM items WHERE session_id = ? AND item_id = ?",
                (session_id, before_id),
            ).fetchone()
            if anchor:
                anchor_seq = int(anchor[0])
                earlier = int(
                    self._conn.execute(
                        "SELECT COUNT(*) FROM items WHERE session_id = ? AND seq < ?",
                        (session_id, anchor_seq),
                    ).fetchone()[0]
                )
                rows = self._conn.execute(
                    "SELECT payload FROM ("
                    "SELECT seq, payload FROM items WHERE session_id = ? AND seq < ? ORDER BY seq DESC LIMIT ?"
                    ") ORDER BY seq ASC",
                    (session_id, anchor_seq, limit),
                ).fetchall()
                items = self._decode_payload_rows(rows)
                return items, total, max(0, earlier - len(items))

        if before_offset is not None:
            end_idx = max(0, min(total, int(before_offset)))
            start_idx = max(0, end_idx - limit)
            if end_idx <= start_idx:
                return [], total, start_idx
            rows = self._conn.execute(
                "SELECT payload FROM items WHERE session_id = ? ORDER BY seq ASC LIMIT ? OFFSET ?",
                (session_id, end_idx - start_idx, start_idx),
            ).fetchall()
            return self._decode_payload_rows(rows), total, start_idx

        rows = self._conn.execute(
            "SELECT payload FROM ("
            "SELECT seq, payload FROM items WHERE session_id = ? ORDER BY seq DESC LIMIT ?"
            ") ORDER BY seq ASC",
            (session_id, limit),
        ).fetchall()
        items = self._decode_payload_rows(rows)
        return items, total, max(0, total - len(items))
