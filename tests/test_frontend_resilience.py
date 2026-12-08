"""Frontend resilience tests for WS backoff, profile login polling, and Relay telemetry."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    if os.path.isfile(jsc):
        return jsc
    return shutil.which("jsc") or ""


class FrontendResilienceTest(unittest.TestCase):
    def _run_jsc(self, script: str) -> dict:
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")
        res = subprocess.run([jsc, "-e", script], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"jsc failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return json.loads(res.stdout.strip())

    def test_ws_backoff_stable_reset_and_hidden_pause(self):
        ws_js = (ROOT / "static" / "app-websocket.js").read_text(encoding="utf-8")
        harness = f"""
let nowMs = 10000;
Date.now = () => nowMs;
Math.random = () => 0.5; // jitter = 1.0

let nextTimerId = 1;
const timers = new Map();
function setTimeout(fn, ms) {{
  const id = nextTimerId++;
  timers.set(id, {{ fn, ms, interval: false }});
  return id;
}}
function clearTimeout(id) {{ timers.delete(id); }}
function setInterval(fn, ms) {{
  const id = nextTimerId++;
  timers.set(id, {{ fn, ms, interval: true }});
  return id;
}}
function clearInterval(id) {{ timers.delete(id); }}

const docListeners = {{}};
const winListeners = {{}};
const document = {{
  visibilityState: 'visible',
  addEventListener(ev, fn) {{ docListeners[ev] = fn; }},
  getElementById() {{ return null; }},
}};
const window = {{
  addEventListener(ev, fn) {{ winListeners[ev] = fn; }},
  sessionStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
  localStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
}};
const WebSocket = {{ CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 }};
class URLSearchParams {{
  constructor() {{ this._p = []; }}
  set(k, v) {{ this._p.push(`${{k}}=${{v}}`); }}
  toString() {{ return this._p.join('&'); }}
}}
const els = {{
  connDot: {{ className: '' }},
  authOverlay: {{ classList: {{ contains: () => true }} }},
  offlineOverlay: {{ classList: {{ contains: () => true }} }},
  chatList: {{ addEventListener() {{}} }},
}};
const state = {{
  ws: null, reconnectTimer: null, reconnectDelay: 1000,
  heartbeatTimer: null, pongTimer: null, connectTimer: null,
  lastWsMessageAt: 0, manualClose: false, booted: true,
  currentProfile: 'agy', currentSessionId: 's1',
  items: [], itemsById: new Map(), pendingPermissions: new Map(),
}};
const pushState = {{}};
const tracked = [];
const VibeTelemetry = {{
  getClientId: () => 'c_test',
  getPageId: () => 'p_test',
  track(ev, data) {{ tracked.push({{ ev, data }}); }},
  noteWsMessage() {{}},
  recordSpan() {{}},
}};

const sockets = [];
function openVibeSocket(path) {{
  const s = {{ path, readyState: 0, send() {{}}, close() {{ this.readyState = 3; }} }};
  sockets.push(s);
  return s;
}}
function showToast() {{}}
function showAuthOverlay() {{}}
function loadSidebarSessions() {{}}

{ws_js}

// 1. Short-lived connections (< 15s) should back off exponentially (1000 -> 2000 -> 4000)
connectWs();
let s1 = sockets[sockets.length - 1];
s1.readyState = 1; s1.onopen();
nowMs += 4000;
s1.readyState = 3; s1.onclose({{ code: 1006, reason: 'relay_closed' }});
const d1 = tracked[tracked.length - 1].data.delay;
const next1 = state.reconnectDelay;

// Fire reconnect timer
const t1 = timers.get(state.reconnectTimer);
t1.fn();
let s2 = sockets[sockets.length - 1];
s2.readyState = 1; s2.onopen();
nowMs += 4000;
s2.readyState = 3; s2.onclose({{ code: 1006, reason: 'relay_closed' }});
const d2 = tracked[tracked.length - 1].data.delay;
const next2 = state.reconnectDelay;

