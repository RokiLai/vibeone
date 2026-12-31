"""Node-simulated contract tests for static/app-account-passkey.js."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PASSKEY_JS = ROOT / "static" / "app-account-passkey.js"
JSC_BIN = Path(
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
)


def run_node_script(script: str) -> dict:
    node_bin = shutil.which("node")
    if not node_bin:
        raise unittest.SkipTest("node is not installed")
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        raise AssertionError(f"Node failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return json.loads(proc.stdout.strip())


HARNESS = f"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const code = fs.readFileSync({json.dumps(str(PASSKEY_JS))}, 'utf8');

function loadWindow(props) {{
  const win = Object.assign({{}}, props || {{}});
  const prev = globalThis.window;
  globalThis.window = win;
  try {{ vm.runInThisContext(code, {{ filename: 'app-account-passkey.js' }}); }}
  finally {{ if (prev === undefined) delete globalThis.window; else globalThis.window = prev; }}
  return win;
}}

function mockJson(status, body, headersObj) {{
  const raw = typeof body === 'string' ? body : JSON.stringify(body);
  const headers = new Map(Object.entries(headersObj || {{}}).map(([k, v]) => [k.toLowerCase(), String(v)]));
  return {{
    ok: status >= 200 && status < 300, status,
    headers: {{ get: (k) => headers.get(String(k).toLowerCase()) ?? null }},
    async text() {{ return raw; }},
    async json() {{ return JSON.parse(raw); }},
  }};
}}

function domError(name, msg) {{ const e = new Error(msg || name); e.name = name; return e; }}
"""


