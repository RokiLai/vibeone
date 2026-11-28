import json
import os
import pathlib
import tempfile
import unittest

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-token")

from vibeone import AgyACPManager, ProfileManagerPool, SessionStore, config, quota  # noqa: E402


class QuotaAndProfilePoolTest(unittest.IsolatedAsyncioTestCase):
    def test_profile_name_validation(self) -> None:
        self.assertTrue(config._is_valid_profile_name("agy2"))
        self.assertTrue(config._is_valid_profile_name("agy_r"))
        self.assertTrue(config._is_valid_profile_name("work-1"))
        self.assertFalse(config._is_valid_profile_name(""))
        self.assertFalse(config._is_valid_profile_name("../etc"))
        self.assertFalse(config._is_valid_profile_name("a/b"))

    def test_summary_splits_5h_and_weekly(self) -> None:
        payload = {
            "groups": [
                {
                    "displayName": "Claude and GPT models",
                    "description": "Models within this group: Claude Opus 5.5, GPT-OSS 120B",
                    "buckets": [
                        {"window": "weekly", "remainingFraction": 0.63, "resetTime": "W"},
                        {"window": "5h", "remainingFraction": 0.27, "resetTime": "H"},
                    ],
                }
            ]
        }
        g = quota.parse_quota_summary(payload)[0]
        self.assertEqual(g["members"], ["Claude Opus 5.5", "GPT-OSS 120B"])
        self.assertEqual([b["window"] for b in g["buckets"]], ["5h", "weekly"])
        self.assertEqual(g["buckets"][0]["remaining"], 0.27)

    def test_groups_by_pool_and_treats_missing_fraction_as_zero(self) -> None:
        payload = {
            "models": {
                "a": {"displayName": "Claude A", "quotaInfo": {"remainingFraction": 0.71, "resetTime": "T2"}},
                "b": {"displayName": "Claude B", "quotaInfo": {"remainingFraction": 0.71, "resetTime": "T2"}},
                "g": {"displayName": "Gemini 3 Flash", "quotaInfo": {"resetTime": "T1"}},
                "tab": {"displayName": None, "quotaInfo": {"remainingFraction": 1}},
                "noq": {"displayName": "NoQuota"},
                "unk": {"displayName": "Unknown", "quotaInfo": {}},
            }
        }
        groups = quota.parse_quota_response(payload)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0], {"remaining": 0.0, "reset_time": "T1", "models": ["Gemini 3 Flash"]})
        self.assertEqual(groups[1]["remaining"], 0.71)
        self.assertEqual(groups[1]["models"], ["Claude A", "Claude B"])
        names = [n for g in groups for n in g["models"]]
        self.assertNotIn("NoQuota", names)
        self.assertNotIn("Unknown", names)

    def test_empty_payload(self) -> None:
        self.assertEqual(quota.parse_quota_response({}), [])

    async def test_pool_hot_switch_and_failed_cold_switch(self) -> None:
        class DummyProc:
            returncode = None

        with tempfile.TemporaryDirectory() as td:
            pdir = pathlib.Path(td) / "profiles"
            for name in ("p1", "p2", "bad"):
                tf = pdir / name / ".gemini/antigravity-cli/antigravity-oauth-token"
                tf.parent.mkdir(parents=True)
                tf.write_text(json.dumps({"token": {"access_token": "tok"}, "id_token_email": f"{name}@example.com"}))
            orig_pdir, orig_home = config.AGY_PROFILES_DIR, config.REAL_HOME
            config.AGY_PROFILES_DIR = pdir
            config.REAL_HOME = pathlib.Path(td)
            try:
                st = SessionStore(pathlib.Path(td) / "test.db")
                st.set_meta("active_profile", "p1")
                pool = ProfileManagerPool(td, st)
                started = []

                orig_start = AgyACPManager.start

                async def fake_start(mgr_self):
                    started.append(mgr_self.current_profile)
                    if mgr_self.current_profile == "bad":
                        raise RuntimeError("Authentication required")
                    mgr_self.proc = DummyProc()
                    mgr_self.connected = True

                AgyACPManager.start = fake_start
                try:
                    await pool.start()
                    r1 = await pool.switch_profile("p2")
                    self.assertTrue(r1["ok"] and not r1["hot"] and pool.current_profile == "p2")
                    r2 = await pool.switch_profile("p1")
                    self.assertTrue(r2["ok"] and r2["hot"] and pool.current_profile == "p1")
                    with self.assertRaises(RuntimeError) as ctx:
                        await pool.switch_profile("bad")
                    self.assertIn("认证已过期或未登录", str(ctx.exception))
                    self.assertEqual(pool.current_profile, "p1")
                    self.assertEqual(started, ["p1", "p2", "bad"])
                finally:
                    AgyACPManager.start = orig_start
                    st._conn.close()
            finally:
                config.AGY_PROFILES_DIR = orig_pdir
                config.REAL_HOME = orig_home


