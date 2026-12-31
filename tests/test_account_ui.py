"""Unit tests for standalone Multi-Device Account UI via Node mock DOM/API."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DICT_JS = ROOT / "static" / "app-i18n-dict-account.js"
UI_JS = ROOT / "static" / "app-account-ui.js"

NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');

class MockElement {
  constructor(tag, doc) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.ownerDocument = doc;
    this.attributes = {};
    this.children = [];
    this.parentNode = null;
    this.listeners = {};
    this.className = '';
    this.disabled = false;
    this.value = '';
    this._text = '';
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() { return this.children.length ? this.children.map((c) => c.textContent).join('') : this._text; }
  set textContent(v) { this.children = []; this._text = String(v == null ? '' : v); }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === 'disabled') this.disabled = true; }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; if (k === 'disabled') this.disabled = false; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  removeChild(c) {
    const i = this.children.indexOf(c);
    if (i >= 0) { this.children.splice(i, 1); c.parentNode = null; }
    return c;
  }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  removeEventListener(ev, fn) { if (this.listeners[ev]) this.listeners[ev] = this.listeners[ev].filter((f) => f !== fn); }
  dispatch(ev, payload) {
    const e = Object.assign({ target: this, preventDefault() {} }, payload || {});
    for (const fn of (this.listeners[ev] || []).slice()) fn(e);
  }
  click() { if (!this.disabled) this.dispatch('click'); }
  setInput(v) { this.value = String(v); this.dispatch('input', { target: this }); }
  findAll(pred, out = []) {
    for (const c of this.children) { if (pred(c)) out.push(c); c.findAll(pred, out); }
    return out;
  }
  byRole(role) { return this.findAll((n) => n.getAttribute('data-role') === role)[0] || null; }
  allByRole(role) { return this.findAll((n) => n.getAttribute('data-role') === role); }
}

function createEnv() {
  const timers = new Map();
  let nextId = 1;
  const doc = { createElement(tag) { return new MockElement(tag, doc); } };
  const win = {
    document: doc,
    setInterval(fn, ms) { const id = nextId++; timers.set(id, { fn, ms }); return id; },
    clearInterval(id) { timers.delete(id); },
  };
  win.window = win;
  win.globalThis = win;
  const ctx = vm.createContext(win);
  vm.runInContext(fs.readFileSync(process.env.DICT_JS, 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(process.env.UI_JS, 'utf8'), ctx);
  return {
    win,
    root: doc.createElement('div'),
    timers,
    tick() { for (const entry of Array.from(timers.values())) entry.fn(); },
    async flush() { for (let i = 0; i < 6; i++) await Promise.resolve(); },
  };
}

function apiError(code, detail) {
  const e = new Error(detail || code);
  e.code = code;
  return e;
}
"""