class PasskeyAccountApiTests(unittest.TestCase):
    def test_register_login_recover_me_revoke_success_and_safari_binary(self) -> None:
        script = HARNESS + """
(async () => {
  const win = loadWindow();
  assert.strictEqual(typeof win.createPasskeyAccountApi, 'function');

  const calls = [];
  const sessions = [
    { session_id: 'sess_1', current: true, created_at: 1735560000 },
    { session_id: 'sess_2', current: false, created_at: 1735550000 },
  ];
  const challengeBytes = Uint8Array.from([0xfb, 0xff, 0xfe, 0x01, 0x02]);
  const challengeB64 = Buffer.from(challengeBytes).toString('base64url');
  const userIdBytes = Uint8Array.from([10, 20, 30, 40]);
  const userIdB64Padded = Buffer.from(userIdBytes).toString('base64url') + '==';
  const credIdBytes = Uint8Array.from([99, 100, 101]);
  const credIdB64 = Buffer.from(credIdBytes).toString('base64url');

  // 40KB attestation buffer (Safari stack safety) + non-zero byteOffset slice + Buffer + ArrayBuffer
  const largeAttest = new Uint8Array(40960);
  for (let i = 0; i < largeAttest.length; i++) largeAttest[i] = (i * 31) & 0xff;
  const clientSlice = Uint8Array.from([0, 0, 0xfb, 0xff, 0xfe, 0x42, 0]).subarray(2, 6);
  const authDataBuf = Buffer.from([0xaa, 0xbb, 0xcc, 0xdd]);
  const sigArrBuf = Uint8Array.from([0xde, 0xad, 0xbe, 0xef, 0x01]).buffer;
  const rawIdBuf = Uint8Array.from([0x11, 0x22, 0x33, 0xfb, 0xff]).buffer;

  let createCalls = 0, getCalls = 0;
  const creds = {
    async create(opts) {
      assert.strictEqual(this, creds, 'Safari requires credentials this-binding');
      createCalls += 1;
      const pk = opts.publicKey;
      assert.ok(pk.challenge instanceof Uint8Array && pk.challenge.byteOffset === 0);
      assert.deepStrictEqual(Array.from(pk.challenge), Array.from(challengeBytes));
      assert.deepStrictEqual(Array.from(pk.user.id), Array.from(userIdBytes));
      assert.strictEqual(pk.user.name, 'u@example.com');
      assert.strictEqual(pk.user.displayName, '');
      // Safari WebIDL null-stripping
      assert.strictEqual('id' in pk.rp, false);
      assert.strictEqual(pk.rp.name, 'VibeOne');
      assert.strictEqual('attestation' in pk, false);
      assert.strictEqual('authenticatorAttachment' in pk.authenticatorSelection, false);
      assert.strictEqual(pk.authenticatorSelection.requireResidentKey, false);
      assert.deepStrictEqual(Array.from(pk.excludeCredentials[0].id), Array.from(credIdBytes));
      assert.strictEqual('transports' in pk.excludeCredentials[0], false);
      if (createCalls === 1) {
        return { id: 'cred_reg_1==', response: { clientDataJSON: clientSlice, attestationObject: largeAttest.buffer } };
      }
      return { rawId: rawIdBuf, response: { clientDataJSON: clientSlice, attestationObject: Uint8Array.from([1, 2, 3, 4]) } };
    },
    async get(opts) {
      assert.strictEqual(this, creds, 'Safari requires credentials this-binding');
      getCalls += 1;
      const pk = opts.publicKey;
      assert.deepStrictEqual(Array.from(pk.challenge), Array.from(challengeBytes));
      assert.strictEqual('rpId' in pk, false);
      assert.deepStrictEqual(Array.from(pk.allowCredentials[0].id), Array.from(credIdBytes));
      assert.deepStrictEqual(pk.allowCredentials[0].transports, ['internal']);
      return {
        id: 'cred_login_1',
        response: { clientDataJSON: clientSlice, authenticatorData: authDataBuf, signature: sigArrBuf },
      };
    },
  };

  const api = win.createPasskeyAccountApi(async (url, init) => {
    calls.push({ url, init });
    if (url.endsWith('/register/options') || url.endsWith('/recover/options')) {
      return mockJson(200, {
        challenge_id: url.includes('register') ? 'ch_reg' : 'ch_rec',
        publicKey: {
          challenge: challengeB64,
          rp: { name: 'VibeOne', id: null },
          user: { id: userIdB64Padded, name: 'u@example.com', displayName: '' },
          pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
          excludeCredentials: [{ type: 'public-key', id: credIdB64, transports: null }],
          authenticatorSelection: { requireResidentKey: false, authenticatorAttachment: null },
          attestation: null,
        },
      });
    }
    if (url === '/relay/v2/account/register/verify') {
      return mockJson(200, { email: 'u@example.com', email_verified: false, sessions, recovery_code: 'REC-ONCE-1111' });
    }
    if (url === '/relay/v2/account/login/options') {
      return mockJson(200, {
        challenge_id: 'ch_login',
        publicKey: {
          challenge: challengeB64, rpId: null, userVerification: 'preferred',
          allowCredentials: [{ type: 'public-key', id: credIdB64, transports: ['internal', ''] }],
        },
      });
    }
    if (url === '/relay/v2/account/login/verify') {
      return mockJson(200, { email: 'u@example.com', email_verified: false, sessions: [sessions[0]] });
    }
    if (url === '/relay/v2/account/recover/verify') {
      return mockJson(200, {
        email: 'u@example.com', email_verified: false,
        sessions: [{ session_id: 'sess_new', current: true, created_at: 1735569999 }],
        recovery_code: 'REC-NEW-2222',
      });
    }
    if (url === '/relay/v2/account/me') {
      return mockJson(200, { email: 'u@example.com', email_verified: false, sessions });
    }
    if (url === '/relay/v2/account/revoke') return mockJson(200, { ok: true });
    throw new Error('Unexpected URL: ' + url);
  }, creds);

  const regRes = await api.register('u@example.com', 'INV-01');
  assert.deepStrictEqual(regRes, { email: 'u@example.com', email_verified: false, sessions, recovery_code: 'REC-ONCE-1111' });
  const loginRes = await api.login('u@example.com');
  assert.deepStrictEqual(loginRes, { email: 'u@example.com', email_verified: false, sessions: [sessions[0]] });
  assert.strictEqual('recovery_code' in loginRes, false);
  const recRes = await api.recover('u@example.com', 'REC-ONCE-1111');
  assert.strictEqual(recRes.recovery_code, 'REC-NEW-2222');
  assert.strictEqual(recRes.sessions[0].session_id, 'sess_new');
  assert.deepStrictEqual(await api.me(), { email: 'u@example.com', email_verified: false, sessions });
  assert.deepStrictEqual(await api.revoke('sess_2'), { ok: true });

  assert.strictEqual(calls.length, 8);
  for (const c of calls) {
    assert.strictEqual(c.init.credentials, 'same-origin');
    assert.strictEqual(c.init.cache, 'no-store');
  }
  assert.deepStrictEqual(JSON.parse(calls[0].init.body), { email: 'u@example.com', invite: 'INV-01' });
  const regVerify = JSON.parse(calls[1].init.body);
  assert.strictEqual(regVerify.challenge_id, 'ch_reg');
  assert.strictEqual(regVerify.id, 'cred_reg_1');
  assert.strictEqual(regVerify.clientDataJSON, Buffer.from(clientSlice).toString('base64url'));
  assert.strictEqual(regVerify.attestationObject, Buffer.from(largeAttest).toString('base64url'));
  assert.strictEqual(/[+/=]/.test(regVerify.clientDataJSON + regVerify.attestationObject), false);

  assert.deepStrictEqual(JSON.parse(calls[2].init.body), { email: 'u@example.com' });
  assert.deepStrictEqual(JSON.parse(calls[3].init.body), {
    challenge_id: 'ch_login', id: 'cred_login_1',
    clientDataJSON: Buffer.from(clientSlice).toString('base64url'),
    authenticatorData: authDataBuf.toString('base64url'),
    signature: Buffer.from(sigArrBuf).toString('base64url'),
  });
  assert.deepStrictEqual(JSON.parse(calls[4].init.body), { email: 'u@example.com', recovery_code: 'REC-ONCE-1111' });
  assert.strictEqual(JSON.parse(calls[5].init.body).id, Buffer.from(rawIdBuf).toString('base64url'));
  assert.strictEqual(calls[6].init.method, 'GET');
  assert.strictEqual(calls[6].init.body, undefined);
  assert.strictEqual(calls[6].init.headers['Content-Type'], undefined);
  assert.deepStrictEqual(JSON.parse(calls[7].init.body), { session_id: 'sess_2' });
  console.log(JSON.stringify({ ok: true, calls: calls.length, createCalls, getCalls }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
        res = run_node_script(script)
        self.assertTrue(res["ok"])
        self.assertEqual((res["calls"], res["createCalls"], res["getCalls"]), (8, 2, 1))

    def test_http_error_mapping_all_contract_codes(self) -> None:
        script = HARNESS + """
