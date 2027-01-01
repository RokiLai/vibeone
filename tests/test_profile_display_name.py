"""Run the real PWA renderers with mock account responses in JavaScriptCore."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
SCRIPTS = ["i18n-dict", "composer-cards", "profile-display", "profiles", "handoff", "profile-login"]
PRELUDE = """
const nodes = {};
function $(id) {
    return nodes[id] ||= {
        classList: { add(){}, remove(){}, toggle(){} },
        addEventListener(event, fn) { this[event] = fn; },
        querySelector(){ return null; },
        value: ''
    };
}
const els = {chatList: $('chat')}, document = {getElementById: $, addEventListener(){}};
const toasts = [], requests = [], prompts = [];
const window = {confirm(text) { prompts.push(text); return true; }};
const state = {currentProfile:'', profiles:[], currentSessionId:'old', items:[{}]};
const escapeHtml = String, showToast = msg => toasts.push(msg);
const WebSocket = {OPEN:1};
class URLSearchParams { set(){} toString(){return '';} }
let relay = false;
const VibeRelayMuse = {isRelayMode:()=>relay, checkStatus:async()=>({enabled:true})};
const legacy = {name:'default', backend:'agy', logged_in:true, email:'a@example.org', unread_count:3};
let profiles = [legacy], result = {}, status = 200;
async function apiFetch(url, options) {
    requests.push([url, JSON.parse(options.body || '{}')]);
    if (url.startsWith('/api/profiles')) return {ok:true, json:async()=>({profiles, current_profile:'default'})};
    return {ok:status===200, status, json:async()=>result};
}
function check(ok, msg) { if (!ok) throw new Error(msg); }
function visible(html) { return html.replace(/<[^>]+>/g, ''); }
function buildProfileUnreadBadgeHtml(count){return 'unread-' + count;}
"""
CASES = {
    "list": """
        renderProfileHeader();
        const header = $('profile-current-label');
        check(header.textContent === '未登录', 'missing account');
        check(window.__VIBEONE_ZH_TO_EN['未登录'] === 'Not signed in', 'English');
        for (relay of [false,true]) {
            await loadProfiles();
            const html = $('profile-list').innerHTML;
            check(html.includes('data-profile-name="default"'), 'button ID');
            check(!visible(html).includes('default') && !visible(html).includes('agy') && visible(html).includes('a@example.org'), 'list');
            check(html.includes('title="账号: default"'), 'list tooltip');
            check(html.includes('a@example.org</span>unread-3') && html.includes('bg-blue-600/25 border border-blue-500/45'), 'badge/current');
            check(!html.includes('data-profile-name="muse"'), 'standalone Muse excluded from host rows');
            check(header.textContent === 'a@example.org', 'header');
            check(state.currentProfile === 'default', 'legacy state');
        }
        profiles = [{...legacy, name:'agy', email:'b@example.org'}];
        await loadProfiles();
        check(header.textContent === 'b@example.org', 'alias email');
        check(requests.at(-1)[0].endsWith('?profile=default'), 'profile query');
        profiles = [{...legacy, name:'agy', email:''}, {name:'pending', logged_in:false, email:'stale@example.org'}, {name:'duplicate', logged_in:true, email:'b@example.org', duplicate_of:'default'}];
        await loadProfiles();
        const fallback = visible($('profile-list').innerHTML);
        check(fallback.includes('agy') && fallback.includes('pending') && fallback.includes('未登录（点击登录）'), 'fallback labels');
        check(!fallback.includes('stale@example.org') && fallback.includes('重复'), 'signed out and duplicate');
        renderProfileHeader();
        check(header.textContent === '账号: agy', 'without email');
        state.profiles = [];
        renderProfileHeader();
        check(header.textContent === '未登录', 'unresolved fallback');
        for (const key of ['codex','muse','work','default.dev']) check(profileDisplayName(key) === key, key);
        check(profileDisplayMessage('账号 default.dev 登录成功').includes('default.dev'), 'named profile');
    """,
    "cards": """
        await loadProfiles();
        let quota;
        appendLocalInfoCard = () => ({setContent(html){quota=html;}});
        result = {accounts:[{profile:'default', email:'a@example.org'}, {}]};
        await showQuotaCard();
        check(quota.includes('data-switch-profile="default"'), 'quota ID');
        check(visible(quota).includes('agy · a@example.org') && visible(quota).includes('未登录'), 'quota');
        check(quota.split('data-switch-profile').length === 2, 'missing account has no switch action');
        loadHandoffPreview = async()=>{};
        navigateToProfileSession = ()=>{};
        await openHandoffModal('default');
        check($('handoff-source-meta').textContent.includes('来自 agy'), 'source');
        const options = $('handoff-profile-list').innerHTML;
        check(options.includes('data-handoff-profile="default"') && !visible(options).includes('agy') && visible(options).includes('a@example.org'), 'target');
        check(options.includes('title="账号: default"'), 'handoff tooltip');
        state.profiles.push({name:'fallback', logged_in:true}, {name:'pending', logged_in:false});
        await openHandoffModal('default');
        const fallback = $('handoff-profile-list').innerHTML;
        check(visible(fallback).includes('fallback') && !visible(fallback).includes('pending'), 'handoff fallback and eligibility');
        result = {target_profile:'default',target_session_id:'new'};
        await submitHandoff();
        const body = requests.at(-1)[1];
        check(body.source_profile === 'default' && body.target_profile === 'default', 'handoff IDs');
        check(toasts.at(-1).includes('已交接至 agy'), 'handoff toast');
        const card = renderHandoffCardDom($('card'), {source_profile:'default',source_session_id:'old'});
        check(card.innerHTML.includes('data-source-profile="default"') && visible(card.innerHTML).includes('从 agy'), 'jump');
        state.profiles = [{name:'work',logged_in:true}];
        await openHandoffModal('default');
        check($('handoff-error').textContent.includes('「agy」'), 'missing target');
    """,
    "login": """
        for (const backend of ['agy','codex']) {
            profileLoginState.backend = backend;
            $('profile-login-new-name').value = 'default';
            $('btn-profile-login-create-start').click();
            check(window.__VIBEONE_ZH_TO_EN[toasts.at(-1)].includes('reserved'), 'reserved');
        }
        $('profile-login-new-name').value = 'a b';
        $('btn-profile-login-create-start').click();
        check(toasts.at(-1).includes('仅支持'), 'invalid name');
        startProfileLoginFlow = profile => check(profile === 'default', 'login ID');
        openProfileLoginModal({profile:'default'});
        check($('profile-login-title').textContent === '账号登录 · agy', 'login title');
        profileLoginState.flowId = 'mock';
        result = {status:'succeeded',profile:'default',message:'账号 default 登录并热重载成功'};
        await pollProfileLoginStatus();
        check($('profile-login-status-text').textContent === '账号 agy 登录并热重载成功', 'status');
        check(toasts.at(-1) === '账号 agy 登录并热重载成功', 'login notification');
        result.message = '';
        $('profile-login-code-input').value = 'mock';
        await $('btn-profile-login-submit-code').click();
        check(toasts.at(-1) === '账号 agy 登录成功', 'login fallback');
    """,
    "actions": """
        _snapshotCurrentProfileCache = ()=>{};
        _applyOptimisticProfileView = name => {state.currentProfile=name;};
        function reset() {state.currentProfile='work'; state.profiles=[legacy];}
        for (const mode of ['cold','warm','relay']) {
            reset();
            legacy.warm = mode==='warm';
            state.ws={readyState:1};
            relay = mode==='relay';
            if (relay) state.currentProfile='muse';
            await switchProfile('default');
            check(state.currentProfile==='default' && toasts.at(-1)==='已切换账号: agy', mode);
        }
        check(toasts.includes('首次启动账号 agy，请稍候...'), 'cold switch');
        check(requests[0][1].profile === 'default', 'switch ID');
        await reloadProfile('default');
        check(toasts.at(-1)==='账号 agy 热重载成功', 'reload');
        reset();
        await deleteProfile('default');
        check(toasts.at(-1)==='已删除账号: agy', 'delete');
        status=409;
        result={needs_confirm:true,detail:'账号 default 当前有 1 个任务正在运行'};
        await reloadProfile('default');
        await deleteProfile('default');
        await switchProfile('default');
        check(prompts.length===4 && prompts.every(p=>p.includes('agy')), 'confirmation labels');
        check(toasts.slice(-3).every(t=>t.includes('agy')), 'action errors');
        check(requests.filter(r=>r[1].profile).every(r=>r[1].profile==='default'), 'action IDs');
    """
}
STUBS = """
function loadSidebarSessions(){}
function forceReconnectWs(){}
function sendWs(m){check(m.profile==='default','socket ID');return true;}
"""


class ProfileDisplayTest(unittest.TestCase):
    def test_profile_display(self):
        scripts = [(ROOT / 'static' / f'app-{s}.js').read_text(encoding='utf-8') for s in SCRIPTS]
        for name, case in CASES.items():
            with self.subTest(name=name):
                source = '\n'.join([PRELUDE, *scripts, STUBS, '(async()=>{', case,
                                    "})().then(()=>print('ok'),err=>print(err,err.stack));"])
                run = subprocess.run([JSC, '-e', source], capture_output=True, text=True, check=True)
                self.assertEqual(run.stdout.strip(), 'ok', run.stderr + run.stdout)
