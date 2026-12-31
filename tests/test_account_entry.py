"""Exercise the Relay account entry without network traffic or real credentials."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_collaboration_links import browser
from vibeone.relay_branding import apply_relay_branding
from vibeone.web_build import build_web_dist


ROOT = Path(__file__).resolve().parents[1]


class EntryTests(unittest.TestCase):
    def test_only_relay_offers_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / 'dist'
            build_web_dist(ROOT, dist)
            self.assertNotIn("data-vibeone-relay", (dist / "index.html").read_text())
            apply_relay_branding(dist)
            index = (dist / "index.html").read_text()
            self.assertIn('data-vibeone-relay="1"', index)
            for anchor in ['btn-offline-retry', 'btn-settings-security']:
                self.assertIn(f'id="{anchor}"', index)
            bundle = (dist / "static/app.bundle.js").read_text()
            for name in ["app-account-panel.js", "app-account-passkey.js", "app-i18n-dict-account-panel.js"]:
                self.assertLess(bundle.index(name), bundle.index("app-account-entry.js"))

    def test_entry_lifecycle(self):
        js = (ROOT / "static/app-account-entry.js").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            for relay in (False, True):
                marker = 'data-vibeone-relay="1"' if relay else ''
                html = Path(tmp) / 'entry.html'
                html.write_text('<meta charset="UTF-8"><body ' + marker + """>
<div id="offline-overlay"><div><h1>Offline</h1><p id="offline-detail">HTTP 404</p>
<button id="btn-offline-retry">Retry</button></div></div>
<button id="btn-settings-security">Security</button>
<script>
let cleanups=0,requests=0;
window.__VIBEONE_ZH_TO_EN={};
window.fetch=async()=>{requests++;return {ok:true,json:async()=>({ok:true})}};
window.createPasskeyAccountApi=()=>({});
window.mountAccountPanel=(root,api,lang,onClose)=>{
  root.innerHTML='<div data-role="recovery-code-value"></div>';
  window.finish=onClose;
  return ()=>{cleanups++};
};
</script><script>""" + js + """</script><script>
window.addEventListener('load',async()=>{
 const entries=document.querySelectorAll('[data-relay-account]');
 if (document.body.dataset.vibeoneRelay) {
   if(entries.length!==2||requests!==1||document.querySelector('h1').textContent!=='VibeOne Relay')return;
   entries[0].click();
   const dialog=document.querySelector('dialog');
   finish();
   if(!dialog.open)return;
   dialog.querySelector('[data-role]').remove();
   dialog.dispatchEvent(new Event('cancel',{cancelable:true}));
   await new Promise(resolve=>setTimeout(resolve,80));
   if(dialog.open||cleanups!==1)return;
   document.getElementById('btn-offline-retry').click();
   if(document.querySelector('h1').textContent!=='Offline')return;
   entries[1].click();
   if(!dialog.open)return;
 } else if(entries.length||requests||document.querySelector('dialog'))return;
 document.body.dataset.result='pass';
});
</script>""", encoding="utf-8")
                result = subprocess.run([browser(), "--headless", "--use-mock-keychain", "--disable-background-networking",
                                         "--disable-gpu", "--user-data-dir=" + tmp, "--no-first-run",
                                         "--virtual-time-budget=500", "--dump-dom", html.as_uri()],
                                        capture_output=True, text=True, timeout=20, check=True)
                self.assertIn('data-result="pass"', result.stdout.split('<body', 1)[1].split('>', 1)[0])

    def test_mobile_keyboard_repositions_dialog(self):
        js = (ROOT / "static/app-account-entry.js").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            html = Path(tmp) / 'kb.html'
            html.write_text('<meta charset="UTF-8"><body data-vibeone-relay="1">' + """
<div id="offline-overlay"><div><h1>Offline</h1><p id="offline-detail"></p>
<button id="btn-offline-retry">Retry</button></div></div>
<button id="btn-settings-security">Security</button>
<script>
const vvListeners = {};
const fakeVv = {
  height: 852, offsetTop: 0,
  addEventListener(ev, fn){ (vvListeners[ev] ||= []).push(fn); },
};
Object.defineProperty(window, 'innerHeight', { value: 852, configurable: true });
Object.defineProperty(window, 'visualViewport', { value: fakeVv, configurable: true });
window.__VIBEONE_ZH_TO_EN={};
window.createPasskeyAccountApi=()=>({});
window.mountAccountPanel=(root)=>{ root.innerHTML='<input id="em">'; return ()=>{}; };
</script><script>""" + js + """</script><script>
window.addEventListener('load',()=>{
  document.querySelector('[data-relay-account]').click();
  const dialog = document.getElementById('relay-account-dialog');
  fakeVv.height = 420;
  fakeVv.offsetTop = 12;
  (vvListeners.resize || []).forEach(fn => fn());
  const maxH = parseInt(dialog.style.maxHeight, 10);
  if (dialog.dataset.kbOpen !== '1' || maxH > 420 || dialog.style.top !== '20px') return;
  fakeVv.height = 852;
  fakeVv.offsetTop = 0;
  (vvListeners.resize || []).forEach(fn => fn());
  if (dialog.dataset.kbOpen || dialog.style.margin !== 'auto') return;
  document.body.dataset.result='pass';
});
</script>""", encoding="utf-8")
            result = subprocess.run([browser(), "--headless", "--use-mock-keychain", "--disable-background-networking",
                                     "--disable-gpu", "--user-data-dir=" + tmp, "--no-first-run",
                                     "--virtual-time-budget=500", "--dump-dom", html.as_uri()],
                                    capture_output=True, text=True, timeout=20, check=True)
            self.assertIn('data-result="pass"', result.stdout.split('<body', 1)[1].split('>', 1)[0])
