"""Muse v1 outbound message validation, attachment persistence, and store mixin."""

import base64
import binascii
import hashlib
import json
import re
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

MAX_IDEMPOTENCY_KEY_CHARS = 128
MAX_THREAD_KEY_CHARS = 128
MAX_TITLE_CHARS = 80
MAX_OUTBOUND_CONTENT_CHARS = 64000
MAX_OUTBOUND_ATTACHMENTS = 5
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_METADATA_BYTES = 4096

ALLOWED_OUTBOUND_MIMES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}

OUTBOUND_SCHEMA_SQL = (
    """CREATE TABLE IF NOT EXISTS muse_thread_keys (
        thread_key TEXT PRIMARY KEY,
        thread_id TEXT UNIQUE NOT NULL,
        created_at REAL NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS muse_outbound_idempotency (
        idempotency_key TEXT PRIMARY KEY,
        content_hash TEXT NOT NULL,
        message_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        metadata_json TEXT,
        created_at REAL NOT NULL
    )""",
)


class MuseValidationError(ValueError):
    """Raised when a Muse v1 request fails schema validation (HTTP 422)."""


def _clean_filename(raw: str, ext: str) -> str:
    name = " ".join(str(raw or "").replace("\x00", "").split()).strip()
    name = name.replace("/", "_").replace("\\", "_")[:160].strip(" .")
    if not name:
        return f"attachment{ext}"
    return name


