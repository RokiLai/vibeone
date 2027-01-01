import asyncio
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from vibeone import auth_dedupe, config
from vibeone.agy_credentials import unified_path
from vibeone.auth_flow import ProfileAuthFlow, ProfileAuthFlowManager
from vibeone.routes.profiles import build_profiles_router


class AccountEmailIdentityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.agy = self.home / "agy-profiles"
        self.codex = self.home / "codex-profiles"
        self.pool = SimpleNamespace(reload_profile=AsyncMock(return_value={"email": "owner@example.test"}))
        self.manager = ProfileAuthFlowManager(self.pool)
        settings = patch.multiple(
            config, REAL_HOME=self.home, AGY_PROFILES_DIR=self.agy, CODEX_PROFILES_DIR=self.codex,
            resolve_codex_binary=Mock(return_value="codex"),
        )
        settings.start()
        self.addCleanup(settings.stop)

    def write_agy(self, profile, email, *, unified=True):
        if profile not in ("agy", "default"):
            (self.agy / profile).mkdir(parents=True, exist_ok=True)
        legacy = config.get_profile_token_file(profile)
        path = unified_path(legacy) if unified else legacy
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"token": {"access_token": "fixture"}, "id_token_email": email}))
        return path

    def write_codex(self, profile, email):
        home = self.codex / profile
        home.mkdir(parents=True)
        payload = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode()
        (home / "auth.json").write_text(json.dumps({"tokens": {"id_token": f"fixture.{payload}.fixture"}}))

    async def finish(self, profile, backend="agy", **kwargs):
        flow = ProfileAuthFlow("flow", profile, backend, **kwargs)
        await self.manager._finish_login_and_reload(flow)
        return flow

    async def test_new_agy_duplicate_is_rejected_and_directory_removed(self):
        existing = self.write_agy("agy", "Owner@example.test")
        (self.home / "work").mkdir()
        candidate = self.write_agy("extra", "  owner@EXAMPLE.test ")
        (self.agy / "extra" / "work").symlink_to(self.home / "work")
        flow = await self.finish("extra", new_profile_dir=self.agy / "extra")
        self.assertEqual(flow.status, "failed")
        self.assertEqual(flow.message, "该邮箱已登录于账号 agy，请直接切换使用")
        self.assertEqual(flow.error, flow.message)
        self.assertFalse(candidate.exists())
        self.assertFalse((self.agy / "extra").exists())
        self.assertTrue(existing.exists())
        self.assertTrue((self.home / "work").is_dir())
        self.pool.reload_profile.assert_not_awaited()

    async def test_existing_agy_profile_keeps_directory_and_unmodified_credentials(self):
        self.write_agy("owner", "owner@example.test")
        old_file = self.write_agy("extra", "old@example.test", unified=False)
        before = auth_dedupe.agy_credential_versions("extra")
        new_file = self.write_agy("extra", "owner@example.test")
        flow = await self.finish("extra", agy_credential_versions=before)
        self.assertEqual(flow.status, "failed")
        self.assertTrue(old_file.exists())
        self.assertFalse(new_file.exists())
        self.assertTrue((self.agy / "extra").is_dir())
        self.pool.reload_profile.assert_not_awaited()

    async def test_codex_duplicate_logs_out_only_the_target_home(self):
        self.write_codex("primary", "owner@example.test")
        self.write_codex("extra", "OWNER@example.test")
        with patch.object(auth_dedupe, "_run_logout", new_callable=AsyncMock) as logout:
            flow = await self.finish("extra", "codex", new_profile_dir=self.codex / "extra")
        self.assertEqual(flow.status, "failed")
        self.assertIn("primary", flow.error)
        logout.assert_awaited_once()
        self.assertEqual(logout.await_args.args, ("codex", "logout"))
        self.assertEqual(logout.await_args.kwargs["env"]["CODEX_HOME"], str(self.codex / "extra"))
        self.assertTrue((self.codex / "primary" / "auth.json").exists())
        self.assertFalse((self.codex / "extra").exists())
        self.pool.reload_profile.assert_not_awaited()

    async def test_same_email_across_backends_and_missing_email_are_allowed(self):
        self.write_agy("owner", "owner@example.test")
        self.write_codex("other", "owner@example.test")
        self.write_agy("unknown", " ")
        self.assertEqual((await self.finish("other", "codex")).status, "succeeded")
        self.assertEqual((await self.finish("unknown")).status, "succeeded")
        self.assertEqual(self.pool.reload_profile.await_count, 2)

    async def test_relogin_and_default_alias_are_allowed(self):
        self.write_agy("agy", "owner@example.test")
        self.assertEqual((await self.finish("default")).status, "succeeded")
        self.write_agy("already_duplicate", "owner@example.test")
        self.assertEqual(
            (await self.finish("agy", previous_email="OWNER@example.test")).status, "succeeded"
        )
        self.assertEqual(self.pool.reload_profile.await_count, 2)

    async def test_successful_cli_login_is_checked_before_reload(self):
        self.write_agy("agy", "owner@example.test")
        cli = self.home / "fake-agy"
        cli.write_text(
            f"#!{sys.executable}\n"
            "import json\n"
            "from pathlib import Path\n"
            "token = Path.home() / '.gemini/antigravity-cli/antigravity-oauth-token'\n"
            "token.parent.mkdir(parents=True, exist_ok=True)\n"
            "token.write_text(json.dumps({'token': {'access_token': 'fixture'}, "
            "'id_token_email': 'owner@example.test'}))\n"
        )
        cli.chmod(0o700)
        with patch.object(config, "resolve_agy_binary", return_value=str(cli)):
            started = await self.manager.start_login("extra", backend="agy", create_if_missing=True)
        flow = self.manager._flows[started["flow_id"]]
        await asyncio.wait_for(flow.task, 5)
        self.assertEqual(flow.status, "failed")
        self.assertFalse((self.agy / "extra").exists())
        self.pool.reload_profile.assert_not_awaited()

    async def test_two_concurrent_new_profiles_keep_first_completed_login(self):
        for name in ("first", "second"):
            token = self.write_agy(name, "owner@example.test")
            self.manager._flows[name] = ProfileAuthFlow(
                name, name, "agy", new_profile_dir=token.parents[2], status="submitting"
            )
        first = self.manager._flows["first"]
        second = self.manager._flows["second"]
        await asyncio.gather(*(self.manager._finish_login_and_reload(flow) for flow in (first, second)))
        self.assertEqual(first.status, "succeeded")
        self.assertEqual(second.status, "failed")
        self.assertFalse((self.agy / "second").exists())
        self.pool.reload_profile.assert_awaited_once_with("first", force=True)

    async def test_duplicate_cleanup_finishes_before_a_retry_starts(self):
        self.write_codex("owner", "owner@example.test")
        self.write_codex("extra", "owner@example.test")
        started, resume = asyncio.Event(), asyncio.Event()

        async def logout(*args, **kwargs):
            started.set()
            await resume.wait()

        flow = ProfileAuthFlow("extra", "extra", "codex", new_profile_dir=self.codex / "extra")
        self.manager._flows[flow.flow_id] = flow
        with patch.object(auth_dedupe, "_run_logout", side_effect=logout):
            flow.task = asyncio.create_task(self.manager._finish_login_and_reload(flow))
            await asyncio.wait_for(started.wait(), 5)
            retry = asyncio.create_task(self.manager.start_login("extra", backend="codex"))
            await asyncio.sleep(0)
            self.assertFalse(retry.done())
            await self.manager.cancel_flow(flow.flow_id)
            resume.set()
            await asyncio.wait_for(flow.task, 5)
            with self.assertRaisesRegex(ValueError, "账号配置目录不存在"):
                await asyncio.wait_for(retry, 5)
        self.assertEqual(flow.status, "failed")
        self.assertFalse((self.codex / "extra").exists())

    async def test_profiles_endpoint_marks_existing_duplicates(self):
        self.write_agy("alpha", "owner@example.test")
        self.write_agy("beta", "OWNER@example.test ")
        self.write_codex("other", "owner@example.test")
        manager = SimpleNamespace(
            current_profile="alpha", get_manager=lambda _: SimpleNamespace(_runtimes={}),
            get_profiles_info=lambda active_profile: config.list_agy_profiles(active_profile),
        )
        router, _ = build_profiles_router(lambda: "allowed", lambda: manager, Mock(), Mock())
        endpoint = next(route.endpoint for route in router.routes if route.path == "/api/profiles")
        payload = await endpoint()
        profiles = {entry["name"]: entry for entry in payload["profiles"]}
        self.assertEqual(profiles["beta"]["duplicate_of"], "alpha")
        self.assertNotIn("duplicate_of", profiles["alpha"])
        self.assertNotIn("duplicate_of", profiles["other"])
