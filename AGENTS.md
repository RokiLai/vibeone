# VibeOne — Project Rules

## Service Restart
- Frontend edits take effect on browser refresh. Restart the service after backend edits.
- **Relay static asset sync**: Whenever frontend files (`index.html`, `templates/*`, `static/*`, `sw.js`, `manifest.json`, `vendor/*`) are modified and verified, automatically rebuild `web_dist/` and sync it to `vibeone-relay` by running `/Volumes/disk-500/Projects/vibeone-relay/scripts/sync_web_dist.sh /Volumes/disk-500/Projects/vibeone` (when the sibling relay directory exists).
- For a LaunchAgent deployment, set `VIBEONE_LAUNCHD_LABEL` to the installed service label. The `.restart_after_turn` marker requests a restart after active turns and push notifications finish.
- **Avoid half-updated live service**: Because the running server reads `index.html` from disk while keeping static asset whitelists (`_STATIC_MEDIA_TYPES`) and template assembly logic in memory, never leave a live service un-restarted after adding new `/static/*` files or `index.html` template includes—coordinate a restart (e.g. via `.restart_after_turn`) immediately after verification passes.

## Verification & Environment
- Python runtime is `.venv/bin/python` (Python 3.9); run `.venv/bin/python -m py_compile server.py` after backend edits.
- After splitting Python classes or modules into mixins/submodules, run a static undefined-name / stale-class-reference check (AST or linter) across all extracted files before restarting, in addition to `py_compile` and `unittest`.
- Validate JS syntax in `index.html` and `sw.js` using `/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc`.
- **Full-bundle browser boot check before sync/restart**: Before running `sync_web_dist.sh` or restarting the live service after frontend edits (especially when other uncommitted frontend files exist in the workspace), build the full bundle, validate `app.bundle.js` syntax with `jsc`, run `tests/test_frontend_assets.py` + `tests/test_index_templates.py`, and boot the assembled page in headless Chromium to confirm zero uncaught runtime JS errors (e.g. `TypeError` on frozen globals) before syncing to `vibeone-relay` or restarting.
- **Headless Chrome binary & keychain flag (macOS)**: Whenever launching headless Chrome/Chromium for automated tests or boot checks on macOS, prefer Playwright's CLI binary `chromium_headless_shell-*/*/chrome-headless-shell` instead of `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` (invoking the full `.app` bundle registers GUI icons in macOS Dock `recent-apps`), and always pass `--use-mock-keychain` to avoid triggering the macOS "login" Keychain password prompt. Note that multi-profile agents (e.g. `agy2`) override `$HOME`, so check `PLAYWRIGHT_BROWSERS_PATH`, `$HOME/Library/Caches/ms-playwright`, and the real user home (`pwd.getpwuid(os.getuid()).pw_dir` + `/Library/Caches/ms-playwright`).
- Supported agent engines: Antigravity CLI (`agy acp --stdio`) and OpenAI Codex (`codex app-server --stdio`).

## Code Organization & Size Limits
- **Max 500 lines per file**: No code file (including `.py`, `.js`, `.css`, `.html`, and test files under `tests/`, excluding third-party `vendor/` files) may exceed 500 lines.
- **Existing oversized files**: Do not add net new lines to files that currently exceed 500 lines; extract new logic or changes into dedicated modules to keep files at or under 500 lines.
- **Bilingual i18n sync**: Whenever adding or updating user-facing Chinese UI strings (HTML templates, placeholders, titles, JS labels/toasts), always add matching English translations in `static/app-i18n-dict.js` (static strings) and/or `static/app-i18n.js` (`ZH_PATTERNS` for dynamic strings) in the same change.

## Platform & Safety Invariants
- **Sidebar removal safety**: Removing a workspace directory or session from the sidebar must NEVER delete local filesystem files or directories—only update SQLite/sidebar tracking state.
- **History preservation**: Prefer `session/resume` / `thread/resume(excludeTurns=True)` whenever SQLite already stores items for a session; never let history replay overwrite existing local user messages/images.
- **iOS Standalone PWA layout**: Keep `<meta name="apple-mobile-web-app-status-bar-style" content="black">` (do NOT change to `black-translucent`, which causes a 59pt bottom dead zone in iOS WKWebView).
- **iOS Web Push**:
  - In `sw.js`, ALWAYS call `self.registration.showNotification(...)` on `push` events (foreground anti-disturb suppression must be enforced server-side so Apple WebKit does not revoke subscriptions).
  - In `pywebpush`, pass a `Vapid` object (`Vapid.from_pem(...)`) instead of a raw PEM string, and use a valid domain for `VIBEONE_VAPID_SUBJECT` (never `@localhost`).
