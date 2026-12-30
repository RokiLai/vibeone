import json
import runpy
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.build_web import _sync_dir
from vibeone import relay_branding
from vibeone.web_build import build_web_dist


class RelayBrandingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.local = Path(tmp.name) / "local"
        self.relay = Path(tmp.name) / "relay"
        build_web_dist(Path(__file__).resolve().parents[1], self.local)

    def test_repeat_sync_keeps_local_identity_and_updates_relay(self):
        before = {p.name: p.read_bytes() for p in self.local.iterdir() if p.is_file()}
        for _ in range(2):
            _sync_dir(self.local, self.relay)
            self.check_relay(self.relay)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.local.iterdir() if p.is_file()})
        self.assertEqual(json.loads(before["manifest.json"])["short_name"], "VibeOne")

    def check_relay(self, dist):
        data = json.loads((dist / "manifest.json").read_text())
        self.assertEqual((data["name"], data["short_name"]), ("VibeOne Relay",) * 2)
        self.assertEqual([i["src"] for i in data["icons"]],
                         ["/icon-192.png?v=relay-1", "/icon-512.png?v=relay-1"])
        html = (dist / "index.html").read_text()
        self.assertIn('name="apple-mobile-web-app-title" content="VibeOne Relay"', html)
        self.assertIn("<title>VibeOne Relay</title>", html)
        worker = (dist / "sw.js").read_text()
        self.assertIn("vibeone-relay-1-shell-", worker)
        for path in ("manifest.json", "apple-touch-icon.png", "favicon.png", "icon-192.png"):
            self.assertIn(f"/{path}?v=relay-1", html)
            self.assertIn(f"/{path}?v=relay-1", worker)
        self.assertIn(relay_branding.BADGE, (dist / "icon.svg").read_text())
        for stem, size in (("apple-touch-icon", 180), ("icon-192", 192), ("icon-512", 512), ("favicon", 64)):
            raw = (dist / f"{stem}.png").read_bytes()
            self.assertEqual(struct.unpack(">II", raw[16:24]), (size, size))
            self.assertNotEqual(raw, (self.local / f"{stem}.png").read_bytes())
        self.assertEqual((dist / "favicon.ico").read_bytes(), (dist / "favicon.png").read_bytes())

    def test_shell_entrypoint(self):
        build_web_dist(Path(__file__).resolve().parents[1], self.relay)
        script = relay_branding.__file__
        with patch.object(sys, "argv", [script, str(self.relay)]):
            runpy.run_path(script, run_name="__main__")
        self.check_relay(self.relay)

    def test_missing_title_preserves_previous_release(self):
        _sync_dir(self.local, self.relay)
        (self.local / "index.html").write_text("<html></html>")
        with self.assertRaisesRegex(ValueError, "title tag"):
            _sync_dir(self.local, self.relay)
        self.check_relay(self.relay)
