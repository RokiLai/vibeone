import asyncio
import json
import unittest
from types import SimpleNamespace as Box
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI, HTTPException

from vibeone.collaboration.control import Settings, Selection, router
from vibeone.collaboration.remote import Remote, accept_remote
from vibeone.collaboration.transport import PeerTransport
from vibeone.relay_crypto import RelayIdentity
from vibeone.relay_client import RelayBridgeClient
from vibeone.engines import AgyACPManager

if __package__:
    from . import test_collaboration_control as fixtures
else:
    import test_collaboration_control as fixtures


class RemoteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.CollaborationControlTests.asyncSetUp

    def endpoint(self, path):
        return next(r.endpoint for r in router(lambda: True).routes if r.path.endswith(path))

    async def test_cross_device(self):
        app = FastAPI()
        lead = Remote(app, self.ctrl)
        worker = Remote(app, self.ctrl)
        self.ctrl.remote = lead
        app.state.collaboration = self.ctrl
        req = Box(app=app)
        self.addAsyncCleanup(worker.close)
        source = dict(binding_id="lead", host_pubkey="pub1", name="Lead", online=True)
        dest = dict(binding_id="worker", host_pubkey="pub2", name="Laptop", online=True)
        ref = Selection(profile="agy", session_id="root")
        grant_ref = Selection(profile="agy2", session_id="other_sid")
        lead.transport.identity = lambda: (None, source)
        worker.transport.identity = lambda: (None, dest)
        worker.transport.request = AsyncMock(return_value=[source])
        await self.endpoint("/devices/{peer_id}")(Box(app=Box(state=Box(collaboration=Box(remote=worker)))),
                                                  "lead", grant_ref, True)
        calls = []

        async def request(peer=None, **data):
            if not peer:
                return [dest]
            calls.append(data["op"])
            response = worker.handle("worker", source, data)
            if data["op"] == "submit":
                raise ConnectionError("reply lost")
            return response

        lead.transport.request = request
        catalog = await self.endpoint("/devices")(req, "agy", "root")
        agent = catalog["choices"][0]["name"]
        self.assertEqual(worker.handle("worker", dict(source, host_pubkey="other"), {"op": "list"}), [])
        settings = Settings(profile="agy", session_id="root", agents=[agent], mode="auto",
                            members={agent: {"name": "Laptop"}})
        await self.ctrl.configure(settings)
        dispatcher = self.ctrl.current(ref)
        self.release.set()
        task = dispatcher.submit("once", dict(agent="local/" + agent, title="Remote",
                                 instruction="review", allowed_paths=[], acceptance_criteria=[]))
        tid = task["task_id"]
        self.assertTrue(self.ctrl.view(ref)["tasks"][0]["remote"])
        await asyncio.wait_for(dispatcher.schedule.jobs[tid].worker, 6)
        self.assertEqual(dispatcher.get(tid)["status"], "submitted")
        self.assertEqual(calls.count("submit"), 1)
        self.assertEqual(dispatcher.get(tid)["summary"], "CONTROL_OK")
        self.assertIsNone(dispatcher.get(tid)["session_id"])
        manager = AgyACPManager(self.directory.name, self.store, profile="agy2")
        manager._runtimes.update(self.agy2_mgr._runtimes)
        self.agy2_mgr.get_items_page = manager.get_items_page
        items = self.endpoint("/{tid}/items")
        result = await items(req, tid, "agy", "root")
        self.assertEqual(result["items"][-1]["text"], "CONTROL_OK")
        with self.assertRaises(HTTPException):
            await items(req, tid, "agy2", "other_sid")
        self.assertEqual((await accept_remote(dispatcher, tid))["status"], "completed")
        dispatcher.tasks.update(tid, "disconnected")
        dispatcher.recover_remote()
        await dispatcher.schedule.jobs[tid].worker
        self.assertEqual(dispatcher.get(tid)["status"], "completed")
        self.assertEqual(calls.count("submit"), 1)
        await worker.share(grant_ref, "lead", False)
        with self.assertRaises(HTTPException):
            await items(req, tid, "agy", "root")
        lead.transport.request = AsyncMock(side_effect=ConnectionError())
        self.assertTrue((await items(req, tid, "agy", "root"))["offline"])

    async def test_encrypted_roundtrip(self):
        peers = {}
        for name in ("first", "second"):
            key = RelayIdentity.generate(device_id=name)
            bridge = Box(identity=key, connected=True, relay_url="wss://example.org/relay/host")
            transport = PeerTransport(Box(state=Box(relay_bridge=bridge)), lambda local, peer, data: data["op"])
            binding = dict(binding_id=name, host_id=name, host_pubkey=key.public_key_b64,
                           status="active", relay_url="https://example.org", device_token="test")
            transport.bindings = Mock()
            transport.bindings.get_binding.return_value = binding
            peers[name] = transport

        def connect(me):
            async def send(text):
                row = json.loads(text)
                self.assertNotIn("private payload", text)
                bridge = peers[row["to"]].identity()[0]
                bridge.app = Box(state=Box(collaboration=Box(remote=Box(transport=peers[row["to"]]))))
                msg = dict(type="collab", to=row["to"], source=me, frame=row["frame"],
                           public=peers[me].identity()[0].identity.public_key_b64)
                await RelayBridgeClient.handle_relay_message(bridge, msg, None)
            return Box(send=send)

        for name, transport in peers.items():
            transport.identity()[0]._active_ws = connect(name)
        answer = await peers["first"].request(peers["second"].identity()[1], op="private payload")
        self.assertEqual(answer, "private payload")
        self.assertFalse(peers["first"].pending)
        peers["first"].bindings.get_binding.return_value["status"] = "revoked"
        with self.assertRaises(ConnectionError):
            await peers["first"].request()
