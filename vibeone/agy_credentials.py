"""Read agy account metadata independently of the CLI's storage settings."""

import json
from pathlib import Path
from typing import Any, Dict, Optional


def unified_path(legacy: Path) -> Path:
    return legacy.with_name(legacy.name + "-unified")


def read_file_auth(legacy: Path) -> Optional[Dict[str, Any]]:
    """None permits Keychain lookup. An invalid file must not revive an old login."""
    for path in (unified_path(legacy), legacy):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return {}
        if isinstance(data, dict) and isinstance(data.get("token"), dict):
            return data
        return {}
    return None