// 2. Staying open >= 15s resets reconnectDelay to 1000 via stableTimer
const t2 = timers.get(state.reconnectTimer);
t2.fn();
let s3 = sockets[sockets.length - 1];
s3.readyState = 1; s3.onopen();
const stableEntry = timers.get(state.stableTimer);
nowMs += 16000;
stableEntry.fn();
const afterStable = state.reconnectDelay;

// 3. Page hidden pauses reconnect scheduling
document.visibilityState = 'hidden';
docListeners.visibilitychange();
s3.readyState = 3; s3.onclose({{ code: 1006, reason: 'relay_closed' }});
const hiddenTimer = state.reconnectTimer;
const hiddenClose = tracked[tracked.length - 1].data;

// 4. Pending reconnect timer is cleared when switching to hidden
document.visibilityState = 'visible';
connectWs();
let s4 = sockets[sockets.length - 1];
s4.readyState = 3; s4.onclose({{ code: 1006, reason: 'relay_closed' }});
const hadTimerBeforeHide = state.reconnectTimer !== null;
document.visibilityState = 'hidden';
docListeners.visibilitychange();
const timerAfterHide = state.reconnectTimer;

print(JSON.stringify({{
  d1, next1, d2, next2, afterStable, hiddenTimer, hiddenClose, hadTimerBeforeHide, timerAfterHide
}}));
"""
        out = self._run_jsc(harness)
        self.assertEqual(out["d1"], 1000)
        self.assertEqual(out["next1"], 2000)
        self.assertEqual(out["d2"], 2000)
        self.assertEqual(out["next2"], 4000)
        self.assertEqual(out["afterStable"], 1000)
        self.assertIsNone(out["hiddenTimer"])
        self.assertEqual(out["hiddenClose"].get("paused"), "hidden")
        self.assertTrue(out["hadTimerBeforeHide"])
        self.assertIsNone(out["timerAfterHide"])

    def test_profile_login_polling_stops_on_404_and_repeated_5xx(self):
        login_js = (ROOT / "static" / "app-profile-login.js").read_text(encoding="utf-8")
        dict_js = (ROOT / "static" / "app-i18n-dict.js").read_text(encoding="utf-8")
        self.assertIn("登录会话已失效（服务可能已重启），请点击重试重新发起登录。", dict_js)
        self.assertIn("获取登录状态连续失败，请点击重试重新发起登录。", dict_js)

        harness = f"""
let clearedIntervals = [];
function setInterval(fn, ms) {{ return 99; }}
function clearInterval(id) {{ clearedIntervals.push(id); }}

const domNodes = {{}};
function makeNode(id) {{
  const classes = new Set();
  return {{
    id,
    textContent: '',
    className: '',
    disabled: false,
    href: '',
    value: '',
    classList: {{
      add(c) {{ classes.add(c); }},
      remove(c) {{ classes.delete(c); }},
      toggle(c, force) {{ if (force) classes.add(c); else classes.delete(c); }},
      contains(c) {{ return classes.has(c); }},
    }},
    addEventListener() {{}},
  }};
}}
function $(id) {{
  if (!domNodes[id]) domNodes[id] = makeNode(id);
  return domNodes[id];
}}
const els = {{ chatList: {{ addEventListener() {{}} }} }};
const state = {{ itemsById: new Map() }};
const profileLoginState = {{
  flowId: '', profile: 'agy2', backend: 'agy', status: '',
  authUrl: '', userCode: '', pollTimer: null,
}};
function getProfileBackend() {{ return 'agy'; }}
function showToast() {{}}
async function loadProfiles() {{}}

let mockStatuses = [];
async function apiFetch(url) {{
  const status = mockStatuses.shift() ?? 200;
  return {{ ok: status >= 200 && status < 300, status, async json() {{ return {{}}; }} }};
}}

{login_js}

