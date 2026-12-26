"""SQLite persistence for Muse v1 reverse-pull messaging protocol."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .muse_outbound import MuseOutboundStoreMixin, OUTBOUND_SCHEMA_SQL

DEFAULT_LEASE_SECONDS = 30 * 60
MAX_USER_CONTENT_CHARS = 32000
MAX_REPLY_CONTENT_CHARS = 64000
MAX_PROGRESS_CONTENT_CHARS = 8000
MAX_CLAIM_LIMIT = 5
MAX_HISTORY_ITEMS = 20

_SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS muse_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "INSERT OR IGNORE INTO muse_meta (key, value) VALUES ('signal_version', '0')",
    """CREATE TABLE IF NOT EXISTS muse_messages (
        id TEXT PRIMARY KEY, thread_id TEXT NOT NULL,
        user_item_id TEXT NOT NULL, assistant_item_id TEXT NOT NULL,
        thought_item_id TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL, context TEXT,
        attachments_json TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL, claim_id TEXT,
        claimed_at REAL, lease_expires_at REAL,
        reply_content TEXT, error_detail TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_muse_msg_status ON muse_messages(status, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_muse_msg_thread ON muse_messages(thread_id, status)",
    """CREATE TABLE IF NOT EXISTS muse_attachments (
        id TEXT PRIMARY KEY, message_id TEXT NOT NULL,
        filename TEXT NOT NULL, storage_name TEXT NOT NULL,
        mime_type TEXT NOT NULL, size INTEGER NOT NULL, created_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_muse_att_msg ON muse_attachments(message_id)",
    """CREATE TABLE IF NOT EXISTS muse_progress (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL,
        claim_id TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL
    )""",
)


def format_iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(str(raw_key or "").encode("utf-8")).hexdigest()


def generate_api_key() -> Tuple[str, str]:
    raw = secrets.token_urlsafe(36)
    return raw, hash_api_key(raw)


def is_muse_configured(db_path: Path) -> bool:
    """Return True if Muse is explicitly enabled or has an API key hash configured."""
    raw = os.environ.get("VIBEONE_MUSE_ENABLED", "").strip().lower()
    if raw in ("0", "false", "off", "no"):
        return False
    if raw in ("1", "true", "on", "yes"):
        return True
    if os.environ.get("VIBEONE_MUSE_API_KEY_HASH", "").strip():
        return True
    try:
        if Path(db_path).is_file():
            conn = sqlite3.connect(str(db_path))
            try:
                row = conn.execute(
                    "SELECT value FROM muse_meta WHERE key = 'api_key_hash'"
                ).fetchone()
                return bool(row and str(row[0] or "").strip())
            finally:
                conn.close()
    except Exception:
        pass
    return False


class MuseNotFoundError(KeyError):
    """Raised when a Muse message or attachment does not exist."""


class MuseConflictError(RuntimeError):
    """Raised when claim_id mismatches or message is already finalized."""


class MuseStore(MuseOutboundStoreMixin):
    """Atomic SQLite store for Muse signal versions, message queue, leases, and attachments."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA busy_timeout=5000;")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for stmt in _SCHEMA_SQL + OUTBOUND_SCHEMA_SQL:
                    self._conn.execute(stmt)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_signal_version(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM muse_meta WHERE key = 'signal_version'"
            ).fetchone()
            return int(row["value"]) if row else 0

    def get_api_key_hash(self) -> str:
        env_hash = os.environ.get("VIBEONE_MUSE_API_KEY_HASH", "").strip().lower()
        if env_hash:
            return env_hash
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM muse_meta WHERE key = 'api_key_hash'"
            ).fetchone()
            return str(row["value"]).strip().lower() if row and row["value"] else ""

    def set_api_key_hash(self, key_hash: str) -> None:
        clean = str(key_hash or "").strip().lower()
        if len(clean) != 64:
            raise ValueError("api_key_hash must be a 64-char SHA-256 hex digest")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO muse_meta (key, value) VALUES ('api_key_hash', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (clean,),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def verify_api_key(self, raw_key: Optional[str]) -> bool:
        expected = self.get_api_key_hash()
        candidate = str(raw_key or "").strip()
        if not expected or not candidate:
            return False
        return hmac.compare_digest(hash_api_key(candidate), expected)

    def enqueue_message(
        self,
        *,
        thread_id: str,
        user_item_id: str,
        assistant_item_id: str,
        content: str,
        context: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
        now: Optional[float] = None,
    ) -> Tuple[Dict[str, Any], int]:
        ts = float(now) if now is not None else time.time()
        msg_id = f"msg_{uuid.uuid4().hex}"
        att_records = [
            {
                "id": str(att.get("id") or f"att_{uuid.uuid4().hex[:16]}"),
                "filename": str(att.get("filename") or "attachment"),
                "storage_name": str(att.get("storage_name") or ""),
                "mime_type": str(att.get("mime_type") or "application/octet-stream"),
                "size": int(att.get("size") or 0),
            }
            for att in (attachments or [])
        ]
        att_json = json.dumps(att_records, ensure_ascii=False)
        clean_context = str(context) if context else None

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO muse_messages ("
                    "id, thread_id, user_item_id, assistant_item_id, thought_item_id, "
                    "content, context, attachments_json, status, claim_id, claimed_at, "
                    "lease_expires_at, reply_content, error_detail, created_at, updated_at"
                    ") VALUES (?, ?, ?, ?, '', ?, ?, ?, 'pending', NULL, NULL, NULL, NULL, NULL, ?, ?)",
                    (msg_id, thread_id, user_item_id, assistant_item_id, content, clean_context, att_json, ts, ts),
                )
                for att in att_records:
                    self._conn.execute(
                        "INSERT INTO muse_attachments (id, message_id, filename, storage_name, mime_type, size, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (att["id"], msg_id, att["filename"], att["storage_name"], att["mime_type"], att["size"], ts),
                    )
                row = self._conn.execute("SELECT value FROM muse_meta WHERE key = 'signal_version'").fetchone()
                new_version = (int(row["value"]) if row else 0) + 1
                self._conn.execute(
                    "INSERT INTO muse_meta (key, value) VALUES ('signal_version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (str(new_version),),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        return {
            "id": msg_id,
            "thread_id": thread_id,
            "user_item_id": user_item_id,
            "assistant_item_id": assistant_item_id,
            "content": content,
            "context": clean_context,
            "attachments": att_records,
            "status": "pending",
            "created_at": ts,
        }, new_version

    def claim_pending(
        self,
        *,
        limit: int = 1,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        base_url: str = "",
        history_loader: Optional[Callable[[str, str], List[Dict[str, Any]]]] = None,
        now: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        ts = float(now) if now is not None else time.time()
        eff_limit = max(1, min(MAX_CLAIM_LIMIT, int(limit)))
        lease_until = ts + max(60, int(lease_seconds))
        claimed_rows: List[Dict[str, Any]] = []

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "UPDATE muse_messages SET status='pending', claim_id=NULL, claimed_at=NULL, "
                    "lease_expires_at=NULL, updated_at=? "
                    "WHERE status='processing' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?",
                    (ts, ts),
                )
                busy_threads: Set[str] = {
                    str(r["thread_id"])
                    for r in self._conn.execute(
                        "SELECT DISTINCT thread_id FROM muse_messages WHERE status='processing'"
                    ).fetchall()
                }
                pending_rows = self._conn.execute(
                    "SELECT * FROM muse_messages WHERE status='pending' ORDER BY created_at ASC, rowid ASC"
                ).fetchall()
                for row in pending_rows:
                    if len(claimed_rows) >= eff_limit:
                        break
                    tid = str(row["thread_id"])
                    if tid in busy_threads:
                        continue
                    claim_id = f"claim_{uuid.uuid4().hex}"
                    self._conn.execute(
                        "UPDATE muse_messages SET status='processing', claim_id=?, claimed_at=?, "
                        "lease_expires_at=?, updated_at=? WHERE id=? AND status='pending'",
                        (claim_id, ts, lease_until, ts, row["id"]),
                    )
                    busy_threads.add(tid)
                    rec = dict(row)
                    rec["claim_id"] = claim_id
                    rec["status"] = "processing"
                    claimed_rows.append(rec)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

        clean_base = str(base_url or "").rstrip("/")
        result: List[Dict[str, Any]] = []
        for rec in claimed_rows:
            raw_atts = json.loads(rec.get("attachments_json") or "[]")
            attachments_out = [
                {
                    "id": str(att.get("id") or ""),
                    "filename": str(att.get("filename") or "attachment"),
                    "mime_type": str(att.get("mime_type") or "application/octet-stream"),
                    "size": int(att.get("size") or 0),
                    "download_url": (
                        f"{clean_base}/attachments/{att.get('id')}"
                        if clean_base
                        else f"/api/muse/v1/attachments/{att.get('id')}"
                    ),
                }
                for att in raw_atts
            ]
            history = (
                history_loader(str(rec["thread_id"]), str(rec["user_item_id"]))
                if history_loader is not None
                else []
            )
            payload: Dict[str, Any] = {
                "id": str(rec["id"]),
                "thread_id": str(rec["thread_id"]),
                "claim_id": str(rec["claim_id"]),
                "content": str(rec["content"]),
                "history": history[-MAX_HISTORY_ITEMS:],
                "attachments": attachments_out,
                "created_at": format_iso_utc(float(rec["created_at"])),
            }
            if rec.get("context") is not None:
                payload["context"] = rec["context"]
            result.append(payload)
        return result

    def verify_active_claim(self, msg_id: str, claim_id: str) -> Dict[str, Any]:
        """Validate that msg_id exists, is currently processing, and matches claim_id."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM muse_messages WHERE id = ?", (msg_id,)).fetchone()
            if row is None:
                raise MuseNotFoundError(f"message not found: {msg_id}")
            if str(row["status"]) != "processing" or str(row["claim_id"] or "") != claim_id:
                raise MuseConflictError("claim_id mismatch or message not in processing state")
            return dict(row)

    def record_progress(
        self, msg_id: str, claim_id: str, content: str, *, now: Optional[float] = None
    ) -> Dict[str, Any]:
        ts = float(now) if now is not None else time.time()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM muse_messages WHERE id = ?", (msg_id,)).fetchone()
                if row is None:
                    raise MuseNotFoundError(f"message not found: {msg_id}")
                if str(row["status"]) != "processing" or str(row["claim_id"] or "") != claim_id:
                    raise MuseConflictError("claim_id mismatch or message not in processing state")
                self._conn.execute(
                    "INSERT INTO muse_progress (message_id, claim_id, content, created_at) VALUES (?, ?, ?, ?)",
                    (msg_id, claim_id, content, ts),
                )
                self._conn.execute("UPDATE muse_messages SET updated_at = ? WHERE id = ?", (ts, msg_id))
                self._conn.execute("COMMIT")
                return dict(row)
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def set_thought_item_id(self, msg_id: str, thought_item_id: str) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "UPDATE muse_messages SET thought_item_id = ? WHERE id = ?",
                    (thought_item_id, msg_id),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def complete_reply(
        self,
        msg_id: str,
        claim_id: str,
        status: str,
        content: str,
        *,
        error: Optional[str] = None,
        now: Optional[float] = None,
    ) -> Tuple[Dict[str, Any], bool]:
        ts = float(now) if now is not None else time.time()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM muse_messages WHERE id = ?", (msg_id,)).fetchone()
                if row is None:
                    raise MuseNotFoundError(f"message not found: {msg_id}")
                cur_status = str(row["status"])
                cur_claim = str(row["claim_id"] or "")
                if cur_status in ("done", "failed"):
                    if cur_claim == claim_id:
                        self._conn.execute("COMMIT")
                        return dict(row), True
                    raise MuseConflictError("message already completed with a different claim_id")
                if cur_status != "processing" or cur_claim != claim_id:
                    raise MuseConflictError("claim_id mismatch or message not claimed")
                self._conn.execute(
                    "UPDATE muse_messages SET status=?, reply_content=?, error_detail=?, updated_at=? WHERE id=?",
                    (status, content, error, ts, msg_id),
                )
                updated = self._conn.execute("SELECT * FROM muse_messages WHERE id = ?", (msg_id,)).fetchone()
                self._conn.execute("COMMIT")
                return dict(updated), False
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_attachment(self, att_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM muse_attachments WHERE id = ?", (att_id,)).fetchone()
            return dict(row) if row else None

    def list_completed_thread_messages(
        self, thread_id: str, *, exclude_user_item_id: str = ""
    ) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT content, reply_content, created_at, updated_at, user_item_id "
                "FROM muse_messages WHERE thread_id=? AND status='done' "
                "ORDER BY created_at ASC, rowid ASC",
                (thread_id,),
            ).fetchall()
            return [
                dict(r)
                for r in rows
                if not exclude_user_item_id or str(r["user_item_id"]) != exclude_user_item_id
            ]

    def has_active_messages(self, thread_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM muse_messages WHERE thread_id=? AND status IN ('pending','processing') LIMIT 1",
                (thread_id,),
            ).fetchone()
            return row is not None

    def claim_thread_title_slot(self, thread_id: str) -> bool:
        """Return True once per thread_id to allow Muse to set its initial title without later overwrites."""
        key = f"titled:{thread_id}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO muse_meta (key, value) VALUES (?, '1')",
                    (key,),
                )
                claimed = int(cur.rowcount or 0) > 0
                self._conn.execute("COMMIT")
                return claimed
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def list_active_thread_ids(self) -> Set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT thread_id FROM muse_messages WHERE status IN ('pending','processing')"
            ).fetchall()
            return {str(r["thread_id"]) for r in rows}

    def cancel_thread_messages(self, thread_id: str, *, now: Optional[float] = None) -> int:
        ts = float(now) if now is not None else time.time()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._conn.execute(
                    "UPDATE muse_messages SET status='failed', reply_content=COALESCE(reply_content,'已取消'), "
                    "error_detail='cancelled_by_user', updated_at=? "
                    "WHERE thread_id=? AND status IN ('pending','processing')",
                    (ts, thread_id),
                )
                count = int(cur.rowcount or 0)
                self._conn.execute("COMMIT")
                return count
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
