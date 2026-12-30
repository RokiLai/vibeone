"""Profile discovery, path resolution, and binary lookup helpers for AGY & Codex."""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .agy_credentials import read_file_auth, unified_path
from .mcp_sync import sync_shared_agy_mcp_config, sync_shared_codex_mcp_config


def _cfg():
    from . import config

    return config


def _is_valid_profile_name(name: str) -> bool:
    return bool(name) and all(c.isalnum() or c in ("_", "-") for c in name)


def _detect_default_profile() -> str:
    cfg = _cfg()
    env_p = os.environ.get("AGY_PROFILE", "").strip()
    if env_p:
        return env_p
    explicit_bin = os.environ.get("AGY_BIN", "").strip()
    if explicit_bin:
        bin_name = Path(explicit_bin).name
        if bin_name and (cfg.AGY_PROFILES_DIR / bin_name).is_dir():
            return bin_name
    try:
        discovered = cfg.list_agy_profiles()
    except OSError:
        discovered = []
    for p in discovered:
        if p.get("logged_in"):
            return str(p["name"])
    if discovered:
        return str(discovered[0]["name"])
    return "default"


def get_prewarm_profiles(
    discovered_profiles: Optional[List[Dict[str, Any]]] = None,
) -> List[str]:
    """Return profile names to asynchronously start on server startup.

    By default (or when set to ``all``), scans all discovered logged-in profiles
    so every available engine starts asynchronously without primary/secondary distinction.
    """
    cfg = _cfg()
    raw = os.environ.get("VIBEONE_PREWARM_PROFILES")
    if raw is not None:
        cleaned = raw.strip()
        if not cleaned or cleaned.lower() in {"none", "off", "false", "0"}:
            return []
        if cleaned.lower() != "all":
            names = [part.strip() for part in cleaned.split(",") if part.strip()]
        else:
            profiles = cfg.list_agy_profiles() if discovered_profiles is None else discovered_profiles
            names = [p["name"] for p in profiles if p.get("logged_in")]
    else:
        profiles = cfg.list_agy_profiles() if discovered_profiles is None else discovered_profiles
        names = [p["name"] for p in profiles if p.get("logged_in")]
    seen = set()
    result: List[str] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            result.append(name)
    return result


def is_codex_profile(profile: Optional[str]) -> bool:
    cfg = _cfg()
    p = str(profile or "").strip()
    if not p:
        return False
    if p == cfg.CODEX_PROFILE_NAME:
        return True
    return _is_valid_profile_name(p) and (cfg.CODEX_PROFILES_DIR / p).is_dir()


def is_muse_profile(profile: Optional[str]) -> bool:
    return str(profile or "").strip() == _cfg().MUSE_PROFILE_NAME


def is_muse_enabled() -> bool:
    from .muse_store import is_muse_configured

    return is_muse_configured(_cfg().DB_PATH)


def _unwrap_native_codex_binary(bin_path: str) -> str:
    """If `bin_path` is the npm JS wrapper (`codex.js`), resolve the native Rust binary directly."""
    try:
        real = Path(bin_path).resolve()
        if real.suffix == ".js":
            pkg_root = real.parent.parent
            for rel in (
                "node_modules/@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin/codex",
                "node_modules/@openai/codex-darwin-x64/vendor/x86_64-apple-darwin/bin/codex",
                "node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex",
                "node_modules/@openai/codex-linux-arm64/vendor/aarch64-unknown-linux-musl/bin/codex",
                "vendor/aarch64-apple-darwin/bin/codex",
                "vendor/x86_64-apple-darwin/bin/codex",
                "vendor/x86_64-unknown-linux-musl/bin/codex",
                "vendor/aarch64-unknown-linux-musl/bin/codex",
            ):
                cand = pkg_root / rel
                if cand.is_file() and os.access(str(cand), os.X_OK):
                    return str(cand)
    except Exception:
        pass
    return bin_path