(async () => {{
  // Case 1: 404 stops immediately
  profileLoginState.flowId = 'auth_404';
  profileLoginState.pollTimer = 101;
  mockStatuses = [404];
  await pollProfileLoginStatus();
  const after404 = {{
    flowId: profileLoginState.flowId,
    pollTimer: profileLoginState.pollTimer,
    status: profileLoginState.status,
    errorText: $('profile-login-status-text').textContent,
    retryHidden: $('btn-profile-login-retry').classList.contains('hidden'),
  }};

  // Case 2: 5 consecutive 500s stop polling
  profileLoginState.flowId = 'auth_500';
  profileLoginState.pollTimer = 202;
  profileLoginState.pollErrorCount = 0;
  mockStatuses = [500, 500, 500, 500, 500];
  for (let i = 0; i < 4; i++) await pollProfileLoginStatus();
  const after4Errors = {{ flowId: profileLoginState.flowId, pollTimer: profileLoginState.pollTimer }};
  await pollProfileLoginStatus();
  const after5Errors = {{
    flowId: profileLoginState.flowId,
    pollTimer: profileLoginState.pollTimer,
    status: profileLoginState.status,
    errorText: $('profile-login-status-text').textContent,
  }};

  print(JSON.stringify({{ after404, after4Errors, after5Errors, clearedIntervals }}));
}})();
"""
        out = self._run_jsc(harness)
        self.assertEqual(out["after404"]["flowId"], "")
        self.assertIsNone(out["after404"]["pollTimer"])
        self.assertEqual(out["after404"]["status"], "failed")
        self.assertFalse(out["after404"]["retryHidden"])
        self.assertIn("失效", out["after404"]["errorText"])
        self.assertEqual(out["after4Errors"]["flowId"], "auth_500")
        self.assertEqual(out["after4Errors"]["pollTimer"], 202)
        self.assertEqual(out["after5Errors"]["flowId"], "")
        self.assertIsNone(out["after5Errors"]["pollTimer"])
        self.assertEqual(out["after5Errors"]["status"], "failed")
        self.assertIn(101, out["clearedIntervals"])
        self.assertIn(202, out["clearedIntervals"])

    def test_relay_telemetry_skips_when_host_offline_and_backs_off_on_error(self):
        telemetry_js = (ROOT / "static" / "app-telemetry.js").read_text(encoding="utf-8")
        harness = f"""
let nowMs = 50000;
Date.now = () => nowMs;
const location = {{ origin: 'http://localhost' }};
const navigator = {{ onLine: true, language: 'zh-CN', platform: 'MacIntel' }};
const performance = {{ now: () => 100 }};
const state = {{ currentSessionId: 's1', currentProfile: 'agy', manualClose: false, items: [] }};
const els = {{ authOverlay: {{ classList: {{ contains: () => true }} }} }};
function setTimeout() {{ return 1; }}
function clearTimeout() {{}}
const document = {{ visibilityState: 'visible', addEventListener() {{}} }};

let hostOnline = false;
let relayFetchCalls = 0;
let shouldReject = true;
const window = {{
  innerWidth: 390, innerHeight: 844, devicePixelRatio: 2,
  localStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
  addEventListener() {{}},
  requestAnimationFrame() {{ return 1; }},
  cancelAnimationFrame() {{}},
  fetch() {{ return Promise.resolve({{ ok: true, status: 200 }}); }},
  vibeTransport: {{
    getMode: () => 'relay',
    apiFetch(url, init) {{
      relayFetchCalls += 1;
      if (shouldReject) return Promise.reject(new Error('Relay RPC timeout: POST /api/telemetry'));
      return Promise.resolve({{ ok: true, status: 200 }});
    }},
  }},
  vibeRelay: {{
    isHostOnline: () => hostOnline,
  }},
}};

{telemetry_js}

