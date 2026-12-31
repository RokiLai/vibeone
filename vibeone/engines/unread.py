"""Persistent per-profile, per-session unread message counter mixin."""

from typing import Any, Dict, Iterable, Optional

from .. import config

UNREAD_META_KEY = "unread_sessions_by_profile"
MAX_UNREAD_SESSIONS_PER_PROFILE = 300


class EngineUnreadMixin:
    """Tracks unread assistant/background replies per (profile, session_id) in SQLite meta."""

    def _get_all_unread_map(self) -> Dict[str, Dict[str, int]]:
        raw = self.store.get_meta(UNREAD_META_KEY, {})
        if not isinstance(raw, dict):
            return {}
        out: Dict[str, Dict[str, int]] = {}
        for prof, entries in raw.items():
            if not isinstance(prof, str) or not prof.strip() or not isinstance(entries, dict):
                continue
            cleaned: Dict[str, int] = {}
            for sid, cnt in entries.items():
                clean_sid = str(sid or "").strip()
                if not clean_sid:
                    continue
                try:
                    n = int(cnt)
                except (TypeError, ValueError):
                    continue
                if n > 0:
                    cleaned[clean_sid] = n
            if cleaned:
                out[prof] = cleaned
        return out

    def _save_all_unread_map(self, data: Dict[str, Dict[str, int]]) -> None:
        cleaned_all: Dict[str, Dict[str, int]] = {}
        for prof, entries in data.items():
            if not isinstance(prof, str) or not prof.strip() or not isinstance(entries, dict):
                continue
            cleaned: Dict[str, int] = {}
            for sid, cnt in entries.items():
                clean_sid = str(sid or "").strip()
                if not clean_sid:
                    continue
                try:
                    n = int(cnt)
                except (TypeError, ValueError):
                    continue
                if n > 0:
                    cleaned[clean_sid] = min(n, 999)
            if len(cleaned) > MAX_UNREAD_SESSIONS_PER_PROFILE:
                for old_sid in list(cleaned.keys())[:-MAX_UNREAD_SESSIONS_PER_PROFILE]:
                    cleaned.pop(old_sid, None)
            if cleaned:
                cleaned_all[prof] = cleaned
        self.store.set_meta(UNREAD_META_KEY, cleaned_all)

    def _resolve_unread_profile(self, profile: Optional[str] = None) -> str:
        prof = str(profile or getattr(self, "current_profile", "") or "").strip()
        return prof or config.DEFAULT_AGY_PROFILE

    def get_unread_map(self, profile: Optional[str] = None) -> Dict[str, int]:
        prof = self._resolve_unread_profile(profile)
        return dict(self._get_all_unread_map().get(prof, {}))

    def get_unread_count(self, sid: str, profile: Optional[str] = None) -> int:
        clean_sid = str(sid or "").strip()
        if not clean_sid:
            return 0
        return int(self.get_unread_map(profile).get(clean_sid, 0))

    def get_total_unread_summary(self) -> Dict[str, Any]:
        all_map = self._get_all_unread_map()
        by_profile: Dict[str, int] = {}
        total = 0
        for prof, entries in all_map.items():
            prof_total = sum(int(v) for v in entries.values() if int(v) > 0)
            if prof_total > 0:
                by_profile[prof] = prof_total
                total += prof_total
        return {
            "total_unread": total,
            "by_profile": by_profile,
        }

    def increment_unread(self, sid: str, delta: int = 1, profile: Optional[str] = None) -> int:
        clean_sid = str(sid or "").strip()
        if not clean_sid or delta <= 0:
            return 0
        prof = self._resolve_unread_profile(profile)
        all_map = self._get_all_unread_map()
        prof_map = all_map.setdefault(prof, {})
        next_val = min(int(prof_map.get(clean_sid, 0)) + int(delta), 999)
        prof_map[clean_sid] = next_val
        self._save_all_unread_map(all_map)
        return next_val

    def mark_session_read(self, sid: str, profile: Optional[str] = None) -> bool:
        clean_sid = str(sid or "").strip()
        if not clean_sid:
            return False
        prof = self._resolve_unread_profile(profile)
        all_map = self._get_all_unread_map()
        prof_map = all_map.get(prof)
        if not prof_map or clean_sid not in prof_map:
            return False
        prof_map.pop(clean_sid, None)
        if not prof_map:
            all_map.pop(prof, None)
        self._save_all_unread_map(all_map)
        return True

    def clear_sessions_unread(self, sids: Iterable[str], profile: Optional[str] = None) -> bool:
        clean_sids = {str(s or "").strip() for s in (sids or []) if str(s or "").strip()}
        if not clean_sids:
            return False
        prof = self._resolve_unread_profile(profile)
        all_map = self._get_all_unread_map()
        prof_map = all_map.get(prof)
        if not prof_map:
            return False
        changed = False
        for sid in clean_sids:
            if sid in prof_map:
                prof_map.pop(sid, None)
                changed = True
        if changed:
            if not prof_map:
                all_map.pop(prof, None)
            self._save_all_unread_map(all_map)
        return changed

    def _has_any_visible_viewer(self, sid: str) -> bool:
        if hasattr(self, "_has_visible_viewer_for"):
            return bool(self._has_visible_viewer_for(sid))
        if hasattr(self, "_has_visible_viewer"):
            return bool(self._has_visible_viewer(sid))
        return False

    def mark_unread_if_unseen(self, sid: str, delta: int = 1) -> bool:
        clean_sid = str(sid or "").strip()
        if not clean_sid:
            return False
        if self._has_any_visible_viewer(clean_sid):
            return False
        self.increment_unread(clean_sid, delta=delta)
        return True

    async def broadcast_unread_update(self) -> None:
        from ..relay_push import schedule_relay_device_summary
        schedule_relay_device_summary()
        if not hasattr(self, "broadcast"):
            return
        await self.broadcast(
            {"type": "unread_update", "data": self.get_total_unread_summary()},
            targets=list(self.clients),
        )
