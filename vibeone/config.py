import atexit
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration & Startup Validation
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("vibeone")

BASE_DIR = Path(__file__).resolve().parent.parent
UPLOADS_DIR = BASE_DIR / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
CODEX_MODEL_CACHE_DIR = BASE_DIR / ".cache" / "codex_models"
RELAY_IDENTITY_PATH = BASE_DIR / ".cache" / "relay_identity.json"
_DEFAULT_RELAY_URL = "wss://vibeone.rokilai.online"
_RAW_RELAY_URL = os.environ.get("VIBEONE_RELAY_URL")
if _RAW_RELAY_URL is None:
    VIBEONE_RELAY_URL = _DEFAULT_RELAY_URL
elif _RAW_RELAY_URL.strip().lower() in ("", "off", "none", "disabled", "false", "0"):
    VIBEONE_RELAY_URL = ""
else:
    VIBEONE_RELAY_URL = _RAW_RELAY_URL.strip()
VIBEONE_RELAY_PUBLIC_URL = (
    os.environ.get("VIBEONE_RELAY_PUBLIC_URL", "").strip()
    or "https://vibeone.rokilai.online"
)
VIBEONE_RELAY_DEVICE_ID = os.environ.get("VIBEONE_RELAY_DEVICE_ID", "").strip()
VIBEONE_RELAY_ACCESS_KEY = os.environ.get("VIBEONE_RELAY_ACCESS_KEY", "").strip()
VIBEONE_RELAY_PAIR_CODE = os.environ.get("VIBEONE_RELAY_PAIR_CODE", "").strip()
MUSE_PROFILE_NAME = "muse"
VIBEONE_MUSE_PUBLIC_BASE_URL = os.environ.get("VIBEONE_MUSE_PUBLIC_BASE_URL", "").strip()
LEGACY_DB_PATH = BASE_DIR / "agy_web.db"
_ENV_DB_PATH = os.environ.get("VIBEONE_DB_PATH", "").strip()
if _ENV_DB_PATH:
    DB_PATH = Path(_ENV_DB_PATH).expanduser()
elif "unittest" in sys.modules or "pytest" in sys.modules:
    _TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="vibeone-test-db-"))
    atexit.register(shutil.rmtree, _TEST_DB_DIR, True)
    DB_PATH = _TEST_DB_DIR / "vibeone.db"
else:
    DB_PATH = BASE_DIR / "vibeone.db"
RESTART_MARKER_FILE = BASE_DIR / ".restart_after_turn"
VIBEONE_LAUNCHD_LABEL = (
    os.environ.get("VIBEONE_LAUNCHD_LABEL", "").strip()
    or os.environ.get("AGY_LAUNCHD_LABEL", "").strip()
    or "local.vibeone"
)
AGY_LAUNCHD_LABEL = VIBEONE_LAUNCHD_LABEL
_deferred_restart_scheduled = False

def _load_or_create_internal_web_token() -> str:
    env_tok = (
        os.environ.get("VIBEONE_WEB_TOKEN", "").strip()
        or os.environ.get("AGY_WEB_TOKEN", "").strip()
    )
    if env_tok:
        return env_tok
    tok_path = BASE_DIR / ".cache" / "internal_web_token"
    if tok_path.is_file():
        saved = tok_path.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    generated = secrets.token_urlsafe(24)
    tok_path.parent.mkdir(parents=True, exist_ok=True)
    tok_path.write_text(generated + "\n", encoding="utf-8")
    try:
        os.chmod(tok_path, 0o600)
    except OSError:
        pass
    return generated


VIBEONE_WEB_TOKEN = _load_or_create_internal_web_token()
AGY_WEB_TOKEN = VIBEONE_WEB_TOKEN

VIBEONE_WORKDIR = os.path.abspath(
    os.environ.get("VIBEONE_WORKDIR") or os.environ.get("AGY_WORKDIR") or str(BASE_DIR)
)
AGY_WORKDIR = VIBEONE_WORKDIR
VIBEONE_DEFAULT_MODE = (
    os.environ.get("VIBEONE_DEFAULT_MODE", "").strip()
    or os.environ.get("AGY_DEFAULT_MODE", "").strip()
    or "auto"
)
AGY_DEFAULT_MODE = VIBEONE_DEFAULT_MODE
VIBEONE_VAPID_SUBJECT = (
    os.environ.get("VIBEONE_VAPID_SUBJECT", "").strip()
    or os.environ.get("AGY_VAPID_SUBJECT", "").strip()
    or "mailto:admin@example.com"
)
AGY_VAPID_SUBJECT = VIBEONE_VAPID_SUBJECT
AUTH_COOKIE_NAME = "vibeone_token"
LEGACY_AUTH_COOKIE_NAME = "agy_web_token"
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".heif", ".bmp"}
MAX_UPLOAD_BYTES = int(
    os.environ.get("VIBEONE_MAX_UPLOAD_BYTES")
    or os.environ.get("AGY_MAX_UPLOAD_BYTES")
    or str(25 * 1024 * 1024)
)


def _resolve_real_home() -> Path:
    raw = os.environ.get("USER_REAL_HOME") or os.path.expanduser("~")
    p = Path(raw).resolve()
    if p.parent.name == "profiles" and p.parent.parent.name == "agy":
        return p.parent.parent.parent.parent
    return p


REAL_HOME = _resolve_real_home()


def ensure_general_workdir() -> str:
    raw = (
        os.environ.get("VIBEONE_GENERAL_WORKDIR", "").strip()
        or str(REAL_HOME / ".vibeone" / "general")
    )
    path = Path(raw).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return str(path.resolve())


VIBEONE_GENERAL_WORKDIR = ensure_general_workdir()


def is_general_workdir(path: object) -> bool:
    raw = str(path or "").strip()
    if not raw:
        return False
    try:
        return os.path.realpath(os.path.abspath(raw)) == os.path.realpath(VIBEONE_GENERAL_WORKDIR)
    except OSError:
        return os.path.abspath(raw) == os.path.abspath(VIBEONE_GENERAL_WORKDIR)


AGY_PROFILES_DIR = Path(
    os.environ.get("AGY_PROFILES_DIR", str(REAL_HOME / ".config/agy/profiles"))
)
CODEX_PROFILE_NAME = "codex"
CODEX_PROFILES_DIR = REAL_HOME / ".config" / "codex" / "profiles"

from .mcp_sync import (  # noqa: E402
    sync_shared_agy_mcp_config,
    sync_shared_codex_mcp_config,
)
from .profile_config import (  # noqa: E402
    _decode_jwt_payload,
    _detect_default_profile,
    _is_valid_profile_name,
    _read_codex_auth_hint,
    _sync_shared_agy_skills_config,
    _unwrap_native_codex_binary,
    delete_profile_dir,
    ensure_codex_home,
    ensure_profile_home,
    get_codex_account_cache_key,
    get_prewarm_profiles,
    get_profile_token_file,
    is_codex_profile,
    is_muse_enabled,
    is_muse_profile,
    list_agy_profiles,
    read_agy_auth,
    resolve_agy_binary,
    resolve_codex_binary,
    resolve_codex_home,
    resolve_deletable_profile_dir,
    resolve_profile_home,
)

DEFAULT_AGY_PROFILE = _detect_default_profile()

_deferred_restart_hook = None


def register_deferred_restart_hook(hook) -> None:
    global _deferred_restart_hook
    _deferred_restart_hook = hook


def trigger_deferred_restart(push_task=None) -> bool:
    if _deferred_restart_hook is not None:
        return bool(_deferred_restart_hook(push_task=push_task))
    return False
