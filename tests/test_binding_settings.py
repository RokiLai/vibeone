"""Host settings route tests with isolated credentials and a temporary device."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI

from vibeone.auth_http import make_http_auth_dependency
from vibeone.device_binding import HostDeviceBinder, HostBindingStore
from vibeone.relay_asgi import invoke_asgi_http
from vibeone.relay_crypto import RelayIdentity
from vibeone.routes.device_binding import binding_router


class BindingSettings(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.store = HostBindingStore(root / 'binding.json')
        self.bridge = SimpleNamespace(identity=RelayIdentity.load_or_create(root / 'id.json'),
                                      relay_url='ws://127.0.0.1:8767', connected=True)
        self.claimed = False
        self.calls = []
        self.app = FastAPI()
        auth = make_http_auth_dependency(lambda token: False)
        self.app.include_router(binding_router(auth, lambda: self.bridge, self.factory, .05))

    def factory(self, url, identity):
        return HostDeviceBinder(url, identity, self.store, self.relay)

    def relay(self, method, url, payload, headers, timeout):
        self.calls.append(url.split('/')[-1])
        if url.endswith('/start'):
            return 200, dict(code='ABCD-EFGH-2345', request_id=str(len(self.calls)),
                             poll_token='poll-private', expires_at=int(time.time())+300)
        if url.endswith('/poll'):
            if self.claimed:
                return 200, dict(status='claimed', binding_id='bound', device_token='device-private',
                                 account_email='test@example.test')
            return 200, {'status':'pending'}
        return 200, {'ok':True}

    async def call(self, action, target='', code=200, port=30001, **extra):
        async def client(scope, receive, send):
            scope['client'] = ('127.0.0.1', port)
            await self.app(scope, receive, send)
        headers = {'origin':'http://localhost:8766', 'host':'localhost:8766',
                   'content-type':'application/json', **extra}
        status, _, raw = await invoke_asgi_http(client, 'POST', '/api/relay/binding/'+action,
                                                headers, json.dumps({'target':target}).encode())
        self.assertEqual(status, code, raw[:120])
        self.assertNotIn(b'poll-private', raw)
        self.assertNotIn(b'device-private', raw)
        return json.loads(raw)

    async def test_direct_only(self):
        await self.call('start', port=0, code=403)
        await self.call('start', origin='https://other.test', code=403)
        await self.call('start', code=403, **{'sec-fetch-site':'cross-site'})
        await self.call('start', code=401, **{'x-forwarded-for':'192.0.2.1'})
        self.assertFalse(self.calls)
        self.bridge.connected = False
        self.assertFalse((await self.call('status'))['connected'])
        self.bridge = None
        await self.call('start', code=409)

    async def test_regenerate_cancel(self):
        first = await self.call('start')
        self.assertIn('<svg', first['svg'])
        self.assertNotIn('svg', await self.call('status', first['request_id']))
        await self.call('unknown', code=404)
        self.assertEqual(first['code'], 'ABCD-EFGH-2345')
        second = await self.call('start', first['request_id'])
        self.assertIn('cancel', self.calls)
        self.assertNotEqual(first['request_id'], second['request_id'])
        await self.call('cancel', first['request_id'], code=409)
        await self.call('cancel', second['request_id'])
        self.assertIsNone(self.store.get_pending_request())
        await asyncio.sleep(.08)

    async def test_background_claim_trust_unbind(self):
        await self.call('start')
        self.claimed = True
        for _ in range(50):
            if self.store.get_binding():
                break
            await asyncio.sleep(.02)
        self.assertIsNotNone(self.store.get_binding())
        data = await self.call('status')
        self.assertTrue(data['bound'])
        self.assertEqual(data['email'], 'test@example.test')
        self.assertNotIn('code', data)
        await self.call('trust', 'bad session', code=400)
        await self.call('trust', 'new_session')
        self.assertIn('trust', self.calls)
        await self.call('unbind', 'old', code=409)
        await self.call('unbind', data['binding_id'])
        self.assertIn('unbind', self.calls)
        self.assertIsNone(self.store.get_binding())

    async def test_cancel_after_claim_preserves_new_binding(self):
        first = await self.call('start')
        self.claimed = True
        result = await self.call('cancel', first['request_id'])
        self.assertTrue(result['bound'])
        self.assertNotIn('cancel', self.calls)
        await self.call('start', code=409)

    async def test_expiration_and_manual_fallback(self):
        from unittest.mock import patch
        with patch('vibeone.routes.device_binding.render_qr_svg', side_effect=ValueError):
            start = await self.call('start')
        self.assertIn('code', start)
        self.assertNotIn('svg', start)
        self.relay = lambda *args: (200, {'status':'expired'})
        await asyncio.sleep(.14)
        self.assertNotIn('code', await self.call('status'))
