"""Browser contract for the real account, device picker and workspace entry scripts."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_collaboration_links import ROOT, browser

SCRIPTS = ("app-i18n-dict-account-panel.js", "app-i18n-dict-devices.js", "app-devices-panel.js",
           "app-account-panel.js", "app-account-workspace.js", "app-account-entry.js")
PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><body data-vibeone-relay="1">
<div id="offline-overlay"><div><h1>Offline</h1><p id="offline-detail"></p><button id="btn-offline-retry"></button></div></div>
<button id="btn-settings-security"></button>
<script>
const state={booted:false}, calls=[], base={host_id:'h1',binding_id:'b1',name:'Desk',client_trusted:true,online:true,status:'active'};
let devices=[base], logged=false, fail=false;
const account={email:'test@example.org',sessions:[{session_id:'s',current:true,created_at:1}]};
window.__VIBEONE_ZH_TO_EN={};
window.createPasskeyAccountApi=()=>({
  me:async()=>{if(!logged)throw {code:'unauthorized'};return account},
  register:async()=>{logged=true;return {...account,recovery_code:'recovery'}},
  login:async()=>{logged=true;return account},recover:async()=>{},revoke:async()=>{logged=false}
});
window.createDevicesApi=()=>({
  list:async()=>({devices}),
  authorize:async id=>{calls.push(id);return {ok:true,binding_id:id,host_id:fail?'wrong':devices.find(d=>d.binding_id===id).host_id}}
});
const VibeRelay={loadCredentials:()=>null,disconnect:()=>{},connectAccount:async()=>calls.push('socket')};
const VibeCrypto={generateKeypair:async()=>({privateJwk:{},publicKeyB64:'test'})};
const VibeTransport={useAccountHost:id=>calls.push(id)};
const VibeRelayUi={renderModeBadge:()=>{}};
function showOfflineOverlay(){}
async function checkAuthAndBoot(){state.booted=true;calls.push('boot')}
</script>"""
CHECKS = """
<script>
const el=sel=>document.querySelector(sel),role=name=>el('[data-role="'+name+'"]');
const wait=()=>new Promise(r=>setTimeout(r,25));
function check(value,reason){if(!value)throw Error(reason)}
function fill(name,value){const t=role(name);t.value=value;t.dispatchEvent(new Event('input'))}
window.addEventListener('load',async()=>{
 try{
  await VibeAccountWorkspace.restore();
  el('[data-relay-account]').click();await wait();
  if(MODE==='register'){
    role('tab-register').click();fill('invite-input','invite');
  }
  fill('email-input',account.email);role('submit-btn').click();await wait();
  if(MODE==='register'){
    check(role('recovery-code-value') && !calls.length,'wait for recovery');
    role('recovery-confirm-checkbox').click();role('recovery-continue-btn').click();await wait();
  }
  if(MODE==='multiple'){
    check(!calls.length && document.querySelectorAll('[data-device-connect]').length===2,'picker');
    check(!el('[data-device-connect="pending"]') && !el('[data-device-connect="untrusted"]'),'trust gate');
    el('[data-device-connect="b2"]').click();await wait();
  }
  if(MODE==='mismatch'){
    check(!state.booted && !calls.includes('socket') && el('.vap-banner-error'),'mismatch');
    role('close-btn').click();await wait();
    check(el('[data-relay-account]').textContent==='Choose a work device','signed-in welcome');
  }else if(MODE==='empty'){
    check(!calls.length && el('[data-devices-toggle-add]'),'no host');
  }else{
    check(calls.join(',')===(MODE==='multiple'?'b2,h2':'b1,h1')+',socket,boot','routing '+calls.join(','));
    check(!el('dialog[open]') && state.booted,'boot');
  }
  document.body.dataset.result='pass';
 }catch(e){document.body.dataset.error=e.message}
});
</script>"""


class WorkspaceEntryTests(unittest.TestCase):
    def test_login_registration_and_picker(self):
        scripts = "\n".join((ROOT / "static" / f).read_text() for f in SCRIPTS)
        cases = {
            "register": "", "login": "", "empty": "devices=[];", "mismatch": "fail=true;",
            "multiple": """devices.push({...base,host_id:'h2',binding_id:'b2'},
                {...base,binding_id:'pending',status:'pending_verify'},
                {...base,binding_id:'untrusted',client_trusted:false},
                {...base,binding_id:'offline',online:false});""",
        }
        for mode, setup in cases.items():
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                page = Path(tmp) / "view.html"
                page.write_text(PAGE + f"<script>const MODE='{mode}';{setup}\n" + scripts + "</script>" + CHECKS)
                result = subprocess.run([browser(), "--headless", "--use-mock-keychain", "--disable-gpu",
                                         "--user-data-dir=" + tmp, "--no-first-run", "--virtual-time-budget=1200",
                                         "--dump-dom", page.as_uri()], text=True, capture_output=True,
                                        timeout=20, check=True)
                body = result.stdout.split("<body", 1)[1].split(">", 1)[0]
                self.assertIn('data-result="pass"', body, body)

    def test_restore_purges_legacy_and_skips_modal(self):
        scripts = "\n".join((ROOT / "static" / f).read_text() for f in SCRIPTS)
        check = """
<script>
let opened=false, purged=false;
VibeRelay.purgeLegacyCredentials=()=>{purged=true};
const origShow=HTMLDialogElement.prototype.showModal;
HTMLDialogElement.prototype.showModal=function(){opened=true;return origShow.apply(this,arguments)};
window.addEventListener('load',async()=>{
 try{
  logged=true;
  await VibeAccountWorkspace.restore();
  if(!purged)throw Error('not_purged');
  if(opened)throw Error('modal_opened_on_restore');
  if(!state.booted || calls.join(',')!=='b1,h1,socket,boot')throw Error('bad_boot:'+calls.join(','));
  document.body.dataset.result='pass';
 }catch(e){document.body.dataset.error=e.message}
});
</script>"""
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "restore.html"
            page.write_text(PAGE + "<script>\n" + scripts + "</script>" + check)
            result = subprocess.run([browser(), "--headless", "--use-mock-keychain", "--disable-gpu",
                                     "--user-data-dir=" + tmp, "--no-first-run", "--virtual-time-budget=1200",
                                     "--dump-dom", page.as_uri()], text=True, capture_output=True,
                                    timeout=20, check=True)
            body = result.stdout.split("<body", 1)[1].split(">", 1)[0]
            self.assertIn('data-result="pass"', body, body)
