"""Tests for PWA cold-start optimizations: SW SWR/warming, HTML CSS hints, telemetry, and timeouts."""

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from vibeone.routes.static_assets import render_index_html  # noqa: E402


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    return jsc if os.path.isfile(jsc) else (shutil.which("jsc") or "")


_TIMER_MOCK_JS = """
let nextTimerId = 1;
const activeTimers = new Map();
function setTimeout(fn, ms) { const id = nextTimerId++; activeTimers.set(id, { fn: () => { activeTimers.delete(id); return fn(); }, ms }); return id; }
function clearTimeout(id) { activeTimers.delete(id); }
"""


class PwaColdStartTest(unittest.IsolatedAsyncioTestCase):
    def _run_jsc(self, script: str) -> dict:
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")
        res = subprocess.run([jsc, "-e", script], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"jsc failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return json.loads(res.stdout.strip())

    def _sw_jsc_preamble(self) -> str:
        sw_js = (ROOT / "sw.js").read_text(encoding="utf-8")
        return f"""
const ORIGIN = 'https://vibe.test';
{_TIMER_MOCK_JS}
class AbortController {{ constructor() {{ this.signal = {{ aborted: false }}; }} abort() {{ this.signal.aborted = true; }} }}
class URL {{
  constructor(input, base) {{
    const s = String(input || '');
    const full = /^https?:\\/\\//i.test(s) ? s : String(base || ORIGIN).replace(/\\/+$/, '') + (s.startsWith('/') ? s : '/' + s);
    const m = full.match(/^(https?:\\/\\/[^/?#]+)([^?#]*)(\\?[^#]*)?/);
    this.origin = m ? m[1] : ORIGIN; this.pathname = m ? (m[2] || '/') : '/'; this.search = m && m[3] ? m[3] : '';
    this.href = this.origin + this.pathname + this.search;
    const map = new Map();
    if (this.search) for (const p of this.search.slice(1).split('&')) {{
      if (!p) continue; const eq = p.indexOf('=');
      map.set(eq >= 0 ? p.slice(0, eq) : p, eq >= 0 ? p.slice(eq + 1) : '');
    }}
    this.searchParams = {{ has: (k) => map.has(k), get: (k) => map.get(k) ?? null }};
  }}
}}
function makeResp(body, status = 200) {{
  return {{ ok: status >= 200 && status < 300, status, _body: String(body ?? ''),
    clone() {{ return makeResp(this._body, this.status); }}, async text() {{ return this._body; }} }};
}}
const cacheStores = new Map();
const getStore = (name) => {{ if (!cacheStores.has(name)) cacheStores.set(name, new Map()); return cacheStores.get(name); }};
const normKey = (req) => new URL(typeof req === 'string' ? req : (req && req.url) || '', ORIGIN).href;
const caches = {{
  async open(name) {{
    const st = getStore(name);
    return {{
      async match(req) {{ return st.get(normKey(req)); }},
      async put(req, resp) {{ st.set(normKey(req), resp); }},
      async keys() {{ return Array.from(st.keys()).map((u) => ({{ url: u }})); }},
      async delete(req) {{ return st.delete(normKey(req)); }},
      async addAll() {{}},
    }};
  }},
  async match(req) {{ const k = normKey(req); for (const st of cacheStores.values()) if (st.has(k)) return st.get(k); return undefined; }},
  async keys() {{ return Array.from(cacheStores.keys()); }},
  async delete(k) {{ return cacheStores.delete(k); }},
}};
const listeners = {{}};
const self = {{
  location: {{ origin: ORIGIN }}, addEventListener(ev, fn) {{ listeners[ev] = fn; }},
  skipWaiting() {{ return Promise.resolve(); }},
  clients: {{ claim() {{ return Promise.resolve(); }}, matchAll() {{ return Promise.resolve([]); }} }},
  registration: {{ showNotification() {{ return Promise.resolve(); }} }},
}};
{sw_js}
"""

    def test_sw_navigation_swr_returns_cached_and_warms_before_commit(self):
        script = self._sw_jsc_preamble() + """
const oldHtml = '<link rel="stylesheet" href="/static/app.css?v=old111"><script defer src="/static/app.bundle.js?v=old111"></script>';
const newHtml = '<link rel="stylesheet" href="/vendor/tailwind.min.css?v=new222"><link rel="stylesheet" href="/static/app.css?v=new222"><script defer src="/static/app.bundle.js?v=new222"></script>';
const fetchCalls = [];
function fetch(url) {
  const path = new URL(url, ORIGIN).pathname + new URL(url, ORIGIN).search;
  fetchCalls.push(path);
  if (path === '/') return Promise.resolve(makeResp(newHtml, 200));
  if (path === '/vendor/tailwind.min.css?v=new222') return Promise.resolve(makeResp('tw-new', 200));
  if (path === '/static/app.css?v=new222') return Promise.resolve(makeResp('css-new', 200));
  if (path === '/static/app.bundle.js?v=new222') return Promise.resolve(makeResp('js-new', 200));
  return Promise.resolve(makeResp('not-found', 404));
}
(async () => {
  const c = await caches.open(CACHE_NAME);
  await c.put('/', makeResp(oldHtml, 200));
  await c.put('/static/app.css?v=old111', makeResp('css-old', 200));
  await c.put('/static/app.bundle.js?v=old111', makeResp('js-old', 200));
  await c.put('/static/app.bundle.js', makeResp('js-fallback', 200));
  let respPromise = null; const waitPromises = [];
  listeners.fetch({
    request: { method: 'GET', url: ORIGIN + '/', mode: 'navigate' },
    respondWith(p) { respPromise = p; }, waitUntil(p) { waitPromises.push(p); },
  });
  const immediateBody = await (await respPromise).text();
  await Promise.all(waitPromises);
  print(JSON.stringify({
    immediateBody,
    cachedAfter: await (await c.match('/')).text(),
    hasNewTw: Boolean(await c.match('/vendor/tailwind.min.css?v=new222')),
    hasNewCss: Boolean(await c.match('/static/app.css?v=new222')),
    hasNewJs: Boolean(await c.match('/static/app.bundle.js?v=new222')),
    hasOldCss: Boolean(await c.match('/static/app.css?v=old111')),
    hasOldJs: Boolean(await c.match('/static/app.bundle.js?v=old111')),
    keptUnversionedJs: Boolean(await c.match('/static/app.bundle.js')),
    fetchCalls, remainingTimers: activeTimers.size,
  }));
})();
"""
        out = self._run_jsc(script)
        self.assertIn("old111", out["immediateBody"])
        self.assertIn("new222", out["cachedAfter"])
        self.assertTrue(out["hasNewTw"] and out["hasNewCss"] and out["hasNewJs"])
        self.assertFalse(out["hasOldCss"] or out["hasOldJs"])
        self.assertTrue(out["keptUnversionedJs"])
        self.assertEqual(out["remainingTimers"], 0)

    def test_sw_navigation_does_not_commit_html_when_asset_warming_fails(self):
        script = self._sw_jsc_preamble() + """
const oldHtml = '<script defer src="/static/app.bundle.js?v=old111"></script>';
const newHtml = '<link rel="stylesheet" href="/static/app.css?v=new222"><script defer src="/static/app.bundle.js?v=new222"></script>';
function fetch(url) {
  const path = new URL(url, ORIGIN).pathname + new URL(url, ORIGIN).search;
  if (path === '/') return Promise.resolve(makeResp(newHtml, 200));
  if (path === '/static/app.css?v=new222') return Promise.resolve(makeResp('css-new', 200));
  if (path === '/static/app.bundle.js?v=new222') return Promise.resolve(makeResp('bad gateway', 502));
  return Promise.reject(new Error('network error'));
}
(async () => {
  const c = await caches.open(CACHE_NAME);
  await c.put('/', makeResp(oldHtml, 200));
  await c.put('/static/app.bundle.js?v=old111', makeResp('js-old', 200));
  let respPromise = null; const waitPromises = [];
  listeners.fetch({
    request: { method: 'GET', url: ORIGIN + '/', mode: 'navigate' },
    respondWith(p) { respPromise = p; }, waitUntil(p) { waitPromises.push(p); },
  });
  const immediateText = await (await respPromise).text();
  await Promise.all(waitPromises);
  print(JSON.stringify({
    immediateText,
    cachedAfter: await (await c.match('/')).text(),
    keptOldJs: Boolean(await c.match('/static/app.bundle.js?v=old111')),
    remainingTimers: activeTimers.size,
  }));
})();
"""
        out = self._run_jsc(script)
        self.assertIn("old111", out["immediateText"])
        self.assertIn("old111", out["cachedAfter"])
        self.assertTrue(out["keptOldJs"])
        self.assertEqual(out["remainingTimers"], 0)

    def test_sw_versioned_asset_falls_back_to_unversioned_cache_on_error_or_502(self):
        script = self._sw_jsc_preamble() + """
function fetch(url) {
  const path = new URL(url, ORIGIN).pathname;
  if (path === '/static/app.bundle.js') return Promise.reject(new Error('offline'));
  if (path === '/vendor/tailwind.min.css') return Promise.resolve(makeResp('err', 502));
  return Promise.resolve(makeResp('', 404));
}
(async () => {
  const c = await caches.open(CACHE_NAME);
  await c.put('/static/app.bundle.js', makeResp('fallback-js', 200));
  await c.put('/vendor/tailwind.min.css', makeResp('fallback-tw', 200));
  let jsPromise = null; let twPromise = null;
  listeners.fetch({ request: { method: 'GET', url: ORIGIN + '/static/app.bundle.js?v=missing1', mode: 'no-cors' }, respondWith(p) { jsPromise = p; }, waitUntil() {} });
  listeners.fetch({ request: { method: 'GET', url: ORIGIN + '/vendor/tailwind.min.css?v=missing2', mode: 'no-cors' }, respondWith(p) { twPromise = p; }, waitUntil() {} });
  print(JSON.stringify({ jsText: await (await jsPromise).text(), twText: await (await twPromise).text(), remainingTimers: activeTimers.size }));
})();
"""
        out = self._run_jsc(script)
        self.assertEqual(out["jsText"], "fallback-js")
        self.assertEqual(out["twText"], "fallback-tw")
        self.assertEqual(out["remainingTimers"], 0)

    async def test_index_html_inlines_dark_bg_and_defers_non_critical_css(self):
        html = render_index_html()
        style_idx = html.find("background:#0b0f17")
        tw_idx = html.find("/vendor/tailwind.min.css?v=")
        self.assertGreater(style_idx, 0)
        self.assertGreater(tw_idx, style_idx)
        self.assertRegex(html, r'<link[^>]+href="/vendor/github-dark\.min\.css"[^>]+media="print"[^>]+data-async-css="1"[^>]+onload="this\.media=\'all\'"')
        self.assertRegex(html, r'<link[^>]+href="/vendor/katex\.min\.css"[^>]+media="print"[^>]+data-async-css="1"[^>]+onload="this\.media=\'all\'"')
        tw_tag = re.search(r'<link[^>]+href="/vendor/tailwind\.min\.css\?v=[^"]+"[^>]*>', html)
        app_tag = re.search(r'<link[^>]+href="/static/app\.css\?v=[^"]+"[^>]*>', html)
        self.assertIsNotNone(tw_tag)
        self.assertIsNotNone(app_tag)
        self.assertNotIn('media="print"', tw_tag.group(0))
        self.assertNotIn('media="print"', app_tag.group(0))
        self.assertIn('content="black"', html)
        resp = await server.serve_index()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("cache-control"), "no-cache")

    def test_telemetry_app_boot_reports_navigation_timing(self):
        telemetry_js = (ROOT / "static" / "app-telemetry.js").read_text(encoding="utf-8")
        script = f"""
const sent = []; const storage = {{}};
class Headers {{ constructor() {{}} has() {{ return false; }} set() {{}} }}
const location = {{ origin: 'https://vibe.test' }};
const navigator = {{ onLine: true, language: 'zh-CN', platform: 'iPhone', standalone: true }};
const performance = {{
  now: () => 245.6,
  getEntriesByType(kind) {{
    if (kind === 'navigation') return [{{ type: 'navigate', workerStart: 10, fetchStart: 50, responseStart: 120, responseEnd: 150, transferSize: 14146 }}];
    if (kind === 'paint') return [{{ name: 'first-contentful-paint', startTime: 210.4 }}];
    return [];
  }},
}};
const state = {{ currentSessionId: 's1', currentProfile: 'agy', manualClose: false, items: [] }};
const els = {{ authOverlay: {{ classList: {{ contains: () => true }} }} }};
function setTimeout() {{ return 1; }} function clearTimeout() {{}}
const document = {{ visibilityState: 'visible', addEventListener() {{}} }};
const window = {{
  innerWidth: 393, innerHeight: 793, devicePixelRatio: 3,
  localStorage: {{ getItem: (k) => storage[k] || null, setItem: (k, v) => {{ storage[k] = String(v); }} }},
  addEventListener() {{}}, requestAnimationFrame() {{ return 1; }}, cancelAnimationFrame() {{}},
  fetch(url, init) {{ sent.push({{ url, init }}); return Promise.resolve({{ ok: true, status: 200 }}); }},
}};
{telemetry_js}
VibeTelemetry.flush(false);
const body = JSON.parse(sent.find((f) => f.url === '/api/telemetry').init.body);
print(JSON.stringify({{ bootData: body.events.find((e) => e.event === 'app_boot').data }}));
"""
        bd = self._run_jsc(script)["bootData"]
        self.assertEqual(bd["boot_ms"], 246)
        self.assertEqual(bd["nav_type"], "navigate")
        self.assertEqual(bd["sw_ms"], 40)
        self.assertEqual(bd["ttfb_ms"], 70)
        self.assertEqual(bd["html_ms"], 30)
        self.assertEqual(bd["html_bytes"], 14146)
        self.assertEqual(bd["fcp_ms"], 210)

    def test_relay_transport_connect_timeout_host_offline_and_close_rejects_rpcs(self):
        relay_js = (ROOT / "static" / "app-transport-relay.js").read_text(encoding="utf-8")
        script = f"""
{_TIMER_MOCK_JS}
class CustomEvent {{ constructor(t, o) {{ this.type = t; this.detail = o && o.detail; }} }}
const storage = {{ vibeone_relay_cred_v1: JSON.stringify({{ deviceId: 'dev1', clientId: 'cli1', hostPubB64: 'pub', publicKeyB64: 'cpub', privateJwk: {{ kty: 'EC' }}, relayUrl: 'https://relay.example.com' }}) }};
const window = {{ localStorage: {{ getItem: (k) => storage[k] || null, setItem: (k, v) => {{ storage[k] = String(v); }}, removeItem: (k) => {{ delete storage[k]; }} }}, dispatchEvent() {{}} }};
const sockets = [];
class WebSocket {{
  constructor() {{ this.readyState = 0; this.sent = []; sockets.push(this); }}
  send(d) {{ this.sent.push(d); }} close() {{ this.readyState = 3; }}
}}
WebSocket.OPEN = 1;
let registeredDriver = null;
const VibeTransport = {{
  registerDriver(m, drv) {{ registeredDriver = drv; }},
  async encodeRequestBody() {{ return {{ bytes: new Uint8Array(0), contentType: '' }}; }},
  setConfig() {{}}, getMode() {{ return 'relay'; }},
}};
const VibeCrypto = {{
  async importPrivateKey() {{ return {{}}; }}, async deriveSessionKey() {{ return {{}}; }},
  async encryptFrame() {{ return {{ type: 'frame', iv: 'a', ct: 'b', seq: 1 }}; }}, b64StdEncode() {{ return ''; }},
}};
{relay_js}
const flushMicrotasks = async () => {{ for (let i = 0; i < 8; i++) await Promise.resolve(); }};
(async () => {{
  const p1 = registeredDriver.fetch('/api/auth/check', {{}}, {{ relayUrl: 'https://relay.example.com' }});
  await flushMicrotasks();
  Array.from(activeTimers.values()).find((t) => t.ms === 10000).fn();
  let err1 = ''; try {{ await p1; }} catch (e) {{ err1 = e.message; }}
  const timersAfter1 = activeTimers.size;

  const p2 = registeredDriver.fetch('/api/auth/check', {{}}, {{ relayUrl: 'https://relay.example.com' }});
  await flushMicrotasks();
  const s2 = sockets[sockets.length - 1]; s2.readyState = 1; s2.onopen();
  s2.onmessage({{ data: JSON.stringify({{ type: 'client_ready', host_online: false }}) }});
  let err2 = ''; try {{ await p2; }} catch (e) {{ err2 = e.message; }}
  const timersAfter2 = activeTimers.size;

  s2.onmessage({{ data: JSON.stringify({{ type: 'host_online' }}) }});
  const p3 = registeredDriver.fetch('/api/auth/check', {{}}, {{ relayUrl: 'https://relay.example.com' }});
  await flushMicrotasks();
  s2.onmessage({{ data: JSON.stringify({{ type: 'host_offline' }}) }});
  let err3 = ''; try {{ await p3; }} catch (e) {{ err3 = e.message; }}
  const timersAfter3 = activeTimers.size;

  s2.onmessage({{ data: JSON.stringify({{ type: 'host_online' }}) }});
  const p4 = registeredDriver.fetch('/api/auth/check', {{}}, {{ relayUrl: 'https://relay.example.com' }});
  await flushMicrotasks();
  s2.readyState = 3; s2.onclose();
  let err4 = ''; try {{ await p4; }} catch (e) {{ err4 = e.message; }}
  const timersAfter4 = activeTimers.size;

  print(JSON.stringify({{ err1, timersAfter1, err2, timersAfter2, err3, timersAfter3, err4, timersAfter4 }}));
}})();
"""
        out = self._run_jsc(script)
        self.assertIn("connect timeout", out["err1"])
        self.assertEqual(out["timersAfter1"], 0)
        self.assertIn("host offline", out["err2"])
        self.assertEqual(out["timersAfter2"], 0)
        self.assertIn("host offline", out["err3"])
        self.assertEqual(out["timersAfter3"], 0)
        self.assertIn("Relay disconnected", out["err4"])
        self.assertEqual(out["timersAfter4"], 0)

    def test_direct_idb_restore_times_out_cleanly_on_hang_or_blocked(self):
        transport_js = (ROOT / "static" / "app-transport.js").read_text(encoding="utf-8")
        script = f"""
{_TIMER_MOCK_JS}
let idbMode = 'hang';
const indexedDB = {{
  open() {{
    const req = {{}};
    if (idbMode === 'blocked') Promise.resolve().then(() => {{ if (typeof req.onblocked === 'function') req.onblocked(); }});
    else if (idbMode === 'ok') Promise.resolve().then(() => {{
      req.result = {{
        objectStoreNames: {{ contains: () => true }},
        transaction: () => ({{ objectStore: () => ({{ get: () => {{
          const gr = {{}};
          Promise.resolve().then(() => {{ gr.result = {{ mode: 'relay', deviceId: 'dev_recovered', relayUrl: 'https://r.test' }}; if (gr.onsuccess) gr.onsuccess(); }});
          return gr;
        }} }}) }}),
      }};
      if (typeof req.onsuccess === 'function') req.onsuccess();
    }});
    return req;
  }},
}};
const store = new Map();
const window = {{ localStorage: {{ getItem: (k) => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) }} }};
{transport_js}
(async () => {{
  const pHang = VibeTransport.restoreConfigFromBackup();
  await Promise.resolve();
  Array.from(activeTimers.values()).forEach((t) => t.fn());
  const cfgAfterHang = await pHang; const timersAfterHang = activeTimers.size;
  idbMode = 'blocked';
  const cfgAfterBlocked = await VibeTransport.restoreConfigFromBackup(); const timersAfterBlocked = activeTimers.size;
  idbMode = 'ok';
  const cfgRecovered = await VibeTransport.restoreConfigFromBackup(); const timersAfterOk = activeTimers.size;
  print(JSON.stringify({{ cfgAfterHang, timersAfterHang, cfgAfterBlocked, timersAfterBlocked, cfgRecovered, timersAfterOk }}));
}})();
"""
        out = self._run_jsc(script)
        self.assertEqual(out["cfgAfterHang"]["mode"], "direct")
        self.assertEqual(out["timersAfterHang"], 0)
        self.assertEqual(out["cfgAfterBlocked"]["mode"], "direct")
        self.assertEqual(out["timersAfterBlocked"], 0)
        self.assertEqual(out["cfgRecovered"]["mode"], "relay")
        self.assertEqual(out["cfgRecovered"]["deviceId"], "dev_recovered")
        self.assertEqual(out["timersAfterOk"], 0)


if __name__ == "__main__":
    unittest.main()
