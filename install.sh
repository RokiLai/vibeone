#!/bin/bash
set -euo pipefail
# A streamed installer only clones the repo. Run the checked-out version locally.
if [[ -z "${BASH_SOURCE[0]:-}" || "${BASH_SOURCE[0]:-}" == /dev/stdin ]]; then
  target="${VIBEONE_INSTALL_DIR:-$HOME/Projects/vibeone}"
  git clone -- https://github.com/RokiLai/vibeone.git "$target"
  exec bash "$target/install.sh" "$@"
fi
cd "$(dirname "${BASH_SOURCE[0]}")"
exec python3 -I - "$@" <<'PY'
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time
import urllib.request

if sys.version_info < (3, 9):
    sys.exit("Python 3.9+ required")
os.umask(0o077)
cache = Path(".cache")
cache.mkdir(exist_ok=True)
lock = (cache / "install.lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
state = cache / "service.json"
venv = Path(".venv")
log = cache / "service.log"
os.environ["PATH"] = f"{Path.home()}/.local/bin:/opt/homebrew/bin:{os.environ['PATH']}"


def git(*args):
    return sp.check_output(["git", *args], text=True).strip()


def dirty():
    # .gitignore's .venv/ rule only matches directories, not the managed link.
    # The server may remove the empty upload placeholder during orphan cleanup.
    status = sp.check_output(["git", "status", "--porcelain", "-z", "--untracked-files=all"])
    ignored = {b"", b" D uploads/.gitkeep"}
    if venv.is_symlink() and venv.resolve().parent == cache.resolve():
        ignored.add(b"?? .venv")
    return any(entry not in ignored for entry in status.split(b"\0"))


def revision():
    if dirty():
        sys.exit("Local changes detected. Commit or stash them before upgrading.")
    old = git("rev-parse", "HEAD")
    branch = git("symbolic-ref", "--short", "HEAD")
    remote = git("config", "--get", f"branch.{branch}.remote")
    git("fetch", remote)
    new = git("rev-parse", "@{upstream}")
    if old == new:
        print("Already up to date.")
        sys.exit(0)
    if sp.call(["git", "merge-base", "--is-ancestor", old, new]):
        sys.exit("Cannot fast-forward. Check local commits and upstream.")
    paths = git("diff", "--no-renames", "--name-only", "-z", old, new).split("\0")
    if any(p.startswith((".env/", ".venv/", ".cache/", "uploads/", "logs/",
                         "vibeone.db", "agy_web.db")) or p in (".env", ".venv", ".cache", "uploads")
           for p in paths):
        sys.exit("Update touches local data paths. Review manually.")
    return old, new


def configure(upgrade):
    env = Path(".env")
    placeholder = "change-me-to-a-strong-random-token"
    if not env.exists():
        if upgrade:
            sys.exit("Missing .env. Run ./install.sh first.")
        template = Path(".env.example").read_text(encoding="utf-8")
        if not re.search(r"(?m)^(VIBEONE|AGY)_WEB_TOKEN=", template):
            template += "\nVIBEONE_WEB_TOKEN=" + placeholder + "\n"
        with env.open("x", encoding="utf-8") as out:
            out.write(template.replace(placeholder, secrets.token_urlsafe(32)))
    values = dict(os.environ)
    for line in env.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if key and not key.startswith("#") and not values.get(key):
            if len(value) >= 2 and value[0] in "'\"" and value[-1] == value[0]:
                value = value[1:-1]
            values[key] = value

    def setting(name, default):
        return values.get("VIBEONE_" + name) or values.get("AGY_" + name) or default

    if setting("WEB_TOKEN", "") in ("", placeholder):
        sys.exit("Set a private VIBEONE_WEB_TOKEN in .env before starting.")
    return setting("HOST", "127.0.0.1"), int(setting("PORT", "8765"))


def identity(pid):
    if sys.platform.startswith("linux"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            start_ticks = stat.rsplit(")", 1)[1].split()[19]
            cmd = query("ps", "-ww", "-p", str(pid), "-o", "command=")
            return f"{start_ticks} {cmd}" if cmd else ""
        except (OSError, IndexError):
            return ""
    env = dict(os.environ, LC_ALL="C")
    result = sp.run(["ps", "-ww", "-p", str(pid), "-o", "lstart=,command="],
                    stdout=sp.PIPE, text=True, env=env)
    return result.stdout.strip()


def running():
    if state.exists():
        record = json.loads(state.read_text())
        pid = record["pid"]
        if pid > 1 and record["identity"] and identity(pid) == record["identity"]:
            return pid
    return None


def query(*args):
    result = sp.run(args, stdout=sp.PIPE, stderr=sp.DEVNULL, text=True, timeout=10)
    return result.stdout.strip() if result.returncode == 0 else ""


def listeners(port):
    if sys.platform == "darwin":
        data = query("lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp")
        return {int(line[1:]) for line in data.splitlines() if line.startswith("p")}
    # Linux: match LISTEN socket inodes without requiring lsof or ss.
    sockets = set()
    for table in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
        if table.exists():
            for line in table.read_text().splitlines()[1:]:
                fields = line.split()
                if fields[3] == "0A" and int(fields[1].split(":")[1], 16) == port:
                    sockets.add("socket:[" + fields[9] + "]")
    if not sockets:
        return set()
    owners = set()
    for directory in Path("/proc").glob("[0-9]*/fd"):
        try:
            for fd in directory.iterdir():
                try:
                    if os.readlink(fd) in sockets:
                        owners.add(int(directory.parent.name))
                        break
                except OSError:
                    continue
        except OSError:
            continue
    return owners


def manager(pid):
    if sys.platform == "darwin":
        jobs = sp.check_output(["launchctl", "list"], text=True)
        for line in jobs.splitlines():
            fields = line.split(None, 2)
            if len(fields) != 3 or fields[0] != str(pid):
                continue
            domain = f"gui/{os.getuid()}"
            target = domain + "/" + fields[2]
            info = query("launchctl", "print", target)
            path = re.search(r"(?m)^\s*path = (.+)$", info)
            if (not path or not Path(path[1]).is_file()
                    or not re.search(rf"(?m)^\s*pid = {pid}$", info)):
                sys.exit("Cannot verify LaunchAgent configuration.")
            return (["launchctl", "bootout", target],
                    ["launchctl", "bootstrap", domain, path[1]])
    elif sys.platform.startswith("linux"):
        groups = Path(f"/proc/{pid}/cgroup").read_text()
        for group in groups.splitlines():
            units = [part for part in group.split("/") if part.endswith(".service")]
            if not units or re.fullmatch(r"user@\d+\.service", units[-1]):
                continue
            unit = units[-1]
            ctl = ["systemctl"]
            if f"/user@{os.getuid()}.service/" in group:
                ctl.append("--user")
            if query(*ctl, "show", "--property=MainPID", "--value", "--", unit) != str(pid):
                sys.exit("Cannot verify systemd MainPID.")
            return (ctl + ["stop", "--", unit], ctl + ["start", "--", unit])
    return None


def available(host, port):
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((host, port))


def detect(host, port):
    try:
        available(host, port)
        return None
    except OSError as error:
        owners = listeners(port)
        if len(owners) != 1:
            raise
        pid = owners.pop()
        fingerprint = identity(pid)
        if sys.platform == "darwin":
            cwd = query("lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn").splitlines()
            directory = next((line[1:] for line in cwd if line.startswith("n")), "")
        else:
            directory = os.readlink(f"/proc/{pid}/cwd")
        command = query("ps", "-ww", "-p", str(pid), "-o", "command=")
        expected = (f" -m uvicorn server:app --host {host} --port {port}"
                    " --ws-ping-interval 25 --ws-ping-timeout 25")
        if (pid <= 1 or not fingerprint or not directory or Path(directory).resolve() != Path.cwd()
                or not command.endswith(expected)
                or query("ps", "-p", str(pid), "-o", "uid=") != str(os.getuid())):
            sys.exit(f"{error}. Cannot verify VibeOne ownership. No process stopped.")
        control = manager(pid)
        if not control:
            parent = query("ps", "-p", str(pid), "-o", "ppid=")
            shell = query("ps", "-p", parent, "-o", "comm=")
            name = Path(shell).name.lstrip("-")
            detached = False
            if parent == "1":
                if sys.platform == "darwin":
                    detached = name == "launchd"
                elif sys.platform.startswith("linux"):
                    detached = name in ("systemd", "init", "tini", "dumb-init")
            elif sys.platform.startswith("linux") and name == "systemd":
                parent_cmd = query("ps", "-p", parent, "-o", "command=")
                detached = "--user" in parent_cmd.split()
            allowed = ("bash", "zsh", "sh", "fish", "dash", "tmux", "tmux: server", "screen", "SCREEN")
            if not detached and name not in allowed:
                sys.exit(
                    f"Unknown supervisor (PID {pid}, parent {parent or '?'} {name or '?'}). "
                    "Stop the service manually before upgrading."
                )
        return pid, fingerprint, control


def stop(pid, control, host, port):
    if control:
        sp.check_call(control[0])
    else:
        os.kill(pid, signal.SIGTERM)
    wait_stopped(pid, host, port)
    if not control:
        state.unlink(missing_ok=True)


def wait_stopped(pid, host, port):
    for _ in range(150):
        try:
            available(host, port)
            if not pid or not identity(pid):
                return
        except OSError:
            pass
        time.sleep(0.1)
    sys.exit("Service still running. Aborting upgrade.")


def start(host, port, control=None):
    address = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    url = f"http://{'[' + address + ']' if ':' in address else address}:{port}"
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    proc = None
    if control:
        sp.check_call(control[1])
    else:
        with log.open("ab") as output:
            proc = sp.Popen(["bash", "./start.sh"], start_new_session=True,
                            stdin=sp.DEVNULL, stdout=output, stderr=sp.STDOUT)
    try:
        for _ in range(200):
            if proc and proc.poll() is not None:
                break
            time.sleep(0.1)
            try:
                with client.open(url + "/api/health", timeout=1) as response:
                    if json.load(response).get("ok") is not True:
                        continue
            except (OSError, ValueError):
                continue
            if control:
                owners = listeners(port)
                if len(owners) == 1 and manager(owners.pop()) == control:
                    print(f"VibeOne: {url} ({control[0][-1]})")
                    return
                continue
            fingerprint = identity(proc.pid)
            if fingerprint and proc.poll() is None:
                state.write_text(json.dumps(dict(pid=proc.pid, identity=fingerprint)))
                print(f"VibeOne: {url} (PID {proc.pid}). Login token: see .env. Log: {log}")
                return
            break
        detail = control[0][-1] if control else log
        raise RuntimeError(f"Startup failed. Check {detail}")
    except BaseException:
        if control:
            sp.check_call(control[0])
            wait_stopped(None, host, port)
        elif proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait()
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--upgrade", action="store_true")
    parser.add_argument("--no-start", action="store_true")
    args = parser.parse_args()
    if not shutil.which("git"):
        sys.exit("Git required")
    if not (shutil.which("codex") or shutil.which("agy")):
        print("Warning: install and sign in to codex or agy to use an agent.", file=sys.stderr)
    pid = running()
    if pid and not args.upgrade:
        print(f"Already running (PID {pid}). Use ./upgrade.sh to update.")
        return
    if pid and args.no_start:
        sys.exit("Stop the managed service before using --no-start.")
    host, port = configure(args.upgrade)
    if not 1 <= port <= 65535:
        sys.exit("Invalid port")
    external = None
    control = None
    if not pid:
        if args.upgrade and not args.no_start:
            external = detect(host, port)
            if external:
                pid, _, control = external
        else:
            available(host, port)
    if args.upgrade:
        old, new = revision()
    if not args.upgrade and (venv / "bin/python").exists():
        sp.check_call([str(venv / "bin/python"), "-m", "pip", "install", "-r", "requirements.txt"])
        if not args.no_start:
            start(host, port, control)
        return

    # Keep the new environment at a stable path so pip entry points remain valid.
    backup = cache / "previous-venv"
    if backup.is_symlink() or backup.exists():
        sys.exit(f"Inspect leftover backup {backup} first.")
    candidate = Path(tempfile.mkdtemp(prefix="venv-", dir=cache)).resolve()
    switched = updated = stopped = False
    try:
        sp.check_call([sys.executable, "-m", "venv", str(candidate)])
        if args.upgrade:
            requirements = candidate / "requirements.txt"
            requirements.write_text(git("show", new + ":requirements.txt") + "\n")
        else:
            requirements = Path("requirements.txt")
        sp.check_call([str(candidate / "bin/python"), "-m", "pip", "install", "-r", str(requirements)])
        if args.upgrade:
            if git("rev-parse", "HEAD") != old or dirty():
                sys.exit("Checkout changed during preparation.")
            if pid:
                current = detect(host, port) if external else running()
                if current != (external or pid):
                    sys.exit("Managed process changed during upgrade.")
                stop(pid, control, host, port)
                stopped = True
            git("merge", "--ff-only", "--no-overwrite-ignore", new)
            updated = True
        if venv.exists() or venv.is_symlink():
            venv.rename(backup)
        venv.symlink_to(candidate)
        switched = True
        if not args.no_start:
            start(host, port, control)
    except BaseException:
        if switched:
            venv.unlink()
        if backup.exists() or backup.is_symlink():
            backup.rename(venv)
        shutil.rmtree(candidate)
        if updated:
            git("reset", "--keep", old)
            print("Restored previous revision and environment.", file=sys.stderr)
        if stopped:
            start(host, port, control)
        raise
    print("Upgrade successful." if args.upgrade else "Installation successful.")
    if backup.is_symlink():
        previous = backup.resolve()
        backup.unlink()
        if (previous.parent == cache.resolve() and previous.name.startswith("venv-")
                and (previous / "pyvenv.cfg").is_file()):
            shutil.rmtree(previous)
    elif backup.exists():
        backup.rename(cache / ("original-venv-" + secrets.token_hex(4)))


try:
    main()
except (OSError, RuntimeError, ValueError, sp.SubprocessError) as error:
    sys.exit(f"VibeOne: {error}")
PY
