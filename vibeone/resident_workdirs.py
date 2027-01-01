"""Per-profile directory exemptions from scheduled archival."""

import os

from . import config

KEY = "resident_workdirs_by_profile"


def paths(mgr):
    return set(mgr.store.get_meta(KEY, {}).get(mgr.current_profile, []))


async def configure(mgr, path, enabled):
    raw = path.strip()
    if not os.path.isabs(raw) or "\0" in raw:
        raise ValueError("Expected an absolute workspace path")
    cwd = mgr._canonical_workdir(raw)
    if config.is_general_workdir(cwd):
        raise ValueError("General chat is already exempt")
    async with mgr._session_lock:
        by_profile = mgr.store.get_meta(KEY, {})
        current = set(by_profile.get(mgr.current_profile, []))
        if (cwd in current) == enabled:
            return sorted(current)
        if enabled:
            current.add(cwd)
        else:
            current.remove(cwd)
        by_profile[mgr.current_profile] = sorted(current)
        mgr.store.set_meta(KEY, by_profile)
    await mgr.broadcast({"type": "sessions_changed"})
    return by_profile[mgr.current_profile]


def child_exemption(mgr):
    """A completed child can belong to another profile or a different directory."""
    by_profile = mgr.store.get_meta(KEY, {})

    def exempt(sid):
        rows = mgr.store._conn.execute(
            """SELECT profile, workdir FROM sessions WHERE session_id=?
               UNION ALL SELECT profile, workdir FROM archive_remote WHERE session_id=?""",
            (sid, sid),
        )
        return any(profile in by_profile and mgr._canonical_workdir(path) in by_profile[profile]
                   for profile, path in rows)

    return exempt if any(by_profile.values()) else None
