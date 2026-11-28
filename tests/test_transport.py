"""Tests for unified frontend transport abstraction (static/app-transport.js)."""

import json
import os
import re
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


class TransportAbstractionTest(unittest.TestCase):
    def test_no_raw_fetch_or_websocket_calls_outside_transport_module(self):
        static_dir = ROOT / "static"
        raw_fetch_re = re.compile(r"(?<![.\w])fetch\s*\(")
        raw_ws_re = re.compile(r"\bnew\s+WebSocket\s*\(")

        offenders = []
        for path in sorted(static_dir.glob("app*.js")):
            if path.name in ("app-transport.js", "app-transport-relay.js"):
                continue
            text = path.read_text(encoding="utf-8")
            if raw_fetch_re.search(text):
                offenders.append(f"{path.name}: raw fetch()")
            if raw_ws_re.search(text):
                offenders.append(f"{path.name}: raw new WebSocket()")

        self.assertEqual(offenders, [], f"Found unmigrated network calls: {offenders}")

    def test_direct_mode_and_pluggable_driver_dispatch(self):
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        transport_js = (ROOT / "static" / "app-transport.js").read_text(encoding="utf-8")
        harness = f"""
const store = new Map();
const fetchCalls = [];
const wsCalls = [];
class Headers {{
  constructor(init) {{
    this._map = new Map();
    if (init && typeof init === 'object') {{
      Object.entries(init).forEach(([k, v]) => this._map.set(k.toLowerCase(), String(v)));
    }}
  }}
  has(k) {{ return this._map.has(String(k).toLowerCase()); }}
  set(k, v) {{ this._map.set(String(k).toLowerCase(), String(v)); }}
  get(k) {{ return this._map.get(String(k).toLowerCase()) || null; }}
}}
class WebSocket {{
  constructor(url) {{
    this.url = url;
    this.readyState = 0;
    wsCalls.push(url);
  }}
}}
const location = {{ protocol: 'https:', host: 'vibe.local:8765' }};
const window = {{
  localStorage: {{
    getItem(k) {{ return store.has(k) ? store.get(k) : null; }},
    setItem(k, v) {{ store.set(k, String(v)); }},
    removeItem(k) {{ store.delete(k); }},
  }},
  fetch(url, init) {{
    fetchCalls.push({{
      url,
      credentials: init && init.credentials,
      auth: init && init.headers && typeof init.headers.get === 'function' ? init.headers.get('Authorization') : null,
    }});
    return Promise.resolve({{ ok: true, status: 200 }});
  }},
}};
{transport_js}

// 1. Default same-origin direct mode
apiFetch('/api/auth/check', {{ method: 'GET' }});
openVibeSocket('/ws?profile=agy2');
const sameOriginAsset = resolveVibeAssetUrl('/uploads/a.png');

// 2. Cross-origin direct mode with baseUrl + Bearer token
VibeTransport.setConfig({{ mode: 'direct', baseUrl: 'https://host.example.com/', token: 'tok-123' }});
apiFetch('/api/sessions', {{ method: 'GET' }});
openVibeSocket('/ws?session=s1');
const remoteAsset = resolveVibeAssetUrl('/uploads/b.png');

// 3. Pluggable relay driver dispatch
const relayCalls = [];
VibeTransport.registerDriver('relay', {{
  fetch(path, init, cfg) {{
    relayCalls.push({{ kind: 'fetch', path, deviceId: cfg.deviceId }});
    return Promise.resolve({{ ok: true, status: 200 }});
  }},
  openSocket(path, cfg) {{
    relayCalls.push({{ kind: 'ws', path, relayUrl: cfg.relayUrl }});
    return {{ readyState: 1, send() {{}}, close() {{}} }};
  }},
  resolveAssetUrl(path) {{
    return 'relay-asset://' + path;
  }},
}});
VibeTransport.setConfig({{ mode: 'relay', relayUrl: 'wss://relay.example.com', deviceId: 'dev-1' }});
apiFetch('/api/profiles');
openVibeSocket('/ws');
const relayAsset = resolveVibeAssetUrl('/uploads/c.png');

print(JSON.stringify({{
  fetchCalls,
  wsCalls,
  sameOriginAsset,
  remoteAsset,
  relayCalls,
  relayAsset,
}}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())

        self.assertEqual(
            out["fetchCalls"][0],
            {"url": "/api/auth/check", "credentials": "same-origin", "auth": None},
        )
        self.assertEqual(
            out["fetchCalls"][1],
            {"url": "https://host.example.com/api/sessions", "auth": "Bearer tok-123"},
        )
        self.assertEqual(
            out["wsCalls"],
            [
                "wss://vibe.local:8765/ws?profile=agy2",
                "wss://host.example.com/ws?session=s1",
            ],
        )
        self.assertEqual(out["sameOriginAsset"], "/uploads/a.png")
        self.assertEqual(out["remoteAsset"], "https://host.example.com/uploads/b.png")
        self.assertEqual(
            out["relayCalls"],
            [
                {"kind": "fetch", "path": "/api/profiles", "deviceId": "dev-1"},
                {"kind": "ws", "path": "/ws", "relayUrl": "wss://relay.example.com"},
            ],
        )
        self.assertEqual(out["relayAsset"], "relay-asset:///uploads/c.png")


if __name__ == "__main__":
    unittest.main()
