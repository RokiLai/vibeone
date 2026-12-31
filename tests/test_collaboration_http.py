import asyncio
import hashlib
import http.client
import json
import secrets
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from vibeone.collaboration.http_server import listener
from vibeone.collaboration.store import TaskStore
from vibeone.engines import ProfileManagerPool
from vibeone.store import SessionStore


def settings(parent, token):
    return {
        "VIBEONE_DELEGATION_SESSION": parent,
        "VIBEONE_DELEGATION_AGENTS": "agy,agy2,codex",
        "VIBEONE_DELEGATION_SHA256": hashlib.sha256(token.encode()).hexdigest(),
        "VIBEONE_DELEGATION_EXPIRES": str(int(time.time()) + 300),
        "VIBEONE_DELEGATION_PORT": "0",
    }


def request(port, token, path, data=None, key="one"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        if key:
            headers["Idempotency-Key"] = key
        body = json.dumps(data) if data is not None else None
        conn.request("POST" if body else "GET", "/v1/" + path, body, headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


class LocalHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = SessionStore(Path(self.directory.name) / "tasks.db")
        self.addCleanup(self.store._conn.close)
        self.store.upsert_session("root", self.directory.name, "main", profile="codex")
        self.pool = Mock(spec=ProfileManagerPool)
        self.pool.store = self.store
        self.pool.get_profiles_info.return_value = [
            dict(name=p, logged_in=p != "agy2", backend="agy", busy_count=0)
            for p in ["codex", "agy", "agy2", "other"]
        ]
        self.manager = Mock(store=self.store, current_profile="agy", session_id="focus",
                            _session_lock=asyncio.Lock(), _runtimes={})
        self.manager._send_new_session_with_recovery = AsyncMock(return_value={"sessionId": "child"})
        self.manager._apply_preferred_model = AsyncMock()
        self.pool.ensure_profile_ready.return_value = self.manager, True
        self.release = asyncio.Event()

        async def send(prompt, sid):
            rt = self.manager._runtimes[sid]
            rt.items.append({"type": "user", "text": prompt})

            async def finish():
                await self.release.wait()
                rt.items.extend([
                    {"type": "assistant", "text": "x" * 2001},
                    {"type": "user", "text": "second"},
                    {"type": "assistant", "text": "private"},
                ])
            rt.prompt_task = asyncio.create_task(finish())
            return {"queued": False}

        self.manager.send_prompt = AsyncMock(side_effect=send)
        self.manager.cancel_current_turn = AsyncMock(side_effect=lambda sid: self.release.set())
        self.token = secrets.token_urlsafe()
        self.env = settings("root", self.token)
        self.data = {"agent": "local/agy", "instruction": "Review", "title": "Review"}

    async def call(self, path, data=None, key="one", expected=200, token=None):
        status, result = await asyncio.to_thread(request, self.port, token or self.token, path, data, key)
        self.assertEqual(status, expected, result)
        return result

    async def test_dispatch(self):
        async with listener(self.pool, self.env) as self.port:
            await self.call("agents", token="invalid", expected=401)
            agents = await self.call("agents")
            self.assertEqual([a["profile"] for a in agents], ["agy", "agy2"])
            self.assertFalse(agents[1]["delegation_enabled"])
            with patch("vibeone.quota._fetch_quota_sync", return_value={"summary": [1]}):
                self.assertEqual((await self.call("agents/agy?usage=true"))["quota"], [1])
            with patch("vibeone.quota._fetch_quota_sync", side_effect=RuntimeError):
                self.assertIsNone((await self.call("agents/agy?usage=true"))["quota"])
            first = await self.call("tasks", self.data, expected=202)
            tid = first["task_id"]
            again = await self.call("tasks", self.data, expected=202)
            self.assertEqual(again["task_id"], tid)
            self.assertEqual(again["status"], "running")
            await self.call("tasks", self.data, key="two", expected=409)
            await self.call("tasks", dict(self.data, title="changed"), expected=409)
            self.release.set()
            result = await self.call("tasks/" + tid + "/result")
            self.assertEqual(result["summary"], "x" * 2000)
            self.assertTrue(result["truncated"])
            self.assertEqual(result["status"], "submitted")
            self.assertEqual(result["session_id"], "child")
            self.manager.send_prompt.assert_awaited_once()
            self.assertEqual(self.manager.session_id, "focus")
        async with listener(self.pool, self.env) as self.port:
            self.assertEqual(await self.call("tasks"), [result])
            self.assertEqual(await self.call("tasks", self.data, expected=202), result)
        async with listener(self.pool, settings("child", self.token)) as self.port:
            await self.call("tasks", expected=403)
        self.store.upsert_session("other", self.directory.name, "main", profile="codex")
        async with listener(self.pool, settings("other", self.token)) as self.port:
            self.assertEqual(await self.call("tasks"), [])
            await self.call("tasks/" + tid, expected=404)

    async def test_invalid_requests(self):
        async with listener(self.pool, self.env) as self.port:
            for update in ({"workdir": "/"}, {"allowed_paths": ["../other"]},
                           {"title": " "}, {"timeout_seconds": -1}, {"agent": 12}):
                await self.call("tasks", dict(self.data, **update), expected=422)
            await self.call("tasks", self.data, key=None, expected=422)
            await self.call("tasks", self.data, key="?", expected=422)
            await self.call("tasks", dict(self.data, acceptance_criteria=["z"*132000]), expected=413)
            await self.call("tasks", dict(self.data, agent="local/codex"), expected=404)
            await self.call("tasks", dict(self.data, agent="local/agy2"), expected=409)
            self.pool.ensure_profile_ready.assert_not_called()
            self.store.delete_session("root")
            await self.call("agents", expected=403)

    async def test_stop_and_recover(self):
        tasks = TaskStore(self.store.db_path, "root")
        tasks.create("prior", json.dumps(self.data), "local/agy")
        tasks.db.close()
        async with listener(self.pool, self.env) as self.port:
            self.assertEqual((await self.call("tasks"))[0]["status"], "interrupted")
            await self.call("tasks", self.data, expected=202)
            self.assertEqual((await self.call("tasks"))[0]["status"], "running")
        self.manager.cancel_current_turn.assert_awaited_once_with(sid="child")
        async with listener(self.pool, self.env) as self.port:
            self.assertEqual((await self.call("tasks"))[0]["status"], "interrupted")

    async def test_failed_dispatch(self):
        self.pool.ensure_profile_ready.side_effect = RuntimeError("sensitive data")
        async with listener(self.pool, self.env) as self.port:
            await self.call("tasks", self.data, expected=202)
            result = (await self.call("tasks"))[0]
            self.assertEqual(result["status"], "failed")
            self.assertNotIn("sensitive", str(result))

    async def test_disabled(self):
        for env in ({}, dict(self.env, VIBEONE_DELEGATION_EXPIRES="0")):
            async with listener(self.pool, env) as port:
                self.assertIsNone(port)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.env["VIBEONE_DELEGATION_PORT"] = str(sock.getsockname()[1])
            async with listener(self.pool, self.env) as port:
                self.assertIsNone(port)

    async def test_account_becomes_busy_and_no_retry(self):
        async def ready(profile):
            self.pool.get_profiles_info.return_value[1]["busy_count"] = 1
            return self.manager, True
        self.pool.ensure_profile_ready.side_effect = ready
        async with listener(self.pool, self.env) as self.port:
            task = await self.call("tasks", self.data, expected=202)
            result = await self.call("tasks/" + task["task_id"])
            self.assertEqual(result["status"], "failed")
            self.manager.send_prompt.assert_not_awaited()
            self.assertEqual(await self.call("tasks", self.data, expected=202), result)

    async def test_listener_start_failure_and_legacy_signal_hook(self):
        from vibeone.collaboration.http_server import LocalServer
        LocalServer.install_signal_handlers(None)
        with patch.object(LocalServer, "serve", new=AsyncMock(return_value=None)):
            with self.assertRaisesRegex(RuntimeError, "failed to start"):
                async with listener(self.pool, self.env):
                    self.fail("listener unexpectedly started")

    async def test_long_wait_returns_on_submission(self):
        async with listener(self.pool, self.env) as self.port:
            tid = (await self.call("tasks", self.data, expected=202))["task_id"]
            payload = {"task_ids": [tid], "timeout": 0}
            result = await self.call("tasks/wait", payload)
            self.assertTrue(result["timed_out"])
            self.assertEqual(result["tasks"][0]["status"], "running")
            asyncio.get_running_loop().call_later(0.1, self.release.set)
            result = await self.call("tasks/wait", dict(payload, timeout=3))
            self.assertFalse(result["timed_out"])
            self.assertEqual(result["tasks"][0]["status"], "submitted")
            self.assertEqual(await self.call("tasks/wait", dict(payload, mode="any")), result)
            self.manager.send_prompt.assert_awaited_once()

    async def test_invalid_wait_requests(self):
        async with listener(self.pool, self.env) as self.port:
            for body in ({"task_ids": []}, {"task_ids": ["a", "a"]},
                         {"task_ids": ["a"], "mode": "bad"}, {"task_ids": ["a"], "timeout": 301}):
                await self.call("tasks/wait", body, expected=422)
            await self.call("tasks/wait", {"task_ids": ["not-mine"]}, expected=404)

    async def test_skill_bound_to_one_thread_and_only_while_busy(self):
        from vibeone.collaboration.binding import attach_skill, prepare_resume
        from vibeone.engines import SessionRuntime
        from vibeone.engines.codex_parts.lifecycle import CodexLifecycleMixin
        env = dict(self.env, VIBEONE_DELEGATION_SKILL="1")
        del env["VIBEONE_DELEGATION_SHA256"]
        manager = self.pool.get_manager.return_value
        manager.current_profile = "codex"
        manager.store = self.store
        cwd = self.directory.name
        rt = SessionRuntime("root", cwd)
        manager._runtimes = {"root": rt}
        manager._mode_to_codex_policy.return_value = ("never", "workspace-write", {})
        manager._split_model_and_effort.return_value = ("", None)
        manager._send_request = AsyncMock(return_value={"thread": {"id": "root"}})
        async with listener(self.pool, env) as self.port:
            good = dict(threadId="root", cwd=cwd)
            for bad in (dict(good, threadId="sibling"), dict(good, cwd="/")):
                self.assertIsNone(prepare_resume(manager, bad))
                self.assertNotIn("config", bad)
            await CodexLifecycleMixin._load_or_resume_session(manager, "root", cwd)
            params = manager._send_request.await_args.args[1]
            config = params["config"]
            self.assertEqual(config["shell_environment_policy.set.VIBEONE_AGENT_URL"],
                             f"http://127.0.0.1:{self.port}")
            token = config["shell_environment_policy.set.VIBEONE_AGENT_TOKEN"]
            attach_skill(manager, good)
            self.assertIn("VIBEONE_AGENT_URL", good["additionalContext"]["vibeone-agent"]["value"])
            self.assertNotIn(token, str(good))
            sibling = dict(threadId="other", cwd=cwd)
            attach_skill(manager, sibling)
            self.assertNotIn("additionalContext", sibling)
            await self.call("agents", token=token, expected=401)
            rt.is_busy = True
            await self.call("agents", token=token)
            await self.call("agents", expected=401)
            manager.current_profile = "another"
            await self.call("agents", token=token, expected=401)
        self.assertFalse(hasattr(manager, "_delegation_binding"))

    async def test_child_cannot_get_skill(self):
        self.store.upsert_session("child", self.directory.name, "child", profile="codex")
        tasks = TaskStore(self.store.db_path, "root")
        tid = tasks.create("prior", json.dumps(self.data), "local/agy")
        tasks.update(tid, "submitted", child="child")
        tasks.db.close()
        env = dict(self.env, VIBEONE_DELEGATION_SESSION="child", VIBEONE_DELEGATION_SKILL="1")
        async with listener(self.pool, env) as self.port:
            self.pool.get_manager.assert_not_called()
            await self.call("agents", expected=403)

    async def test_codex_turn_injects_only_application_context(self):
        from vibeone.engines import CodexAppServerManager
        cwd = self.directory.name
        m = CodexAppServerManager(cwd, self.store)
        m.session_id = "root"
        m.broadcast = AsyncMock()
        m._ensure_session_loaded = AsyncMock()
        self.pool.get_manager.return_value = m
        env = dict(self.env, VIBEONE_DELEGATION_SKILL="1")
        m._get_or_create_runtime("root", workdir=cwd)

        async def rpc(method, params, **kwargs):
            if method == "thread/resume":
                return {"thread": {"id": params["threadId"]}}
            sid = params["threadId"]
            m._runtimes[sid].items.append({"type": "assistant", "text": "ok"})
            m._turn_futures[sid].set_result({"status": "completed"})
            return {"turn": {"id": "tid"}}

        m._send_request = AsyncMock(side_effect=rpc)
        async with listener(self.pool, env):
            for sid in ("root", "sibling"):
                await m._load_or_resume_session(sid, cwd)
                resume = m._send_request.await_args.args[1]
                self.assertEqual("config" in resume, sid == "root")
                await m._run_prompt_turn(sid, "test")
                method, turn = m._send_request.await_args.args
                self.assertEqual(method, "turn/start")
                self.assertEqual(turn["input"], [{"type": "text", "text": "test"}])
                self.assertEqual("additionalContext" in turn, sid == "root")
                self.assertNotIn(m._delegation_binding._token, json.dumps(turn))

    async def test_wait_any_and_all(self):
        tasks = TaskStore(self.store.db_path, "root")
        prior = tasks.create("prior", json.dumps(self.data), "local/agy")
        tasks.update(prior, "submitted", summary="ready")
        tasks.db.close()
        async with listener(self.pool, self.env) as self.port:
            current = (await self.call("tasks", self.data, expected=202))["task_id"]
            payload = {"task_ids": [prior, current], "mode": "any", "timeout": 0}
            self.assertFalse((await self.call("tasks/wait", payload))["timed_out"])
            payload["mode"] = "all"
            self.assertTrue((await self.call("tasks/wait", payload))["timed_out"])
            self.release.set()
            payload["timeout"] = 2
            self.assertFalse((await self.call("tasks/wait", payload))["timed_out"])

    async def test_model_selection_and_validation(self):
        self.manager.backend = "agy"
        self.manager.available_models = [
            {"modelId": "MODEL_NEON_HIGH", "name": "Gemini Neon (High)"},
            {"modelId": "MODEL_NEON_LOW", "name": "Gemini Neon (Low)"},
        ]
        self.manager.current_model = "MODEL_NEON_LOW"
        self.manager._send_request = AsyncMock()
        self.pool._managers = {"agy": self.manager}
        async with listener(self.pool, self.env) as self.port:
            agents = await self.call("agents")
            agy = next(a for a in agents if a["profile"] == "agy")
            self.assertEqual(agy["default_model"], "MODEL_NEON_LOW")
            self.assertEqual(
                agy["models"],
                [
                    {"id": "MODEL_NEON_HIGH", "name": "Gemini Neon (High)"},
                    {"id": "MODEL_NEON_LOW", "name": "Gemini Neon (Low)"},
                ],
            )
            await self.call("tasks", dict(self.data, model="does-not-exist"), key="bad", expected=422)
            created = await self.call("tasks", dict(self.data, model="Gemini Neon (High)"), key="ok", expected=202)
            self.assertEqual(created["model"], "Gemini Neon (High)")
            self.release.set()
            result = await self.call("tasks/" + created["task_id"] + "/result")
            self.assertEqual(result["status"], "submitted")
            self.manager._apply_preferred_model.assert_not_awaited()
            self.manager._send_request.assert_awaited_once_with(
                "session/set_model",
                {"sessionId": "child", "modelId": "MODEL_NEON_HIGH"},
                timeout=10.0,
            )

    async def test_task_group_metadata_validation_and_persistence(self):
        async with listener(self.pool, self.env) as self.port:
            await self.call("tasks", dict(self.data, group_id="   "), key="blank-gid", expected=422)
            await self.call("tasks", dict(self.data, project="  "), key="blank-proj", expected=422)
            await self.call("tasks", dict(self.data, group_title="\t"), key="blank-gt", expected=422)

            grouped = dict(
                self.data,
                project=" 多设备接入 ",
                group_id=" P1C ",
                group_title=" 邀请注册与认证 ",
            )
            created = await self.call("tasks", grouped, key="grp-1", expected=202)
            self.assertEqual(created["project"], "多设备接入")
            self.assertEqual(created["group_id"], "P1C")
            self.assertEqual(created["group_title"], "邀请注册与认证")
            self.release.set()
            result = await self.call("tasks/" + created["task_id"] + "/result")
            self.assertEqual(result["status"], "submitted")
            self.assertEqual(result["group_id"], "P1C")
            listed = await self.call("tasks")
            self.assertEqual(listed[0]["project"], "多设备接入")
            self.assertEqual(listed[0]["group_title"], "邀请注册与认证")

            revised = await self.call(
                "tasks/" + created["task_id"] + "/messages",
                {"instruction": "Polish details"},
                key="grp-rev-1",
                expected=202,
            )
            self.assertEqual(revised["group_id"], "P1C")
            self.assertEqual(revised["group_title"], "邀请注册与认证")
            self.assertEqual(revised["project"], "多设备接入")

    async def test_auto_generated_group_fallback_and_idempotency(self):
        async with listener(self.pool, self.env) as self.port:
            plain = dict(self.data, title="修复登录超时问题")
            created = await self.call("tasks", plain, key="auto-1", expected=202)
            self.assertEqual(created["group_title"], "修复登录超时问题")
            self.assertNotIn("group_id", created)
            retry = await self.call("tasks", plain, key="auto-1", expected=202)
            self.assertEqual(retry["task_id"], created["task_id"])
            self.assertEqual(retry["group_title"], "修复登录超时问题")

            self.release.set()
            await self.call("tasks/wait", {"task_ids": [created["task_id"]], "timeout": 3})

            staged = dict(self.data, title="[P2A] 收尾检查")
            staged_task = await self.call("tasks", staged, key="auto-2", expected=202)
            self.assertEqual(staged_task["group_id"], "P2A")
            self.assertNotIn("group_title", staged_task)

            long_title = "这是一个非常非常长的协作任务标题用来验证自动生成组名时会被优雅截断而不是超长显示超出部分"
            await self.call("tasks/wait", {"task_ids": [staged_task["task_id"]], "timeout": 3})
            long_task = await self.call("tasks", dict(self.data, title=long_title), key="auto-3", expected=202)
            self.assertEqual(len(long_task["group_title"]), 40)
            self.assertTrue(long_task["group_title"].endswith("…"))