def parse_outbound_payload(body: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize POST /api/muse/v1/outbound JSON payload."""
    raw_idem = body.get("idempotency_key")
    if not isinstance(raw_idem, str) or not raw_idem.strip():
        raise MuseValidationError("idempotency_key is required and must be a non-empty string")
    idempotency_key = raw_idem.strip()
    if len(idempotency_key) > MAX_IDEMPOTENCY_KEY_CHARS:
        raise MuseValidationError(
            f"idempotency_key exceeds maximum length of {MAX_IDEMPOTENCY_KEY_CHARS} chars"
        )

    raw_thread_key = body.get("thread_key")
    thread_key: Optional[str] = None
    if raw_thread_key is not None:
        if not isinstance(raw_thread_key, str) or not raw_thread_key.strip():
            raise MuseValidationError("thread_key must be a non-empty string when provided")
        thread_key = raw_thread_key.strip()
        if len(thread_key) > MAX_THREAD_KEY_CHARS:
            raise MuseValidationError(
                f"thread_key exceeds maximum length of {MAX_THREAD_KEY_CHARS} chars"
            )

    raw_thread_id = body.get("thread_id")
    thread_id: Optional[str] = None
    if raw_thread_id is not None:
        if not isinstance(raw_thread_id, str) or not raw_thread_id.strip():
            raise MuseValidationError("thread_id must be a non-empty string when provided")
        thread_id = raw_thread_id.strip()

    if thread_key is not None and thread_id is not None:
        raise MuseValidationError("thread_key and thread_id cannot both be provided")

    raw_title = body.get("title")
    title: Optional[str] = None
    if raw_title is not None:
        if not isinstance(raw_title, str):
            raise MuseValidationError("title must be a string")
        title = " ".join(raw_title.split()).strip()[:MAX_TITLE_CHARS] or None

    raw_content = body.get("content")
    if not isinstance(raw_content, str) or not raw_content.strip():
        raise MuseValidationError("content is required and must be a non-empty string")
    if len(raw_content) > MAX_OUTBOUND_CONTENT_CHARS:
        raise MuseValidationError(
            f"content exceeds maximum length of {MAX_OUTBOUND_CONTENT_CHARS} chars"
        )

    raw_meta = body.get("metadata")
    metadata_json: Optional[str] = None
    if raw_meta is not None:
        if not isinstance(raw_meta, dict):
            raise MuseValidationError("metadata must be a JSON object")
        metadata_json = json.dumps(raw_meta, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(metadata_json.encode("utf-8")) > MAX_METADATA_BYTES:
            raise MuseValidationError(f"metadata exceeds maximum serialized size of {MAX_METADATA_BYTES} bytes")

    raw_notify = body.get("notify", True)
    if not isinstance(raw_notify, bool):
        raise MuseValidationError("notify must be a boolean")

    raw_atts = body.get("attachments")
    attachments: List[Dict[str, Any]] = []
    if raw_atts is not None:
        if not isinstance(raw_atts, list):
            raise MuseValidationError("attachments must be an array")
        if len(raw_atts) > MAX_OUTBOUND_ATTACHMENTS:
            raise MuseValidationError(f"attachments exceeds maximum count of {MAX_OUTBOUND_ATTACHMENTS}")
        total_bytes = 0
        for idx, item in enumerate(raw_atts):
            if not isinstance(item, dict):
                raise MuseValidationError(f"attachments[{idx}] must be an object")
            raw_mime = item.get("mime_type")
            if not isinstance(raw_mime, str):
                raise MuseValidationError(f"attachments[{idx}].mime_type must be a string")
            mime = raw_mime.strip().lower()
            ext = ALLOWED_OUTBOUND_MIMES.get(mime)
            if not ext:
                raise MuseValidationError(
                    f"attachments[{idx}].mime_type must be one of image/jpeg, image/png, image/webp"
                )
            raw_fname = item.get("filename")
            if not isinstance(raw_fname, str) or not raw_fname.strip():
                raise MuseValidationError(f"attachments[{idx}].filename must be a non-empty string")
            filename = _clean_filename(raw_fname, ext)

            raw_b64 = item.get("data_base64")
            if not isinstance(raw_b64, str) or not raw_b64.strip():
                raise MuseValidationError(f"attachments[{idx}].data_base64 must be a non-empty string")
            b64_clean = raw_b64.strip()
            if b64_clean.lower().startswith("data:"):
                raise MuseValidationError(f"attachments[{idx}].data_base64 must not include a data: prefix")
            b64_compact = "".join(b64_clean.split())
            try:
                decoded = base64.b64decode(b64_compact, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise MuseValidationError(f"attachments[{idx}].data_base64 is not valid base64") from exc
            if not decoded:
                raise MuseValidationError(f"attachments[{idx}].data_base64 decoded to empty bytes")
            if len(decoded) > MAX_ATTACHMENT_BYTES:
                raise MuseValidationError(
                    f"attachments[{idx}] exceeds maximum decoded size of {MAX_ATTACHMENT_BYTES} bytes"
                )
            total_bytes += len(decoded)
            if total_bytes > MAX_TOTAL_ATTACHMENT_BYTES:
                raise MuseValidationError(
                    f"attachments total decoded size exceeds {MAX_TOTAL_ATTACHMENT_BYTES} bytes"
                )
            attachments.append(
                {
                    "filename": filename,
                    "mime_type": mime,
                    "ext": ext,
                    "data": decoded,
                    "size": len(decoded),
                    "sha256": hashlib.sha256(decoded).hexdigest(),
                }
            )

    fingerprint = json.dumps(
        {
            "thread_key": thread_key,
            "thread_id": thread_id,
            "content": raw_content,
            "attachments": [
                {"filename": a["filename"], "mime_type": a["mime_type"], "sha256": a["sha256"]}
                for a in attachments
            ],
            "metadata_json": metadata_json,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    content_hash = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()

    return {
        "idempotency_key": idempotency_key,
        "thread_key": thread_key,
        "thread_id": thread_id,
        "title": title,
        "content": raw_content,
        "attachments": attachments,
        "metadata_json": metadata_json,
        "notify": raw_notify,
        "content_hash": content_hash,
    }


_INLINE_ATT_RE = re.compile(
    r"!\[([^\]]*)\]\(\s*attachment:([^)\s]+)(\s+\"[^\"]*\")?\s*\)",
    re.IGNORECASE,
)


def resolve_inline_attachments(
    content: str,
    att_records: List[Dict[str, Any]],
    *,
    url_prefix: str = "/uploads/",
) -> Tuple[str, List[Dict[str, Any]]]:
    """Replace ![alt](attachment:<filename|index>) with real URLs and return unreferenced attachments."""
    if not att_records or "attachment:" not in content.lower():
        return content, list(att_records)

    by_exact: Dict[str, int] = {}
    by_lower: Dict[str, int] = {}
    for idx, att in enumerate(att_records):
        fname = str(att.get("filename") or "")
        if fname:
            by_exact.setdefault(fname, idx)
            by_lower.setdefault(fname.lower(), idx)

    referenced: set = set()

    def _repl(match: re.Match) -> str:
        alt = match.group(1)
        raw_ref = match.group(2)
        title_part = match.group(3) or ""
        ref = urllib.parse.unquote(raw_ref).strip()
        idx: Optional[int] = by_exact.get(ref)
        if idx is None:
            idx = by_lower.get(ref.lower())
        if idx is None and ref.isdigit():
            cand = int(ref)
            if 0 <= cand < len(att_records):
                idx = cand
        if idx is None:
            return match.group(0)
        referenced.add(idx)
        storage_name = str(att_records[idx].get("storage_name") or "")
        return f"![{alt}]({url_prefix}{storage_name}{title_part})"

    rendered = _INLINE_ATT_RE.sub(_repl, content)
    remaining = [att for i, att in enumerate(att_records) if i not in referenced]
    return rendered, remaining


def write_outbound_attachments(
    uploads_dir: Path,
    parsed_attachments: List[Dict[str, Any]],
    *,
    filename_prefix: str = "",
) -> Tuple[List[Dict[str, Any]], List[Path]]:
    """Persist decoded outbound image attachments to uploads_dir."""
    root = Path(uploads_dir)
    root.mkdir(parents=True, exist_ok=True)
    records: List[Dict[str, Any]] = []
    written: List[Path] = []
    stamp = time.strftime("%Y%m%d_%H%M%S")
    try:
        for att in parsed_attachments:
            safe_name = f"{filename_prefix}muse_out_{stamp}_{uuid.uuid4().hex[:8]}{att['ext']}"
            dest = (root / safe_name).resolve()
            dest.write_bytes(att["data"])
            written.append(dest)
            records.append(
                {
                    "id": f"att_{uuid.uuid4().hex[:16]}",
                    "filename": att["filename"],
                    "storage_name": safe_name,
                    "mime_type": att["mime_type"],
                    "size": att["size"],
                }
            )
    except Exception:
        for p in written:
            p.unlink(missing_ok=True)
        raise
    return records, written


class MuseOutboundStoreMixin:
    """Outbound message idempotency and thread_key persistence for single-user MuseStore."""

    def lookup_outbound_idempotency(self, idempotency_key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT idempotency_key, content_hash, message_id, thread_id, metadata_json, created_at "
                "FROM muse_outbound_idempotency WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            return dict(row) if row else None

    def delete_thread_key_for_thread(self, thread_id: str) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("DELETE FROM muse_thread_keys WHERE thread_id = ?", (thread_id,))
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def record_outbound_message(
        self,
        *,
        idempotency_key: str,
        content_hash: str,
        thread_key: Optional[str],
        thread_id: Optional[str],
        content: str,
        assistant_item_id: str,
        attachments: List[Dict[str, Any]],
        metadata_json: Optional[str],
        session_exists: Callable[[str], bool],
        now: Optional[float] = None,
    ) -> Tuple[Dict[str, Any], bool, bool]:
        """Atomically record an outbound assistant message without bumping signal_version.

        Returns (record_dict, deduplicated, created_thread).
        """
        from .muse_store import MuseConflictError, MuseNotFoundError

        ts = float(now) if now is not None else time.time()
        att_json = json.dumps(attachments, ensure_ascii=False)

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT idempotency_key, content_hash, message_id, thread_id, created_at "
                    "FROM muse_outbound_idempotency WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    if str(existing["content_hash"]) == content_hash:
                        self._conn.execute("COMMIT")
                        return (
                            {
                                "message_id": str(existing["message_id"]),
                                "thread_id": str(existing["thread_id"]),
                                "created_at": float(existing["created_at"]),
                            },
                            True,
                            False,
                        )
                    raise MuseConflictError("idempotency_key already exists with different content")

                created_thread = False
                resolved_tid = ""
                if thread_id is not None:
                    if not session_exists(thread_id):
                        raise MuseNotFoundError(f"thread not found: {thread_id}")
                    resolved_tid = thread_id
                elif thread_key is not None:
                    tk_row = self._conn.execute(
                        "SELECT thread_id FROM muse_thread_keys WHERE thread_key = ?",
                        (thread_key,),
                    ).fetchone()
                    if tk_row is not None and session_exists(str(tk_row["thread_id"])):
                        resolved_tid = str(tk_row["thread_id"])
                    else:
                        resolved_tid = f"thread_{uuid.uuid4().hex[:16]}"
                        self._conn.execute(
                            "INSERT OR REPLACE INTO muse_thread_keys (thread_key, thread_id, created_at) "
                            "VALUES (?, ?, ?)",
                            (thread_key, resolved_tid, ts),
                        )
                        created_thread = True
                else:
                    resolved_tid = f"thread_{uuid.uuid4().hex[:16]}"
                    created_thread = True

                msg_id = f"msg_{uuid.uuid4().hex}"
                self._conn.execute(
                    "INSERT INTO muse_messages ("
                    "id, thread_id, user_item_id, assistant_item_id, thought_item_id, "
                    "content, context, attachments_json, status, claim_id, claimed_at, "
                    "lease_expires_at, reply_content, error_detail, created_at, updated_at"
                    ") VALUES (?, ?, '', ?, '', '', NULL, ?, 'done', NULL, NULL, NULL, ?, NULL, ?, ?)",
                    (msg_id, resolved_tid, assistant_item_id, att_json, content, ts, ts),
                )
                for att in attachments:
                    self._conn.execute(
                        "INSERT INTO muse_attachments "
                        "(id, message_id, filename, storage_name, mime_type, size, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            att["id"],
                            msg_id,
                            att["filename"],
                            att["storage_name"],
                            att["mime_type"],
                            att["size"],
                            ts,
                        ),
                    )
                self._conn.execute(
                    "INSERT INTO muse_outbound_idempotency "
                    "(idempotency_key, content_hash, message_id, thread_id, metadata_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (idempotency_key, content_hash, msg_id, resolved_tid, metadata_json, ts),
                )
                self._conn.execute("COMMIT")
                return (
                    {
                        "message_id": msg_id,
                        "thread_id": resolved_tid,
                        "created_at": ts,
                    },
                    False,
                    created_thread,
                )
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
