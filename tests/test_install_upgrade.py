"""Offline end-to-end tests using a private Git upstream and loopback service."""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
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


class ServiceDetectionTest(unittest.TestCase):
    def setUp(self):
        # Load the installer's Python functions without its filesystem setup or main().
        source = (ROOT / "install.sh").read_text().split("<<'PY'\n", 1)[1]
        source = source[:source.index("os.umask")] + source[source.index("def git("):]
        self.app = {}
        exec(compile(source.split("\ntry:\n    main()")[0], "installer", "exec"), self.app)
        self.app["sys"] = mock.Mock(platform="darwin")
        self.app["sys"].exit.side_effect = sys.exit
        self.app["log"] = "test.log"
        self.app["sp"] = mock.Mock()
        self.app["time"] = mock.Mock()
        self.app["query"] = mock.Mock()
        self.pid = 98765
        self.port = 8766
        self.host = "127.0.0.1"

    def test_launch_agent(self):
        self.app["query"].return_value = "p98765\nf22\np98765\nf23"
        self.assertEqual(self.app["listeners"](self.port), {self.pid})
        jobs = self.app["sp"].check_output
        jobs.return_value = "PID Status Label\n123 - other\n98765 - my.agent"
        plist = ROOT / "start.sh"
        self.app["query"].return_value = f"  path = {plist}\n  pid = 98765"
        domain = f"gui/{os.getuid()}"
        self.assertEqual(self.app["manager"](self.pid), (
            ["launchctl", "bootout", domain + "/my.agent"],
            ["launchctl", "bootstrap", domain, str(plist)]))
        self.app["query"].return_value = f"path = {plist}\npid = 123"
        with self.assertRaisesRegex(SystemExit, "LaunchAgent"):
            self.app["manager"](self.pid)

    def test_linux_listener(self):
        self.app["sys"].platform = "linux"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "net").mkdir()
            (root / "net/tcp").write_text(
                "header\n0: 0100007F:223E 0 0A x x x x x 777\n1: 0:223E 0 01 x x x x x 888\n")
            for pid, ino in [(98765, 777), (123, 888)]:
                directory = root / str(pid) / "fd"
                directory.mkdir(parents=True)
                (directory / "1").symlink_to(f"socket:[{ino}]")
            (root / "123/fd/closed").touch()
            (root / "456").mkdir()
            (root / "456/fd").touch()
            self.app["Path"] = lambda name: root / Path(name).relative_to("/proc")
            self.assertEqual(self.app["listeners"](self.port), {98765})
            self.assertEqual(self.app["listeners"](self.port + 1), set())
            (root / "98765/stat").write_text(
                "98765 (py (1)) S 1 " + "0 " * 17 + "424242 0\n")
            self.app["query"].return_value = "python -m uvicorn server:app"
            self.assertEqual(self.app["identity"](98765), "424242 python -m uvicorn server:app")
            self.assertEqual(self.app["identity"](99999), "")

    def test_systemd_scopes(self):
        self.app["sys"].platform = "linux"
        self.app["query"].return_value = str(self.pid)
        for group, flags in [("system.slice", []),
                             (f"user.slice/user@{os.getuid()}.service/app.slice", ["--user"])]:
            with mock.patch.object(Path, "read_text", return_value=f"0::/{group}/custom.service"):
                ctl = ["systemctl"] + flags
                self.assertEqual(self.app["manager"](self.pid), (
                    ctl + ["stop", "--", "custom.service"], ctl + ["start", "--", "custom.service"]))
                self.app["query"].assert_called_with(
                    *ctl, "show", "--property=MainPID", "--value", "--", "custom.service")
        self.app["query"].return_value = "123"
        with mock.patch.object(Path, "read_text", return_value="0::/system.slice/other.service"):
            with self.assertRaisesRegex(SystemExit, "MainPID"):
                self.app["manager"](self.pid)

    def test_manual_and_unknown_process(self):
        self.app.update(available=mock.Mock(side_effect=OSError("busy")),
                        listeners=lambda port: {self.pid}, identity=lambda pid: "same")
        self.app["sp"].check_output.return_value = ""
        command = ("python -m uvicorn server:app --host 127.0.0.1 --port 8766"
                   " --ws-ping-interval 25 --ws-ping-timeout 25")
        answers = ["fcwd\nn" + str(Path.cwd()), command, str(os.getuid()), "123", "/bin/zsh"]
        self.app["query"].side_effect = answers
        self.assertEqual(self.app["detect"](self.host, self.port), (self.pid, "same", None))
        self.app["sys"].platform = "linux"
        self.app["query"].side_effect = answers[1:]
        self.app["os"] = mock.Mock(wraps=os)
        self.app["os"].readlink.return_value = str(Path.cwd())
        with mock.patch.object(Path, "read_text", return_value="0::/user.slice/session-1.scope"):
            self.assertEqual(self.app["detect"](self.host, self.port), (self.pid, "same", None))
        self.app["sys"].platform = "darwin"
        self.app["query"].side_effect = answers[:-1] + ["supervisor"]
        with self.assertRaisesRegex(SystemExit, r"Unknown supervisor \(PID 98765, parent 123 supervisor\)"):
            self.app["detect"](self.host, self.port)
        # Detached/orphaned background processes and terminal multiplexers are safe to restart.
        self.app["query"].side_effect = answers[:-2] + ["1", "/sbin/launchd"]
        self.assertEqual(self.app["detect"](self.host, self.port), (self.pid, "same", None))
        self.app["query"].side_effect = answers[:-2] + ["222", "tmux: server"]
        self.assertEqual(self.app["detect"](self.host, self.port), (self.pid, "same", None))
        self.app["sys"].platform = "linux"
        with mock.patch.object(Path, "read_text", return_value="0::/user.slice/session-1.scope"):
            self.app["query"].side_effect = answers[1:-2] + ["1", "systemd"]
            self.assertEqual(self.app["detect"](self.host, self.port), (self.pid, "same", None))
            self.app["query"].side_effect = answers[1:-2] + ["500", "systemd", "/lib/systemd/systemd --user"]
            self.assertEqual(self.app["detect"](self.host, self.port), (self.pid, "same", None))
            self.app["query"].side_effect = answers[1:-2] + ["1", "supervisord"]
            with self.assertRaisesRegex(SystemExit, r"Unknown supervisor \(PID 98765, parent 1 supervisord\)"):
                self.app["detect"](self.host, self.port)
        self.app["sys"].platform = "darwin"
        for results in [["n/other", command], [answers[0], "python unrelated.py"]]:
            self.app["query"].side_effect = results
            with self.assertRaisesRegex(SystemExit, "Cannot verify VibeOne"):
                self.app["detect"](self.host, self.port)
        self.app["listeners"] = lambda port: {self.pid, 123}
        with self.assertRaisesRegex(OSError, "busy"):
            self.app["detect"](self.host, self.port)

    def test_manager_health_and_failure_cleanup(self):
        control = (["systemctl", "stop", "unit"], ["systemctl", "start", "unit"])
        self.app.update(available=mock.Mock(), identity=lambda pid: "",
                        listeners=mock.Mock(side_effect=[set(), {self.pid}]), manager=lambda pid: control)
        self.app["stop"](self.pid, control, self.host, self.port)
        with mock.patch("urllib.request.build_opener") as client:
            response = client.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"ok": true}'
            self.app["start"](self.host, self.port, control)
            response.read.return_value = b'{"ok": false}'
            with self.assertRaisesRegex(RuntimeError, "Startup failed"):
                self.app["start"](self.host, self.port, control)
        self.assertEqual(self.app["sp"].check_call.call_args_list,
                         [mock.call(control[i]) for i in (0, 1, 1, 0)])
        self.app["sp"].Popen.assert_not_called()

    def test_upgrade_restores_original_manager_after_failed_health_check(self):
        control = (["launchctl", "bootout", "gui/501/test"],
                   ["launchctl", "bootstrap", "gui/501", "test.plist"])
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            venv = cache / ".venv"
            venv.mkdir()
            (venv / "original").touch()
            self.app.update(cache=cache, venv=venv, running=lambda: None,
                            configure=lambda upgrade: (self.host, self.port),
                            detect=mock.Mock(return_value=(self.pid, "same", control)),
                            revision=lambda: ("old", "new"), dirty=lambda: False,
                            git=mock.Mock(return_value="old"), identity=lambda pid: "",
                            available=mock.Mock(), listeners=lambda port: {self.pid},
                            manager=lambda pid: control)
            with mock.patch.object(sys, "argv", ["install", "--upgrade"]), \
                    mock.patch("urllib.request.build_opener") as client:
                response = client.return_value.open.return_value.__enter__.return_value
                response.read.side_effect = [b'{"ok":false}'] * 200 + [b'{"ok":true}']
                with self.assertRaisesRegex(RuntimeError, "Startup failed"):
                    self.app["main"]()
            self.assertEqual(self.app["detect"].call_count, 2)
            checks = self.app["sp"].check_call.call_args_list
            self.assertEqual(checks[-4:], [mock.call(control[i]) for i in (0, 1, 0, 1)])
            self.app["git"].assert_called_with("reset", "--keep", "old")
            self.assertTrue((venv / "original").is_file())
            self.app["sp"].Popen.assert_not_called()
