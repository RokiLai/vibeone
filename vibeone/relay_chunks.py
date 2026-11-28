"""Chunked binary framing helpers for large RPC uploads and downloads over E2EE Relay."""

import base64
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_CHUNK_BYTES = 48 * 1024
MAX_RELAY_BODY_BYTES = 25 * 1024 * 1024
ASSEMBLER_TTL_SECONDS = 60.0


def split_rpc_response_frames(
    req_id: str,
    status: int,
    headers: Dict[str, str],
    body: bytes,
    chunk_size: int = DEFAULT_CHUNK_BYTES,
) -> List[Dict[str, Any]]:
    """Return a single rpc_res for small responses, or start/chunk/end frames for large ones."""
    if len(body) <= chunk_size:
        return [{
            "ch": "rpc_res",
            "id": req_id,
            "status": int(status),
            "headers": headers,
            "body_b64": base64.b64encode(body).decode("ascii"),
        }]

    total_chunks = (len(body) + chunk_size - 1) // chunk_size
    frames: List[Dict[str, Any]] = [{
        "ch": "rpc_res_start",
        "id": req_id,
        "status": int(status),
        "headers": headers,
        "total_bytes": len(body),
        "total_chunks": total_chunks,
    }]
    for idx in range(total_chunks):
        piece = body[idx * chunk_size : (idx + 1) * chunk_size]
        frames.append({
            "ch": "rpc_res_chunk",
            "id": req_id,
            "idx": idx,
            "data_b64": base64.b64encode(piece).decode("ascii"),
        })
    frames.append({
        "ch": "rpc_res_end",
        "id": req_id,
        "total_chunks": total_chunks,
    })
    return frames


@dataclass
class _PendingUpload:
    method: str
    path: str
    headers: Dict[str, str]
    total_chunks: int
    chunks: Dict[int, bytes] = field(default_factory=dict)
    total_bytes: int = 0
    created_at: float = field(default_factory=time.monotonic)


class RpcRequestAssembler:
    """Reassembles chunked rpc_req_start / rpc_req_chunk / rpc_req_end frames safely."""

    def __init__(self, max_body_bytes: int = MAX_RELAY_BODY_BYTES):
        self.max_body_bytes = max(1024, int(max_body_bytes))
        self._pending: Dict[Tuple[str, str], _PendingUpload] = {}

    def prune_expired(self) -> None:
        cutoff = time.monotonic() - ASSEMBLER_TTL_SECONDS
        expired = [k for k, v in self._pending.items() if v.created_at < cutoff]
        for k in expired:
            self._pending.pop(k, None)

    def clear_client(self, client_id: str) -> None:
        for k in [k for k in self._pending if k[0] == client_id]:
            self._pending.pop(k, None)

    def start(self, client_id: str, msg: Dict[str, Any]) -> None:
        self.prune_expired()
        req_id = str(msg.get("id") or "").strip()
        if not req_id:
            return
        total_bytes = int(msg.get("total_bytes") or 0)
        if total_bytes > self.max_body_bytes:
            raise ValueError(f"Relay request body exceeds limit ({self.max_body_bytes} bytes)")
        self._pending[(client_id, req_id)] = _PendingUpload(
            method=str(msg.get("method") or "POST").upper(),
            path=str(msg.get("path") or "/"),
            headers=msg.get("headers") if isinstance(msg.get("headers"), dict) else {},
            total_chunks=max(0, int(msg.get("total_chunks") or 0)),
        )

    def add_chunk(self, client_id: str, msg: Dict[str, Any]) -> None:
        req_id = str(msg.get("id") or "").strip()
        entry = self._pending.get((client_id, req_id))
        if not entry:
            return
        idx = int(msg.get("idx") or 0)
        raw = base64.b64decode(str(msg.get("data_b64") or ""))
        if entry.total_bytes + len(raw) > self.max_body_bytes:
            self._pending.pop((client_id, req_id), None)
            raise ValueError(f"Relay chunked body exceeds limit ({self.max_body_bytes} bytes)")
        if idx not in entry.chunks:
            entry.total_bytes += len(raw)
        entry.chunks[idx] = raw

    def finish(self, client_id: str, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        req_id = str(msg.get("id") or "").strip()
        entry = self._pending.pop((client_id, req_id), None)
        if not entry:
            return None
        ordered = [entry.chunks.get(i, b"") for i in range(entry.total_chunks)]
        body = b"".join(ordered)
        return {
            "id": req_id,
            "method": entry.method,
            "path": entry.path,
            "headers": entry.headers,
            "body_bytes": body,
        }
