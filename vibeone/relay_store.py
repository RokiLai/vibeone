"""SQLite-backed authorized E2EE relay client registry and revocation store."""

import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List


class RelayClientStore:
    """Tracks paired relay clients and supports instant revocation on the host."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS relay_clients (
                    client_id TEXT PRIMARY KEY,
                    public_key_b64 TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    paired_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.commit()

    def authorize_or_check(
        self,
        client_id: str,
        public_key_b64: str,
        label: str = "",
        allow_new: bool = False,
    ) -> bool:
        """Validate an existing client or authorize a new one (only when allow_new=True)."""
        cid = str(client_id or "").strip()
        pub = str(public_key_b64 or "").strip()
        if not cid or not pub:
            return False
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT public_key_b64, revoked FROM relay_clients WHERE client_id = ?",
                (cid,),
            ).fetchone()
            if row is not None:
                if int(row["revoked"]):
                    return False
                if str(row["public_key_b64"]) != pub:
                    return False
                clean_label = str(label or "").strip()[:80]
                if clean_label:
                    conn.execute(
                        "UPDATE relay_clients SET last_seen_at = ?, label = CASE WHEN label = '' THEN ? ELSE label END WHERE client_id = ?",
                        (now, clean_label, cid),
                    )
                else:
                    conn.execute(
                        "UPDATE relay_clients SET last_seen_at = ? WHERE client_id = ?",
                        (now, cid),
                    )
                conn.commit()
                return True

            if not allow_new:
                return False

            conn.execute(
                """
                INSERT INTO relay_clients (client_id, public_key_b64, label, paired_at, last_seen_at, revoked)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (cid, pub, str(label or "").strip()[:80], now, now),
            )
            conn.commit()
            return True

    def list_clients(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT client_id, public_key_b64, label, paired_at, last_seen_at, revoked
                FROM relay_clients
                ORDER BY revoked ASC, last_seen_at DESC
                """
            ).fetchall()
        return [
            {
                "client_id": str(r["client_id"]),
                "public_key_b64": str(r["public_key_b64"]),
                "label": str(r["label"] or ""),
                "paired_at": float(r["paired_at"]),
                "last_seen_at": float(r["last_seen_at"]),
                "revoked": bool(r["revoked"]),
            }
            for r in rows
        ]

    def revoke_client(self, client_id: str) -> bool:
        cid = str(client_id or "").strip()
        if not cid:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE relay_clients SET revoked = 1 WHERE client_id = ?",
                (cid,),
            )
            conn.commit()
            return cur.rowcount > 0

    def revoke_all_clients(self) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE relay_clients SET revoked = 1 WHERE revoked = 0"
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def purge_revoked_clients(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM relay_clients WHERE revoked = 1")
            conn.commit()
            return int(cur.rowcount or 0)

    def unrevoke_client(self, client_id: str) -> bool:
        cid = str(client_id or "").strip()
        if not cid:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE relay_clients SET revoked = 0 WHERE client_id = ?",
                (cid,),
            )
            conn.commit()
            return cur.rowcount > 0
