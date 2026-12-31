"""Contract tests for static/app-account-api.js via Node.js."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
API_JS = ROOT / "static" / "app-account-api.js"
JSC_BIN = Path(
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
)


def run_node_script(script: str) -> dict:
    node_bin = shutil.which("node")
    if not node_bin:
        raise unittest.SkipTest("node is not installed")
    proc = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"Node test script failed (rc={proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return json.loads(proc.stdout.strip())


HARNESS_PREFIX = f"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const code = fs.readFileSync({json.dumps(str(API_JS))}, 'utf8');

function loadWindow(defaultFetch) {{
  const win = {{}};
  if (defaultFetch !== undefined) win.fetch = defaultFetch;
  const prevWindow = globalThis.window;
  globalThis.window = win;
  try {{
    vm.runInThisContext(code, {{ filename: 'app-account-api.js' }});
  }} finally {{
    if (prevWindow === undefined) delete globalThis.window;
    else globalThis.window = prevWindow;
  }}
  return win;
}}

function mockJsonResponse(status, body, headersObj) {{
  const ok = status >= 200 && status < 300;
  const raw = typeof body === 'string' ? body : JSON.stringify(body);
  const headers = new Map(
    Object.entries(headersObj || {{}}).map(([k, v]) => [k.toLowerCase(), String(v)])
  );
  return {{
    ok,
    status,
    headers: {{ get: (k) => headers.get(String(k).toLowerCase()) ?? null }},
    async text() {{ return raw; }},
    async json() {{ return JSON.parse(raw); }},
  }};
}}
"""


class AccountApiContractTests(unittest.TestCase):
    def test_success_endpoints_and_same_origin_cookie(self) -> None:
        script = HARNESS_PREFIX + """
(async () => {
  const win = loadWindow();
  assert.strictEqual(typeof win.createAccountApi, 'function');

  const calls = [];
  const sampleSessions = [
    { session_id: 'sess_1', current: true, created_at: 1735560000 },
    { session_id: 'sess_2', current: false, created_at: 1735550000 },
  ];

  const api = win.createAccountApi(async (url, init) => {
    calls.push({ url, init });
    if (url === '/relay/v2/account/code') {
      return mockJsonResponse(200, { challenge_id: 'ch_abc', retry_after: 60 });
    }
    if (url === '/relay/v2/account/verify') {
      return mockJsonResponse(200, { email: 'user@example.com', sessions: sampleSessions });
    }
    if (url === '/relay/v2/account/me') {
      return mockJsonResponse(200, { email: 'user@example.com', sessions: sampleSessions });
    }
    if (url === '/relay/v2/account/revoke') {
      return mockJsonResponse(200, { ok: true });
    }
    throw new Error('Unexpected URL: ' + url);
  });

  const codeRes = await api.requestCode('user@example.com', 'INV-01');
  assert.deepStrictEqual(codeRes, { challenge_id: 'ch_abc', retry_after: 60 });

  const codeNoInvite = await api.requestCode('user@example.com');
  assert.deepStrictEqual(codeNoInvite, { challenge_id: 'ch_abc', retry_after: 60 });

  const verifyRes = await api.verify('ch_abc', '123456');
  assert.deepStrictEqual(verifyRes, { email: 'user@example.com', sessions: sampleSessions });

  const meRes = await api.me();
  assert.deepStrictEqual(meRes, { email: 'user@example.com', sessions: sampleSessions });

  const revokeRes = await api.revoke('sess_2');
  assert.deepStrictEqual(revokeRes, { ok: true });

  assert.strictEqual(calls.length, 5);

  // requestCode with invite
  assert.strictEqual(calls[0].url, '/relay/v2/account/code');
  assert.strictEqual(calls[0].init.method, 'POST');
  assert.strictEqual(calls[0].init.credentials, 'same-origin');
  assert.strictEqual(calls[0].init.headers['Content-Type'], 'application/json');
  assert.deepStrictEqual(JSON.parse(calls[0].init.body), { email: 'user@example.com', invite: 'INV-01' });

  // requestCode without invite
  assert.deepStrictEqual(JSON.parse(calls[1].init.body), { email: 'user@example.com', invite: '' });

  // verify
  assert.strictEqual(calls[2].url, '/relay/v2/account/verify');
  assert.strictEqual(calls[2].init.method, 'POST');
  assert.strictEqual(calls[2].init.credentials, 'same-origin');
  assert.strictEqual(calls[2].init.headers['Content-Type'], 'application/json');
  assert.deepStrictEqual(JSON.parse(calls[2].init.body), { challenge_id: 'ch_abc', code: '123456' });

  // me (GET, no body, no Content-Type)
  assert.strictEqual(calls[3].url, '/relay/v2/account/me');
  assert.strictEqual(calls[3].init.method, 'GET');
  assert.strictEqual(calls[3].init.credentials, 'same-origin');
  assert.strictEqual(calls[3].init.body, undefined);
  assert.strictEqual(calls[3].init.headers['Content-Type'], undefined);

  // revoke
  assert.strictEqual(calls[4].url, '/relay/v2/account/revoke');
  assert.strictEqual(calls[4].init.method, 'POST');
  assert.strictEqual(calls[4].init.credentials, 'same-origin');
  assert.strictEqual(calls[4].init.headers['Content-Type'], 'application/json');
  assert.deepStrictEqual(JSON.parse(calls[4].init.body), { session_id: 'sess_2' });

  console.log(JSON.stringify({ ok: true, count: calls.length }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
        result = run_node_script(script)
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 5)

    def test_error_mapping_all_contract_codes(self) -> None:
        script = HARNESS_PREFIX + """
