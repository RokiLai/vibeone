import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi import FastAPI, HTTPException
from pydantic import ValidationError

from vibeone.collaboration.api import Assignment
from vibeone.collaboration.control import Selection, Settings
from vibeone.collaboration.folder import groups
from vibeone.collaboration.remote import Remote
from vibeone.collaboration.workspaces import local_id

if __package__:
    from . import test_collaboration_control as fixtures
else:
    import test_collaboration_control as fixtures


class ProjectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.CollaborationControlTests.asyncSetUp(self)
        self.root = Path(self.directory.name).resolve()
        self.extra = self.root / "second"
        self.extra.mkdir()
        self.release.set()
        self.ref = Selection(profile="agy", session_id="root")
        self.agy2_mgr._ensure_session_loaded = AsyncMock()
        self.agy2_mgr._send_new_session_with_recovery.side_effect = [
            dict(sessionId="first"), dict(sessionId="second"), dict(sessionId="third")]

    async def setup_member(self, **member):
        await self.ctrl.configure(Settings(**self.ref.model_dump(), mode="auto",
                                           agents=["agy2"], members={"agy2": member}))
        return self.ctrl.current(self.ref)

    @staticmethod
    def body(**fields):
        return Assignment(agent="local/agy2", title="inspect", instruction="review", **fields).model_dump()

    async def test_alternating_projects_preserve_context_and_one_folder_entry_per_child(self):
        d = await self.setup_member(workspaces=[dict(workdir=str(self.extra), access="write")])
        options = d.agents()[0]["workspaces"]
        self.assertEqual([o["default"] for o in options], [True, False])
        self.assertEqual(options[0]["workdir"], str(self.root))
        for i in range(4):
            entry = options[i % 2]
            body = self.body(workspace_id=entry["id"], allowed_paths=["src/**"])
            tid = d.submit(str(i), body)["task_id"]
            await d.schedule.jobs[tid].worker
            task = d.accept(tid)
            self.assertEqual(task["session_id"], ("first", "second")[i % 2])
            self.assertEqual(task["workdir"], entry["workdir"])
            self.assertEqual(task["workspace_id"], entry["id"])
        folder = groups(self.store)
        self.assertEqual(len(folder), 1)
        self.assertEqual(folder[0]["parent_id"], "root")
        self.assertEqual(len(folder[0]["children"]), 2)
        self.assertEqual({c["session_id"] for c in folder[0]["children"]}, {"first", "second"})
        self.store.set_meta("archived_sessions", {"root": 1})
        self.assertEqual(groups(self.store), [])

    async def test_authorization_and_mode(self):
        d = await self.setup_member(workspaces=[dict(workdir=str(self.extra), access="read")])
        extra = local_id(str(self.extra))
        for body in [self.body(workspace_id=extra, allowed_paths=["file"]),
                     self.body(workspace_id="unknown"), self.body(workspace_id="/tmp")]:
            with self.assertRaises(HTTPException) as exc:
                d.submit("invalid", body)
            self.assertEqual(exc.exception.status_code, 403)
        with self.assertRaises(ValidationError):
            self.body(workdir=str(self.extra))
        self.assertFalse(d.own_jobs())
        async def apply(sid, mode, rt):
            rt.acp_mode = mode
        self.agy2_mgr._restore_acp_mode = AsyncMock(side_effect=apply)
        tid = d.submit("read", self.body(workspace_id=extra))["task_id"]
        await d.schedule.jobs[tid].worker
        self.assertEqual(d.get(tid)["status"], "submitted")
        self.assertEqual(self.agy2_mgr._runtimes["first"].current_mode, "plan")
        self.agy2_mgr._restore_acp_mode.side_effect = RuntimeError("unsupported")
        tid = d.submit("denied", self.body(workspace_id=extra))["task_id"]
        await d.schedule.jobs[tid].worker
        self.assertEqual(d.get(tid)["status"], "failed")
        self.assertEqual(self.agy2_mgr.send_prompt.await_count, 1)

    async def test_defaults_revocation_and_symlinks(self):
        d = await self.setup_member(workdir=str(self.extra))
        tid = d.submit("one", self.body())["task_id"]
        await d.schedule.jobs[tid].worker
        self.assertEqual(d.get(tid)["workdir"], str(self.extra))
        await self.setup_member()
        with self.assertRaises(HTTPException):
            d.revise(tid, "feedback", "revise")
        await self.setup_member(workspaces=[dict(workdir=str(self.extra), access="write")])
        self.extra.rmdir()
        self.extra.symlink_to(self.root)
        with self.assertRaises(HTTPException):
            d.reserve(self.body(workspace_id=local_id(str(self.extra))))
        with self.assertRaises(HTTPException):
            await self.setup_member(workspaces=[dict(workdir=str(self.extra)), dict(workdir=str(self.root))])

    async def test_codex_read_default_cannot_be_overridden_by_duplicate(self):
        await self.ctrl.configure(Settings(**self.ref.model_dump(), mode="auto", agents=["codex"],
            members={"codex": dict(access="read", workspaces=[dict(workdir=str(self.root), access="write")])}))
        d = self.ctrl.current(self.ref)
        mgr = self.agy2_mgr
        mgr.backend = "codex"
        mgr.current_profile = "codex"
        mgr._send_new_session_with_recovery.side_effect = [dict(thread=dict(id="readchild"))]
        body = dict(self.body(), agent="local/codex")
        with self.assertRaises(HTTPException):
            d.reserve(dict(body, allowed_paths=["change.py"]))
        tid = d.submit("readcodex", body)["task_id"]
        await d.schedule.jobs[tid].worker
        self.assertEqual(d.get(tid)["status"], "submitted")
        self.assertEqual(mgr._runtimes["readchild"].current_mode, "read-only")

    async def test_remote_directory_selection_and_authority(self):
        app = FastAPI()
        lead, worker = Remote(app, self.ctrl), Remote(app, self.ctrl)
        self.ctrl.remote = lead
        self.addAsyncCleanup(worker.close)
        src = dict(binding_id="src", host_pubkey="first", name="lead", online=True)
        dest = dict(binding_id="dst", host_pubkey="second", name="desktop", online=True)
        lead.transport.identity = lambda: (None, src)
        worker.transport.identity = lambda: (None, dest)
        worker.transport.request = AsyncMock(return_value=[src])
        self.store.upsert_session("second-project", str(self.extra), "project", profile="agy2")
        for sid, access in [("other_sid", "write"), ("second-project", "read")]:
            await worker.share(Selection(profile="agy2", session_id=sid), "src", True, access)
        async def request(peer=None, **data):
            return worker.handle("dst", src, data) if peer else [dest]
        lead.transport.request = request
        choices = (await lead.discover(self.ref))["choices"]
        self.assertEqual(len(choices), 1)
        name = choices[0]["name"]
        await self.ctrl.configure(Settings(**self.ref.model_dump(), mode="auto", agents=[name],
                                           members={name: {"device_id": "dst"}}))
        d = self.ctrl.current(self.ref)
        areas = d.agents()[0]["workspaces"]
        self.assertEqual(len(areas), 2)
        body = dict(self.body(), agent="local/" + name)
        with self.assertRaises(HTTPException):
            d.reserve(body)
        job = d.reserve(dict(body, workspace_id=areas[1]["id"]))
        self.assertEqual(job.workdir, str(self.extra))
        self.assertEqual(job.access, "read")
        bad = dict(body, allowed_paths=["a.py"], workspace_id=areas[0]["id"])
        denied = await lead.call(job.remote, "fake", "root", "submit", context="", body=bad)
        self.assertEqual(denied, {"error": 403})
        self.agy2_mgr.send_prompt.assert_not_awaited()
        for i in range(2):
            tid = d.tasks.create("remote" + str(i), '{"title":"task"}', body["agent"], job)
            d.tasks.record_remote_child(tid, "remote-session")
            d.tasks.update(tid, "completed")
        children = groups(self.store)[0]["children"]
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0]["device_name"], "desktop")
        self.assertIsNone(children[0]["session_id"])
        self.assertEqual(children[0]["task_id"], tid)
        legacy = "peer-" + areas[0]["id"]
        self.store.set_meta("collab_members:root", {legacy: d.members[name]})
        self.extra.rmdir()
        updated = (await lead.discover(self.ref))["choices"]
        self.assertEqual(updated[0]["name"], legacy)
        self.assertEqual(len(updated[0]["workspaces"]), 1)