def resolve_codex_binary() -> Optional[str]:
    explicit = os.environ.get("CODEX_BIN", "").strip()
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return _unwrap_native_codex_binary(explicit)
    found = shutil.which("codex")
    if found:
        return _unwrap_native_codex_binary(found)
    for cand in ("/opt/homebrew/bin/codex", "/usr/local/bin/codex"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return _unwrap_native_codex_binary(cand)
    return None


def resolve_codex_home(profile: Optional[str] = None) -> Path:
    cfg = _cfg()
    p = str(profile or "").strip()
    if p and p != cfg.CODEX_PROFILE_NAME:
        if not _is_valid_profile_name(p):
            raise ValueError(f"非法 Codex 账号名称: {p}")
        return cfg.CODEX_PROFILES_DIR / p
    explicit = os.environ.get("CODEX_HOME", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return cfg.REAL_HOME / ".codex"


def ensure_codex_home(profile: Optional[str] = None) -> Path:
    cfg = _cfg()
    home = cfg.resolve_codex_home(profile)
    home.mkdir(parents=True, exist_ok=True)
    default_home = cfg.REAL_HOME / ".codex"
    if home != default_home:
        src_skills = default_home / "skills"
        dst_skills = home / "skills"
        if src_skills.exists() and not dst_skills.exists() and not dst_skills.is_symlink():
            try:
                dst_skills.symlink_to(src_skills)
            except OSError:
                pass
        sync_shared_codex_mcp_config(home, cfg.REAL_HOME, cfg.CODEX_PROFILES_DIR)
    return home


def _decode_jwt_payload(token: str) -> Dict[str, Any]:
    parts = str(token or "").split(".")
    if len(parts) < 2 or not parts[1]:
        return {}
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_codex_account_cache_key(codex_home: Optional[Path] = None) -> str:
    """Return a stable, non-sensitive per-account cache key for Codex model catalogs."""
    cfg = _cfg()
    home = Path(codex_home) if codex_home is not None else cfg.resolve_codex_home()
    env_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if env_key:
        return hashlib.sha256(f"apikey:{env_key}".encode("utf-8")).hexdigest()[:16]

    auth_file = home / "auth.json"
    try:
        if auth_file.is_file():
            data = json.loads(auth_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                file_key = str(data.get("OPENAI_API_KEY") or "").strip()
                if file_key:
                    return hashlib.sha256(f"apikey:{file_key}".encode("utf-8")).hexdigest()[:16]
                tokens = data.get("tokens") or {}
                if isinstance(tokens, dict):
                    acct_id = str(tokens.get("account_id") or "").strip()
                    if acct_id:
                        return hashlib.sha256(f"acct:{acct_id}".encode("utf-8")).hexdigest()[:16]
                    id_token = str(tokens.get("id_token") or "").strip()
                    if id_token:
                        claims = _decode_jwt_payload(id_token)
                        ident = str(claims.get("email") or claims.get("sub") or "").strip()
                        if ident:
                            return hashlib.sha256(f"jwt:{ident}".encode("utf-8")).hexdigest()[:16]
                    acc_tok = str(tokens.get("access_token") or "").strip()
                    if acc_tok:
                        return hashlib.sha256(f"tok:{acc_tok[:64]}".encode("utf-8")).hexdigest()[:16]
    except Exception:
        pass

    cache_file = home / "models_cache.json"
    try:
        if cache_file.is_file():
            cache_data = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cache_data, dict):
                ident = str(cache_data.get("identity") or "").strip()
                if ident:
                    return hashlib.sha256(f"ident:{ident}".encode("utf-8")).hexdigest()[:16]
    except Exception:
        pass

    return "default"


def _read_codex_auth_hint(profile: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    cfg = _cfg()
    p = str(profile or "").strip()
    is_default = not p or p == cfg.CODEX_PROFILE_NAME
    if is_default and os.environ.get("OPENAI_API_KEY", "").strip():
        return True, "API Key"
    auth_file = cfg.resolve_codex_home(profile) / "auth.json"
    try:
        if auth_file.is_file():
            data = json.loads(auth_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if data.get("OPENAI_API_KEY"):
                    return True, "API Key"
                tokens = data.get("tokens") or {}
                if isinstance(tokens, dict) and (tokens.get("access_token") or tokens.get("id_token")):
                    email: Optional[str] = None
                    id_token = str(tokens.get("id_token") or "").strip()
                    if id_token:
                        claims = _decode_jwt_payload(id_token)
                        email = str(claims.get("email") or "").strip() or None
                    return True, email
    except Exception:
        pass
    return (bool(cfg.resolve_codex_binary()) if is_default else False), None


def resolve_profile_home(profile: str) -> Path:
    cfg = _cfg()
    if cfg.is_muse_profile(profile):
        return Path(cfg.ensure_general_workdir())
    if cfg.is_codex_profile(profile):
        return cfg.REAL_HOME
    if profile == "default":
        return cfg.REAL_HOME
    if profile == "agy" and not (cfg.AGY_PROFILES_DIR / profile).is_dir():
        return cfg.REAL_HOME
    if not _is_valid_profile_name(profile):
        raise ValueError(f"非法账号名称: {profile}")
    p = cfg.AGY_PROFILES_DIR / profile
    if not p.is_dir():
        raise ValueError(f"账号配置目录不存在: {profile}")
    return p


def _sync_shared_agy_skills_config(home: Path) -> None:
    """Register REAL_HOME shared skill directories in an isolated agy profile's skills.json."""
    cfg = _cfg()
    shared_dirs = [
        str(p)
        for p in (cfg.REAL_HOME / ".gemini" / "config" / "skills", cfg.REAL_HOME / ".codex" / "skills")
        if p.is_dir()
    ]
    if not shared_dirs:
        return
    cfg_dir = home / ".gemini" / "config"
    cfg_file = cfg_dir / "skills.json"
    data: Dict[str, Any] = {}
    if cfg_file.exists():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(loaded, dict):
            return
        data = loaded
    entries = data.get("entries")
    if entries is None:
        entries = []
    elif not isinstance(entries, list):
        return
    existing_paths = {
        str(item.get("path")).strip()
        for item in entries
        if isinstance(item, dict) and item.get("path")
    }
    changed = not cfg_file.exists()
    for path_str in shared_dirs:
        if path_str not in existing_paths:
            entries.append({"path": path_str})
            existing_paths.add(path_str)
            changed = True
    if not changed:
        return
    data["entries"] = entries
    try:
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass


def ensure_profile_home(profile: str) -> Path:
    cfg = _cfg()
    home = cfg.resolve_profile_home(profile)
    (home / ".gemini").mkdir(parents=True, exist_ok=True)
    if home != cfg.REAL_HOME:
        for dot in (".ssh", ".gitconfig", ".zshrc", ".bashrc", ".local"):
            src = cfg.REAL_HOME / dot
            dst = home / dot
            if src.exists() and not dst.exists() and not dst.is_symlink():
                try:
                    dst.symlink_to(src)
                except OSError:
                    pass
        _sync_shared_agy_skills_config(home)
        sync_shared_agy_mcp_config(home, cfg.REAL_HOME, cfg.AGY_PROFILES_DIR)
    return home


def get_profile_token_file(profile: str) -> Path:
    cfg = _cfg()
    return cfg.resolve_profile_home(profile) / ".gemini/antigravity-cli/antigravity-oauth-token"


def read_agy_auth(profile: str) -> Dict[str, Any]:
    """Read existing credentials without copying, modifying, or logging secrets."""
    cfg = _cfg()
    home = cfg.resolve_profile_home(profile)
    tf = cfg.get_profile_token_file(profile)
    file_auth = read_file_auth(tf)
    if file_auth is not None:
        return file_auth
    try:
        if cfg.sys.platform == "darwin" and home == cfg.REAL_HOME and home == cfg.Path.home().resolve():
            result = cfg.subprocess.run(
                ["/usr/bin/security", "find-generic-password", "-s", "gemini", "-a", "antigravity", "-w"],
                capture_output=True, text=True, timeout=3, check=True,
            )
            raw = result.stdout.strip()
            prefix = "go-keyring-base64:"
            if raw.startswith(prefix):
                raw = base64.b64decode(raw[len(prefix):], validate=True).decode("utf-8")
            data = json.loads(raw)
        else:
            return {}
        return data if isinstance(data, dict) and isinstance(data.get("token"), dict) else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def list_agy_profiles(current_profile: Optional[str] = None) -> List[Dict[str, Any]]:
    cfg = _cfg()
    profiles: List[Dict[str, Any]] = []
    try:
        agy_entries = sorted(cfg.AGY_PROFILES_DIR.iterdir(), key=lambda x: x.name) if cfg.AGY_PROFILES_DIR.is_dir() else []
    except OSError:
        agy_entries = []
    for entry in agy_entries:
        if not entry.is_dir() or not _is_valid_profile_name(entry.name):
            continue
        tf = entry / ".gemini/antigravity-cli/antigravity-oauth-token"
        auth = read_file_auth(tf) or {}
        logged_in = bool((auth.get("token") or {}).get("access_token"))
        email = auth.get("id_token_email") or None
        profiles.append(
            {
                "name": entry.name,
                "backend": "agy",
                "email": email,
                "logged_in": logged_in,
                "is_current": entry.name == current_profile,
                "deletable": True,
            }
        )
    if not any(p["name"] == "agy" for p in profiles):
        auth = cfg.read_agy_auth("agy")
        if (auth.get("token") or {}).get("access_token"):
            # Linux sessions created before unified credential discovery use "default".
            legacy = cfg.get_profile_token_file("agy")
            keep_default = (cfg.sys.platform == "linux" and not legacy.is_file()
                            and unified_path(legacy).is_file()
                            and not any(p["name"] == "default" for p in profiles))
            profiles.append({
                "name": "default" if keep_default else "agy",
                "backend": "agy",
                "email": auth.get("id_token_email") or None,
                "logged_in": True,
                "is_current": current_profile in ("agy", "default"),
                "deletable": False,
            })
    if cfg.resolve_codex_binary() or current_profile == cfg.CODEX_PROFILE_NAME:
        codex_logged, codex_email = _read_codex_auth_hint(cfg.CODEX_PROFILE_NAME)
        profiles.append(
            {
                "name": cfg.CODEX_PROFILE_NAME,
                "backend": "codex",
                "email": codex_email,
                "logged_in": codex_logged,
                "is_current": current_profile == cfg.CODEX_PROFILE_NAME,
                "deletable": False,
            }
        )
    try:
        codex_entries = sorted(cfg.CODEX_PROFILES_DIR.iterdir(), key=lambda x: x.name) if cfg.CODEX_PROFILES_DIR.is_dir() else []
    except OSError:
        codex_entries = []
    for entry in codex_entries:
        if not entry.is_dir() or not _is_valid_profile_name(entry.name) or entry.name == cfg.CODEX_PROFILE_NAME:
            continue
        c_logged, c_email = _read_codex_auth_hint(entry.name)
        profiles.append(
            {
                "name": entry.name,
                "backend": "codex",
                "email": c_email,
                "logged_in": c_logged,
                "is_current": entry.name == current_profile,
                "deletable": True,
            }
        )
    if cfg.is_muse_enabled() or current_profile == cfg.MUSE_PROFILE_NAME:
        profiles.append(
            {
                "name": cfg.MUSE_PROFILE_NAME,
                "backend": "muse",
                "email": "Muse",
                "logged_in": True,
                "is_current": current_profile == cfg.MUSE_PROFILE_NAME,
                "deletable": False,
            }
        )
    return profiles


def resolve_deletable_profile_dir(profile: str) -> Tuple[str, Path]:
    cfg = _cfg()
    p = str(profile or "").strip()
    if not p or p in ("default", cfg.CODEX_PROFILE_NAME, cfg.MUSE_PROFILE_NAME) or not _is_valid_profile_name(p):
        raise ValueError(f"系统默认账号或非法名称不可删除: {p}")
    real_home = cfg.REAL_HOME.resolve()
    for backend, base_dir in (("codex", cfg.CODEX_PROFILES_DIR), ("agy", cfg.AGY_PROFILES_DIR)):
        cand = base_dir / p
        if cand.is_dir() and not cand.is_symlink():
            resolved = cand.resolve()
            if resolved != real_home and resolved.parent == base_dir.resolve():
                return backend, cand
    raise ValueError(f"账号「{p}」不支持删除或独立配置目录不存在")


def delete_profile_dir(profile: str) -> Tuple[str, Path]:
    backend, target_dir = resolve_deletable_profile_dir(profile)
    for child in list(target_dir.iterdir()):
        if child.is_symlink():
            child.unlink()
    shutil.rmtree(target_dir)
    return backend, target_dir


def resolve_agy_binary(for_profile: Optional[str] = None) -> str:
    cfg = _cfg()
    if for_profile:
        real_explicit = os.environ.get("AGY_REAL_BIN", "").strip()
        if real_explicit and os.path.isfile(real_explicit) and os.access(real_explicit, os.X_OK):
            return real_explicit
        real_local = str(cfg.REAL_HOME / ".local/bin/agy")
        if os.path.isfile(real_local) and os.access(real_local, os.X_OK):
            return real_local
        found = shutil.which("agy")
        if found:
            return found
    explicit = os.environ.get("AGY_BIN", "").strip()
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    found = shutil.which("agy")
    if found:
        return found
    fallback = str(cfg.REAL_HOME / ".local/bin/agy")
    if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
        return fallback
    raise RuntimeError(
        "Cannot locate `agy` binary. Set AGY_BIN or add ~/.local/bin to PATH."
    )
