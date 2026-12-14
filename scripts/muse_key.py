#!/usr/bin/env python3
"""Generate or rotate the Muse v1 API key (stores only SHA-256 hash in vibeone.db)."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibeone import config  # noqa: E402
from vibeone.muse_store import MuseStore, generate_api_key  # noqa: E402


def _read_device_id() -> str:
    try:
        if config.RELAY_IDENTITY_PATH.is_file():
            data = json.loads(config.RELAY_IDENTITY_PATH.read_text(encoding="utf-8"))
            return str(data.get("device_id") or "").strip()
    except Exception:
        pass
    return ""


def main() -> None:
    store = MuseStore(config.DB_PATH)
    raw_key, key_hash = generate_api_key()
    store.set_api_key_hash(key_hash)
    store.close()
    device_id = _read_device_id()
    public_origin = (config.VIBEONE_RELAY_PUBLIC_URL or "").rstrip("/")
    print("Muse API Key generated and SHA-256 hash saved to:", config.DB_PATH)
    if device_id and public_origin:
        print(f"Per-device Base URL: {public_origin}/api/muse/d/{device_id}/v1")
    print("API_KEY (copy once into Muse's secure link; never commit or share in chat):")
    print(raw_key)
    print("SHA256:", key_hash)


if __name__ == "__main__":
    main()