(async () => {
  const win = loadWindow();
  const dummy = { create: async () => null, get: async () => null };
  const exact = [
    [400, 'invalid_input'], [400, 'invalid_invite'], [400, 'invalid_recovery'],
    [400, 'invalid_credential'], [410, 'expired'], [401, 'unauthorized'],
    [429, 'rate_limited', { 'Retry-After': '30' }], [404, 'not_found'],
    [503, 'unavailable'], [400, 'cancelled'], [400, 'unsupported'],
  ];
  for (const [status, detail, headers] of exact) {
    const api = win.createPasskeyAccountApi(async () => mockJson(status, { detail }, headers), dummy);
    let err = null;
    try { await api.me(); } catch (e) { err = e; }
    assert.ok(err instanceof Error);
    assert.strictEqual(err.code, detail);
    assert.strictEqual(err.status, status);
    assert.strictEqual(err.detail, detail);
    if (detail === 'rate_limited') assert.strictEqual(err.retry_after, 30);
  }

  const fallbacks = [
    [400, { detail: 'Invite code already used' }, 'invalid_invite'],
    [400, { detail: 'Recovery code mismatch' }, 'invalid_recovery'],
    [400, { detail: 'Passkey signature invalid' }, 'invalid_credential'],
    [400, { detail: 'Challenge expired' }, 'expired'],
    [429, { detail: 'Too many attempts', retry_after: 15 }, 'rate_limited', 15],
    [401, 'Unauthorized', 'unauthorized'], [403, 'Forbidden', 'unauthorized'],
    [404, 'Not Found', 'not_found'], [410, '', 'expired'],
    [422, 'Bad input', 'invalid_input'], [502, '<html>Bad Gateway</html>', 'unavailable'],
  ];
  for (const [status, body, expected, retry] of fallbacks) {
    const api = win.createPasskeyAccountApi(async () => mockJson(status, body), dummy);
    let err = null;
    try { await api.revoke('s1'); } catch (e) { err = e; }
    assert.strictEqual(err.code, expected);
    if (retry !== undefined) assert.strictEqual(err.retry_after, retry);
  }
  console.log(JSON.stringify({ ok: true, count: exact.length + fallbacks.length }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
        res = run_node_script(script)
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 22)

    def test_webauthn_cancel_unsupported_and_credential_errors(self) -> None:
        script = HARNESS + """
(async () => {
  const win = loadWindow();
  const validOpt = () => mockJson(200, {
    challenge_id: 'ch_1',
    publicKey: { challenge: 'AQIDBA', user: { id: 'BQYHCA', name: 'u@e.com', displayName: 'U' } },
  });
  const cases = [
    [async () => { throw domError('NotAllowedError'); }, 'cancelled'],
    [async () => { throw domError('AbortError'); }, 'cancelled'],
    [async () => null, 'cancelled'],
    [async () => { throw domError('NotSupportedError'); }, 'unsupported'],
    [async () => { throw domError('SecurityError'); }, 'unsupported'],
    [async () => { throw domError('ConstraintError'); }, 'unsupported'],
    [async () => { throw domError('InvalidStateError'); }, 'invalid_credential'],
    [async () => { throw domError('DataError'); }, 'invalid_credential'],
    [async () => { throw domError('UnknownError'); }, 'invalid_credential'],
    [async () => { throw new Error('boom'); }, 'unavailable'],
    [async () => ({ id: 'c1', response: {} }), 'invalid_credential'],
    [async () => ({ response: { clientDataJSON: new Uint8Array([1]), attestationObject: new Uint8Array([2]) } }), 'invalid_credential'],
  ];
  for (const [fn, expected] of cases) {
    let fetchCount = 0;
    const api = win.createPasskeyAccountApi(async () => { fetchCount += 1; return validOpt(); }, { create: fn, get: fn });
    for (const op of ['register', 'login', 'recover']) {
      fetchCount = 0;
      let err = null;
      try {
        if (op === 'register') await api.register('u@e.com', 'SECRET-INV');
        else if (op === 'login') await api.login('u@e.com');
        else await api.recover('u@e.com', 'SECRET-REC');
      } catch (e) { err = e; }
      assert.strictEqual(err.code, expected);
      assert.strictEqual(fetchCount, 1);
      assert.strictEqual(err.message.includes('SECRET-INV') || err.message.includes('SECRET-REC'), false);
    }
  }

  const dummyNav = { credentials: { create: async () => null, get: async () => null } };
  const unsupportedEnvs = [
    [{}, null],
    [{}, {}],
    [{ isSecureContext: false, navigator: dummyNav }, undefined],
    [{ document: {}, navigator: dummyNav }, undefined],
    [{ PublicKeyCredential: null, navigator: dummyNav }, undefined],
  ];
  for (const [winProps, creds] of unsupportedEnvs) {
    const w = loadWindow(winProps);
    let netCalls = 0;
    const api = w.createPasskeyAccountApi(async (url) => {
      netCalls += 1;
      if (url.endsWith('/me')) return mockJson(200, { email: 'u@e.com', email_verified: false, sessions: [] });
      return mockJson(200, { ok: true });
    }, creds);
    for (const fn of [() => api.register('u@e.com', 'i'), () => api.login('u@e.com'), () => api.recover('u@e.com', 'r')]) {
      let err = null;
      try { await fn(); } catch (e) { err = e; }
      assert.strictEqual(err.code, 'unsupported');
    }
    assert.strictEqual(netCalls, 0);
    assert.strictEqual((await api.me()).email, 'u@e.com');
    assert.deepStrictEqual(await api.revoke('s1'), { ok: true });
  }
  console.log(JSON.stringify({ ok: true, tested: cases.length * 3 + unsupportedEnvs.length }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
        res = run_node_script(script)
        self.assertTrue(res["ok"])
        self.assertEqual(res["tested"], 41)

    def test_network_malformed_defaults_and_binding(self) -> None:
        script = HARNESS + """
(async () => {
  const win = loadWindow();
  const okCreds = {
    create: async () => ({ id: 'cid', response: { clientDataJSON: new Uint8Array([1]), attestationObject: new Uint8Array([2]) } }),
    get: async () => ({ id: 'cid', response: { clientDataJSON: new Uint8Array([1]), authenticatorData: new Uint8Array([2]), signature: new Uint8Array([3]) } }),
  };

  const netApi = win.createPasskeyAccountApi(async () => { throw new TypeError('offline'); }, okCreds);
  let netErr = null;
  try { await netApi.login('u@e.com'); } catch (e) { netErr = e; }
  assert.strictEqual(netErr.code, 'unavailable');
  assert.strictEqual(netErr.status, 0);
  assert.ok(netErr.cause instanceof TypeError);

  const badResps = [
    () => win.createPasskeyAccountApi(async () => mockJson(200, 'not-json'), okCreds).me(),
    () => win.createPasskeyAccountApi(async () => mockJson(200, { challenge_id: 'c1', publicKey: { challenge: '!!!' } }), okCreds).login('u@e.com'),
    () => win.createPasskeyAccountApi(async () => mockJson(200, { challenge_id: 'c1', publicKey: { challenge: 'AQID', user: { id: 'AQID' }, excludeCredentials: 'x' } }), okCreds).register('u@e.com', 'i'),
    () => {
      let n = 0;
      return win.createPasskeyAccountApi(async () => (++n === 1
        ? mockJson(200, { challenge_id: 'c1', publicKey: { challenge: 'AQID', user: { id: 'AQID', name: 'u@e.com' } } })
        : mockJson(200, { email: 'u@e.com', email_verified: false, sessions: [] })), okCreds).register('u@e.com', 'i');
    },
    () => win.createPasskeyAccountApi(async () => mockJson(200, { email: 'u@e.com', email_verified: 'no', sessions: [] }), okCreds).me(),
    () => win.createPasskeyAccountApi(async () => mockJson(200, { ok: false }), okCreds).revoke('s1'),
  ];
  for (const fn of badResps) {
    let err = null;
    try { await fn(); } catch (e) { err = e; }
    assert.strictEqual(err.code, 'unavailable');
  }

  assert.throws(() => win.createPasskeyAccountApi(123), TypeError);
  assert.throws(() => win.createPasskeyAccountApi(null), TypeError);
  assert.throws(() => win.createPasskeyAccountApi(), TypeError);

  let fetchThisOk = false, credsThisOk = false;
  const navCreds = { async get() { credsThisOk = (this === navCreds); return okCreds.get(); } };
  const winDef = loadWindow({ isSecureContext: true, PublicKeyCredential: function () {}, navigator: { credentials: navCreds } });
  winDef.fetch = async function (url) {
    fetchThisOk = (this === winDef);
    if (url.endsWith('/login/options')) return mockJson(200, { challenge_id: 'ch', publicKey: { challenge: 'AQID' } });
    return mockJson(200, { email: 'u@e.com', email_verified: false, sessions: [] });
  };
  const res = await winDef.createPasskeyAccountApi().login('u@e.com');
  assert.strictEqual(fetchThisOk && credsThisOk && res.email === 'u@e.com', true);
  console.log(JSON.stringify({ ok: true }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
        self.assertTrue(run_node_script(script)["ok"])

    def test_syntax_jsc_privacy_and_line_limits(self) -> None:
        raw = PASSKEY_JS.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "Must be UTF-8 without BOM")
        src = raw.decode("utf-8")
        for forbidden in ("localStorage", "sessionStorage", "document.cookie", "console.", "b64urlToBuf", "bufToB64url", "apiFetch", "createAccountApi"):
            self.assertNotIn(forbidden, src)

        node_bin = shutil.which("node")
        if node_bin:
            proc = subprocess.run([node_bin, "--check", str(PASSKEY_JS)], capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        if JSC_BIN.exists():
            expr = f"load({json.dumps(str(PASSKEY_JS))}); if (typeof createPasskeyAccountApi !== 'function') throw new Error('missing');"
            proc = subprocess.run([str(JSC_BIN), "-e", expr], capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        self.assertLessEqual(len(src.splitlines()), 500)
        self.assertLessEqual(len(Path(__file__).read_text(encoding="utf-8").splitlines()), 500)


if __name__ == "__main__":
    unittest.main()
