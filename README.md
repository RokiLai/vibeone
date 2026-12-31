# VibeOne

<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

**Continue your desktop AI coding sessions from your phone.**

VibeOne is a self-hosted web console for **OpenAI Codex CLI** and **Antigravity CLI** running on your own machine. Kick off a bug fix or refactor before stepping away from your desk, then monitor streaming progress, review Git diffs, approve permissions, and send follow-up prompts right from your phone. Your code, session history, and CLI credentials stay strictly on your local computer.

---

## Highlights

- **Local loopback-only, zero-login desktop use**: Open `http://127.0.0.1:8765` on your computer with no login screen. Direct LAN, public, reverse-proxied, and cross-origin requests are rejected at the host boundary.
- **Keep coding away from your desk via E2EE Relay**: Sign in on your phone or another browser with **Email + Passkey** via [vibeone-relay](https://github.com/RokiLai/vibeone-relay). Stream live output, inspect Git diffs, approve tool permissions, and receive iOS Web Push notifications when tasks finish or need approval.
- **Account-scoped multi-device binding**: Link one or more work computers to your Relay account via QR code or 12-character code in Settings. Once linked, any phone or browser signed in to the same account can access the workspace directly.
- **Unified multi-account, dual-engine & collaboration control**: Switch seamlessly between multiple Codex and Antigravity accounts with background prewarming, per-account model/reasoning preferences, Mermaid diagram rendering, and multi-account Agent collaboration.
- **Cloud Muse on Relay**: Cloud-hosted Muse chat and API Key management live exclusively on Relay accounts (local mode stays focused on Codex/Antigravity development).
- **Direct local official CLI integration**: Talks directly to `codex app-server --stdio` and `agy acp --stdio` over stdio ([Codex integration guide](https://developers.openai.com/blog/codex-as-a-platform) · [Antigravity ACP docs](https://antigravity.google/docs/cli/acp/)). Your code, session history, and CLI credentials stay on your own machine.

---

## Quick Start

### Prerequisites

- **Python 3.9+** and **Git**
- At least one of the following CLIs installed and signed in:
  - **OpenAI Codex CLI (`codex`)**: signed in via terminal (`~/.codex` or `OPENAI_API_KEY`)
  - **Antigravity CLI (`agy`)**: signed in via terminal (multi-account profiles in `~/.config/agy/profiles/<name>`)

### One-command install and upgrade (macOS / Linux)

Install Git, Python 3.9+ with venv and pip, and curl. The command below runs the installer from the official repository and clones into `~/Projects/vibeone`. Set `VIBEONE_INSTALL_DIR` beforehand to choose a different new directory.

```bash
curl -fsSL https://raw.githubusercontent.com/RokiLai/vibeone/main/install.sh | bash
```

In an existing checkout, run `./install.sh` from the project root. It prepares the virtual environment, installs dependencies, and initializes `.env` if missing while preserving existing settings. Once the background service starts, open `http://127.0.0.1:8765` locally with no login required. Logs are in `.cache/service.log`.

Wait for sessions to finish before upgrading. The service will briefly stop.

```bash
cd ~/Projects/vibeone
./upgrade.sh
```

- Upgrades require a clean checkout and fast-forward to the current branch’s upstream. The installer prepares dependencies before restarting the service it manages. If startup fails its health check, it restores the previous code and environment and attempts to restart the old service.
- The scripts preserve `.env`, the database and uploads. Rollback does not undo database migrations. Back up important data first. Keep the managed virtual environment in `.cache/venv-*` intact.
- Run the upgrade as the service user. For this checkout’s standard `start.sh` command, the script detects macOS GUI LaunchAgents and Linux systemd units (user or system) by listening PID. It stops and restarts the same job. You need permission to control that job. No boot registration is added.
- A directly shell-launched `./start.sh` restarts in the background with the current environment and `.env`. For custom commands, unknown supervisors or temporary environment overrides, stop the service yourself, run `./upgrade.sh --no-start`, then restart it as usual. This mode skips health checks. Use `./install.sh --no-start` for an offline install.

### Manual install and launch

```bash
git clone https://github.com/RokiLai/vibeone.git
cd vibeone

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp .env.example .env
# Optional: set VIBEONE_RELAY_URL in .env if you want remote access via VibeOne Relay

./start.sh
```

Open `http://127.0.0.1:8765` in your local browser—loopback access requires no login.

---

## Mobile Remote Access (E2EE Relay) & iPhone Push

> **Access boundary**: Local VibeOne only accepts direct loopback requests (`127.0.0.1` / `localhost`) and in-process Relay bridge scopes. Public/LAN direct access and reverse-proxied direct access are intentionally disabled; all remote access goes through **VibeOne Relay** with end-to-end encryption (ECDH P-256 + HKDF-SHA256 + AES-256-GCM).

### Connect via VibeOne Relay

1. Deploy or point to your `vibeone-relay` instance and set `VIBEONE_RELAY_URL` in your local `.env`, then restart VibeOne.
2. Open your Relay HTTPS URL on your phone or browser and sign in with **Email + Passkey** (invitation-based registration).
3. Link your computer to your account:
   - On your computer, open `http://127.0.0.1:8765` → **Settings → Work device linking → Link account** to display a QR code and 12-character code.
   - On your phone, open **Settings → Relay account center → Add Device**, scan the QR code or enter the code, and confirm.
4. Once linked to your account, any phone or browser signed in to the same account can connect to that computer's workspace automatically. You can unbind from either side at any time without deleting local files or sessions.

### Enable iPhone Push Notifications (iOS PWA)

1. Set `VIBEONE_VAPID_SUBJECT=mailto:your@domain.com` in `.env` (must use a real domain, never `@localhost`) and restart VibeOne.
2. Open your Relay HTTPS URL in iPhone Safari and tap **Share → Add to Home Screen**.
3. Launch VibeOne from the Home Screen icon, open Settings, and enable Web Push notifications.

---

## Environment Variables

Common settings (see [.env.example](.env.example) for a starter template):

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `VIBEONE_HOST` | No | `127.0.0.1` | Bind host (keep loopback) |
| `VIBEONE_PORT` | No | `8765` | Bind port |
| `VIBEONE_WORKDIR` | No | Repo root | Default workspace directory |
| `VIBEONE_RELAY_URL` | No | None | E2EE Relay WebSocket/HTTPS URL for remote access |
| `VIBEONE_VAPID_SUBJECT` | No | `mailto:admin@example.com` | Contact email for Web Push VAPID (valid domain required) |

<details>
<summary>Show advanced configuration (modes, prewarming, CLI paths, LaunchAgent)</summary>

| Variable | Default | Description |
| --- | --- | --- |
| `VIBEONE_DEFAULT_MODE` | `auto` | Default permission mode when creating/resuming sessions |
| `VIBEONE_PREWARM_PROFILES` | `all` | Profiles to prewarm asynchronously on startup (`all`, comma-separated names, or `none`) |
| `VIBEONE_MAX_UPLOAD_BYTES` | `26214400` (25MB) | Max upload size per image |
| `VIBEONE_LAUNCHD_LABEL` | `local.vibeone` | macOS LaunchAgent label for `.restart_after_turn` deferred restarts |
| `AGY_PROFILE` | Auto-detected (prefers logged-in profile) | Default profile selected on first launch |
| `AGY_PROFILES_DIR` | `~/.config/agy/profiles` | Antigravity multi-account profiles directory |
| `AGY_BIN` / `AGY_REAL_BIN` | Auto-discovered from `~/.local/bin` and `PATH` | Custom `agy` binary path |
| `CODEX_BIN` | Auto-discovered from `PATH` / Homebrew | Custom `codex` binary path |
| `CODEX_HOME` | `~/.codex` | Custom Codex config directory |

> Binary discovery checks environment variables first, then `PATH` and common install locations—no code changes needed across machines.

</details>

---

## Development & Testing

```bash
# Backend syntax check
.venv/bin/python -m py_compile server.py vibeone/*.py vibeone/engines/*.py

# Run unit tests
.venv/bin/python -m unittest discover -s tests -v
```

- Frontend edits (`index.html`, `static/*`) take effect on browser refresh without restarting the server.
- Backend Python edits require a service restart; under a macOS LaunchAgent, creating `.restart_after_turn` triggers a clean restart after active turns and push notifications finish.

<details>
<summary>Project Structure</summary>

```text
vibeone/
├── server.py               # FastAPI entrypoint & HTTP / WebSocket API
├── start.sh                # Startup script (loads .env & PATH)
├── .env.example            # Environment variable template
├── index.html              # Frontend entrypoint
├── manifest.json           # PWA manifest
├── sw.js                   # Service Worker (offline shell cache & Web Push)
├── requirements.txt        # Python dependencies
├── vibeone/
│   ├── config.py           # Env vars, binary discovery & profile resolution
│   ├── host_access.py      # Loopback-only & Relay-bridge access boundary
│   ├── device_binding.py   # Host-to-Relay account binding & token storage
│   ├── account_channel.py  # E2EE Relay v2 account channel handler
│   ├── store.py            # SQLite persistence for sessions, items & metadata
│   ├── auth_flow.py        # In-browser CLI login flow manager
│   ├── push.py             # VAPID Web Push manager
│   ├── quota.py            # Account quota queries
│   ├── collaboration/      # Multi-account Agent collaboration engine & routes
│   ├── routes/             # Modular FastAPI routers (sessions, profiles, relay, ws, etc.)
│   └── engines/
│       ├── acp.py          # Antigravity ACP engine wrapper
│       ├── codex.py        # OpenAI Codex App-Server engine wrapper
│       └── pool.py         # Multi-account hot-switch pool & prewarming
├── static/                 # Modular frontend scripts & styles (app-*.js, app.css)
├── vendor/                 # Bundled frontend libraries (Tailwind CSS, marked, highlight.js, DOMPurify)
├── icons/                  # PWA icons
└── tests/                  # Unit tests
```

</details>

---

## License

VibeOne is released under the [MIT License](LICENSE). Bundled third-party frontend assets are distributed under [their respective licenses](vendor/README.md).
