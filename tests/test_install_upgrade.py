"""Offline end-to-end tests using a private Git upstream and loopback service."""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import tempfile
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SERVER = """
import http.server, os
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == '/api/health' else 404)
        self.end_headers()
        self.wfile.write(b'{"ok": true}')
http.server.HTTPServer(('127.0.0.1', int(os.environ['VIBEONE_PORT'])), Handler).serve_forever()
"""


class InstallUpgradeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "source"
        self.source.mkdir()
        self.repo = Path(tmp.name) / "test checkout"
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("VIBEONE_", "AGY_", "GIT_", "PIP_"))}
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.env.update(PIP_NO_INDEX="1", VIBEONE_PORT=str(self.port),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        VIBEONE_INSTALL_DIR=str(self.repo))
        for name in ("install.sh", "upgrade.sh", ".gitignore", ".env.example"):
            shutil.copy(ROOT / name, self.source)
        (self.source / "start.sh").write_text('exec .venv/bin/python service.py\n')
        (self.source / "service.py").write_text(SERVER)
        (self.source / "requirements.txt").touch()
        (self.source / "uploads").mkdir()
        (self.source / "uploads/.gitkeep").touch()
        self.git("init", "-b", "main")
        self.commit()
        self.git("clone", str(self.source), str(self.repo))
        self.addCleanup(self.cleanup_service)

    def git(self, *args, local=False):
        return subprocess.check_output(["git", *args], cwd=self.repo if local else self.source,
                                       env=self.env, stderr=subprocess.STDOUT, text=True).strip()

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-m", "fixture")

    def script(self, *args, fail=False, stream=None):
        command = ["bash", "-s", "--"] if stream else []
        result = subprocess.run(command + list(args), cwd=self.repo.parent if stream else self.repo,
                                env=self.env, input=stream, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=90)
        self.assertEqual(result.returncode != 0, fail, result.stdout)
        return result.stdout

    def pid(self):
        return json.loads((self.repo / ".cache/service.json").read_text())["pid"]

    def cleanup_service(self):
        try:
            os.kill(self.pid(), signal.SIGTERM)
        except (FileNotFoundError, ProcessLookupError):
            pass

    def healthy(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/health", timeout=2) as r:
            self.assertTrue(json.load(r)["ok"])

    def test_install_upgrade_and_rollback(self):
        output = self.script("./install.sh")
        self.healthy()
        env = self.repo / ".env"
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        original = env.read_text()
        token = next(line.split("=", 1)[1] for line in original.splitlines()
                     if line.startswith("VIBEONE_WEB_TOKEN="))
        self.assertGreaterEqual(len(token), 40)
        self.assertNotIn(token, output)
        self.assertIn("Already running", self.script("./install.sh"))
        self.assertIn("Stop the managed", self.script("./upgrade.sh", "--no-start", fail=True))
        self.assertIn("Already up to date", self.script("./upgrade.sh"))
        pid = self.pid()
        (self.repo / "uploads/.gitkeep").unlink()
        for name in ("uploads/photo", "vibeone.db"):
            (self.repo / name).write_bytes(b"keep")
        (self.source / "version").write_text("2")
        self.commit()
        self.script("./upgrade.sh")
        self.assertNotEqual(pid, self.pid())
        self.healthy()
        self.assertEqual((self.repo / "version").read_text(), "2")
        old = self.git("rev-parse", "HEAD", local=True)
        previous = (self.repo / ".venv").resolve()
        (self.source / "start.sh").write_text("exit 1\n")
        self.commit()
        self.assertIn("Restored previous", self.script("./upgrade.sh", fail=True))
        self.assertEqual(self.git("rev-parse", "HEAD", local=True), old)
        self.assertEqual((self.repo / ".venv").resolve(), previous)
        self.healthy()
        pid = self.pid()
        (self.source / "requirements.txt").write_text("missing-vibeone-test-package==0\n")
        self.commit()
        self.assertIn("No matching distribution", self.script("./upgrade.sh", fail=True))
        self.assertEqual(self.pid(), pid)
        self.healthy()
        self.assertEqual(env.read_text(), original)
        for name in ("uploads/photo", "vibeone.db"):
            self.assertEqual((self.repo / name).read_bytes(), b"keep")

    def test_stream_and_offline_upgrade(self):
        shutil.rmtree(self.repo)
        self.env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{self.source}.insteadOf",
                        GIT_CONFIG_VALUE_0="https://github.com/RokiLai/vibeone.git")
        stream = (ROOT / "install.sh").read_text()
        self.script("--no-start", stream=stream)
        self.script("--no-start", stream=stream, fail=True)
        self.script("./install.sh", "--no-start")
        (self.source / "version").write_text("new")
        self.commit()
        self.script("./upgrade.sh", "--no-start")
        self.assertFalse((self.repo / ".cache/service.json").exists())
        self.assertEqual((self.repo / "version").read_text(), "new")

    def test_existing_environment_and_local_commits(self):
        (self.repo / ".env").write_text("VIBEONE_WEB_TOKEN=existing\n")
        (self.repo / ".venv").mkdir()
        (self.repo / ".venv/original").touch()
        (self.source / "version").write_text("new")
        self.commit()
        self.script("./upgrade.sh", "--no-start")
        self.assertTrue(list((self.repo / ".cache").glob("original-venv-*/original")))
        self.script("./install.sh")
        self.healthy()
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "--allow-empty", "-m", "local", local=True)
        self.assertIn("Cannot fast-forward", self.script("./upgrade.sh", fail=True))
        self.healthy()

    def test_refuse_unsafe_updates(self):
        self.env["VIBEONE_PORT"] = "0"
        self.assertIn("Invalid port", self.script("./install.sh", fail=True))
        self.env["VIBEONE_PORT"] = str(self.port)
        (self.repo / ".env").unlink()
        self.assertIn("Missing .env", self.script("./upgrade.sh", fail=True))
        shutil.copy(self.repo / ".env.example", self.repo / ".env")
        self.assertIn("private", self.script("./install.sh", fail=True))
        (self.repo / ".env").write_text("AGY_WEB_TOKEN='test-secret'\n")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", self.port))
            listener.listen()
            self.assertIn("Address already in use", self.script("./upgrade.sh", fail=True))
        (self.repo / "local").touch()
        self.assertIn("Local changes", self.script("./upgrade.sh", fail=True))
        (self.repo / "local").unlink()
        (self.source / ".env").write_text("unsafe")
        self.git("add", "-f", ".env")
        self.commit()
        self.assertIn("local data", self.script("./upgrade.sh", fail=True))
        self.assertIn("test-secret", (self.repo / ".env").read_text())