(async () => {{
  // 1. Host offline -> skipped
  VibeTelemetry.track('test_ev_1');
  VibeTelemetry.flush(false);
  const callsWhileOffline = relayFetchCalls;

  // 2. Host online -> fails once, enters 30s backoff
  hostOnline = true;
  VibeTelemetry.flush(false);
  for (let i = 0; i < 6; i++) await Promise.resolve();
  const callsAfterFirstFail = relayFetchCalls;

  // 3. Immediate second flush within backoff -> skipped
  VibeTelemetry.track('test_ev_2');
  VibeTelemetry.flush(false);
  const callsDuringBackoff = relayFetchCalls;

  // 4. After 31s backoff expires -> sends again
  nowMs += 31000;
  shouldReject = false;
  VibeTelemetry.flush(false);
  for (let i = 0; i < 6; i++) await Promise.resolve();
  const callsAfterBackoff = relayFetchCalls;

  print(JSON.stringify({{ callsWhileOffline, callsAfterFirstFail, callsDuringBackoff, callsAfterBackoff }}));
}})();
"""
        out = self._run_jsc(harness)
        self.assertEqual(out["callsWhileOffline"], 0)
        self.assertEqual(out["callsAfterFirstFail"], 1)
        self.assertEqual(out["callsDuringBackoff"], 1)
        self.assertEqual(out["callsAfterBackoff"], 2)

    def test_relay_fetch_does_not_leak_rpc_timeout_timer_when_connect_fails(self):
        relay_js = (ROOT / "static" / "app-transport-relay.js").read_text(encoding="utf-8")
        harness = f"""
let activeTimers = new Map();
let nextId = 1;
function setTimeout(fn, ms) {{
  const id = nextId++;
  activeTimers.set(id, {{ fn, ms }});
  return id;
}}
function clearTimeout(id) {{ activeTimers.delete(id); }}

const storage = {{
  vibeone_relay_cred_v1: JSON.stringify({{
    deviceId: 'dev1', clientId: 'cli1', hostPubB64: 'pub',
    publicKeyB64: 'cpub', privateJwk: {{ kty: 'EC' }}, relayUrl: 'https://relay.example.com',
  }}),
}};
const window = {{
  localStorage: {{
    getItem(k) {{ return storage[k] || null; }},
    setItem(k, v) {{ storage[k] = String(v); }},
    removeItem(k) {{ delete storage[k]; }},
  }},
  dispatchEvent() {{}},
}};
class WebSocket {{
  constructor() {{
    this.readyState = 0;
    Promise.resolve().then(() => {{
      if (typeof this.onclose === 'function') this.onclose();
    }});
  }}
  close() {{}}
}}
let registeredDriver = null;
const VibeTransport = {{
  registerDriver(mode, drv) {{ registeredDriver = drv; }},
  async encodeRequestBody() {{ return {{ bytes: new Uint8Array(0), contentType: '' }}; }},
  setConfig() {{}},
  getMode() {{ return 'relay'; }},
}};
const VibeCrypto = {{}};

{relay_js}

(async () => {{
  let caughtErr = '';
  try {{
    await registeredDriver.fetch('/api/telemetry', {{ method: 'POST', body: '{{}}' }}, {{ relayUrl: 'https://relay.example.com' }});
  }} catch (err) {{
    caughtErr = String(err && err.message || err);
  }}
  print(JSON.stringify({{ caughtErr, remainingTimers: activeTimers.size }}));
}})();
"""
        out = self._run_jsc(harness)
        self.assertIn("Relay WebSocket closed before ready", out["caughtErr"])
        self.assertEqual(out["remainingTimers"], 0)

    def test_snapshot_reconnect_updates_equal_length_seventh_and_expanded_tool(self):
        ws_js = (ROOT / "static" / "app-chat-helpers.js").read_text(encoding="utf-8") + "\n" + (ROOT / "static" / "app-websocket.js").read_text(encoding="utf-8")
        harness = f"""