(async () => {
  const win = loadWindow();
  const exactCases = [
    { status: 400, detail: 'invalid_input', expected: 'invalid_input' },
    { status: 400, detail: 'invalid_code', expected: 'invalid_code' },
    { status: 410, detail: 'expired', expected: 'expired' },
    { status: 429, detail: 'rate_limited', expected: 'rate_limited', headers: { 'Retry-After': '45' } },
    { status: 401, detail: 'unauthorized', expected: 'unauthorized' },
    { status: 503, detail: 'unavailable', expected: 'unavailable' },
    { status: 404, detail: 'not_found', expected: 'not_found' },
  ];

  for (const tc of exactCases) {
    const api = win.createAccountApi(async () =>
      mockJsonResponse(tc.status, { detail: tc.detail }, tc.headers)
    );
    let caught = null;
    try {
      await api.me();
    } catch (err) {
      caught = err;
    }
    assert.ok(caught instanceof Error, 'expected Error for ' + tc.detail);
    assert.strictEqual(caught.code, tc.expected);
    assert.strictEqual(caught.status, tc.status);
    assert.strictEqual(caught.detail, tc.detail);
    if (tc.expected === 'rate_limited') {
      assert.strictEqual(caught.retry_after, 45);
    }
  }

  // Descriptive detail messages and non-JSON fallback by HTTP status
  const fallbackCases = [
    { status: 400, body: { detail: 'Verification code is invalid' }, expected: 'invalid_code' },
    { status: 400, body: { detail: 'Challenge expired' }, expected: 'expired' },
    { status: 429, body: { detail: 'Too many requests', retry_after: 30 }, expected: 'rate_limited', retry: 30 },
    { status: 401, body: '<html>Unauthorized</html>', expected: 'unauthorized' },
    { status: 404, body: 'Not Found', expected: 'not_found' },
    { status: 410, body: '', expected: 'expired' },
    { status: 422, body: 'Unprocessable', expected: 'invalid_input' },
    { status: 502, body: '<html>Bad Gateway</html>', expected: 'unavailable' },
  ];

  for (const tc of fallbackCases) {
    const api = win.createAccountApi(async () => mockJsonResponse(tc.status, tc.body));
    let caught = null;
    try {
      await api.verify('ch_1', '000000');
    } catch (err) {
      caught = err;
    }
    assert.ok(caught instanceof Error);
    assert.strictEqual(caught.code, tc.expected, JSON.stringify(tc));
    assert.strictEqual(caught.status, tc.status);
    if (tc.retry !== undefined) {
      assert.strictEqual(caught.retry_after, tc.retry);
    }
  }

  console.log(JSON.stringify({ ok: true, tested: exactCases.length + fallbackCases.length }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
        result = run_node_script(script)
        self.assertTrue(result["ok"])
        self.assertEqual(result["tested"], 15)

    def test_network_failure_and_malformed_responses(self) -> None:
        script = HARNESS_PREFIX + """
(async () => {
  const win = loadWindow();

  // 1. Network failure
  const netApi = win.createAccountApi(async () => {
    throw new TypeError('Failed to fetch');
  });
  let netErr = null;
  try {
    await netApi.requestCode('a@b.com', '');
  } catch (err) {
    netErr = err;
  }
  assert.ok(netErr instanceof Error);
  assert.strictEqual(netErr.code, 'unavailable');
  assert.strictEqual(netErr.status, 0);
  assert.ok(netErr.cause instanceof TypeError);

  // 2. 200 OK with invalid JSON
  const badJsonApi = win.createAccountApi(async () => mockJsonResponse(200, 'not-json'));
  let badJsonErr = null;
  try {
    await badJsonApi.me();
  } catch (err) {
    badJsonErr = err;
  }
  assert.strictEqual(badJsonErr.code, 'unavailable');

  // 3. 200 OK with malformed contract shapes
  const badShapes = [
    async () => {
      const api = win.createAccountApi(async () => mockJsonResponse(200, { challenge_id: 'ch_1' }));
      await api.requestCode('a@b.com', '');
    },
    async () => {
      const api = win.createAccountApi(async () => mockJsonResponse(200, { email: 'a@b.com', sessions: 'nope' }));
      await api.me();
    },
    async () => {
      const api = win.createAccountApi(async () => mockJsonResponse(200, {
        email: 'a@b.com',
        sessions: [{ session_id: 's1', current: true, created_at: 'not-a-number' }],
      }));
      await api.verify('ch_1', '123456');
    },
    async () => {
      const api = win.createAccountApi(async () => mockJsonResponse(200, { ok: false }));
      await api.revoke('s1');
    },
  ];
  for (const fn of badShapes) {
    let err = null;
    try { await fn(); } catch (e) { err = e; }
    assert.ok(err instanceof Error);
    assert.strictEqual(err.code, 'unavailable');
  }

  // 4. Invalid fetchFn throws TypeError; omitted fetchFn uses window.fetch
  assert.throws(() => win.createAccountApi(123), TypeError);
  assert.throws(() => win.createAccountApi(), TypeError);

  let usedGlobal = false;
  const winWithFetch = loadWindow(async (url, init) => {
    usedGlobal = true;
    return {
      ok: true,
      status: 200,
      async json() { return { ok: true }; },
    };
  });
  const globalApi = winWithFetch.createAccountApi();
  const res = await globalApi.revoke('s1');
  assert.strictEqual(usedGlobal, true);
  assert.deepStrictEqual(res, { ok: true });

  console.log(JSON.stringify({ ok: true }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
        result = run_node_script(script)
        self.assertTrue(result["ok"])

    def test_syntax_and_line_limits(self) -> None:
        node_bin = shutil.which("node")
        if node_bin:
            proc = subprocess.run(
                [node_bin, "--check", str(API_JS)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

        if JSC_BIN.exists():
            jsc_expr = (
                f"load({json.dumps(str(API_JS))}); "
                "if (typeof createAccountApi !== 'function') throw new Error('missing');"
            )
            proc = subprocess.run(
                [str(JSC_BIN), "-e", jsc_expr],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        api_lines = len(API_JS.read_text(encoding="utf-8").splitlines())
        test_lines = len(Path(__file__).read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(api_lines, 500)
        self.assertLessEqual(test_lines, 500)


if __name__ == "__main__":
    unittest.main()
