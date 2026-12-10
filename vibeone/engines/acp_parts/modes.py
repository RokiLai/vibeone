"""AGY ACP execution modes, virtual `full-access` mapping, and auto-approval helpers."""

import time
from typing import Any, Dict, List, Optional

from ... import config
from ..base import SessionRuntime

logger = config.logger

AGY_FULL_ACCESS_MODE_ID = "full-access"
AGY_FULL_ACCESS_MODE_NAME = "full-access (完全权限)"


class ACPModesMixin:
    """Manages AGY execution modes, per-profile preference persistence, and full-access auto-approval."""

    @staticmethod
    def _is_full_access_mode(mode_id: Optional[str]) -> bool:
        return str(mode_id or "").strip().lower() == AGY_FULL_ACCESS_MODE_ID

    def _is_native_full_access_supported(self) -> bool:
        native = getattr(self, "_native_available_modes", None) or []
        return any(
            isinstance(m, dict) and self._is_full_access_mode(m.get("id"))
            for m in native
        )

    def _merge_available_modes(self, raw_modes: Any) -> List[Dict[str, Any]]:
        if not isinstance(raw_modes, list):
            return list(self.available_modes)
        native = [
            dict(m)
            for m in raw_modes
            if isinstance(m, dict) and str(m.get("id") or "").strip()
        ]
        if not native:
            return list(self.available_modes)
        self._native_available_modes = [dict(m) for m in native]
        merged = [dict(m) for m in native]
        if not any(self._is_full_access_mode(m.get("id")) for m in merged):
            entry = {"id": AGY_FULL_ACCESS_MODE_ID, "name": AGY_FULL_ACCESS_MODE_NAME}
            auto_idx = next(
                (i for i, m in enumerate(merged) if str(m.get("id") or "").strip().lower() == "auto"),
                -1,
            )
            if auto_idx >= 0:
                merged.insert(auto_idx + 1, entry)
            else:
                merged.append(entry)
        return merged

    def _resolve_underlying_acp_mode_id(self) -> str:
        native = getattr(self, "_native_available_modes", None) or [
            m
            for m in self.available_modes
            if isinstance(m, dict) and not self._is_full_access_mode(m.get("id"))
        ]
        for group in (("auto",), ("accept-edits", "accept_edits"), ("default",)):
            for m in native:
                mid = str(m.get("id") or "").strip()
                if mid.lower() in group:
                    return mid
        for m in native:
            mid = str(m.get("id") or "").strip()
            if mid and mid.lower() != "plan":
                return mid
        return "auto"

    def _resolve_acp_wire_mode_id(self, mode_id: str) -> str:
        mid = str(mode_id or "").strip()
        if self._is_full_access_mode(mid) and not self._is_native_full_access_supported():
            return self._resolve_underlying_acp_mode_id()
        return mid

    def _get_preferred_agy_mode(self) -> str:
        m = self.store.get_meta("preferred_modes_by_profile", {})
        if isinstance(m, dict):
            val = str(m.get(self.current_profile) or "").strip()
            if val:
                return val
        return config.VIBEONE_DEFAULT_MODE

    def _set_preferred_agy_mode(self, mode_id: str) -> None:
        mid = str(mode_id or "").strip()
        # Do not persist ephemeral plan mode so new sessions never default to read-only plan mode.
        if not mid or mid.lower() == "plan":
            return
        m = self.store.get_meta("preferred_modes_by_profile", {})
        if not isinstance(m, dict):
            m = {}
        m[self.current_profile] = mid
        self.store.set_meta("preferred_modes_by_profile", m)

    def _resolve_default_mode_id(self) -> str:
        want = self._get_preferred_agy_mode()
        if self._is_full_access_mode(want):
            return AGY_FULL_ACCESS_MODE_ID
        want_low = want.lower()
        for m in self.available_modes:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            name = str(m.get("name") or "").strip()
            if mid.lower() == want_low or name.lower() == want_low:
                return mid or want
        return want

    async def _restore_acp_mode(
        self, sid: str, target_mode: str, rt: Optional[SessionRuntime] = None
    ) -> None:
        mode_id = str(target_mode or "").strip()
        if not sid or not mode_id:
            return
        wire_mode = self._resolve_acp_wire_mode_id(mode_id)
        current_wire = (rt.acp_mode or rt.current_mode) if rt else ""
        if wire_mode and current_wire != wire_mode:
            await self._send_request(
                "session/set_mode",
                {"sessionId": sid, "modeId": wire_mode},
                timeout=10.0,
            )
        if rt:
            rt.acp_mode = wire_mode or rt.acp_mode
            rt.current_mode = mode_id
        else:
            self._fallback_mode = mode_id

    async def _apply_default_mode(self, rt: Optional[SessionRuntime] = None) -> None:
        target = rt or self._active_runtime()
        if not target or not target.session_id:
            return
        target_mode = self._resolve_default_mode_id()
        if not target_mode:
            return
        if target.current_mode == target_mode and (
            not self._is_full_access_mode(target_mode)
            or target.acp_mode == self._resolve_acp_wire_mode_id(target_mode)
        ):
            return
        try:
            await self._restore_acp_mode(target.session_id, target_mode, rt=target)
            logger.info(
                "Applied default ACP mode: %s (wire=%s, session=%s)",
                target_mode,
                target.acp_mode,
                target.session_id,
            )
        except Exception as exc:
            logger.warning("Could not apply default mode %s: %s", target_mode, exc)

    @staticmethod
    def _select_auto_approve_option_id(options: List[Dict[str, Any]]) -> Optional[str]:
        valid = [
            o
            for o in (options or [])
            if isinstance(o, dict) and str(o.get("optionId") or "").strip()
        ]
        # Prefer one-shot approvals so switching away from full-access leaves no permanent rules.
        for o in valid:
            if str(o.get("kind") or "").strip() == "allow_once":
                return str(o["optionId"]).strip()
        for o in valid:
            kind = str(o.get("kind") or "").strip()
            if kind.startswith("allow") and kind != "allow_always":
                return str(o["optionId"]).strip()
        for o in valid:
            oid = str(o.get("optionId") or "").strip()
            if oid.lower() in {"allow", "allow_once", "approve", "yes"}:
                return oid
        for o in valid:
            if str(o.get("kind") or "").strip() == "allow_always":
                return str(o["optionId"]).strip()
        return None

    def _is_session_full_access(self, sid: str) -> bool:
        if sid and sid in self._btw_sessions:
            return False
        rt = self._runtimes.get(sid) if sid else None
        mode_id = rt.current_mode if rt else self._fallback_mode
        return self._is_full_access_mode(mode_id)

    async def _try_auto_approve_permission(
        self,
        req_id: Any,
        sid: str,
        tool_call: Dict[str, Any],
        options: List[Dict[str, Any]],
    ) -> bool:
        if not self._is_session_full_access(sid):
            return False
        option_id = self._select_auto_approve_option_id(options)
        if not option_id:
            return False
        if sid and sid in self._runtimes:
            self._runtimes[sid].last_activity_ts = time.time()
        await self._write_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"outcome": {"outcome": "selected", "optionId": option_id}},
            }
        )
        logger.info(
            "Auto-approved permission in full-access mode (id=%s, sid=%s, option=%s): %s",
            req_id,
            sid[:8] if sid else "-",
            option_id,
            tool_call.get("title") or tool_call.get("name") or "tool",
        )
        return True

    async def _auto_approve_pending_permissions(self, sid: str) -> int:
        rt = self._runtimes.get(sid) if sid else None
        if rt:
            items = list(rt.pending_permissions.items())
        elif not sid:
            items = list(self._fallback_permissions.items())
        else:
            items = []
        approved = 0
        for key, perm in items:
            option_id = self._select_auto_approve_option_id(perm.get("options") or [])
            if option_id and await self.respond_permission(key, option_id, cancelled=False):
                approved += 1
        return approved

    def _handle_server_mode_update(
        self, rt: Optional[SessionRuntime], raw_mode_id: Optional[str]
    ) -> bool:
        mid = str(raw_mode_id or "").strip()
        if not mid or not rt:
            return False
        rt.acp_mode = mid
        if self._is_full_access_mode(rt.current_mode) and not self._is_native_full_access_supported():
            if mid.lower() == "plan":
                rt.current_mode = mid
                return True
            return False
        if mid != rt.current_mode:
            rt.current_mode = mid
            return True
        return False