class AgyCliQuotaTest(unittest.TestCase):
    def test_parse_agy_cli_usage_json_and_epoch_reset(self) -> None:
        payload = {
            "conversation_id": "",
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "description": "Models within this group: Gemini 4 Neon, Gemini 4 Carbon",
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "window": "weekly",
                                    "remaining_fraction": 0.47,
                                    "reset_time": "2026-12-03T08:56:03Z",
                                },
                                {
                                    "id": "gemini-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "window": "5h",
                                    "remaining_fraction": 1.0,
                                    "reset_time": "1970-01-01T00:00:00Z",
                                },
                            ],
                        }
                    ]
                },
            },
        }
        parsed = quota.parse_quota_summary(payload)
        self.assertEqual(len(parsed), 1)
        g = parsed[0]
        self.assertEqual(g["name"], "Gemini Models")
        self.assertEqual(g["members"], ["Gemini 4 Neon", "Gemini 4 Carbon"])
        self.assertEqual([b["window"] for b in g["buckets"]], ["5h", "weekly"])
        self.assertEqual(g["buckets"][0]["remaining"], 1.0)
        self.assertEqual(g["buckets"][0]["reset_time"], "")
        self.assertEqual(g["buckets"][1]["remaining"], 0.47)
        self.assertEqual(g["buckets"][1]["reset_time"], "2026-12-03T08:56:03Z")

    def test_fetch_quota_sync_runs_official_agy_cli(self) -> None:
        from unittest.mock import MagicMock, patch

        sample_out = json.dumps(
            {
                "status": "SUCCESS",
                "command": {
                    "name": "usage",
                    "data": {
                        "groups": [
                            {
                                "name": "Gemini Models",
                                "description": "Models within this group: Gemini 4 Neon",
                                "buckets": [
                                    {
                                        "window": "5h",
                                        "name": "Five Hour Limit Remaining",
                                        "remaining_fraction": 0.82,
                                        "reset_time": "2026-12-01T00:00:00Z",
                                    }
                                ],
                            }
                        ]
                    },
                },
            }
        )
        fake_proc = MagicMock(returncode=0, stdout=sample_out, stderr="")
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            with patch.object(config, "resolve_agy_binary", return_value="/usr/local/bin/agy"), \
                    patch.object(config, "ensure_profile_home", return_value=fake_home), \
                    patch.object(config, "get_profile_token_file", return_value=fake_home / "tok"), \
                    patch("subprocess.run", return_value=fake_proc) as run_mock:
                res = quota._fetch_quota_sync("agy2")
                self.assertEqual(res["profile"], "agy2")
                self.assertEqual(res["endpoint"], "agy-cli")
                self.assertEqual(len(res["summary"]), 1)
                self.assertEqual(res["summary"][0]["buckets"][0]["remaining"], 0.82)
                args, kwargs = run_mock.call_args
                self.assertEqual(args[0], ["/usr/local/bin/agy", "-p", "/usage", "--output-format", "json"])
                self.assertEqual(kwargs["env"]["HOME"], str(fake_home))


if __name__ == "__main__":
    unittest.main()
