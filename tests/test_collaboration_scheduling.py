import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException

from vibeone.collaboration.engine import resume
from vibeone.collaboration.http_server import listener
from vibeone.collaboration.scheduling import Job, Schedule, overlaps, write_roots
from vibeone.engines import ProfileManagerPool, SessionRuntime
from vibeone.store import SessionStore
if __package__:
    from .test_collaboration_http import request, settings
else:
    from test_collaboration_http import request, settings


class ScheduleTests(unittest.IsolatedAsyncioTestCase):
    def test_write_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "real").mkdir()
            (root / "alias").symlink_to(root / "real")
            (root / "out").symlink_to(root.parent)

            def roots(*paths):
                return write_roots(directory, paths)

            self.assertTrue(overlaps(roots("Server/**"), roots("server/test.py")))
            self.assertTrue(overlaps(roots("alias/./x"), roots("real/x")))
            self.assertTrue(overlaps(roots("**/index.js"), roots("prod/**")))
            self.assertFalse(overlaps(roots("api"), roots("api2")))
            self.assertFalse(overlaps(roots(), roots("**")))
            for path in ["../escape", "out/x", "/tmp", "~", "x\\y", "a\x00"]:
                with self.assertRaises(HTTPException):
                    roots(path)

    async def test_two_slots(self):
        s = Schedule()
        for profile in "abc":
            s.jobs[profile] = Job(profile, set())
        self.assertTrue(await s.acquire(s.jobs["a"]))
        self.assertTrue(await s.acquire(s.jobs["b"]))
        self.assertFalse(s.eligible(s.jobs["c"]))
        s.release("a")
        self.assertTrue(s.eligible(s.jobs["c"]))

    async def test_refuse_changed_child(self):
        m = Mock(current_profile="agy")
        m.store.get_session.return_value = None
        with self.assertRaises(RuntimeError):
            await resume(m, "old", "/tmp")
        m.store.get_session.return_value = dict(profile="agy", workdir="/tmp")
        m._runtimes = {"old": SessionRuntime("old", "/elsewhere")}
        m._ensure_session_loaded = AsyncMock()
        with self.assertRaises(RuntimeError):
            await resume(m, "old", "/tmp")


class ConcurrentHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = SessionStore(Path(temp.name) / "db")
        self.addCleanup(self.store._conn.close)
        self.store.upsert_session("main", temp.name, "Parent", profile="agy")
        self.pool = Mock(spec=ProfileManagerPool, store=self.store)
        self.pool.get_profiles_info.return_value = [
            dict(name=name, backend=backend, logged_in=True, busy_count=0)
            for name, backend in [("codex", "codex"), ("agy2", "agy"), ("agy", "agy")]
        ]
        self.events = {name: asyncio.Event() for name in ("codex", "agy2")}
        self.managers = {name: self.manager(name) for name in self.events}
        self.pool.ensure_profile_ready.side_effect = lambda name: (self.managers[name], True)
        self.token = "test-only"
        self.env = settings("main", self.token)
        await self.open()

    async def open(self):
        self.server = listener(self.pool, self.env)
        self.port = await self.server.__aenter__()

    async def asyncTearDown(self):
        await self.server.__aexit__(None, None, None)

    def manager(self, name):
        sid = name + "_child"
        m = Mock(store=self.store, current_profile=name, _session_lock=asyncio.Lock(),
                 _runtimes={}, backend="codex" if name == "codex" else "agy")
        data = {"thread": {"id": sid}} if name == "codex" else {"sessionId": sid}
        m._send_new_session_with_recovery = AsyncMock(return_value=data)
        m._apply_preferred_model = AsyncMock()
        m._ensure_session_loaded = AsyncMock()
        m.cancel_current_turn = AsyncMock()

        async def send(prompt, sid):
            rt = m._runtimes[sid]
            rt.items.append({"type": "user", "text": prompt})

            async def finish():
                await self.events[name].wait()
                rt.items.append({"type": "assistant", "text": f"round {m.send_prompt.await_count}"})

            rt.prompt_task = asyncio.create_task(finish())
            return {"queued": False}

        m.send_prompt = AsyncMock(side_effect=send)
        return m

    async def call(self, path, data=None, key="k", code=200):
        status, result = await asyncio.to_thread(request, self.port, self.token, path, data, key)
        self.assertEqual(status, code, result)
        return result

    async def create(self, profile, path):
        data = dict(agent="local/" + profile, title="test", instruction="check", allowed_paths=[path])
        return (await self.call("tasks", data, profile, 202))["task_id"]

    async def wait(self, *ids):
        result = await self.call("tasks/wait", dict(task_ids=ids, timeout=2))
        self.assertFalse(result["timed_out"])
        return result["tasks"]

    async def test_bidirectional_parallel(self):
        self.assertEqual((await self.call("agents/codex?usage=true"))["engine"], "codex")
        a = await self.create("codex", "src/a")
        b = await self.create("agy2", "src/b")
        self.assertEqual([t["status"] for t in await self.call("tasks")], ["running", "running"])
        self.events["agy2"].set()
        result = await self.call("tasks/wait", dict(task_ids=[a, b], mode="any", timeout=1))
        self.assertEqual([r["status"] for r in result["tasks"]], ["running", "submitted"])
        self.events["codex"].set()
        self.assertEqual([r["status"] for r in await self.wait(a, b)], ["submitted", "submitted"])

    async def test_conflict_until_cancel_confirmed(self):
        a = await self.create("codex", "src/**")
        b = await self.create("agy2", "src/file")
        self.assertEqual((await self.call("tasks/" + b))["status"], "queued")
        await self.call("tasks/" + a + "/accept", {}, code=409)
        await self.call("tasks/" + a + "/cancel", {})
        self.assertEqual((await self.call("tasks/" + a))["status"], "cancelling")
        self.managers["agy2"].send_prompt.assert_not_called()
        self.events["codex"].set()
        self.assertEqual((await self.wait(a))[0]["status"], "cancelled")
        self.assertEqual((await self.call("tasks/" + b))["status"], "running")
        self.events["agy2"].set()
        await self.wait(b)

    async def test_cancel_queued(self):
        a = await self.create("codex", "src/**")
        b = await self.create("agy2", "src/file")
        await self.call("tasks/" + b + "/cancel", {})
        self.assertEqual((await self.wait(b))[0]["status"], "cancelled")
        self.managers["agy2"].send_prompt.assert_not_called()
        self.events["codex"].set()
        await self.wait(a)

    async def test_revisions_reuse_thread_and_survive_restart(self):
        self.events["codex"].set()
        tid = await self.create("codex", "src/**")
        path = "tasks/" + tid
        first = (await self.wait(tid))[0]
        await self.call(path + "/messages", {"instruction": " "}, code=422)
        for n in (2, 3):
            body = dict(instruction=f"review {n}")
            await self.call(path + "/messages", body, str(n), 202)
            await self.call(path + "/messages", body, str(n), 202)
            await self.call(path + "/messages", {"instruction": "changed"}, str(n), 409)
            res = (await self.wait(tid))[0]
            self.assertEqual(res["summary"], f"round {n}")
            self.assertEqual(res["session_id"], first["session_id"])
        await self.call(path + "/messages", body, "4", 409)
        self.managers["codex"]._send_new_session_with_recovery.assert_awaited_once()
        self.managers["codex"]._apply_codex_session_meta.assert_called_once()
        await self.server.__aexit__(None, None, None)
        await self.open()
        history = (await self.call(path + "/details"))["revisions"]
        self.assertEqual([r["prior_summary"] for r in history], ["round 1", "round 2"])
        for _ in range(2):
            result = await self.call(path + "/accept", {})
            self.assertEqual((result["status"], result["summary"]), ("completed", "round 3"))

    async def test_cancel_while_creating_thread(self):
        release = asyncio.Event()
        started = asyncio.Event()

        async def create(*args, **kwargs):
            started.set()
            await release.wait()
            return {"thread": {"id": "slow"}}

        self.managers["codex"]._send_new_session_with_recovery.side_effect = create
        tid = await self.create("codex", "src")
        await asyncio.wait_for(started.wait(), 1)
        await self.call("tasks/" + tid + "/cancel", {})
        release.set()
        self.assertEqual((await self.wait(tid))[0]["status"], "cancelled")
        self.managers["codex"].send_prompt.assert_not_called()

    async def test_wait_deadline_does_not_release_lock(self):
        tid = await self.create("codex", "src")
        other = await self.create("agy2", "src")
        res = await self.call("tasks/wait", dict(task_ids=[tid, other], timeout=1))
        self.assertTrue(res["timed_out"])
        self.assertEqual([t["status"] for t in res["tasks"]], ["running", "queued"])
        self.events["codex"].set()
        self.events["agy2"].set()
        await self.wait(tid, other)

    async def test_queued_path_rechecked(self):
        root = Path(self.store.db_path).parent
        tid = await self.create("codex", "src")
        queued = await self.create("agy2", "src/part")
        (root / "src").symlink_to(root / "unexpected")
        self.events["codex"].set()
        self.assertEqual([r["status"] for r in await self.wait(tid, queued)], ["submitted", "failed"])
        self.managers["agy2"].send_prompt.assert_not_called()

    async def test_hidden_unsupported_backend_and_stale_queued_session(self):
        self.pool.get_profiles_info.return_value[1]["backend"] = "muse"
        await self.call("agents/agy2", code=404)
        self.events["codex"].set()
        tid = await self.create("codex", "src")
        first = (await self.wait(tid))[0]
        rt = self.managers["codex"]._runtimes[first["session_id"]]
        rt.queued_prompts.append({"text": "unrelated"})
        await self.call(f"tasks/{tid}/messages", {"instruction": "review"}, "rev", 202)
        self.assertEqual((await self.wait(tid))[0]["status"], "failed")
        self.managers["codex"].send_prompt.assert_awaited_once()