let createdWs = null;
const domUpdates = [];
let renderAllCount = 0;
function setTimeout() {{ return 1; }}
function clearTimeout() {{}}
function setInterval() {{ return 2; }}
function clearInterval() {{}}
const document = {{ visibilityState: 'visible', getElementById() {{ return null; }}, addEventListener() {{}} }};
const window = {{ location: {{ protocol: 'http:', host: '127.0.0.1:8080', pathname: '/', search: '' }}, addEventListener() {{}} }};
const navigator = {{ onLine: true }};
class URLSearchParams {{ constructor() {{ this.p = []; }} set(k, v) {{ this.p.push(k + '=' + v); }} toString() {{ return this.p.join('&'); }} }}
class WebSocket {{ constructor() {{ this.readyState = 1; createdWs = this; }} send() {{}} close() {{}} }}
WebSocket.OPEN = 1; WebSocket.CONNECTING = 0; WebSocket.CLOSED = 3;
function openVibeSocket() {{ return new WebSocket(); }}
function applyStatus(snap) {{ state.currentSessionId = snap.session_id; }}
function persistCurrentView() {{}}
function applyUsage() {{}}
function setWsStatus() {{}}
function setConnBanner() {{}}
function renderPermissions() {{}}
function renderQueueBar() {{}}
function loadSidebarSessions() {{}}
const pushState = {{ subscribed: false }}; function loadPushStatus() {{}}
function createOrUpdateItemDom(it) {{ domUpdates.push({{ id: it.id, text: it.text || '', status: it.status || '', output: it.output || '' }}); }}
function renderAllItems() {{ renderAllCount += 1; }}
const els = {{ authOverlay: {{ classList: {{ contains(c) {{ return c === 'hidden'; }} }} }}, connDot: {{ className: '' }} }};
const state = {{
  currentSessionId: 's1',
  currentProfile: 'default',
  lastSessionByProfile: new Map(),
  pendingPermissions: new Map(),
  items: [
    {{ id: 'i1', type: 'assistant', text: 'item-1' }},
    {{ id: 'i2', type: 'assistant', text: 'item-2' }},
    {{ id: 'i3', type: 'tool', name: 'bash', title: 'run', status: 'running', output: 'full-out', args: {{ cmd: 'ls' }}, detail_deferred: false }},
    {{ id: 'i4', type: 'assistant', text: 'item-4' }},
    {{ id: 'i5', type: 'assistant', text: 'item-5' }},
    {{ id: 'i6', type: 'assistant', text: 'item-6' }},
    {{ id: 'i7', type: 'assistant', text: 'item-7' }},
    {{ id: 'i8', type: 'assistant', text: '尚未完成' }},
  ],
  itemsById: new Map(),
  totalItems: 8,
  itemsOffset: 0,
  hasMoreItems: false,
  reconnectDelay: 1000,
}};
for (const it of state.items) state.itemsById.set(it.id, it);

{ws_js}

connectWs();
createdWs.onmessage({{
  data: JSON.stringify({{
    type: 'snapshot',
    data: {{
      session_id: 's1',
      current_profile: 'default',
      total_items: 8,
      items_offset: 0,
      has_more_items: false,
      items: [
        {{ id: 'i1', type: 'assistant', text: 'item-1' }},
        {{ id: 'i2', type: 'assistant', text: 'item-2-changed' }},
        {{ id: 'i3', type: 'tool', name: 'bash', title: 'run done', status: 'completed', detail_deferred: true }},
        {{ id: 'i4', type: 'assistant', text: 'item-4' }},
        {{ id: 'i5', type: 'assistant', text: 'item-5' }},
        {{ id: 'i6', type: 'assistant', text: 'item-6' }},
        {{ id: 'i7', type: 'assistant', text: 'item-7' }},
        {{ id: 'i8', type: 'assistant', text: '已经完成' }},
      ],
    }},
  }}),
}});

print(JSON.stringify({{
  renderAllCount,
  domUpdates,
  i2InList: state.items[1].text,
  i2InMap: state.itemsById.get('i2').text,
  i3InList: state.items[2],
  i3InMap: state.itemsById.get('i3'),
  i8InList: state.items[7].text,
  i8InMap: state.itemsById.get('i8').text,
}}));
"""
        out = self._run_jsc(harness)
        self.assertEqual(out["renderAllCount"], 0)
        self.assertEqual([u["id"] for u in out["domUpdates"]], ["i2", "i3", "i8"])
        self.assertEqual(out["i2InList"], "item-2-changed")
        self.assertEqual(out["i2InMap"], "item-2-changed")
        self.assertEqual(out["i8InList"], "已经完成")
        self.assertEqual(out["i8InMap"], "已经完成")
        self.assertEqual(out["i3InList"]["status"], "completed")
        self.assertEqual(out["i3InList"]["title"], "run done")
        self.assertEqual(out["i3InList"]["output"], "full-out")
        self.assertFalse(out["i3InList"]["detail_deferred"])
        self.assertEqual(out["i3InMap"]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
