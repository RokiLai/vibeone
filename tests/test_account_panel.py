"""Unit tests for standalone Passkey Account Panel via Node mock DOM/API."""

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DICT_JS = ROOT / "static" / "app-i18n-dict-account-panel.js"
PANEL_JS = ROOT / "static" / "app-account-panel.js"
TEST_PY = Path(__file__).resolve()

NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');

class MockElement {
  constructor(tag, doc) {
    this.tagName = String(tag || 'div').toUpperCase(); this.ownerDocument = doc;
    this.attributes = {}; this.children = []; this.parentNode = null; this.listeners = {};
    this.className = ''; this.id = ''; this.disabled = false; this.checked = false;
    this.value = ''; this._text = ''; this.closed = false;
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() { return this.children.length ? this.children.map((c) => c.textContent).join('') : this._text; }
  set textContent(v) { this.children = []; this._text = String(v == null ? '' : v); }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === 'id') this.id = String(v); if (k === 'disabled') this.disabled = true; if (k === 'checked') this.checked = true; }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; if (k === 'disabled') this.disabled = false; if (k === 'checked') this.checked = false; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) { this.children.splice(i, 1); c.parentNode = null; } return c; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  removeEventListener(ev, fn) { if (this.listeners[ev]) this.listeners[ev] = this.listeners[ev].filter((f) => f !== fn); }
  dispatch(ev, payload) {
    const e = Object.assign({ target: this, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } }, payload || {});
    for (const fn of (this.listeners[ev] || []).slice()) fn(e);
    return e;
  }
  click() { if (!this.disabled) this.dispatch('click'); }
  forceClick() { this.dispatch('click'); }
  setInput(v) { this.value = String(v); this.dispatch('input', { target: this }); }
  setChecked(v) { this.checked = Boolean(v); this.dispatch('change', { target: this }); }
  closest(sel) { const want = String(sel || '').toUpperCase(); for (let cur = this; cur; cur = cur.parentNode) if (cur.tagName === want) return cur; return null; }
  close() { this.closed = true; }
  findAll(pred, out = []) { for (const c of this.children) { if (pred(c)) out.push(c); c.findAll(pred, out); } return out; }
  byRole(role) { return this.findAll((n) => n.getAttribute('data-role') === role)[0] || null; }
  allByRole(role) { return this.findAll((n) => n.getAttribute('data-role') === role); }
}

