"""Detect duplicate account identities and discard rejected credentials."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

from . import config
from .agy_credentials import unified_path

if TYPE_CHECKING:
    from .auth_flow import ProfileAuthFlow


def _identity(profile: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    backend = profile.get("backend")
    email = str(profile.get("email") or "").strip().lower()
    if profile.get("logged_in") and backend in ("agy", "codex") and email and email != "api key":
        return backend, email
    return None


def annotate_duplicate_profiles(profiles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Point later entries in each duplicate group to the first account."""
    first_by_identity: Dict[Tuple[str, str], str] = {}
    result = []
    for profile in profiles:
        key = _identity(profile)
        if key:
            first = first_by_identity.setdefault(key, profile["name"])
            if first != profile["name"]:
                profile = {**profile, "duplicate_of": first}
        result.append(profile)
    return result


def account_email(profile: str, backend: str) -> Optional[str]:
    if backend == "codex":
        logged_in, email = config._read_codex_auth_hint(profile)
        return email if logged_in else None
    auth = config.read_agy_auth(profile)
    return auth.get("id_token_email") if (auth.get("token") or {}).get("access_token") else None


def _duplicate_name(flow: ProfileAuthFlow, pending: Iterable[str]) -> Optional[str]:
    profile, backend = flow.profile, flow.backend
    key = _identity({"backend": backend, "email": account_email(profile, backend), "logged_in": True})
    if not key or key[1] == str(flow.previous_email or "").strip().lower():
        return None
    excluded = set(pending) | {profile}
    if backend == "agy" and profile in ("default", "agy"):
        if config.resolve_profile_home("default") == config.resolve_profile_home("agy"):
            excluded.update(("default", "agy"))
    for other in config.list_agy_profiles():
        if other["name"] not in excluded and _identity(other) == key:
            return other["name"]
    return None


def new_profile_directory(profile: str, backend: str, create_if_missing: bool) -> Optional[Path]:
    if not create_if_missing or profile in ("default", "agy", config.CODEX_PROFILE_NAME):
        return None
    if not config._is_valid_profile_name(profile):
        return None
    base = config.CODEX_PROFILES_DIR if backend == "codex" else config.AGY_PROFILES_DIR
    target = base / profile
    return target if not target.exists() and not target.is_symlink() else None


def _agy_files(profile: str) -> Tuple[Path, Path]:
    legacy = config.get_profile_token_file(profile)
    return unified_path(legacy), legacy


def _file_version(path: Path) -> Optional[Tuple[int, int, int]]:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns


def agy_credential_versions(profile: str) -> Dict[Path, Optional[Tuple[int, int, int]]]:
    return {path: _file_version(path) for path in _agy_files(profile)}


async def _run_logout(*command: str, env: Optional[Dict[str, str]] = None) -> None:
    proc = await asyncio.create_subprocess_exec(
        *command, env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        rc = await asyncio.wait_for(proc.wait(), timeout=10)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    if rc != 0:
        raise RuntimeError(f"Credential cleanup exited with code {rc}")


async def _discard_credentials(flow: ProfileAuthFlow) -> None:
    if flow.backend == "codex":
        binary = config.resolve_codex_binary()
        if not binary:
            raise RuntimeError("Codex CLI is unavailable for logout")
        home = config.resolve_codex_home(flow.profile)
        env = {**os.environ, "HOME": str(config.REAL_HOME), "CODEX_HOME": str(home)}
        await _run_logout(binary, "logout", env=env)
        return

    files = _agy_files(flow.profile)
    had_file_auth = any(path.is_file() for path in files)
    for path in files:
        version = _file_version(path)
        if version is not None and flow.agy_credential_versions.get(path) != version:
            path.unlink(missing_ok=True)
    if not had_file_auth:
        home = config.resolve_profile_home(flow.profile)
        if config.sys.platform == "darwin" and home == config.REAL_HOME == Path.home().resolve():
            await _run_logout("/usr/bin/security", "delete-generic-password", "-s", "gemini", "-a", "antigravity")


async def reject_duplicate_login(flow: ProfileAuthFlow, pending: Iterable[str]) -> bool:
    duplicate = _duplicate_name(flow, pending)
    if not duplicate:
        return False
    flow.discarding_credentials = True
    try:
        await _discard_credentials(flow)
        if flow.new_profile_dir is not None:
            backend, target = config.resolve_deletable_profile_dir(flow.profile)
            if backend == flow.backend and target == flow.new_profile_dir:
                config.delete_profile_dir(flow.profile)
    except (OSError, RuntimeError, ValueError, asyncio.TimeoutError) as exc:
        config.logger.warning("Could not discard duplicate login for %s: %s", flow.profile, exc)
    finally:
        flow.discarding_credentials = False
    flow.status = "failed"
    flow.error = flow.message = f"该邮箱已登录于账号 {duplicate}，请直接切换使用"
    flow.updated_at = time.time()
    return True


async def logout_before_login(binary: str, env: Dict[str, str], terminate: Callable[[asyncio.subprocess.Process], Awaitable[None]]) -> None:
    logout_proc = await asyncio.create_subprocess_exec(
        binary,
        "logout",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
    )
    try:
        await asyncio.wait_for(logout_proc.wait(), timeout=10.0)
    except asyncio.TimeoutError:
        await terminate(logout_proc)



def pending_new_profiles(flows: Iterable[ProfileAuthFlow]) -> Iterable[str]:
    for flow in flows:
        if flow.new_profile_dir and flow.status in ("starting", "awaiting_user", "submitting"):
            yield flow.profile


def prune_flows(flows: Dict[str, ProfileAuthFlow], limit: int) -> None:
    if len(flows) <= limit:
        return
    terminal = [
        f
        for f in flows.values()
        if f.status in ("succeeded", "failed", "cancelled")
    ]
    terminal.sort(key=lambda f: f.updated_at)
    for f in terminal[: max(0, len(flows) - limit)]:
        flows.pop(f.flow_id, None)


async def wait_for_cleanup(
    lock: Optional[asyncio.Lock], flows: Iterable[ProfileAuthFlow], profile: str
) -> None:
    if lock is not None and any(flow.profile == profile and flow.discarding_credentials for flow in flows):
        async with lock:
            pass
