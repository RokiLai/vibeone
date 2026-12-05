"""In-memory short-lived QR login session store for Direct mode."""

import hmac
import secrets
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException


@dataclass
class DirectQrLoginSession:
    token: str
    poll_secret: str
    label: str = ""
    client_ip: str = ""
    status: str = "pending"
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0


class DirectQrLoginStore:
    """Thread/async-loop-safe in-memory store for direct QR login sessions."""

    MAX_SESSIONS = 100
    DEFAULT_TTL = 120.0
    CREATE_RATE_LIMIT = 15
    CLAIM_RATE_LIMIT = 60
    RATE_WINDOW = 60.0

    def __init__(self) -> None:
        self._sessions: Dict[str, DirectQrLoginSession] = {}
        self._create_hits: Dict[str, List[float]] = {}
        self._claim_hits: Dict[str, List[float]] = {}

    def _check_rate_bucket(self, buckets: Dict[str, List[float]], client_ip: str, limit: int) -> None:
        key = str(client_ip or "unknown").strip()[:64] or "unknown"
        now = time.time()
        cutoff = now - self.RATE_WINDOW
        recent = [ts for ts in buckets.get(key, []) if ts > cutoff]
        if len(recent) >= limit:
            buckets[key] = recent
            raise HTTPException(
                status_code=429,
                detail="Too many QR login requests. Try again later.",
            )
        recent.append(now)
        buckets[key] = recent

    def check_create_rate_limit(self, client_ip: str) -> None:
        self._check_rate_bucket(self._create_hits, client_ip, self.CREATE_RATE_LIMIT)

    def check_claim_rate_limit(self, client_ip: str) -> None:
        self._check_rate_bucket(self._claim_hits, client_ip, self.CLAIM_RATE_LIMIT)

    def prune(self) -> None:
        now = time.time()
        for tok in [k for k, sess in self._sessions.items() if sess.expires_at <= now]:
            self._sessions.pop(tok, None)
        if len(self._sessions) > self.MAX_SESSIONS:
            oldest = sorted(self._sessions.items(), key=lambda kv: kv[1].created_at)
            for tok, _ in oldest[: len(self._sessions) - self.MAX_SESSIONS]:
                self._sessions.pop(tok, None)

    def create_session(
        self,
        label: str = "",
        client_ip: str = "",
        ttl_seconds: float = DEFAULT_TTL,
    ) -> DirectQrLoginSession:
        self.prune()
        now = time.time()
        ttl = max(30.0, min(300.0, float(ttl_seconds)))
        sess = DirectQrLoginSession(
            token=f"dqr_{secrets.token_urlsafe(24)}",
            poll_secret=f"dqs_{secrets.token_urlsafe(24)}",
            label=str(label or "").strip()[:80],
            client_ip=str(client_ip or "").strip()[:64],
            status="pending",
            created_at=now,
            expires_at=now + ttl,
        )
        self._sessions[sess.token] = sess
        return sess

    def get_session(self, token: str) -> Optional[DirectQrLoginSession]:
        self.prune()
        return self._sessions.get(str(token or "").strip())

    def approve_session(self, token: str) -> Optional[DirectQrLoginSession]:
        self.prune()
        sess = self._sessions.get(str(token or "").strip())
        if not sess or sess.status != "pending":
            return None
        sess.status = "approved"
        return sess

    def claim_session(
        self,
        token: str,
        poll_secret: str,
    ) -> Tuple[str, Optional[DirectQrLoginSession]]:
        self.prune()
        key = str(token or "").strip()
        sess = self._sessions.get(key)
        if not sess:
            return "expired", None
        candidate = str(poll_secret or "").strip()
        if not candidate or not hmac.compare_digest(sess.poll_secret, candidate):
            return "forbidden", None
        if sess.status == "pending":
            return "pending", sess
        if sess.status == "approved":
            self._sessions.pop(key, None)
            return "approved", sess
        return "expired", None

    def clear(self) -> None:
        self._sessions.clear()
        self._create_hits.clear()
        self._claim_hits.clear()
