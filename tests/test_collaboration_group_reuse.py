"""Group- and project-scoped child session reuse tests (local and remote)."""

import asyncio
import json
import unittest
from types import SimpleNamespace as Box
from unittest.mock import AsyncMock

from fastapi import FastAPI

from vibeone.collaboration.control import Selection, Settings, router
from vibeone.collaboration.dispatch import scope_context
from vibeone.collaboration.remote import Remote, accept_remote
from vibeone.collaboration.scheduling import Job

if __package__:
    from . import test_collaboration_control as fixtures
else:
    import test_collaboration_control as fixtures


class GroupScopedReuseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.CollaborationControlTests.asyncSetUp(self)
        self.seq = 0

        async def new_session(*_args, **_kwargs):
            self.seq += 1
            return {"sessionId": f"child_{self.seq}"}

        self.agy2_mgr._send_new_session_with_recovery = AsyncMock(side_effect=new_session)
        self.agy2_mgr._ensure_session_loaded = AsyncMock()
        self.release.set()

    def _task_body(self, agent="local/agy2", title="task", **extra):
        body = {
            "agent": agent,
            "title": title,
            "instruction": "do work",
            "allowed_paths": [],
            "acceptance_criteria": [],
            "timeout_seconds": 20,
        }
        body.update(extra)
        return body

    async def _run_task(self, d, key, body, accept=True):
        task = d.submit(key, body.copy())
        tid = task["task_id"]
        await asyncio.wait_for(d.schedule.jobs[tid].worker, 6)
        if accept:
            self.assertEqual(d.accept(tid)["status"], "completed")
        return d.get(tid)

    async def _configure_local(self, reuse=True):
        ref = Selection(profile="agy", session_id="root")
        settings = Settings(
            **ref.model_dump(),
            agents=["agy2"],
            mode="auto",
            members={"agy2": {"name": "Worker", "role": "dev", "reuse": reuse}},
        )
        await self.ctrl.configure(settings)
        return ref, self.ctrl.current(ref)

    async def test_aba_changed_title_and_id_vs_title_namespace(self):
        _, d = await self._configure_local()

        a1 = await self._run_task(d, "a1", self._task_body(title="init", group_id="G1", group_title="Alpha"))
        b1 = await self._run_task(d, "b1", self._task_body(title="other", group_id="G2", group_title="Beta"))
        # A-B-A with changed group_title but same group_id must reuse A's child.
        a2 = await self._run_task(d, "a2", self._task_body(title="follow", group_id="G1", group_title="Alpha v2"))
        # Same text as group_title (without group_id) is a separate namespace.
        t_ns = await self._run_task(d, "t1", self._task_body(title="same text", group_title="G1"))

        self.assertEqual(a1["session_id"], "child_1")
        self.assertEqual(b1["session_id"], "child_2")
        self.assertEqual(a2["session_id"], "child_1")
        self.assertEqual(t_ns["session_id"], "child_3")
        self.agy2_mgr._ensure_session_loaded.assert_awaited_once_with("child_1")

    async def test_project_exact_isolation_and_auto_grouping(self):
        _, d = await self._configure_local()

        p_empty = await self._run_task(d, "pe", self._task_body(title="P1: start"))
        p_empty_2 = await self._run_task(d, "pe2", self._task_body(title="P1: finish"))
        p_a = await self._run_task(d, "pa", self._task_body(title="P1: start", project="proj-a"))
        p_cap = await self._run_task(d, "pcap", self._task_body(title="P1: start", project="Proj-A"))
        p_b = await self._run_task(d, "pb", self._task_body(title="P1: start", project="proj-b"))
        t_a = await self._run_task(d, "ta", self._task_body(title="Fix header bug"))
        t_b = await self._run_task(d, "tb", self._task_body(title="Fix footer bug"))

        self.assertEqual(p_empty["session_id"], p_empty_2["session_id"])
        self.assertEqual(len({p_empty["session_id"], p_a["session_id"], p_cap["session_id"], p_b["session_id"]}), 4)
        self.assertNotEqual(t_a["session_id"], t_b["session_id"])

    async def test_latest_completed_only_and_other_group_unaffected(self):
        _, d = await self._configure_local()

        a1 = await self._run_task(d, "a1", self._task_body(group_id="A"))
        b1 = await self._run_task(d, "b1", self._task_body(group_id="B"))
        # Leave latest task in group A as submitted (not completed).
        a2 = await self._run_task(d, "a2", self._task_body(group_id="A"), accept=False)
        self.assertEqual(a2["session_id"], a1["session_id"])
        self.assertEqual(a2["status"], "submitted")
        # Next task in group A must start fresh, while group B still reuses b1.
        a3 = await self._run_task(d, "a3", self._task_body(group_id="A"))
        b2 = await self._run_task(d, "b2", self._task_body(group_id="B"))
        self.assertNotEqual(a3["session_id"], a1["session_id"])
        self.assertEqual(b2["session_id"], b1["session_id"])

    async def test_legacy_unscoped_context_never_reused(self):
        _, d = await self._configure_local()
        raw_ctx = d.members["agy2"]["context"]
        self.store.upsert_session("legacy_child", self.directory.name, "legacy", profile="agy2")
        legacy_body = self._task_body(group_id="LEG")
        legacy_job = Job("agy2", set(), parent="root", workdir=d.parent_dir, context=raw_ctx)
        legacy_tid = d.tasks.create("legacy-k", json.dumps(legacy_body, sort_keys=True), "local/agy2", legacy_job)
        d.tasks.update(legacy_tid, "completed", child="legacy_child")

        fresh = await self._run_task(d, "new-k", self._task_body(group_id="LEG"))
        self.assertNotEqual(fresh["session_id"], "legacy_child")

    async def test_archived_missing_reuse_off_and_revision_same_child(self):
        ref, d = await self._configure_local()

        a1 = await self._run_task(d, "a1", self._task_body(group_id="ARC"))
        self.store.set_meta("archived_sessions", {a1["session_id"]: True})
        a2 = await self._run_task(d, "a2", self._task_body(group_id="ARC"))
        self.assertNotEqual(a2["session_id"], a1["session_id"])

        # Revision keeps the same child session even before acceptance.
        r1 = await self._run_task(d, "r1", self._task_body(group_id="REV"), accept=False)
        d.revise(r1["task_id"], "rev-1", "please fix")
        await asyncio.wait_for(d.schedule.jobs[r1["task_id"]].worker, 6)
        self.assertEqual(d.get(r1["task_id"])["session_id"], r1["session_id"])

        # reuse=False always creates a fresh session.
        settings = Settings(
            **ref.model_dump(),
            agents=["agy2"],
            mode="auto",
            members={"agy2": {"name": "Worker", "role": "dev", "reuse": False}},
        )
        await self.ctrl.configure(settings)
        d = self.ctrl.current(ref)
        f1 = await self._run_task(d, "f1", self._task_body(group_id="OFF"))
        f2 = await self._run_task(d, "f2", self._task_body(group_id="OFF"))
        self.assertNotEqual(f1["session_id"], f2["session_id"])

    async def test_remote_receiver_scopes_once_and_reuses_per_group(self):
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
        ep_share = next(r.endpoint for r in router(lambda: True).routes if r.path.endswith("/devices/{peer_id}"))
        ep_devices = next(r.endpoint for r in router(lambda: True).routes if r.path.endswith("/devices"))
        await ep_share(Box(app=Box(state=Box(collaboration=Box(remote=worker)))), "lead", grant_ref, True)

        seen_contexts = []

        async def request(peer=None, **data):
            if not peer:
                return [dest]
            if data["op"] == "submit":
                seen_contexts.append(data["context"])
            return worker.handle("worker", source, data)

        lead.transport.request = request
        catalog = await ep_devices(req, "agy", "root")
        agent = catalog["choices"][0]["name"]
        await self.ctrl.configure(
            Settings(**ref.model_dump(), agents=[agent], mode="auto", members={agent: {"name": "Laptop", "reuse": True}})
        )
        d = self.ctrl.current(ref)
        raw_ctx = d.members[agent]["context"]

        async def run_remote(key, **kw):
            task = d.submit(key, self._task_body(agent="local/" + agent, **kw))
            tid = task["task_id"]
            await asyncio.wait_for(d.schedule.jobs[tid].worker, 6)
            self.assertEqual((await accept_remote(d, tid))["status"], "completed")
            return tid

        t_a1 = await run_remote("ra1", group_id="RG1", project="alpha")
        t_b1 = await run_remote("rb1", group_id="RG2", project="alpha")
        t_a2 = await run_remote("ra2", group_id="RG1", project="alpha", group_title="renamed")
        t_other_proj = await run_remote("rp1", group_id="RG1", project="beta")

        # Sender forwards raw unscoped context so receiver scopes exactly once.
        self.assertEqual(seen_contexts, [raw_ctx] * 4)
        self.assertEqual(len(worker.workers), 1)
        inbound = next(iter(worker.workers.values()))
        row_a1 = inbound.tasks.db.execute(
            "SELECT child, context FROM collaboration_tasks JOIN collaboration_targets USING(task_id) WHERE request_key=?",
            (t_a1,),
        ).fetchone()
        row_b1 = inbound.tasks.db.execute(
            "SELECT child, context FROM collaboration_tasks JOIN collaboration_targets USING(task_id) WHERE request_key=?",
            (t_b1,),
        ).fetchone()
        row_a2 = inbound.tasks.db.execute(
            "SELECT child, context FROM collaboration_tasks JOIN collaboration_targets USING(task_id) WHERE request_key=?",
            (t_a2,),
        ).fetchone()
        row_p = inbound.tasks.db.execute(
            "SELECT child, context FROM collaboration_tasks JOIN collaboration_targets USING(task_id) WHERE request_key=?",
            (t_other_proj,),
        ).fetchone()

        expected_a = scope_context(raw_ctx, {"project": "alpha", "group_id": "RG1"})
        self.assertEqual(row_a1["context"], expected_a)
        self.assertEqual(row_a2["context"], expected_a)
        self.assertEqual(row_a1["child"], row_a2["child"])
        self.assertNotEqual(row_a1["child"], row_b1["child"])
        self.assertNotEqual(row_a1["child"], row_p["child"])


if __name__ == "__main__":
    unittest.main()
