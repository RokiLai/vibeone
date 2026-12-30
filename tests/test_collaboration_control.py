import asyncio
import http.client
import json
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import uvicorn
from fastapi import FastAPI, HTTPException

from vibeone.collaboration.control import Action, Control, SETTING, Selection, Settings, controls, router
from vibeone.collaboration.http_server import LocalServer
from vibeone.engines import ProfileManagerPool
from vibeone.store import SessionStore


class CollaborationControlTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = SessionStore(Path(self.directory.name) / "ctrl.db")
        self.addCleanup(self.store._conn.close)
        self.store.upsert_session("root", self.directory.name, "main", profile="agy")
        self.store.upsert_session("other_sid", self.directory.name, "other", profile="agy2")
        self.store.upsert_session("codex_empty", self.directory.name, "cx", profile="codex")
        self.store.upsert_session("codex_ready", self.directory.name, "cx2", profile="codex")
        self.store.upsert_item("codex_ready", {"id": "u1", "type": "user", "text": "hello"})

        self.pool = Mock(spec=ProfileManagerPool)
        self.pool.store = self.store
        self.pool.get_profiles_info.return_value = [
            {"name": "agy", "logged_in": True, "backend": "agy", "busy_count": 0},
            {"name": "agy2", "logged_in": True, "backend": "agy", "busy_count": 0},
            {"name": "codex", "logged_in": True, "backend": "codex", "busy_count": 0},
            {"name": "muse", "logged_in": True, "backend": "muse", "busy_count": 0},
        ]
        self.agy_mgr = Mock(store=self.store, current_profile="agy", _session_lock=asyncio.Lock(), _runtimes={})
        self.agy2_mgr = Mock(store=self.store, current_profile="agy2", _session_lock=asyncio.Lock(), _runtimes={})
        self.codex_mgr = Mock(store=self.store, current_profile="codex", _session_lock=asyncio.Lock(), _runtimes={})
        self.managers = {"agy": self.agy_mgr, "agy2": self.agy2_mgr, "codex": self.codex_mgr}
        self.pool.get_manager.side_effect = lambda name: self.managers[name]

        self.release = asyncio.Event()
        self.agy2_mgr._send_new_session_with_recovery = AsyncMock(return_value={"sessionId": "child_1"})
        self.agy2_mgr._apply_preferred_model = AsyncMock()

        async def send(prompt, sid):
            rt = self.agy2_mgr._runtimes[sid]
            rt.items.append({"type": "user", "text": prompt})

            async def finish():
                await self.release.wait()
                rt.items.append({"type": "assistant", "text": "CONTROL_OK"})

            rt.prompt_task = asyncio.create_task(finish())
            return {"queued": False}

        self.agy2_mgr.send_prompt = AsyncMock(side_effect=send)
        self.agy2_mgr.cancel_current_turn = AsyncMock(side_effect=lambda sid: self.release.set())
        self.pool.ensure_profile_ready = AsyncMock(return_value=(self.agy2_mgr, True))

        self.ctrl = Control(self.pool, env={"VIBEONE_DELEGATION_PORT": "0"})
        self.addAsyncCleanup(self.ctrl.close)

    async def test_configure_save_restore_and_disable(self):
        ref = Selection(profile="agy", session_id="root")
        initial = self.ctrl.view(ref)
        self.assertEqual(initial["mode"], "off")
        self.assertEqual({c["name"] for c in initial["choices"]}, {"agy2", "codex"})

        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="confirm", agents=["agy2"]))
        active = self.ctrl.view(ref)
        self.assertEqual(active["mode"], "confirm")
        self.assertTrue(active["owner"])
        self.assertEqual(active["agents"], ["agy2"])

        # Persisted settings can be restored on restart
        saved = self.store.get_meta(SETTING)
        self.assertEqual(saved["mode"], "confirm")
        await self.ctrl.close()
        restarted = Control(self.pool, env={"VIBEONE_DELEGATION_PORT": "0"})
        self.addAsyncCleanup(restarted.close)
        await restarted.start()
        self.assertEqual(restarted.view(ref)["mode"], "confirm")
        await restarted.close()

        # Re-open and disable
        await self.ctrl.start()
        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="off", agents=[]))
        self.assertEqual(self.ctrl.view(ref)["mode"], "off")
        self.assertEqual(self.store.get_meta(SETTING), {})

    async def test_confirm_mode_approve_accept_revise_and_child_view(self):
        ref = Selection(profile="agy", session_id="root")
        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="confirm", agents=["agy2"]))

        task = self.ctrl.dispatcher.submit("k1", {
            "agent": "local/agy2",
            "title": "Check login",
            "instruction": "Inspect auth flow",
            "allowed_paths": ["vibeone/auth.py"],
            "acceptance_criteria": ["No regressions"],
            "timeout_seconds": 60,
        })
        self.assertEqual(task["status"], "approval")

        view = self.ctrl.view(ref)
        self.assertEqual(view["tasks"][0]["instruction"], "Inspect auth flow")
        self.assertEqual(view["tasks"][0]["allowed_paths"], ["vibeone/auth.py"])
        self.assertEqual(view["tasks"][0]["criteria"], ["No regressions"])

        # Approve and let worker finish
        self.release.set()
        self.ctrl.act(Action(profile="agy", session_id="root", action="approve"), task["task_id"])
        for _ in range(40):
            cur = self.ctrl.dispatcher.get(task["task_id"])
            if cur["status"] == "submitted":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(cur["status"], "submitted")
        self.assertEqual(cur["summary"], "CONTROL_OK")

        # Child session reports parent link and cannot enable delegation
        self.store.upsert_session("child_1", self.directory.name, "Check login", profile="agy2")
        child_ref = Selection(profile="agy2", session_id="child_1")
        child_view = self.ctrl.view(child_ref)
        self.assertTrue(child_view["child"])
        self.assertEqual(child_view["parent"]["session_id"], "root")

        # Accept task
        accepted = self.ctrl.act(Action(profile="agy", session_id="root", action="accept"), task["task_id"])
        self.assertEqual(accepted["status"], "completed")

    async def test_validation_guards(self):
        # Muse or unknown session rejected with 404
        with self.assertRaises(HTTPException) as ctx:
            self.ctrl.view(Selection(profile="muse", session_id="root"))
        self.assertEqual(ctx.exception.status_code, 404)

        # Empty codex session rejected with 409 empty
        with self.assertRaises(HTTPException) as ctx:
            await self.ctrl.configure(Settings(profile="codex", session_id="codex_empty", mode="requested", agents=["agy"]))
        self.assertEqual(ctx.exception.detail, "empty")

        # Invalid accounts rejected with 422
        with self.assertRaises(HTTPException) as ctx:
            await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="requested", agents=["unknown"]))
        self.assertEqual(ctx.exception.status_code, 422)

        # Busy runtime rejected with 409 busy
        self.agy_mgr._runtimes["root"] = SimpleNamespace(is_busy=True, loaded_in_acp=False)
        with self.assertRaises(HTTPException) as ctx:
            await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="requested", agents=["agy2"]))
        self.assertEqual(ctx.exception.detail, "busy")
        self.agy_mgr._runtimes.clear()

        # Other session conflict rejected with 409 other
        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="requested", agents=["agy2"]))
        with self.assertRaises(HTTPException) as ctx:
            await self.ctrl.configure(Settings(profile="agy2", session_id="other_sid", mode="requested", agents=["agy"]))
        self.assertEqual(ctx.exception.detail, "other")

        # Fixed env mode rejected with 409 fixed
        fixed_ctrl = Control(self.pool, env={"VIBEONE_DELEGATION_SESSION": "root", "VIBEONE_DELEGATION_PORT": "0"})
        with self.assertRaises(HTTPException) as ctx:
            await fixed_ctrl.configure(Settings(profile="agy", session_id="root", mode="off", agents=[]))
        self.assertEqual(ctx.exception.detail, "fixed")

    async def test_http_router_auth_and_endpoints(self):
        authorized = {"ok": False}

        def auth():
            if not authorized["ok"]:
                raise HTTPException(401, "unauthorized")

        app = FastAPI()
        app.include_router(router(auth))
        async with controls(app, self.pool):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                sock.listen()
                port = sock.getsockname()[1]
                srv = LocalServer(uvicorn.Config(app, lifespan="off", log_config=None, access_log=False))
                runner = asyncio.create_task(srv.serve(sockets=[sock]))
                try:
                    while not srv.started:
                        await asyncio.sleep(0.01)

                    def call(method, path, payload=None):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        try:
                            headers = {"Content-Type": "application/json"} if payload is not None else {}
                            body = json.dumps(payload) if payload is not None else None
                            conn.request(method, path, body, headers)
                            resp = conn.getresponse()
                            return resp.status, json.loads(resp.read())
                        finally:
                            conn.close()

                    code, _ = await asyncio.to_thread(call, "GET", "/api/collaboration?profile=agy&session_id=root")
                    self.assertEqual(code, 401)
                    authorized["ok"] = True
                    code, body = await asyncio.to_thread(
                        call, "GET", "/api/collaboration?profile=agy&session_id=root&compact=true"
                    )
                    self.assertEqual(code, 200)
                    self.assertEqual(body["mode"], "off")
                    self.assertEqual(body["choices"], [])
                finally:
                    srv.should_exit = True
                    await runner


if __name__ == "__main__":
    unittest.main()
