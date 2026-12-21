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
    def test_muse_socket_uses_relay_endpoint_and_preserves_query(self):
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")
        scripts = [(ROOT / "static" / name).read_text(encoding="utf-8")
                   for name in ("app-transport.js", "app-muse-relay.js")]
        harness = """
const store = new Map();
const window = {localStorage: {
  getItem: key => store.get(key),
  setItem: (key, value) => store.set(key, value)
}};
class WebSocket { constructor(url) { this.url = url; } }
class URLSearchParams extends Map {
  constructor(query) {
    super(query ? query.split('&').map(pair => pair.split('=').map(decodeURIComponent)) : []);
  }
  toString() {
    return Array.from(this, pair => pair.map(encodeURIComponent).join('=')).join('&');
  }
}
""" + "\n".join(scripts) + """
VibeTransport.setConfig({mode: 'relay', relayUrl: 'https://relay.example/'});
VibeTransport.registerDriver('relay', {openSocket: () => 'host'});
VibeRelayMuse.saveToken('test+&');
const muse = VibeTransport.openSocket('?profile=muse&session=a%2Fb&extra=1');
const host = VibeTransport.openSocket('?profile=codex');
VibeTransport.setConfig({mode: 'direct', baseUrl: 'http://localhost:8766'});
const direct = VibeTransport.openSocket('?profile=muse');
print(JSON.stringify([muse.url, host, direct.url]));
"""
        result = subprocess.run([jsc, "-e", harness], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [
            "wss://relay.example/relay/muse/ws?token=test%2B%26&session_id=a%2Fb",
            "host",
            "ws://localhost:8766/ws?profile=muse",
        ])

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

    def test_formdata_encoding_roundtrip_with_asgi_upload_route(self):
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        import asyncio
        import base64
        import tempfile
        from fastapi import FastAPI
        from vibeone import config
        from vibeone.relay_asgi import invoke_asgi_http
        from vibeone.routes.uploads import build_uploads_router

        transport_js = (ROOT / "static" / "app-transport.js").read_text(encoding="utf-8")
        # 1x1 valid PNG bytes
        png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
        )
        png_b64 = base64.b64encode(png_bytes).decode("ascii")

        harness = f"""
const window = {{}};
const pngNums = {list(png_bytes)};
class FakeBlob {{
  constructor(bytes, type, name) {{
    this._bytes = new Uint8Array(bytes);
    this.type = type || '';
    if (name) this.name = name;
  }}
  async arrayBuffer() {{
    return this._bytes.buffer.slice(this._bytes.byteOffset, this._bytes.byteOffset + this._bytes.byteLength);
  }}
}}
class FormData {{
  constructor() {{ this._items = []; }}
  append(name, value, filename) {{
    if (filename && value && typeof value === 'object') value.name = filename;
    this._items.push([String(name), value]);
  }}
  entries() {{ return this._items[Symbol.iterator](); }}
}}
{transport_js}

(async () => {{
  const fd = new FormData();
  fd.append('file', new FakeBlob(pngNums, 'image/png'), '测试截图.png');
  const encoded = await VibeTransport.encodeRequestBody(fd);
  const outBytes = Array.from(encoded.bytes);
  print(JSON.stringify({{ contentType: encoded.contentType, bytes: outBytes }}));
}})().catch((e) => {{
  print('ERR:' + (e && e.stack ? e.stack : String(e)));
}});
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out_line = res.stdout.strip()
        self.assertFalse(out_line.startswith("ERR:"), out_line)
        encoded = json.loads(out_line)
        self.assertTrue(encoded["contentType"].startswith("multipart/form-data; boundary="))
        body_bytes = bytes(encoded["bytes"])

        # Send the exact frontend-encoded multipart payload through invoke_asgi_http -> /api/upload
        app = FastAPI()
        uploads_router, _ = build_uploads_router(
            require_http_auth=lambda: "ok",
            get_store=lambda: None,
        )
        app.include_router(uploads_router)

        orig_uploads_dir = config.UPLOADS_DIR
        try:
            with tempfile.TemporaryDirectory(prefix="vibeone-upload-relay-") as tmp:
                config.UPLOADS_DIR = Path(tmp)
                status, _headers, resp_body = asyncio.run(
                    invoke_asgi_http(
                        app,
                        method="POST",
                        path="/api/upload",
                        headers={"Content-Type": encoded["contentType"]},
                        body=body_bytes,
                        auth_token="tok",
                    )
                )
                self.assertEqual(status, 200, resp_body.decode("utf-8", errors="replace"))
                payload = json.loads(resp_body.decode("utf-8"))
                self.assertTrue(payload["url"].startswith("/uploads/"))
                self.assertEqual(payload["mime_type"], "image/png")
                self.assertEqual(payload["size"], len(png_bytes))
                saved = Path(payload["abs_path"]).read_bytes()
                self.assertEqual(saved, png_bytes)
                self.assertEqual(base64.b64encode(saved).decode("ascii"), png_b64)
        finally:
            config.UPLOADS_DIR = orig_uploads_dir

    def test_format_upload_error_detail_avoids_object_object(self):
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        composer_js = (ROOT / "static" / "app-composer.js").read_text(encoding="utf-8")
        m = re.search(r"function formatUploadErrorDetail\([\s\S]*?\n    \}", composer_js)
        self.assertIsNotNone(m, "formatUploadErrorDetail not found in app-composer.js")
        fn_src = m.group(0)
        harness = f"""
{fn_src}
print(JSON.stringify({{
  str: formatUploadErrorDetail('Image too large'),
  arr: formatUploadErrorDetail([{{ type: 'missing', loc: ['body', 'file'], msg: 'Field required' }}]),
  obj: formatUploadErrorDetail({{ message: 'Bad request' }}),
  empty: formatUploadErrorDetail(null, '上传失败'),
}}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["str"], "Image too large")
        self.assertEqual(out["arr"], "Field required")
        self.assertEqual(out["obj"], "Bad request")
        self.assertEqual(out["empty"], "上传失败")


if __name__ == "__main__":
    unittest.main()
