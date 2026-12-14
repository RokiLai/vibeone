"""Regression tests for per-session queued prompt bar isolation in frontend."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    return jsc if os.path.isfile(jsc) else (shutil.which("jsc") or "")


class QueueSessionIsolationFrontendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.jsc = _find_jsc()
        if not self.jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

    def _run_jsc(self, script: str):
        proc = subprocess.run([self.jsc, "-e", script], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            self.fail(f"jsc failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def _dom_preamble(self) -> str:
        return """
class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...xs) { xs.forEach((x) => this.set.add(x)); }
  remove(...xs) { xs.forEach((x) => this.set.delete(x)); }
  toggle(x, force) {
    if (force === undefined) {
      if (this.set.has(x)) { this.set.delete(x); return false; }
      this.set.add(x); return true;
    }
    if (force) this.set.add(x); else this.set.delete(x);
    return Boolean(force);
  }
  contains(x) { return this.set.has(x); }
}
class FakeEl {
  constructor(id = '') {
    this.id = id;
    this.children = [];
    this.classList = new FakeClassList();
    this.dataset = {};
    this.style = {};
    this._innerHTML = '';
    this.textContent = '';
    this.value = '';
    this.title = '';
    this.disabled = false;
  }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(v) { this._innerHTML = String(v || ''); this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener() {}
  querySelector() { return new FakeEl(); }
  querySelectorAll() { return []; }
}
const _domById = new Map();
const document = {
  visibilityState: 'visible',
  getElementById(id) {
    if (!_domById.has(id)) {
      const el = new FakeEl(id);
      if (id === 'auth-overlay' || id === 'offline-overlay') el.classList.add('hidden');
      _domById.set(id, el);
    }
    return _domById.get(id);
  },
  createElement() { return new FakeEl(); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const window = {
  location: { protocol: 'http:', host: '127.0.0.1:8080', pathname: '/', search: '' },
  addEventListener() {},
  matchMedia() { return { matches: false }; },
};
const localStorage = { _m: new Map(), getItem(k) { return this._m.get(k) || null; }, setItem(k, v) { this._m.set(k, String(v)); }, removeItem(k) { this._m.delete(k); } };
const navigator = { userAgent: 'test' };
const history = { replaceState() {} };
const marked = { setOptions() {}, parse(x) { return x; } };
function setTimeout(fn) { return 1; }
function clearTimeout() {}
function setInterval() { return 1; }
function clearInterval() {}
"""

    def test_queue_bar_is_bound_to_session_and_cleared_on_switch(self):
        boot_js = (ROOT / "static" / "app-bootstrap.js").read_text(encoding="utf-8")
        helpers_js = (ROOT / "static" / "app-chat-helpers.js").read_text(encoding="utf-8")
        ws_js = (ROOT / "static" / "app-websocket.js").read_text(encoding="utf-8")
        profiles_js = (ROOT / "static" / "app-profiles.js").read_text(encoding="utf-8")
        harness = f"""
{self._dom_preamble()}
const WebSocket = {{ CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 }};
class URLSearchParams {{ constructor() {{ this.p = []; }} set(k, v) {{ this.p.push(k + '=' + v); }} toString() {{ return this.p.join('&'); }} }}
let createdWs = null;
function isAuthRequired() {{ return false; }}
function openVibeSocket() {{ createdWs = {{ readyState: 1, send() {{}}, close() {{ this.readyState = 3; }} }}; return createdWs; }}
const pushState = {{}};
let queueRenderSnapshots = [];
function renderQueueBar() {{
  const active = getActiveQueuedPrompts();
  els.queueBar.classList.toggle('hidden', !active.length);
  queueRenderSnapshots.push({{
    profile: state.currentProfile,
    sid: state.currentSessionId,
    owner: state.queuedPromptsOwner,
    visibleCount: active.length,
    hidden: els.queueBar.classList.contains('hidden'),
  }});
}}
function showToast() {{}} function showAuthOverlay() {{}} function loadSidebarSessions() {{}}
function isSidebarSessionsVisible() {{ return false; }} function renderSidebarSessions() {{}}
function loadProfiles() {{}} function renderProfileHeader() {{}} function renderProfileList() {{}} function persistCurrentView() {{}}
function applyStatus(s) {{
  if (s && s.current_profile) state.currentProfile = s.current_profile;
  if (s && s.session_id) state.currentSessionId = s.session_id;
  renderQueueBar();
}}
function applyUsage() {{}} function renderPermissions() {{}}
function scrollToBottom() {{}} function collapseCompletedProcessGroups() {{}} function resetFullTextSearchState() {{}}
function updateComposerActionButton() {{}} function showSessionSwitchPlaceholder() {{}}
function cacheCurrentSessionView() {{}} function restoreCachedSessionView() {{ return false; }}
function createOrUpdateItemDom() {{}}
function renderAllItems(items) {{ state.items = items.slice(); state.itemsById = new Map(items.map((x) => [x.id, x])); }}
{boot_js}
{helpers_js}
{ws_js}
{profiles_js}

state.booted = true;
state.currentProfile = 'agy';
state.currentSessionId = 's1';
state.profiles = [
  {{ name: 'agy', backend: 'agy', warm: true, email: 'a@test' }},
  {{ name: 'codex', backend: 'codex', warm: true, email: 'c@test' }},
];
connectWs();

// 1. Snapshot for s1 populates queue bound to agy::s1
createdWs.onmessage({{ data: JSON.stringify({{
  type: 'snapshot',
  data: {{
    current_profile: 'agy',
    session_id: 's1',
    queued_prompts: [{{ id: 'q1', text: 'follow up 1' }}],
    items: [],
    total_items: 0,
  }},
}}) }});
const afterS1Snap = {{
  owner: state.queuedPromptsOwner,
  activeLen: getActiveQueuedPrompts().length,
  barHidden: els.queueBar.classList.contains('hidden'),
}};

// 2. If session changes without clearing queuedPrompts, getActiveQueuedPrompts still hides foreign queue
state.currentSessionId = 's2';
renderQueueBar();
const afterForeignSid = {{
  activeLen: getActiveQueuedPrompts().length,
  barHidden: els.queueBar.classList.contains('hidden'),
}};

// 3. Switching back to s1 and then switching profile clears queuedPrompts immediately
state.currentSessionId = 's1';
renderQueueBar();
switchProfile('codex');
const duringProfileSwitch = {{
  owner: state.queuedPromptsOwner,
  rawLen: state.queuedPrompts.length,
  activeLen: getActiveQueuedPrompts().length,
  barHidden: els.queueBar.classList.contains('hidden'),
}};

// 4. Foreign queue_update from old session during switch is ignored
createdWs.onmessage({{ data: JSON.stringify({{
  type: 'queue_update',
  profile: 'agy',
  session_id: 's1',
  data: [{{ id: 'q_leak', text: 'should not leak' }}],
}}) }});
const afterForeignQueueEvent = {{
  rawLen: state.queuedPrompts.length,
  activeLen: getActiveQueuedPrompts().length,
  barHidden: els.queueBar.classList.contains('hidden'),
}};

// 5. Target snapshot for codex::c1 applies c1's own empty queue
createdWs.onmessage({{ data: JSON.stringify({{
  type: 'snapshot',
  data: {{
    current_profile: 'codex',
    session_id: 'c1',
    queued_prompts: [],
    items: [],
    total_items: 0,
  }},
}}) }});
// And queue_update for codex::c1 updates normally
createdWs.onmessage({{ data: JSON.stringify({{
  type: 'queue_update',
  profile: 'codex',
  session_id: 'c1',
  data: [{{ id: 'qc1', text: 'codex queued' }}],
}}) }});
const afterCodexQueue = {{
  owner: state.queuedPromptsOwner,
  activeIds: getActiveQueuedPrompts().map((x) => x.id),
  barHidden: els.queueBar.classList.contains('hidden'),
}};

print(JSON.stringify({{
  afterS1Snap,
  afterForeignSid,
  duringProfileSwitch,
  afterForeignQueueEvent,
  afterCodexQueue,
}}));
"""
        out = self._run_jsc(harness)
        self.assertEqual(out["afterS1Snap"], {"owner": "agy::s1", "activeLen": 1, "barHidden": False})
        self.assertEqual(out["afterForeignSid"], {"activeLen": 0, "barHidden": True})
        self.assertEqual(
            out["duringProfileSwitch"],
            {"owner": "", "rawLen": 0, "activeLen": 0, "barHidden": True},
        )
        self.assertEqual(
            out["afterForeignQueueEvent"],
            {"rawLen": 0, "activeLen": 0, "barHidden": True},
        )
        self.assertEqual(
            out["afterCodexQueue"],
            {"owner": "codex::c1", "activeIds": ["qc1"], "barHidden": False},
        )

    def test_all_session_switch_entries_clear_queued_prompts(self):
        expected_files = [
            "static/app-sidebar.js",
            "static/app-profiles.js",
            "static/app-handoff.js",
            "static/app-pickers.js",
            "static/app-sidebar-search.js",
        ]
        for rel in expected_files:
            content = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("clearQueuedPrompts", content, f"{rel} should clear queued prompts on switch")


if __name__ == "__main__":
    unittest.main()
