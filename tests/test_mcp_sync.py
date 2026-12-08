import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-mcp-token")

from vibeone import config  # noqa: E402
from vibeone.mcp_sync import merge_codex_mcp_toml  # noqa: E402


class AgyMcpSyncTest(unittest.TestCase):
    def test_symlinks_primary_mcp_config_and_repairs_broken_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            real_home = Path(td) / "real_home"
            agy_profiles = real_home / ".config/agy/profiles"
            codex_profiles = real_home / ".config/codex/profiles"
            (agy_profiles / "agy2").mkdir(parents=True)

            primary = real_home / ".gemini/config/mcp_config.json"
            primary.parent.mkdir(parents=True)
            primary_payload = {"mcpServers": {"iphone-control": {"command": "uv", "args": ["run"]}}}
            primary.write_text(json.dumps(primary_payload), encoding="utf-8")

            with patch.object(config, "REAL_HOME", real_home), \
                    patch.object(config, "AGY_PROFILES_DIR", agy_profiles), \
                    patch.object(config, "CODEX_PROFILES_DIR", codex_profiles):
                home = config.ensure_profile_home("agy2")
                dst = home / ".gemini/config/mcp_config.json"
                self.assertTrue(dst.is_symlink())
                self.assertEqual(dst.resolve(), primary.resolve())

                # Updates to primary become visible immediately
                primary_payload["mcpServers"]["remote-http"] = {"url": "http://127.0.0.1:9000/mcp"}
                primary.write_text(json.dumps(primary_payload), encoding="utf-8")
                self.assertIn("remote-http", json.loads(dst.read_text(encoding="utf-8"))["mcpServers"])

                # Broken symlink gets repaired on next ensure_profile_home
                dst.unlink()
                dst.symlink_to(real_home / ".gemini/config/missing.json")
                config.ensure_profile_home("agy2")
                self.assertTrue(dst.is_symlink())
                self.assertEqual(dst.resolve(), primary.resolve())

                # REAL_HOME itself is untouched
                config.ensure_profile_home("default")
                self.assertIn("iphone-control", json.loads(primary.read_text(encoding="utf-8"))["mcpServers"])

    def test_merges_regular_target_file_non_destructively_and_handles_bad_json(self):
        with tempfile.TemporaryDirectory() as td:
            real_home = Path(td) / "real_home"
            agy_profiles = real_home / ".config/agy/profiles"
            profile_dir = agy_profiles / "agy2"
            (profile_dir / ".gemini/config").mkdir(parents=True)

            primary = real_home / ".gemini/config/mcp_config.json"
            primary.parent.mkdir(parents=True)
            primary.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "shared-mcp": {"command": "new-cmd", "args": ["--v2"]},
                            "remote-http": {"url": "http://127.0.0.1:8787/mcp"},
                        }
                    }
                ),
                encoding="utf-8",
            )

            dst = profile_dir / ".gemini/config/mcp_config.json"
            dst.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "shared-mcp": {"command": "old-cmd"},
                            "local-only": {"command": "custom-tool"},
                        }
                    }
                ),
                encoding="utf-8",
            )

            with patch.object(config, "REAL_HOME", real_home), \
                    patch.object(config, "AGY_PROFILES_DIR", agy_profiles):
                config.ensure_profile_home("agy2")
                merged = json.loads(dst.read_text(encoding="utf-8"))
                self.assertFalse(dst.is_symlink())
                self.assertEqual(merged["mcpServers"]["shared-mcp"], {"command": "new-cmd", "args": ["--v2"]})
                self.assertEqual(merged["mcpServers"]["remote-http"], {"url": "http://127.0.0.1:8787/mcp"})
                self.assertEqual(merged["mcpServers"]["local-only"], {"command": "custom-tool"})

                # Idempotent
                before = dst.read_text(encoding="utf-8")
                config.ensure_profile_home("agy2")
                self.assertEqual(dst.read_text(encoding="utf-8"), before)

                # Malformed JSON does not crash
                dst.write_text("{broken json", encoding="utf-8")
                config.ensure_profile_home("agy2")
                self.assertEqual(dst.read_text(encoding="utf-8"), "{broken json")

    def test_sibling_fallback_when_primary_missing(self):
        with tempfile.TemporaryDirectory() as td:
            real_home = Path(td) / "real_home"
            agy_profiles = real_home / ".config/agy/profiles"
            (agy_profiles / "agy1/.gemini/config").mkdir(parents=True)
            (agy_profiles / "agy2/.gemini/config").mkdir(parents=True)

            (agy_profiles / "agy2/.gemini/config/mcp_config.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "iphone-control": {"command": "iphone-mcp"},
                            "shared-one": {"command": "from-agy2"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            agy1_cfg = agy_profiles / "agy1/.gemini/config/mcp_config.json"
            agy1_cfg.write_text(
                json.dumps({"mcpServers": {"shared-one": {"command": "from-agy1"}}}),
                encoding="utf-8",
            )

            with patch.object(config, "REAL_HOME", real_home), \
                    patch.object(config, "AGY_PROFILES_DIR", agy_profiles):
                config.ensure_profile_home("agy1")
                self.assertFalse((real_home / ".gemini/config/mcp_config.json").exists())
                data = json.loads(agy1_cfg.read_text(encoding="utf-8"))
                self.assertEqual(data["mcpServers"]["iphone-control"], {"command": "iphone-mcp"})
                self.assertEqual(data["mcpServers"]["shared-one"], {"command": "from-agy1"})


class CodexMcpSyncTest(unittest.TestCase):
    def test_toml_merge_respects_multiline_strings_preserves_local_and_is_idempotent(self):
        src_toml = '''model = "o3"
approval_policy = "on-request"
developer_instructions = """
Example block that must NOT be treated as a table:
[mcp_servers.fake]
command = "evil"
"""

[mcp_servers.iphone]
command = "uv"
args = ["run", "iphone-mcp"]

[mcp_servers.iphone.env]
DEVICE_ID = "abc123"

[mcp_servers."my-http"]
url = "http://127.0.0.1:9100/mcp"
'''
        dst_toml = '''model = "gpt-5.3-codex"

[projects."/work"]
trust_level = "trusted"

[mcp_servers.iphone]
command = "old-iphone"

[mcp_servers.iphone.env]
STALE_VAR = "1"

[mcp_servers.local_tool]
command = "my-local-mcp"
'''
        merged = merge_codex_mcp_toml(src_toml, dst_toml, overwrite_existing=True)
        self.assertIn('model = "gpt-5.3-codex"', merged)
        self.assertNotIn('model = "o3"', merged)
        self.assertIn('[projects."/work"]', merged)
        self.assertIn('[mcp_servers.local_tool]', merged)
        self.assertIn('command = "uv"', merged)
        self.assertIn('DEVICE_ID = "abc123"', merged)
        self.assertNotIn('command = "old-iphone"', merged)
        self.assertNotIn('STALE_VAR', merged)
        self.assertIn('[mcp_servers."my-http"]', merged)
        self.assertNotIn('[mcp_servers.fake]', merged)

        # Strictly idempotent
        self.assertEqual(merge_codex_mcp_toml(src_toml, merged, overwrite_existing=True), merged)

    def test_ensure_codex_home_syncs_from_primary_and_sibling_and_isolates_engines(self):
        with tempfile.TemporaryDirectory() as td:
            real_home = Path(td) / "real_home"
            agy_profiles = real_home / ".config/agy/profiles"
            codex_profiles = real_home / ".config/codex/profiles"
            (real_home / ".codex").mkdir(parents=True)
            (real_home / ".gemini/config").mkdir(parents=True)
            (agy_profiles / "agy2").mkdir(parents=True)
            (codex_profiles / "codex2").mkdir(parents=True)
            (codex_profiles / "codex3").mkdir(parents=True)

            # AGY-only MCP must never leak into Codex, and Codex-only MCP must never leak into AGY
            (real_home / ".gemini/config/mcp_config.json").write_text(
                json.dumps({"mcpServers": {"agy-only": {"command": "agy-mcp"}}}),
                encoding="utf-8",
            )
            primary_codex_cfg = real_home / ".codex/config.toml"
            primary_codex_cfg.write_text(
                'model = "o3"\n\n[mcp_servers.codex-only]\ncommand = "codex-mcp"\n',
                encoding="utf-8",
            )
            codex2_cfg = codex_profiles / "codex2/config.toml"
            codex2_cfg.write_text('model = "gpt-5.3-codex"\n', encoding="utf-8")

            with patch.object(config, "REAL_HOME", real_home), \
                    patch.object(config, "AGY_PROFILES_DIR", agy_profiles), \
                    patch.object(config, "CODEX_PROFILES_DIR", codex_profiles):
                agy_home = config.ensure_profile_home("agy2")
                codex_home = config.ensure_codex_home("codex2")

                agy_mcp = json.loads((agy_home / ".gemini/config/mcp_config.json").read_text(encoding="utf-8"))
                self.assertIn("agy-only", agy_mcp["mcpServers"])
                self.assertNotIn("codex-only", agy_mcp["mcpServers"])

                codex2_text = (codex_home / "config.toml").read_text(encoding="utf-8")
                self.assertIn('model = "gpt-5.3-codex"', codex2_text)
                self.assertIn("[mcp_servers.codex-only]", codex2_text)
                self.assertNotIn("agy-only", codex2_text)

                # Primary REAL_HOME config stays untouched even on ensure_codex_home("codex")
                config.ensure_codex_home("codex")
                self.assertIn('model = "o3"', primary_codex_cfg.read_text(encoding="utf-8"))

                # Sibling fallback when primary has no MCP servers
                primary_codex_cfg.write_text('model = "o3"\n', encoding="utf-8")
                codex2_cfg.write_text(
                    'model = "gpt-5.3-codex"\n\n[mcp_servers.from-sib]\ncommand = "sib-mcp"\n',
                    encoding="utf-8",
                )
                codex3_home = config.ensure_codex_home("codex3")
                self.assertIn("[mcp_servers.from-sib]", (codex3_home / "config.toml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
