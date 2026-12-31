"""Scan the Host-generated SVG with the bundled jsQR decoder and confirm on mobile."""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from vibeone.qr import render_qr_svg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_collaboration_links import ROOT, browser


CHECK = """
const q = s => document.querySelector(s);
const wait = () => new Promise(resolve => setTimeout(resolve, 40));
const check = (ok, message) => {if (!ok) throw Error(message)};
let claims = 0, entered = '', previews = 0;
const VibeTransport = {getMode:()=> 'direct'};
window.VibeAccountWorkspace = {land:async()=>{},connect:async d=>{entered=d.host_id}};
const apiFetch = async () => Response.json({enabled:true});
window.fetch = async url => Response.json(url.endsWith('start') ? {
  connected:true,code:payload.code,svg,expires_at:2000000000,request_id:'r'
} : {connected:true});
const VIEW_STORAGE_KEY='test-view';
sessionStorage.setItem(VIEW_STORAGE_KEY,JSON.stringify({profile:'muse',session_id:'cloud'}));
localStorage.setItem(VIEW_STORAGE_KEY,JSON.stringify({profile:'codex'}));
const device={name:'Computer',binding_id:'example',status:'active',host_id:payload.host_id,client_trusted:true,online:true};
const api = {
 list:async()=>({devices:[]}),
 previewBind:async code=>{check(code===payload.code,'code');previews++;return device},
 claimBind:async()=>{claims++;return {device}},
};
window.addEventListener('load',async()=>{
 try {
  await VibeRelayUi.refreshHostRelayInfo();
  await wait();
  q('[data-binding-action=start]').click();
  await wait();
  const img = q('#host-account-binding img');
  await img.decode();
  const canvas = document.createElement('canvas');
  canvas.width=canvas.height=440;
  const ctx=canvas.getContext('2d');
  ctx.drawImage(img,0,0,440,440);
  const decoded=jsQR(ctx.getImageData(0,0,440,440).data,440,440);
  check(decoded && JSON.parse(decoded.data).code===payload.code,'QR decode');
  q('#account').showModal();
  mountDevicesSection(q('#root'),api,'en');
  await wait();
  q('[data-devices-toggle-add]').click();
  q('[data-devices-scan]').click();
  check(q('#qr-scanner-modal').closest('dialog')?.open,'scanner modal');
  check(!await VibeQrScanner.handleScannedText(JSON.stringify({...payload,relay:'https://other.test'})),'origin');
  check(!await VibeQrScanner.handleScannedText('invalid'),'type');
  check(!previews && !claims,'no network');
  await VibeQrScanner.handleScannedText(JSON.stringify({...payload,host_id:'wrong'}));
  check(!q('[data-devices-claim]') && !claims,'wrong host');
  q('[data-devices-scan]').click();
  await VibeQrScanner.handleScannedText(decoded.data);
  check(q('#account').open && !claims && !!q('[data-devices-claim]'),'confirm first');
  q('[data-devices-claim]').click();
  await new Promise(resolve=>setTimeout(resolve,2700));
  check(claims===1 && entered===payload.host_id,'workspace');
  check(!sessionStorage.getItem(VIEW_STORAGE_KEY),'clear cloud view');
  check(JSON.parse(localStorage.getItem(VIEW_STORAGE_KEY)).profile==='codex','preserve project view');
  document.body.dataset.result='pass';
 }catch(err){document.body.dataset.error=err.message}
});
"""


class BindingBrowser(unittest.TestCase):
    def test_scan_device(self):
        class Page(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html;charset=utf-8')
                self.end_headers()
                self.wfile.write(html.encode())

        with ThreadingHTTPServer(('127.0.0.1', 0), Page) as server, tempfile.TemporaryDirectory() as tmp:
            origin = f'http://127.0.0.1:{server.server_port}'
            payload = json.dumps(dict(v=2, type='vibeone_device_bind', relay=origin,
                                      code='ABCD-EFGH-2345', host_id='dev_aabbccddeeff1122'), separators=(',', ':'))
            svg = render_qr_svg(payload, quiet_zone=4)
            scripts = '\n'.join((ROOT/'static'/name).read_text() for name in (
                'app-i18n-dict-devices.js', 'app-relay-ui.js', 'app-devices-panel.js', 'app-qr-scanner.js'))
            html = ('<!doctype html><html lang="en"><body><div id="relay-host-box"></div>'
                    '<dialog id="account"><div id="root"></div></dialog>'
                    + (ROOT/'templates/modals-qr-scanner.html').read_text()
                    + '<script>' + (ROOT/'vendor/jsQR.min.js').read_text() + '</script><script>'
                    + f'const payload={payload},svg={json.dumps(svg)};\n' + scripts + CHECK + '</script>')
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                result = subprocess.run([browser(), '--headless', '--use-mock-keychain', '--disable-gpu',
                                         '--user-data-dir='+tmp, '--no-first-run', '--virtual-time-budget=5000',
                                         '--window-size=393,852', '--dump-dom', origin], capture_output=True,
                                        text=True, timeout=25, check=True)
                body = result.stdout.split('<body', 1)[1].split('>', 1)[0]
                self.assertIn('data-result="pass"', body, body)
            finally:
                server.shutdown()
