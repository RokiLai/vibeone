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

from vibeone.collaboration.binding import attach_skill, get_binding
from vibeone.collaboration.control import Action, Control, SETTING, Selection, Settings, controls, router
from vibeone.collaboration.http_server import LocalServer
from vibeone.collaboration.store import TaskStore
from vibeone.engines import ProfileManagerPool
from vibeone.engines.codex_parts.lifecycle import CodexLifecycleMixin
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
        self.assertEqual(initial["strategy"], "balanced")
        self.assertEqual({c["name"] for c in initial["choices"]}, {"agy2", "codex"})

        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="confirm",
                                           agents=["agy2"], strategy="save_lead"))
        active = self.ctrl.view(ref)
        self.assertEqual(active["strategy"], "save_lead")
        self.assertEqual(active["mode"], "confirm")
        self.assertTrue(active["owner"])
        self.assertEqual(active["agents"], ["agy2"])

        # Persisted settings can be restored on restart
        saved = self.store.get_meta(SETTING)
        self.assertEqual(saved["root"]["strategy"], "save_lead")
        self.assertEqual(saved["root"]["mode"], "confirm")
        await self.ctrl.close()
        restarted = Control(self.pool, env={"VIBEONE_DELEGATION_PORT": "0"})
        self.addAsyncCleanup(restarted.close)
        await restarted.start()
        self.assertEqual(restarted.view(ref)["mode"], "confirm")
        self.assertEqual(restarted.view(ref, compact=True)["strategy"], "save_lead")
        self.assertIn("Conserve lead quota", restarted.sessions["root"][2].skill)
        await restarted.close()

        # Re-open and disable
        await self.ctrl.start()
        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="off", agents=[]))
        self.assertEqual(self.ctrl.view(ref)["mode"], "off")
        self.assertEqual(self.store.get_meta(SETTING), {})

    async def test_strategy_changes_on_next_turn_and_legacy_update_preserves_it(self):
        args = dict(profile="agy", session_id="root", mode="auto", agents=["agy2"])
        legacy = Settings(**args)
        await self.ctrl.configure(legacy)
        binding = self.ctrl.sessions["root"][2]
        self.assertIn("Balance quality", binding.skill)
        expires = binding.expires
        await self.ctrl.configure(Settings(**args, strategy="speed"))
        self.assertIs(binding, self.ctrl.sessions["root"][2])
        self.assertIn("Minimize elapsed time", binding.skill)
        self.assertNotIn("Balance quality", binding.skill)
        await self.ctrl.configure(legacy)
        self.assertEqual(self.ctrl.view(legacy)["strategy"], "speed")
        self.assertEqual(self.store.get_meta(SETTING)["root"]["strategy"], "speed")
        self.assertEqual(binding.expires, expires)
        await self.ctrl.configure(Settings(**args, strategy="balanced"))
        self.assertIn("Balance quality", binding.skill)

    async def test_confirm_mode_approve_accept_revise_and_child_view(self):
        ref = Selection(profile="agy", session_id="root")
        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="confirm", agents=["agy2"]))

        task = self.ctrl.current(ref).submit("k1", {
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
            cur = self.ctrl.current(ref).get(task["task_id"])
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
        compact = self.ctrl.view(ref, compact=True)
        self.assertEqual(compact["tasks"][0]["session_id"], "child_1")
        self.assertEqual(compact["links"], child_view["links"])
        link = compact["links"][0]
        self.assertEqual((link["parent"], link["session_id"], link["status"]), ("root", "child_1", "submitted"))
        self.assertFalse({"instruction", "allowed_paths", "summary", "payload"} & link.keys())
        self.assertEqual(self.ctrl.view(Selection(profile="agy2", session_id="other_sid"))["links"], [])

        # Accept task
        accepted = self.ctrl.act(Action(profile="agy", session_id="root", action="accept"), task["task_id"])
        self.assertEqual(accepted["status"], "completed")
        self.assertEqual(self.ctrl.view(child_ref, compact=True)["links"][0]["status"], "completed")

    async def test_codex_first_turn_binding_and_existing_history(self):
        mgr = self.codex_mgr
        mgr._mode_to_codex_policy.return_value = ("never", "read-only", {})
        mgr._split_model_and_effort.return_value = ("", None)
        mgr._load_or_resume_session = CodexLifecycleMixin._load_or_resume_session.__get__(mgr)
        for sid, title, count in (("codex_empty", "cx", 0), ("codex_ready", "cx2", 1)):
            rt = SimpleNamespace(is_busy=False, loaded_in_acp=True, workdir=self.directory.name)
            mgr._runtimes[sid] = rt
            calls = []

            async def request(method, params, **kwargs):
                calls.append(method)
                if method == "thread/name/set":
                    self.assertEqual(params, {"threadId": sid, "name": title})
                if method == "thread/resume":
                    self.assertEqual(params["excludeTurns"], bool(count))
                    self.assertTrue(params["config"]["shell_environment_policy.set.VIBEONE_AGENT_TOKEN"])
                    return {"thread": {"id": sid, "turns": []}}
                return {}

            mgr._send_request = request
            settings = Settings(profile="codex", session_id=sid, mode="requested", agents=["agy"],
                                strategy="quality")
            await self.ctrl.configure(settings)
            expected = [] if count else ["thread/name/set"]
            self.assertEqual(calls, expected + ["thread/unsubscribe", "thread/resume"])
            self.assertEqual(self.store.count_items(sid), count)
            self.assertEqual(self.ctrl.view(settings)["mode"], "requested")
            self.assertTrue(rt.loaded_in_acp)
            params = {"threadId": sid, "cwd": rt.workdir}
            attach_skill(mgr, params)
            self.assertIn("Prioritize correctness", params["additionalContext"]["vibeone-agent"]["value"])
            self.assertIn("vibeone-agent", params["additionalContext"])
            other = {"threadId": "other_sid", "cwd": rt.workdir}
            attach_skill(mgr, other)
            self.assertNotIn("additionalContext", other)

    async def test_empty_codex_persistence_failure_keeps_thread_loaded(self):
        mgr = self.codex_mgr
        rt = SimpleNamespace(is_busy=False, loaded_in_acp=True)
        mgr._runtimes["codex_empty"] = rt
        mgr._send_request = AsyncMock(side_effect=RuntimeError("failed"))
        settings = Settings(profile="codex", session_id="codex_empty", mode="auto", agents=["agy"])
        with self.assertRaises(HTTPException) as ctx:
            await self.ctrl.configure(settings)
        self.assertEqual(ctx.exception.detail, "resume")
        self.assertTrue(rt.loaded_in_acp)
        mgr._send_request.assert_awaited_once()
        self.assertIsNone(get_binding(mgr, "codex_empty"))
        self.assertEqual(self.ctrl.view(settings)["mode"], "off")

    async def test_validation_guards(self):
        # Muse or unknown session rejected with 404
        with self.assertRaises(HTTPException) as ctx:
            self.ctrl.view(Selection(profile="muse", session_id="root"))
        self.assertEqual(ctx.exception.status_code, 404)

        # A stale empty session without a loaded Codex thread must still be rejected.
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

        # Fixed env mode rejected with 409 fixed
        fixed_ctrl = Control(self.pool, env={"VIBEONE_DELEGATION_SESSION": "root", "VIBEONE_DELEGATION_PORT": "0"})
        with self.assertRaises(HTTPException) as ctx:
            await fixed_ctrl.configure(Settings(profile="agy", session_id="root", mode="off", agents=[]))
        self.assertEqual(ctx.exception.detail, "fixed")

    async def test_multi_parent_sessions_isolated_and_concurrent(self):
        ref_a = Selection(profile="agy", session_id="root")
        ref_b = Selection(profile="agy2", session_id="other_sid")

        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="confirm", agents=["codex"]))
        await self.ctrl.configure(Settings(profile="agy2", session_id="other_sid", mode="requested", agents=["codex"]))

        view_a = self.ctrl.view(ref_a)
        view_b = self.ctrl.view(ref_b)
        self.assertEqual(view_a["mode"], "confirm")
        self.assertEqual(view_b["mode"], "requested")
        self.assertFalse(view_a["other"])
        self.assertFalse(view_b["other"])
        self.assertEqual(view_a["active_sessions"], 2)

        # Both share the same loopback hub port with distinct session tokens
        _, _, bind_a = self.ctrl.sessions["root"]
        _, _, bind_b = self.ctrl.sessions["other_sid"]
        self.assertEqual(bind_a.port, bind_b.port)
        self.assertNotEqual(bind_a._token, bind_b._token)

        # Mark both runtimes busy so bearer auth succeeds for active turns
        self.agy_mgr._runtimes["root"] = SimpleNamespace(is_busy=True, workdir=self.directory.name)
        self.agy2_mgr._runtimes["other_sid"] = SimpleNamespace(is_busy=True, workdir=self.directory.name)

        def call_v1(token, method, path, payload=None, key="k1"):
            conn = http.client.HTTPConnection("127.0.0.1", bind_a.port, timeout=5)
            try:
                headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
                if key:
                    headers["Idempotency-Key"] = key
                body = json.dumps(payload) if payload is not None else None
                conn.request(method, "/v1/" + path, body, headers)
                resp = conn.getresponse()
                return resp.status, json.loads(resp.read())
            finally:
                conn.close()

        # Session A submits a task (stays in approval mode)
        code, task_a = await asyncio.to_thread(
            call_v1, bind_a._token, "POST", "tasks",
            {"agent": "local/codex", "title": "Task A", "instruction": "Do A"}, "key-a",
        )
        self.assertEqual(code, 202)
        self.assertEqual(task_a["status"], "approval")

        # Session B cannot see Session A's task
        code, tasks_b = await asyncio.to_thread(call_v1, bind_b._token, "GET", "tasks")
        self.assertEqual(code, 200)
        self.assertEqual(tasks_b, [])
        code, _ = await asyncio.to_thread(call_v1, bind_b._token, "GET", f"tasks/{task_a['task_id']}")
        self.assertEqual(code, 404)

        # Cancel A's task and disable A; B stays active on the hub
        self.ctrl.act(Action(profile="agy", session_id="root", action="cancel"), task_a["task_id"])
        await asyncio.sleep(0.05)
        self.agy_mgr._runtimes.clear()
        await self.ctrl.configure(Settings(profile="agy", session_id="root", mode="off", agents=[]))
        self.assertEqual(self.ctrl.view(ref_a)["mode"], "off")
        self.assertEqual(self.ctrl.view(ref_b)["mode"], "requested")
        self.assertIsNotNone(self.ctrl.hub.port)

        # Restart restores B
        await self.ctrl.close()
        restarted = Control(self.pool, env={"VIBEONE_DELEGATION_PORT": "0"})
        self.addAsyncCleanup(restarted.close)
        await restarted.start()
        self.assertEqual(restarted.view(ref_a)["mode"], "off")
        self.assertEqual(restarted.view(ref_b)["mode"], "requested")

    async def test_http_router_auth_and_endpoints(self):
        authorized = {"ok": False}

        def auth():
            if not authorized["ok"]:
                raise HTTPException(401, "unauthorized")

        app = FastAPI()
        app.include_router(router(auth))
        async with controls(app, self.pool):
            app.state.collaboration.env = {"VIBEONE_DELEGATION_PORT": "0"}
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
                    path = "/api/collaboration/settings"
                    payload = dict(profile="agy", session_id="root", mode="requested", agents=["agy2"])
                    code, _ = await asyncio.to_thread(call, "POST", path, dict(payload, strategy="invalid"))
                    self.assertEqual(code, 422)
                    code, body = await asyncio.to_thread(call, "POST", path, dict(payload, strategy="save_total"))
                    self.assertEqual(code, 200)
                    self.assertEqual(body["strategy"], "save_total")
                finally:
                    srv.should_exit = True
                    await runner

    async def test_view_and_links_expose_group_metadata(self):
        ref = Selection(profile="agy", session_id="root")
        tasks = TaskStore(self.store.db_path, "root")
        payload = json.dumps({
            "agent": "local/codex",
            "title": "WebAuthn 接口",
            "instruction": "Do work",
            "allowed_paths": ["static/app-account-passkey.js"],
            "acceptance_criteria": ["Pass tests"],
            "project": "多设备接入",
            "group_id": "P1C",
            "group_title": "邀请注册与认证",
        })
        tid = tasks.create("grp-key", payload, "local/codex")
        tasks.update(tid, "submitted", child="child-1", summary="done")
        tasks.db.close()

        full = self.ctrl.view(ref, compact=False)
        self.assertEqual(full["tasks"][0]["project"], "多设备接入")
        self.assertEqual(full["tasks"][0]["group_id"], "P1C")
        self.assertEqual(full["tasks"][0]["group_title"], "邀请注册与认证")
        self.assertEqual(full["links"][0]["project"], "多设备接入")
        self.assertEqual(full["links"][0]["group_id"], "P1C")
        self.assertEqual(full["links"][0]["group_title"], "邀请注册与认证")
        self.assertNotIn("instruction", full["links"][0])

        compact = self.ctrl.view(ref, compact=True)
        self.assertEqual(compact["tasks"][0]["project"], "多设备接入")
        self.assertEqual(compact["tasks"][0]["group_id"], "P1C")
        self.assertEqual(compact["tasks"][0]["group_title"], "邀请注册与认证")


if __name__ == "__main__":
    unittest.main()
