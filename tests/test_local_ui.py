"""Boot the assembled application for both local and Relay origins."""
import functools
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from vibeone.web_build import build_web_dist
from vibeone.relay_branding import apply_relay_branding

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_collaboration_links import ROOT, browser

CHECKS = r"""
<script>
window.failures=[];
window.onerror = msg=>failures.push(String(msg));
window.onunhandledrejection = e=>failures.push(String(e.reason));
const requests=[], sockets=[], ctx='e'.repeat(64);
const onRelay=location.search.includes('relaytest');
if(!onRelay){
  localStorage.setItem('vibeone_transport_v1',JSON.stringify({mode:'relay',deviceId:'stale'}));
  localStorage.setItem('vibeone_client_view_v1',JSON.stringify({profile:'muse',session_id:'cloud'}));
}
window.WebSocket=class extends EventTarget {
  static CONNECTING=0;static OPEN=1;
  constructor(url){super();sockets.push(url);this.readyState=1}
  send(){} close(){}
};
window.confirm=()=>true;
let enabled=false;
window.fetch=async(raw,init={})=>{
  const path=new URL(raw,location.href).pathname;
  requests.push(path);
  if (new Headers(init.headers).has('Authorization')) failures.push('legacy bearer');
  if(path==='/relay/v2/account/me') return Response.json({email:'user@example.test',
    sessions:[{current:true,session_id:'abc',created_at:1}]});
  if(path==='/relay/v2/devices') return Response.json({devices:[]});
  if(path==='/relay/muse/account/status') return Response.json({authenticated:true,enabled,context:ctx});
  if(path==='/relay/muse/account/'+ctx+'/key/rotate'){
    enabled=true;return Response.json({authenticated:true,enabled,api_key:'example-only',base_url:location.origin});
  }
  if(path==='/relay/muse/account/'+ctx+'/disable'){
    enabled=false;return Response.json({authenticated:true,enabled});
  }
  if(path==='/api/relay/status')return Response.json({enabled:true,connected:true});
  return Response.json({ok:true,connected:true,authenticated:true,profiles:[],clients:[]});
};
window.addEventListener('load',async()=>{
 const pause=()=>new Promise(r=>setTimeout(r,120));
 const el=id=>document.getElementById(id);
 const check=(ok,msg)=>{if(!ok)throw Error(msg)};
 try {
  await pause();
  check(!el('btn-passkey-login')&&!el('btn-sidebar-scan')&&!el('btn-offline-relay-qr'),'old login');
  openSettingsModal('main');await pause();
  if(onRelay){
    check(!el('settings-account-section').classList.contains('hidden'),'account section');
    check(el('settings-account-card-slot').textContent.includes('user@example.test'),'account email');
    check(el('settings-security-section').classList.contains('hidden'),'hide security section on relay');
    check(!el('settings-main-view').innerText.includes('Relay'),'no Relay label in settings');
    check(!el('settings-muse-entry').classList.contains('hidden'),'cloud settings');
    el('settings-lang-select').value='en';
    el('settings-lang-select').dispatchEvent(new Event('change',{bubbles:true}));await pause();
    check(document.documentElement.lang==='en','lang select en');
    check(el('settings-main-view').innerText.includes('Switch interface display language'),'en lang subtitle');
    el('settings-lang-select').value='zh';
    el('settings-lang-select').dispatchEvent(new Event('change',{bubbles:true}));await pause();
    check(document.documentElement.lang==='zh-CN','lang select zh');
    el('btn-settings-muse').click();await pause();
    el('btn-muse-rotate-key').click();await pause();
    check(enabled && el('muse-settings-key-text').textContent==='example-only','rotate without Host');
    check(!el('btn-muse-open-chat').classList.contains('hidden'),'open cloud');
    closeSettingsModal();await pause();
    check(!el('muse-settings-key-text').textContent,'clear key');
    openSettingsModal('muse');await pause();
    el('btn-muse-disable').click();await pause();
    check(!enabled && !requests.some(p=>p.includes('muse-token')),'disable');
  } else {
    check(state.booted && VibeTransport.getMode()==='direct','local boot');
    check(sockets.length===1&&!sockets[0].includes('muse')&&!sockets[0].includes('cloud'),'stale cloud');
    check(el('settings-account-section').classList.contains('hidden'),'local hide account section');
    check(!el('settings-security-section').classList.contains('hidden'),'local show security section');
    check(!el('settings-muse-entry')&&!el('settings-muse-view'),'local Muse');
    check(el('settings-account-logout').classList.contains('hidden'),'local logout');
    el('settings-lang-select').value='en';
    el('settings-lang-select').dispatchEvent(new Event('change',{bubbles:true}));await pause();
    check(el('settings-security-section').innerText.includes('Remote Access'),'en remote access');
    check(el('settings-security-section').innerText.includes('Link this computer to your account and manage remote access'),'en remote access sub');
    el('btn-settings-security').click();await pause();
    check(el('settings-security-view').innerText.includes('Encrypted Remote Connection'),'en encrypted remote');
    check(document.querySelector('[data-binding-action=start]'),'device linking');
    check(!requests.some(p=>/passkey|muse|^\/relay\//i.test(p)),'unexpected auth or cloud request');
  }
  check(failures.length===0,failures.join(','));
  document.body.dataset.result='pass';
 } catch(e){document.body.dataset.error=failures.join(',')+' '+e.message}
});
</script>
"""


class BootTests(unittest.TestCase):
    def test_local_and_relay(self):
        class Handler(SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

        for relay in (False, True):
            with self.subTest(relay=relay), tempfile.TemporaryDirectory() as tmp:
                dist = Path(tmp)/'dist'
                build_web_dist(ROOT, dist)
                if relay:
                    apply_relay_branding(dist)
                html = dist/'index.html'
                html.write_text(html.read_text().replace('</head>', CHECKS+'</head>'))
                handler = functools.partial(Handler, directory=str(dist))
                with ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
                    threading.Thread(target=server.serve_forever, daemon=True).start()
                    try:
                        url = f'http://127.0.0.1:{server.server_port}/' + ('?relaytest' if relay else '')
                        out = subprocess.run([browser(), '--headless', '--use-mock-keychain', '--disable-gpu',
                                              '--user-data-dir='+tmp+'/browser','--no-first-run',
                                              '--virtual-time-budget=3500','--window-size=393,852','--dump-dom',url],
                                             text=True, capture_output=True, timeout=30, check=True)
                        body = out.stdout.split('<body', 1)[1].split('>', 1)[0]
                        self.assertIn('data-result="pass"', body, body)
                    finally:
                        server.shutdown()
