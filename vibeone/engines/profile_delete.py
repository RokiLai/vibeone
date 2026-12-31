"""Account deletion & hidden default-profile persistence for ProfileManagerPool."""

from typing import Any, Dict, List, Optional, Set

from .. import config, quota

logger = config.logger

HIDDEN_PROFILES_META_KEY = "hidden_profiles"


def hidden_profile_keys(profile: str) -> Set[str]:
    p = str(profile or "").strip()
    if p in ("agy", "default"):
        return {"agy", "default"}
    return {p} if p else set()


def get_hidden_profiles(store: Any) -> Set[str]:
    raw = store.get_meta(HIDDEN_PROFILES_META_KEY, []) if store is not None else []
    if not isinstance(raw, list):
        return set()
    return {str(item).strip() for item in raw if str(item).strip()}


def hide_profile(store: Any, profile: str) -> None:
    if store is None:
        return
    hidden = get_hidden_profiles(store)
    keys = hidden_profile_keys(profile)
    if not keys or keys.issubset(hidden):
        return
    store.set_meta(HIDDEN_PROFILES_META_KEY, sorted(hidden | keys))


def unhide_profile(store: Any, profile: str) -> None:
    if store is None:
        return
    hidden = get_hidden_profiles(store)
    keys = hidden_profile_keys(profile)
    if not (hidden & keys):
        return
    store.set_meta(HIDDEN_PROFILES_META_KEY, sorted(hidden - keys))


def _has_isolated_dir(profile: str) -> bool:
    p = str(profile or "").strip()
    if not p or not config._is_valid_profile_name(p):
        return False
    return (config.AGY_PROFILES_DIR / p).is_dir() or (config.CODEX_PROFILES_DIR / p).is_dir()


def is_hidden_default_profile(store: Any, profile: str) -> bool:
    p = str(profile or "").strip()
    if not p or _has_isolated_dir(p):
        return False
    return p in get_hidden_profiles(store)


def list_visible_profiles(
    store: Any,
    current_profile: Optional[str] = None,
) -> List[Dict[str, Any]]:
    hidden = get_hidden_profiles(store)
    profiles = config.list_agy_profiles(current_profile)
    if not hidden:
        return profiles
    return [
        p for p in profiles
        if p.get("isolated", True) or p.get("name") not in hidden
    ]


async def delete_profile_from_pool(
    pool: Any,
    profile: str,
    *,
    force: bool = False,
) -> Dict[str, Any]:
    profile = str(profile or "").strip()
    if not profile:
        raise ValueError("缺少账号名称")
    if config.is_muse_profile(profile):
        raise ValueError(f"账号「{profile}」不存在或不支持删除")

    is_isolated = False
    try:
        config.resolve_deletable_profile_dir(profile)
        is_isolated = True
    except ValueError:
        visible = {p["name"] for p in list_visible_profiles(pool.store, pool.current_profile)}
        if profile not in ("agy", "default", config.CODEX_PROFILE_NAME) or profile not in visible:
            raise ValueError(f"账号「{profile}」不存在或不支持删除")

    deleted_keys = {profile} if is_isolated else hidden_profile_keys(profile)
    for key in deleted_keys:
        prewarm = pool._prewarm_tasks.pop(key, None)
        if prewarm is not None and not prewarm.done():
            prewarm.cancel()
            try:
                await prewarm
            except Exception:
                pass

    async with pool._get_profile_lock(profile):
        busy_count = 0
        running_managers = []
        for key in deleted_keys:
            mgr = pool._managers.get(key)
            if mgr is not None:
                busy_count += sum(1 for rt in mgr._runtimes.values() if rt.is_busy)
                running_managers.append((key, mgr))
        if busy_count > 0 and not force:
            return {
                "ok": False,
                "needs_confirm": True,
                "busy_count": busy_count,
                "profile": profile,
            }
        for key, mgr in running_managers:
            try:
                await mgr.stop()
            except Exception as exc:
                logger.warning("Stopping profile %s during delete failed: %s", key, exc)
            if pool._managers.get(key) is mgr:
                pool._managers.pop(key, None)

        if is_isolated:
            backend, deleted_dir = config.delete_profile_dir(profile)
            deleted_path = str(deleted_dir)
            mode = "dir"
        else:
            backend = "codex" if profile == config.CODEX_PROFILE_NAME else "agy"
            hide_profile(pool.store, profile)
            deleted_path = ""
            mode = "hide"

        quota.clear_quota_cache()
        was_current = pool.current_profile in deleted_keys
        next_profile = ""
        next_email = ""
        if was_current:
            remaining = list_visible_profiles(pool.store)
            next_info = next(
                (p for p in remaining if p.get("logged_in")),
                remaining[0] if remaining else None,
            )
            next_profile = str(next_info["name"]) if next_info else ""
            next_email = str(next_info.get("email") or "") if next_info else ""
            pool.current_profile = next_profile or "default"
            pool.store.set_meta("active_profile", next_profile)

        for view in pool._client_views.values():
            if view.get("profile") in deleted_keys:
                view["profile"] = pool.current_profile
                view["session_id"] = None

        logger.info("Deleted profile %s (backend=%s, mode=%s, dir=%s)", profile, backend, mode, deleted_path)
        return {
            "ok": True,
            "profile": profile,
            "backend": backend,
            "mode": mode,
            "deleted_path": deleted_path,
            "was_current": was_current,
            "current_profile": next_profile if was_current else pool.current_profile,
            "current_email": next_email if was_current else "",
        }