class AccountUiTests(unittest.TestCase):
    def _run_node(self, body_js: str) -> dict:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        script = (
            NODE_HARNESS
            + "\n(async () => {\n"
            + body_js
            + "\n})().catch((err) => { console.error(err && err.stack || err); process.exit(1); });\n"
        )
        res = subprocess.run(
            [node, "-e", script],
            capture_output=True,
            text=True,
            env={"DICT_JS": str(DICT_JS), "UI_JS": str(UI_JS)},
        )
        self.assertEqual(res.returncode, 0, f"node failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return json.loads(res.stdout.strip())

    def test_login_invite_countdown_verify_and_local_entry_zh(self):
        out = self._run_node(
            r"""
const env = createEnv();
const calls = [];
let localClicks = 0;
let verifyAttempt = 0;
const api = {
  async me() { throw apiError('unauthorized'); },
  async requestCode(email, invite) {
    calls.push(['requestCode', email, invite]);
    return { challenge_id: 'ch-1', retry_after: 3 };
  },
  async verify(challengeId, code) {
    calls.push(['verify', challengeId, code]);
    if (++verifyAttempt === 1) throw apiError('invalid_code');
    return {
      email: 'alice@example.com',
      sessions: [
        { session_id: 'sess-cur', current: true, created_at: 1700000000 },
        { session_id: 'sess-other', current: false, created_at: 1700003600 },
      ],
    };
  },
  async revoke() { return { ok: true }; },
};

const cleanup = env.win.mountAccountUi(env.root, api, 'zh', () => { localClicks++; });
await env.flush();
const initialView = env.root.firstChild.getAttribute('data-view');
const hasInitialError = Boolean(env.root.byRole('error-banner'));

env.root.byRole('local-btn').click();
env.root.byRole('email-input').setInput('not-an-email');
env.root.byRole('send-code-btn').click();
await env.flush();
const invalidEmailErr = env.root.byRole('error-banner').textContent;

env.root.byRole('email-input').setInput('  alice@example.com  ');
env.root.byRole('invite-input').setInput('  INV-42  ');
env.root.byRole('send-code-btn').click();
await env.flush();

const codeInputBeforeTick = env.root.byRole('code-input');
const cd3 = env.root.byRole('send-code-btn').textContent;
const cd3Disabled = env.root.byRole('send-code-btn').disabled;
env.tick();
const cd2 = env.root.byRole('send-code-btn').textContent;
const codeInputSameNode = env.root.byRole('code-input') === codeInputBeforeTick;
env.tick();
env.tick();
const cdDoneLabel = env.root.byRole('send-code-btn').textContent;
const cdDoneDisabled = env.root.byRole('send-code-btn').disabled;

env.root.byRole('verify-btn').click();
await env.flush();
const emptyCodeErr = env.root.byRole('error-banner').textContent;

env.root.byRole('code-input').setInput('000000');
env.root.byRole('verify-btn').click();
await env.flush();
const wrongCodeErr = env.root.byRole('error-banner').textContent;

env.root.byRole('code-input').setInput('123456');
env.root.byRole('verify-btn').click();
if (!env.root.byRole('send-code-btn').disabled) throw Error('resend race');
await env.flush();
const signedInView = env.root.firstChild.getAttribute('data-view');
const signedInEmail = env.root.byRole('account-email').textContent;
const sessionCount = env.root.allByRole('session-row').length;
const createdText = env.root.allByRole('session-created')[0].textContent;
env.root.allByRole('revoke-btn')[0].click();
const refreshBlocked = env.root.byRole('refresh-btn').disabled;
await env.flush();
const cleared = ['email-input','invite-input'].every(k => !env.root.byRole(k).value);
cleanup();

console.log(JSON.stringify({
  refreshBlocked, cleared, initialView, hasInitialError, localClicks, invalidEmailErr,
  cd3, cd3Disabled, cd2, codeInputSameNode, cdDoneLabel, cdDoneDisabled,
  emptyCodeErr, wrongCodeErr, signedInView, signedInEmail, sessionCount, createdText, calls,
}));
"""
        )
        self.assertTrue(out["refreshBlocked"])
        self.assertTrue(out["cleared"])
        self.assertEqual(out["initialView"], "login")
        self.assertFalse(out["hasInitialError"])
        self.assertEqual(out["localClicks"], 1)
        self.assertIn("有效", out["invalidEmailErr"])
        self.assertEqual(out["cd3"], "3 秒后可重发")
        self.assertTrue(out["cd3Disabled"])
        self.assertEqual(out["cd2"], "2 秒后可重发")
        self.assertTrue(out["codeInputSameNode"])
        self.assertEqual(out["cdDoneLabel"], "重新发送")
        self.assertFalse(out["cdDoneDisabled"])
        self.assertIn("验证码", out["emptyCodeErr"])
        self.assertIn("错误", out["wrongCodeErr"])
        self.assertEqual(out["signedInView"], "account")
        self.assertEqual(out["signedInEmail"], "alice@example.com")
        self.assertEqual(out["sessionCount"], 2)
        self.assertIn("2023-11-14 22:13 UTC", out["createdText"])
        self.assertEqual(
            out["calls"],
            [
                ["requestCode", "alice@example.com", "INV-42"],
                ["verify", "ch-1", "000000"],
                ["verify", "ch-1", "123456"],
            ],
        )

    def test_sessions_per_device_logout_and_refresh(self):
        out = self._run_node(
            r"""
const env = createEnv();
const revoked = [];
let meCalls = 0;
const api = {
  async me() {
    meCalls++;
    return {
      email: 'bob@example.com',
      sessions: [
        { session_id: 's-cur', current: true, created_at: 1700000000 },
        { session_id: 's-phone', current: false, created_at: 1700001000 },
      ],
    };
  },
  async requestCode() { return { challenge_id: 'c', retry_after: 0 }; },
  async verify() { return { email: 'bob@example.com', sessions: [] }; },
  async revoke(sid) { revoked.push(sid); return { ok: true }; },
};

const cleanup = env.win.mountAccountUi(env.root, api, 'zh');
await env.flush();
const badges = env.root.allByRole('session-badge').map((n) => n.textContent);
const hasLocalWithoutCb = Boolean(env.root.byRole('local-btn'));

env.root.allByRole('revoke-btn').find((b) => b.getAttribute('data-session-id') === 's-phone').click();
await env.flush();
const afterOtherView = env.root.firstChild.getAttribute('data-view');
const afterOtherIds = env.root.allByRole('session-row').map((r) => r.getAttribute('data-session-id'));
const afterOtherNotice = env.root.byRole('notice-banner').textContent;

env.root.byRole('refresh-btn').click();
if (!env.root.allByRole('revoke-btn').every(b => b.disabled)) throw Error('refresh race');
await env.flush();
const afterRefreshCount = env.root.allByRole('session-row').length;

env.root.allByRole('revoke-btn').find((b) => b.getAttribute('data-session-id') === 's-cur').click();
await env.flush();
const afterCurrentView = env.root.firstChild.getAttribute('data-view');
const afterCurrentNotice = env.root.byRole('notice-banner').textContent;
cleanup();

console.log(JSON.stringify({
  badges, hasLocalWithoutCb, revoked, afterOtherView, afterOtherIds,
  afterOtherNotice, meCalls, afterRefreshCount, afterCurrentView, afterCurrentNotice,
}));
"""
        )
        self.assertEqual(out["badges"], ["当前设备", "其他设备"])
        self.assertFalse(out["hasLocalWithoutCb"])
        self.assertEqual(out["revoked"], ["s-phone", "s-cur"])
        self.assertEqual(out["afterOtherView"], "account")
        self.assertEqual(out["afterOtherIds"], ["s-cur"])
        self.assertEqual(out["afterOtherNotice"], "已退出该设备")
        self.assertEqual(out["meCalls"], 2)
        self.assertEqual(out["afterRefreshCount"], 2)
        self.assertEqual(out["afterCurrentView"], "login")
        self.assertEqual(out["afterCurrentNotice"], "已退出当前设备")

    def test_english_i18n_and_all_error_codes(self):
        out = self._run_node(
            r"""
const env = createEnv();
const codes = ['invalid_input', 'invalid_code', 'expired', 'rate_limited', 'unauthorized', 'unavailable', 'not_found'];
const mapped = {};
for (const code of codes) {
  const api = {
    async me() { throw apiError('unauthorized'); },
    async requestCode() { throw apiError(code); },
    async verify() { throw apiError(code); },
    async revoke() { throw apiError(code); },
  };
  const cleanup = env.win.mountAccountUi(env.root, api, 'en', () => {});
  await env.flush();
  env.root.byRole('email-input').setInput('user@example.com');
  env.root.byRole('send-code-btn').click();
  await env.flush();
  mapped[code] = env.root.byRole('error-banner').textContent;
  cleanup();
}

const api2 = {
  async me() { throw apiError('unauthorized'); },
  async requestCode() { return { challenge_id: 'c2', retry_after: 2 }; },
  async verify() {
    return { email: 'en@example.com', sessions: [{ session_id: 's1', current: true, created_at: 1700000000 }] };
  },
  async revoke() { return { ok: true }; },
};
const cleanup2 = env.win.mountAccountUi(env.root, api2, 'en', () => {});
await env.flush();
const titleEn = env.root.byRole('title').textContent;
const localEn = env.root.byRole('local-btn').textContent;
env.root.byRole('email-input').setInput('en@example.com');
env.root.byRole('send-code-btn').click();
await env.flush();
const countdownEn = env.root.byRole('send-code-btn').textContent;
env.root.byRole('code-input').setInput('654321');
env.root.byRole('verify-btn').click();
await env.flush();
const badgeEn = env.root.byRole('session-badge').textContent;
const revokeEn = env.root.byRole('revoke-btn').textContent;
cleanup2();

console.log(JSON.stringify({
  mapped, titleEn, localEn, countdownEn, badgeEn, revokeEn,
  globalDictRegistered: env.win.__VIBEONE_ZH_TO_EN['账号登录'] === 'Account Sign-In',
}));
"""
        )
        self.assertTrue(out["globalDictRegistered"])
        self.assertEqual(out["titleEn"], "Account Sign-In")
        self.assertEqual(out["localEn"], "Continue Locally")
        self.assertEqual(out["countdownEn"], "Resend in 2s")
        self.assertEqual(out["badgeEn"], "Current Device")
        self.assertEqual(out["revokeEn"], "Sign Out This Device")
        for code, msg in out["mapped"].items():
            self.assertTrue(msg.isascii(), f"Expected English message for {code}, got {msg!r}")
            self.assertNotEqual(msg, "Operation failed. Please try again.")

    def test_cleanup_cancels_timers_and_ignores_late_async(self):
        out = self._run_node(
            r"""
const env = createEnv();
let resolveMe;
const api = {
  me() { return new Promise((resolve) => { resolveMe = resolve; }); },
  async requestCode() { return { challenge_id: 'c3', retry_after: 10 }; },
  async verify() { return { email: 'a@b.com', sessions: [] }; },
  async revoke() { return { ok: true }; },
};

const cleanup = env.win.mountAccountUi(env.root, api, 'zh');
await env.flush();
cleanup();
resolveMe({
  email: '<img src=x onerror=alert(1)>@example.com',
  sessions: [{ session_id: '<b>s1</b>', current: true, created_at: 1700000000 }],
});
await env.flush();
const childrenAfterLateResolve = env.root.children.length;

const api2 = {
  async me() { throw apiError('unauthorized'); },
  async requestCode() { return { challenge_id: 'c4', retry_after: 30 }; },
  async verify() { return { email: 'a@b.com', sessions: [] }; },
  async revoke() { return { ok: true }; },
};
const cleanup2 = env.win.mountAccountUi(env.root, api2, 'zh');
await env.flush();
env.root.byRole('email-input').setInput('a@b.com');
env.root.byRole('send-code-btn').click();
await env.flush();
const timersBefore = env.timers.size;
cleanup2();
const timersAfter = env.timers.size;

console.log(JSON.stringify({ childrenAfterLateResolve, timersBefore, timersAfter }));
"""
        )
        self.assertEqual(out["childrenAfterLateResolve"], 0)
        self.assertEqual(out["timersBefore"], 1)
        self.assertEqual(out["timersAfter"], 0)


if __name__ == "__main__":
    unittest.main()
