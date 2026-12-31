import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-only")

from vibeone import config


class AgyCredentialsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for target in (
            patch.multiple(config, REAL_HOME=home, AGY_PROFILES_DIR=home / "profiles",
                           resolve_codex_binary=lambda: ""),
            patch.object(config.sys, "platform", "linux"),
            patch.dict(os.environ, AGY_PROFILE="", AGY_BIN=""),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.legacy = config.get_profile_token_file("default")
        self.legacy.parent.mkdir(parents=True)
        self.unified = self.legacy.with_name("antigravity-oauth-token-unified")
        self.auth = {"token": {"access_token": "test"}, "id_token_email": "new@example.org"}

    def test_unified_home_keeps_linux_session_identity(self):
        self.unified.write_text(json.dumps(self.auth), encoding="utf-8")
        for profile in ("agy", "default"):
            self.assertEqual(config.read_agy_auth(profile), self.auth)
        self.assertEqual(config._detect_default_profile(), "default")
        self.assertEqual(config.list_agy_profiles("default"), [{
            "name": "default", "backend": "agy", "email": "new@example.org",
            "logged_in": True, "is_current": True, "deletable": True, "isolated": False,
        }])
        self.assertFalse(self.legacy.exists())
        self.assertEqual(config.get_profile_token_file("agy"), self.legacy)

    def test_unified_takes_precedence_and_legacy_remains_supported(self):
        old = dict(self.auth, id_token_email="old@example.org")
        self.legacy.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(config.read_agy_auth("agy"), old)
        self.unified.write_text(json.dumps(self.auth), encoding="utf-8")
        self.assertEqual(config.list_agy_profiles()[0]["email"], "new@example.org")
        self.assertEqual(config._detect_default_profile(), "agy")
        for content in ("{", "[]", '{"token":null}', '{"token":{}}'):
            self.unified.write_text(content, encoding="utf-8")
            self.assertEqual(config.list_agy_profiles(), [])

    def test_named_profile_isolation(self):
        folder = config.AGY_PROFILES_DIR / "work" / ".gemini/antigravity-cli"
        folder.mkdir(parents=True)
        token = folder / self.unified.name
        token.write_text(json.dumps(self.auth), encoding="utf-8")
        self.assertEqual(config.read_agy_auth("work"), self.auth)
        self.assertEqual(config.read_agy_auth("default"), {})
        self.assertEqual(config.list_agy_profiles("work")[0]["email"], "new@example.org")
        token.write_text("invalid", encoding="utf-8")
        self.assertFalse(config.list_agy_profiles()[0]["logged_in"])
