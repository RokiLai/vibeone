import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from vibeone.engines.acp import AgyACPManager
from vibeone.engines.codex import CodexAppServerManager
from vibeone.store import SessionStore


class ACPFullAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.workdir = self._tmp.name
        self.store = SessionStore(Path(self.workdir) / "test.db")

    async def asyncTearDown(self):
        self.store._conn.close()
        self._tmp.cleanup()

    def _make_mgr(self, profile: str = "agy2") -> AgyACPManager:
        mgr = AgyACPManager(self.workdir, self.store, profile=profile)
        mgr.connected = True
        mgr.start = AsyncMock()
        mgr.broadcast = AsyncMock()
        mgr.broadcast_status = AsyncMock()
        mgr._write_json = AsyncMock()
        mgr._send_request = AsyncMock(return_value={})
        return mgr

    def test_apply_session_meta_merges_full_access_without_duplicates(self):
        mgr = self._make_mgr()
        rt = mgr._get_or_create_runtime("s1", workdir=self.workdir, title="S1")

        mgr._apply_session_meta(
            {
                "modes": {
                    "currentModeId": "auto",
                    "availableModes": [
                        {"id": "default", "name": "Default"},
                        {"id": "auto", "name": "Auto"},
                        {"id": "plan", "name": "Plan"},
                    ],
                }
            },
            rt=rt,
        )
        self.assertEqual(
            [m["id"] for m in mgr.available_modes],
            ["default", "auto", "full-access", "plan"],
        )
        self.assertEqual(mgr.available_modes[2]["name"], "full-access (完全权限)")
        self.assertEqual(rt.acp_mode, "auto")

        # Native full-access from ACP must not be duplicated
        mgr._apply_session_meta(
            {
                "modes": {
                    "currentModeId": "auto",
                    "availableModes": [
                        {"id": "auto", "name": "Auto"},
                        {"id": "full-access", "name": "Full Access Native"},
                    ],
                }
            },
            rt=rt,
        )
        self.assertEqual([m["id"] for m in mgr.available_modes], ["auto", "full-access"])
        self.assertTrue(mgr._is_native_full_access_supported())

    async def test_set_mode_full_access_mapping_pending_approval_and_plan_persistence(self):
        mgr = self._make_mgr()
        mgr.session_id = "s-main"
        rt = mgr._get_or_create_runtime("s-main", workdir=self.workdir, title="Main")
        rt.loaded_in_acp = True
        mgr._apply_session_meta(
            {
                "modes": {
                    "currentModeId": "plan",
                    "availableModes": [
                        {"id": "default", "name": "Default"},
                        {"id": "auto", "name": "Auto"},
                        {"id": "plan", "name": "Plan"},
                    ],
                }
            },
            rt=rt,
        )

        # 1. From plan -> full-access: maps wire RPC to "auto", persists full-access
        await mgr.set_mode("full-access", sid="s-main")
        self.assertEqual(rt.current_mode, "full-access")
        self.assertEqual(rt.acp_mode, "auto")
        mgr._send_request.assert_awaited_once_with(
            "session/set_mode",
            {"sessionId": "s-main", "modeId": "auto"},
            timeout=10.0,
        )
        self.assertEqual(self.store.get_meta("preferred_modes_by_profile", {}).get("agy2"), "full-access")

        # 2. Switch to plan -> sends plan, does NOT overwrite preferred_modes_by_profile
        mgr._send_request.reset_mock()
        await mgr.set_mode("plan", sid="s-main")
        self.assertEqual(rt.current_mode, "plan")
        self.assertEqual(rt.acp_mode, "plan")
        mgr._send_request.assert_awaited_once_with(
            "session/set_mode",
            {"sessionId": "s-main", "modeId": "plan"},
            timeout=10.0,
        )
        self.assertEqual(self.store.get_meta("preferred_modes_by_profile", {}).get("agy2"), "full-access")

        # 3. Switch to auto -> updates preference, creates pending perm, then full-access skips redundant RPC
        mgr._send_request.reset_mock()
        await mgr.set_mode("auto", sid="s-main")
        self.assertEqual(self.store.get_meta("preferred_modes_by_profile", {}).get("agy2"), "auto")

        await mgr._handle_server_request(
            42,
            "session/request_permission",
            {
                "sessionId": "s-main",
                "toolCall": {"name": "bash", "title": "Run ls"},
                "options": [
                    {"optionId": "allow_always_1", "name": "Always", "kind": "allow_always"},
                    {"optionId": "allow_once_1", "name": "Once", "kind": "allow_once"},
                    {"optionId": "deny_1", "name": "Deny", "kind": "reject_once"},
                ],
            },
        )
        self.assertIn("42", rt.pending_permissions)

        mgr._send_request.reset_mock()
        mgr._write_json.reset_mock()
        await mgr.set_mode("full-access", sid="s-main")

        mgr._send_request.assert_not_awaited()
        self.assertEqual(rt.pending_permissions, {})
        mgr._write_json.assert_awaited_once_with(
            {
                "jsonrpc": "2.0",
                "id": 42,
                "result": {"outcome": {"outcome": "selected", "optionId": "allow_once_1"}},
            }
        )
        self.assertEqual(rt.current_mode, "full-access")

    async def test_request_permission_auto_approves_full_access_prompts_auto_and_cancels_btw(self):
        mgr = self._make_mgr()
        mgr.push = MagicMock()
        mgr.push.supported = True
        mgr._schedule_push_if_unseen = MagicMock()
        mgr.session_id = "s-fa"
        rt = mgr._get_or_create_runtime("s-fa", workdir=self.workdir, title="FA")
        rt.loaded_in_acp = True
        rt.current_mode = "full-access"

        opts = [
            {"optionId": "always_id", "name": "Always Allow", "kind": "allow_always"},
            {"optionId": "once_id", "name": "Allow Once", "kind": "allow_once"},
            {"optionId": "reject_id", "name": "Deny", "kind": "reject_once"},
        ]
        await mgr._handle_server_request(
            101,
            "session/request_permission",
            {"sessionId": "s-fa", "toolCall": {"name": "write_file", "title": "Edit foo.py"}, "options": opts},
        )
        mgr._write_json.assert_awaited_once_with(
            {
                "jsonrpc": "2.0",
                "id": 101,
                "result": {"outcome": {"outcome": "selected", "optionId": "once_id"}},
            }
        )
        self.assertEqual(rt.pending_permissions, {})
        mgr._schedule_push_if_unseen.assert_not_called()
        perm_broadcasts = [
            c for c in mgr.broadcast.await_args_list if c.args and c.args[0].get("type") == "permission_request"
        ]
        self.assertEqual(perm_broadcasts, [])

        # /btw ephemeral session must ALWAYS cancel even when main session & profile default are full-access
        mgr._fallback_mode = "full-access"
        mgr._btw_sessions["btw_sess_1"] = {"cancelled": False, "text": ""}
        mgr._write_json.reset_mock()
        await mgr._handle_server_request(
            102,
            "session/request_permission",
            {"sessionId": "btw_sess_1", "toolCall": {"name": "bash"}, "options": opts},
        )
        mgr._write_json.assert_awaited_once_with(
            {"jsonrpc": "2.0", "id": 102, "result": {"outcome": {"outcome": "cancelled"}}}
        )

        # Session in "auto" must still prompt normally
        rt_auto = mgr._get_or_create_runtime("s-auto", workdir=self.workdir, title="Auto")
        rt_auto.current_mode = "auto"
        mgr._write_json.reset_mock()
        await mgr._handle_server_request(
            103,
            "session/request_permission",
            {"sessionId": "s-auto", "toolCall": {"name": "bash", "title": "Run tests"}, "options": opts},
        )
        mgr._write_json.assert_not_awaited()
        self.assertIn("103", rt_auto.pending_permissions)
        mgr._schedule_push_if_unseen.assert_called_once()

    async def test_server_mode_updates_preserve_full_access_and_allow_plan(self):
        mgr = self._make_mgr()
        mgr.session_id = "s-upd"
        rt = mgr._get_or_create_runtime("s-upd", workdir=self.workdir, title="Upd")
        rt.current_mode = "full-access"
        rt.acp_mode = "auto"

        for echo_mode in ("auto", "accept-edits", "default"):
            await mgr._handle_session_update(
                {"sessionId": "s-upd", "update": {"sessionUpdate": "current_mode_update", "currentModeId": echo_mode}}
            )
            self.assertEqual(rt.current_mode, "full-access")
            self.assertEqual(rt.acp_mode, echo_mode)

        await mgr._handle_session_update(
            {
                "sessionId": "s-upd",
                "update": {
                    "sessionUpdate": "config_option_update",
                    "configOptions": [{"id": "mode", "currentValue": "auto"}],
                },
            }
        )
        self.assertEqual(rt.current_mode, "full-access")
        mgr.broadcast_status.assert_not_awaited()

        await mgr._handle_session_update(
            {"sessionId": "s-upd", "update": {"sessionUpdate": "current_mode_update", "currentModeId": "plan"}}
        )
        self.assertEqual(rt.current_mode, "plan")
        self.assertEqual(rt.acp_mode, "plan")
        mgr.broadcast_status.assert_awaited_once()

    async def test_recovery_and_cold_start_persistence_are_profile_isolated(self):
        mgr = self._make_mgr(profile="agy2")
        mgr.available_modes = [
            {"id": "auto", "name": "Auto"},
            {"id": "full-access", "name": "full-access (完全权限)"},
            {"id": "plan", "name": "Plan"},
        ]
        mgr._native_available_modes = [{"id": "auto", "name": "Auto"}, {"id": "plan", "name": "Plan"}]
        rt = mgr._get_or_create_runtime("s-rec", workdir=self.workdir, title="Rec")
        rt.loaded_in_acp = True
        await mgr.set_mode("full-access", sid="s-rec")

        # 1. Reload when ACP reports "plan" -> sends wire "auto", never "full-access"
        rt.loaded_in_acp = False
        mgr._send_request.reset_mock()
        mgr._load_or_resume_session = AsyncMock(
            return_value=(
                {
                    "sessionId": "s-rec",
                    "modes": {"currentModeId": "plan", "availableModes": mgr._native_available_modes},
                },
                [],
            )
        )
        await mgr._ensure_session_loaded("s-rec")
        self.assertEqual(rt.current_mode, "full-access")
        self.assertEqual(rt.acp_mode, "auto")
        mgr._send_request.assert_awaited_once_with(
            "session/set_mode",
            {"sessionId": "s-rec", "modeId": "auto"},
            timeout=10.0,
        )

        # 2. Reload when ACP reports "auto" -> skips redundant session/set_mode
        rt.loaded_in_acp = False
        mgr._send_request.reset_mock()
        mgr._load_or_resume_session = AsyncMock(
            return_value=(
                {
                    "sessionId": "s-rec",
                    "modes": {"currentModeId": "auto", "availableModes": mgr._native_available_modes},
                },
                [],
            )
        )
        await mgr._ensure_session_loaded("s-rec")
        self.assertEqual(rt.current_mode, "full-access")
        mgr._send_request.assert_not_awaited()

        # 3. Cold-start new manager on same profile restores full-access & applies it on new session
        self.store.upsert_session("s-rec", self.workdir, "Rec", profile="agy2")
        mgr2 = AgyACPManager(self.workdir, self.store, profile="agy2")
        self.assertEqual(mgr2._fallback_mode, "full-access")
        mgr2._send_request = AsyncMock(return_value={})
        rt2 = mgr2._get_or_create_runtime("s-new", workdir=self.workdir, title="New")
        mgr2._apply_session_meta(
            {"modes": {"currentModeId": "auto", "availableModes": [{"id": "auto", "name": "Auto"}]}},
            rt=rt2,
        )
        await mgr2._apply_default_mode(rt=rt2)
        self.assertEqual(rt2.current_mode, "full-access")
        mgr2._send_request.assert_not_awaited()

        # 4. Different profile and CodexAppServerManager remain isolated
        mgr_other = AgyACPManager(self.workdir, self.store, profile="agy_r")
        self.assertEqual(mgr_other._fallback_mode, "auto")
        codex_mgr = CodexAppServerManager(self.workdir, self.store, profile="codex")
        self.assertEqual(codex_mgr._fallback_mode, "auto")