function createEnv(clipboardImpl) {
  const head = new MockElement('head', null);
  const doc = {
    head,
    createElement(tag) { return new MockElement(tag, doc); },
    getElementById(id) { return head.findAll((n) => n.id === id || n.getAttribute('id') === id)[0] || null; },
  };
  head.ownerDocument = doc;
  const dialog = doc.createElement('dialog');
  const root = doc.createElement('div');
  dialog.appendChild(root);
  const win = { document: doc, navigator: clipboardImpl === null ? {} : { clipboard: clipboardImpl || { async writeText() {} } } };
  win.window = win;
  win.globalThis = win;
  const ctx = vm.createContext(win);
  vm.runInContext(fs.readFileSync(process.env.DICT_JS, 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(process.env.PANEL_JS, 'utf8'), ctx);
  return { win, doc, dialog, root, async flush() { for (let i = 0; i < 8; i++) await Promise.resolve(); } };
}

function apiError(code, detail) { const e = new Error(detail || code); e.code = code; return e; }
function makeStubApi(overrides) {
  return Object.assign({
    async register() { return { email: 'u@example.com', email_verified: false, sessions: [], recovery_code: 'RC-1' }; },
    async login() { return { email: 'u@example.com', email_verified: false, sessions: [] }; },
    async recover() { return { email: 'u@example.com', email_verified: false, sessions: [], recovery_code: 'RC-2' }; },
    async me() { throw apiError('unauthorized'); },
    async revoke() { return { ok: true }; },
  }, overrides || {});
}
"""


class AccountPanelTests(unittest.TestCase):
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
            env={"DICT_JS": str(DICT_JS), "PANEL_JS": str(PANEL_JS)},
        )
        self.assertEqual(res.returncode, 0, f"node failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return json.loads(res.stdout.strip())

    def test_contract_invariants_and_i18n_coverage(self):
        for path in (PANEL_JS, DICT_JS, TEST_PY):
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(line_count, 500, f"{path.name} has {line_count} lines (> 500)")

        panel_src = PANEL_JS.read_text(encoding="utf-8")
        for forbidden in ("localStorage", "sessionStorage", "indexedDB", "document.cookie", "console.", "innerHTML", "outerHTML"):
            self.assertNotIn(forbidden, panel_src, f"Forbidden token {forbidden!r} found in {PANEL_JS.name}")

        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if os.path.isfile(jsc):
            proc = subprocess.run(
                [jsc, "-e", f"load({json.dumps(str(DICT_JS))}); load({json.dumps(str(PANEL_JS))});"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"jsc failed: {proc.stderr}")

        out = self._run_node(r"""
const env = createEnv();
let badRootErr = false, badApiErr = false;
try { env.win.mountAccountPanel(null, makeStubApi(), 'zh'); } catch (_) { badRootErr = true; }
try { env.win.mountAccountPanel(env.root, { me() {} }, 'zh'); } catch (_) { badApiErr = true; }
const dict = env.win.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN || {};
console.log(JSON.stringify({
  hasPanelDict: Boolean(env.win.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN),
  dictKeys: Object.keys(dict), dictValues: Object.values(dict),
  globalDictUntouched: env.win.__VIBEONE_ZH_TO_EN === undefined && env.win.__VIBEONE_ACCOUNT_ZH_TO_EN === undefined,
  badRootErr, badApiErr,
}));
""")
        self.assertTrue(out["hasPanelDict"] and out["globalDictUntouched"] and out["badRootErr"] and out["badApiErr"])
        dict_keys = set(out["dictKeys"])
        t_calls = set(re.findall(r"\bt\('([^']+)'\)", panel_src))
        err_vals = set(re.findall(r":\s*'([^']*[\u4e00-\u9fff][^']*)'", panel_src))
        needed = {s for s in (t_calls | err_vals) if re.search(r"[\u4e00-\u9fff]", s)}
        self.assertEqual(sorted(needed - dict_keys), [])
        for val in out["dictValues"]:
            self.assertTrue(val.isascii() and val.strip(), f"Non-ASCII/empty translation: {val!r}")

    def test_initial_me_account_center_revoke_refresh_and_close(self):
        out = self._run_node(r"""
const env = createEnv();
const revoked = [];
let meCalls = 0, closeClicks = 0, failNextRevoke = false;
const api = makeStubApi({
  async me() {
    meCalls++;
    return {
      email: 'alice@example.com', email_verified: false,
      sessions: [
        { session_id: 'sess-cur', current: true, created_at: 1700000000, label: 'iPhone · Safari' },
        { session_id: 'sess-phone', current: false, created_at: 1700003600 },
      ],
    };
  },
  async renameSession(sid, label) {
    return { ok: true, session_id: sid, label };
  },
  async revoke(sid) {
    revoked.push(sid);
    if (failNextRevoke) { failNextRevoke = false; throw apiError('not_found'); }
    return { ok: true };
  },
});

const cleanup = env.win.mountAccountPanel(env.root, api, 'zh', () => { closeClicks++; });
const loadingView = env.root.firstChild.getAttribute('data-view');
const i18nSkip = env.root.firstChild.getAttribute('data-i18n-skip');
env.root.byRole('close-btn').click();
await env.flush();

const loadedView = env.root.firstChild.getAttribute('data-view');
const email = env.root.byRole('account-email').textContent;
const unverifiedBadge = env.root.byRole('email-unverified-badge').textContent;
const hasPrivilegeNote = Boolean(env.root.byRole('privilege-note'));
const badges = env.root.allByRole('session-badge').map((n) => n.textContent);
const sessionLabelsBefore = env.root.allByRole('session-id').map((n) => n.textContent);
const created = env.root.allByRole('session-created')[0].textContent;

env.root.allByRole('session-rename-btn').find((b) => b.getAttribute('data-session-id') === 'sess-cur').click();
env.root.byRole('session-rename-input').setInput('我的 iPhone');
env.root.byRole('session-rename-save').click();
await env.flush();
const renamedLabel = env.root.allByRole('session-id')[0].textContent;
const renameNotice = env.root.byRole('notice-banner').textContent;

failNextRevoke = true;
env.root.allByRole('revoke-btn').find((b) => b.getAttribute('data-session-id') === 'sess-phone').click();
await env.flush();
const failedRevokeErr = env.root.byRole('error-banner').textContent;
const stillTwoSessions = env.root.allByRole('session-row').length === 2;

env.root.allByRole('revoke-btn').find((b) => b.getAttribute('data-session-id') === 'sess-phone').click();
const hasRefreshBtn = Boolean(env.root.byRole('refresh-btn'));
const revokeDisabledDuringRevoke = env.root.allByRole('revoke-btn').every((b) => b.disabled);
await env.flush();
const afterOtherView = env.root.firstChild.getAttribute('data-view');
const afterOtherIds = env.root.allByRole('session-row').map((r) => r.getAttribute('data-session-id'));
const afterOtherNotice = env.root.byRole('notice-banner').textContent;

env.root.allByRole('revoke-btn').find((b) => b.getAttribute('data-session-id') === 'sess-cur').click();
await env.flush();
const afterCurrentView = env.root.firstChild.getAttribute('data-view');
const afterCurrentNotice = env.root.byRole('notice-banner').textContent;
cleanup();

const cleanup2 = env.win.mountAccountPanel(env.root, api, 'zh');
await env.flush();
env.root.byRole('close-btn').click();
const dialogClosedFallback = env.dialog.closed;
const styleCount = env.doc.head.children.filter((n) => n.id === 'vibeone-account-panel-style').length;
cleanup2();

console.log(JSON.stringify({
  loadingView, i18nSkip, closeClicks, loadedView, email, unverifiedBadge, hasPrivilegeNote,
  badges, sessionLabelsBefore, renamedLabel, renameNotice, created, failedRevokeErr, stillTwoSessions, hasRefreshBtn, revokeDisabledDuringRevoke,
  afterOtherView, afterOtherIds, afterOtherNotice,
  afterCurrentView, afterCurrentNotice, meCalls, revoked, dialogClosedFallback, styleCount,
}));
""")
        self.assertEqual((out["loadingView"], out["i18nSkip"], out["closeClicks"], out["loadedView"]), ("loading", "1", 1, "account"))
        self.assertEqual((out["email"], out["unverifiedBadge"], out["badges"]), ("alice@example.com", "邮箱未验证", ["当前设备", "其他设备"]))
        self.assertEqual((out["sessionLabelsBefore"], out["renamedLabel"], out["renameNotice"]), (["iPhone · Safari", "sess-phone"], "我的 iPhone", "设备名称已更新"))
        self.assertTrue(out["stillTwoSessions"] and not out["hasRefreshBtn"] and out["revokeDisabledDuringRevoke"])
        self.assertIn("2023-11-14 22:13 UTC", out["created"])
        self.assertIn("未找到", out["failedRevokeErr"])
        self.assertEqual((out["afterOtherView"], out["afterOtherIds"], out["afterOtherNotice"]), ("account", ["sess-cur"], "已撤销该设备会话"))
        self.assertEqual((out["afterCurrentView"], out["afterCurrentNotice"]), ("auth", "已退出当前设备"))
        self.assertEqual(out["revoked"], ["sess-phone", "sess-phone", "sess-cur"])
        self.assertTrue(out["dialogClosedFallback"])
        self.assertEqual(out["styleCount"], 1)

    def test_register_flow_one_time_recovery_code_and_confirmation(self):
        out = self._run_node(r"""
const copiedTexts = [];
let rejectClipboard = false;
const env = createEnv({ async writeText(text) { if (rejectClipboard) throw new Error('denied'); copiedTexts.push(text); } });
const calls = [];
const api = makeStubApi({
  async register(email, invite) {
    calls.push(['register', email, invite]);
    return { email, email_verified: false, sessions: [{ session_id: 's-reg-1', current: true, created_at: 1700000000 }], recovery_code: 'REC-ONCE-9999' };
  },
  async me() {
    if (calls.length === 0) throw apiError('unauthorized');
    return { email: 'new@example.com', email_verified: false, sessions: [{ session_id: 's-reg-1', current: true, created_at: 1700000000 }] };
  },
});

const cleanup = env.win.mountAccountPanel(env.root, api, 'zh', () => {});
await env.flush();
const initialView = env.root.firstChild.getAttribute('data-view');
const initialHasErr = Boolean(env.root.byRole('error-banner'));

env.root.byRole('tab-register').click();
env.root.byRole('email-input').setInput('bad-email');
env.root.byRole('submit-btn').click();
const badEmailErr = env.root.byRole('error-banner').textContent;

env.root.byRole('email-input').setInput('  new@example.com  ');
env.root.byRole('submit-btn').click();
const missingInviteErr = env.root.byRole('error-banner').textContent;

env.root.byRole('invite-input').setInput('  INV-888  ');
env.root.byRole('submit-btn').click();
const busyTabsDisabled = env.root.byRole('tab-login').disabled && env.root.byRole('submit-btn').disabled && env.root.byRole('close-btn').disabled;
await env.flush();

const rcView = env.root.firstChild.getAttribute('data-view');
const rcValue = env.root.byRole('recovery-code-value').textContent;
const continueDisabledInit = env.root.byRole('recovery-continue-btn').disabled && env.root.byRole('close-btn').disabled;
env.root.byRole('recovery-continue-btn').forceClick();
const blockedWithoutConfirm = env.root.firstChild.getAttribute('data-view') === 'recovery_code';

rejectClipboard = true;
env.root.byRole('copy-recovery-btn').click();
await env.flush();
const copyFallbackErr = env.root.byRole('error-banner').textContent;

rejectClipboard = false;
env.root.byRole('copy-recovery-btn').click();
await env.flush();
const copySuccessBtn = env.root.byRole('copy-recovery-btn').textContent;

env.root.byRole('recovery-confirm-checkbox').setChecked(true);
const enabledAfterCheck = !env.root.byRole('recovery-continue-btn').disabled;
env.root.byRole('recovery-confirm-checkbox').setChecked(false);
const disabledAfterUncheck = env.root.byRole('recovery-continue-btn').disabled;
env.root.byRole('recovery-confirm-checkbox').setChecked(true);
env.root.byRole('recovery-continue-btn').click();

const accountView = env.root.firstChild.getAttribute('data-view');
const codeGoneInDom = !env.root.textContent.includes('REC-ONCE-9999') && !env.root.byRole('close-btn').disabled;
cleanup();

console.log(JSON.stringify({
  initialView, initialHasErr, badEmailErr, missingInviteErr, busyTabsDisabled, calls,
  rcView, rcValue, continueDisabledInit, blockedWithoutConfirm, copyFallbackErr, copySuccessBtn,
  copiedTexts, enabledAfterCheck, disabledAfterUncheck, accountView, codeGoneInDom,
}));
""")
        self.assertEqual((out["initialView"], out["initialHasErr"], out["busyTabsDisabled"]), ("auth", False, True))
        self.assertIn("有效", out["badEmailErr"])
        self.assertIn("邀请码", out["missingInviteErr"])
        self.assertEqual(out["calls"], [["register", "new@example.com", "INV-888"]])
        self.assertEqual((out["rcView"], out["rcValue"], out["copySuccessBtn"], out["copiedTexts"]), ("recovery_code", "REC-ONCE-9999", "已复制", ["REC-ONCE-9999"]))
        self.assertTrue(out["continueDisabledInit"] and out["blockedWithoutConfirm"] and out["enabledAfterCheck"] and out["disabledAfterUncheck"])
        self.assertIn("手动", out["copyFallbackErr"])
        self.assertEqual(out["accountView"], "account")
        self.assertTrue(out["codeGoneInDom"])

    def test_login_and_recover_flows_success_and_failure(self):
        out = self._run_node(r"""
const env = createEnv();
let loginAttempts = 0, recoverAttempts = 0;
const api = makeStubApi({
  async me() { throw apiError('unavailable'); },
  async revoke() { throw apiError('unauthorized'); },
  async login(email) {
    if (++loginAttempts === 1) throw apiError('cancelled');
    return { email, email_verified: false, sessions: [{ session_id: 's-login-1', current: true, created_at: 1700001000 }] };
  },
  async recover(email) {
    if (++recoverAttempts === 1) throw apiError('invalid_recovery');
    return { email, email_verified: false, sessions: [{ session_id: 's-recovered-only', current: true, created_at: 1700009000 }], recovery_code: 'REC-NEW-2026' };
  },
});

const cleanup = env.win.mountAccountPanel(env.root, api, 'zh', () => {});
await env.flush();
const initErrShown = env.root.byRole('error-banner').textContent;

env.root.byRole('email-input').setInput('bob@example.com');
env.root.byRole('submit-btn').click();
await env.flush();
const cancelErr = env.root.byRole('error-banner').textContent;
const emailKeptOnError = env.root.byRole('email-input').value;

env.root.byRole('submit-btn').click();
await env.flush();
const afterLoginView = env.root.firstChild.getAttribute('data-view');

env.root.byRole('revoke-btn').click();
await env.flush();
const viewAfterRefresh401 = env.root.firstChild.getAttribute('data-view');
const errAfterRefresh401 = env.root.byRole('error-banner').textContent;

env.root.byRole('tab-recover').click();
env.root.byRole('email-input').setInput('bob@example.com');
env.root.byRole('submit-btn').click();
const missingRecErr = env.root.byRole('error-banner').textContent;

env.root.byRole('recovery-input').setInput('WRONG-CODE');
env.root.byRole('submit-btn').click();
await env.flush();
const badRecErr = env.root.byRole('error-banner').textContent;

env.root.byRole('recovery-input').setInput('OLD-VALID-CODE');
env.root.byRole('submit-btn').click();
await env.flush();
const recCodeView = env.root.firstChild.getAttribute('data-view');
const recSubtitle = env.root.byRole('subtitle').textContent;
const newRecCode = env.root.byRole('recovery-code-value').textContent;
env.root.byRole('recovery-confirm-checkbox').setChecked(true);
env.root.byRole('recovery-continue-btn').click();
const postRecView = env.root.firstChild.getAttribute('data-view');
const postRecSessionIds = env.root.allByRole('session-row').map((r) => r.getAttribute('data-session-id'));
const newCodeWiped = !env.root.textContent.includes('REC-NEW-2026');
cleanup();

console.log(JSON.stringify({
  initErrShown, cancelErr, emailKeptOnError, afterLoginView, viewAfterRefresh401, errAfterRefresh401,
  missingRecErr, badRecErr, recCodeView, recSubtitle, newRecCode, postRecView, postRecSessionIds, newCodeWiped,
}));
""")
        self.assertIn("暂不可用", out["initErrShown"])
        self.assertIn("取消", out["cancelErr"])
        self.assertEqual(out["emailKeptOnError"], "bob@example.com")
        self.assertEqual(out["afterLoginView"], "account")
        self.assertEqual(out["viewAfterRefresh401"], "auth")
        self.assertIn("失效", out["errAfterRefresh401"])
        self.assertIn("恢复码", out["missingRecErr"])
        self.assertIn("无效", out["badRecErr"])
        self.assertEqual(out["recCodeView"], "recovery_code")
        self.assertIn("旧 Passkey", out["recSubtitle"])
        self.assertEqual(out["newRecCode"], "REC-NEW-2026")
        self.assertEqual(out["postRecView"], "account")
        self.assertEqual(out["postRecSessionIds"], ["s-recovered-only"])
        self.assertTrue(out["newCodeWiped"])

    def test_english_i18n_and_all_eleven_error_codes(self):
        out = self._run_node(r"""
const env = createEnv();
const codes = ['invalid_input', 'invalid_invite', 'invalid_recovery', 'invalid_credential', 'expired', 'unauthorized', 'rate_limited', 'not_found', 'unavailable', 'cancelled', 'unsupported'];
const mapped = {};
for (const code of codes) {
  const cleanup = env.win.mountAccountPanel(env.root, makeStubApi({ async login() { throw apiError(code); } }), 'en-US', () => {});
  await env.flush();
  env.root.byRole('email-input').setInput('en@example.com');
  env.root.byRole('submit-btn').click();
  await env.flush();
  mapped[code] = env.root.byRole('error-banner').textContent;
  cleanup();
}

const cleanupU = env.win.mountAccountPanel(env.root, makeStubApi({ async login() { throw new Error('boom'); } }), 'en', () => {});
await env.flush();
env.root.byRole('email-input').setInput('en@example.com');
env.root.byRole('submit-btn').click();
await env.flush();
const fallbackEn = env.root.byRole('error-banner').textContent;
cleanupU();

const apiEn = makeStubApi({
  async register(email) {
    return { email, email_verified: false, sessions: [{ session_id: 's1', current: true, created_at: 1700000000 }, { session_id: 's2', current: false, created_at: 1700001000 }], recovery_code: 'RC-EN-1' };
  },
});
const cleanupEn = env.win.mountAccountPanel(env.root, apiEn, 'en', () => {});
await env.flush();
const titleEn = env.root.byRole('title').textContent;
const closeAriaEn = env.root.byRole('close-btn').getAttribute('aria-label');
env.root.byRole('tab-register').click();
env.root.byRole('email-input').setInput('en@example.com');
env.root.byRole('invite-input').setInput('INV-EN');
env.root.byRole('submit-btn').click();
await env.flush();
const rcTitleEn = env.root.byRole('title').textContent;
env.root.byRole('recovery-confirm-checkbox').setChecked(true);
env.root.byRole('recovery-continue-btn').click();
const badgeEn = env.root.byRole('email-unverified-badge').textContent;
const revokeLabelsEn = env.root.allByRole('revoke-btn').map((b) => b.textContent);
cleanupEn();

console.log(JSON.stringify({ mapped, fallbackEn, titleEn, closeAriaEn, rcTitleEn, badgeEn, revokeLabelsEn }));
""")
        self.assertEqual(out["fallbackEn"], "Operation failed. Please try again.")
        self.assertEqual(out["titleEn"], "Multi-Device Account")
        self.assertEqual(out["closeAriaEn"], "Close")
        self.assertEqual(out["rcTitleEn"], "Save One-Time Recovery Code")
        self.assertEqual(out["badgeEn"], "Email Unverified")
        self.assertEqual(out["revokeLabelsEn"], ["Sign Out This Device", "Revoke"])
        self.assertEqual(len(out["mapped"]), 11)
        for code, msg in out["mapped"].items():
            self.assertTrue(msg.isascii(), f"Expected English message for {code}, got {msg!r}")
            self.assertNotEqual(msg, out["fallbackEn"], f"Error code {code} hit generic fallback")

    def test_cleanup_ignores_late_async_and_prevents_xss(self):
        out = self._run_node(r"""
const env = createEnv();
let resolveMe;
let closeCount = 0;
const api = makeStubApi({ me() { return new Promise((resolve) => { resolveMe = resolve; }); } });
const cleanup = env.win.mountAccountPanel(env.root, api, 'zh', () => { closeCount++; });
await env.flush();
const closeBtn = env.root.byRole('close-btn');
cleanup();
cleanup();
closeBtn.click();
resolveMe({ email: '<img src=x onerror=alert(1)>@example.com', email_verified: false, sessions: [{ session_id: '<script>alert(1)</script>', current: true, created_at: 1700000000 }] });
await env.flush();
const childrenAfterLateResolve = env.root.children.length;

const xssApi = makeStubApi({
  async me() { return { email: '<img src=x onerror=1>@example.com', email_verified: false, sessions: [{ session_id: '<b>sid</b>', current: true, created_at: 1700000000 }] }; },
});
const cleanup2 = env.win.mountAccountPanel(env.root, xssApi, 'zh');
await env.flush();
const emailNode = env.root.byRole('account-email');
const sidNode = env.root.byRole('session-id');
const xssSafe = emailNode.children.length === 0 && emailNode.textContent === '<img src=x onerror=1>@example.com'
  && sidNode.children.length === 0 && sidNode.textContent === '<b>sid</b>';
cleanup2();

console.log(JSON.stringify({ closeCount, childrenAfterLateResolve, xssSafe }));
""")
        self.assertEqual(out["closeCount"], 0)
        self.assertEqual(out["childrenAfterLateResolve"], 0)
        self.assertTrue(out["xssSafe"])


if __name__ == "__main__":
    unittest.main()
