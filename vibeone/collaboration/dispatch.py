"""Resource reservations and session-bound assignment lifecycle."""
import asyncio
import json
import logging
import re
import time

from fastapi import HTTPException

from . import engine
from .scheduling import Job, Schedule, write_roots
from .store import TaskStore

logger = logging.getLogger(__name__)


def check_key(key):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", key):
        raise HTTPException(422, "Invalid idempotency key")


class Dispatcher:
    def __init__(self, pool, parent, allowed):
        self.pool = pool
        self.parent = parent
        self.allowed = allowed
        self.tasks = TaskStore(pool.store.db_path, parent["session_id"])
        self.schedule = Schedule()
        self.mode = "requested"
        self.expires = float("inf")

    def agents(self, include_reservations=True):
        rows = []
        for p in self.pool.get_profiles_info():
            name = p["name"]
            if name not in self.allowed or name == self.parent["profile"]:
                continue
            if p["backend"] not in ("agy", "codex"):
                continue
            busy = p["busy_count"] or (include_reservations and self.schedule.busy(name))
            status = "busy" if busy else "idle"
            if not p["logged_in"]:
                status = "unauthenticated"
            rows.append({"id": "local/" + name, "node_id": "local", "profile": name,
                         "engine": "codex" if p["backend"] == "codex" else "antigravity",
                         "status": status, "delegation_enabled": status == "idle"})
        return rows

    def target(self, agent, include_reservations=True):
        match = next((a for a in self.agents(include_reservations) if a["id"] == agent), None)
        if not match:
            raise HTTPException(404, "Unknown agent")
        return match

    def get(self, tid):
        task = next(self.tasks.read(tid), None)
        if not task:
            raise HTTPException(404, "Unknown task")
        return task

    def reserve(self, body):
        if self.mode == "off" or time.time() >= self.expires:
            raise HTTPException(403, "Delegation disabled")
        target = self.target(body["agent"])
        if not target["delegation_enabled"]:
            raise HTTPException(409, "Agent unavailable")
        return Job(target["profile"], write_roots(self.parent["workdir"], body["allowed_paths"]))

    def launch(self, tid, job, body, child=None):
        if self.mode == "confirm":
            job.approval = asyncio.Event()
            self.tasks.update(tid, "approval")
        self.schedule.jobs[tid] = job
        job.worker = asyncio.create_task(self.run(tid, job, body, child))
        return self.get(tid)

    def submit(self, key, body):
        check_key(key)
        if not body["instruction"].strip() or not body["title"].strip():
            raise HTTPException(422, "Empty task")
        payload = json.dumps(body, sort_keys=True)
        if len(payload) > 131072:
            raise HTTPException(413, "Task too large")
        old = self.tasks.find(key)
        if old:
            if old["payload"] != payload:
                raise HTTPException(409, "Idempotency key already used")
            return self.get(old["task_id"])
        job = self.reserve(body)
        tid = self.tasks.create(key, payload, body["agent"])
        return self.launch(tid, job, body)

    def revise(self, tid, key, instruction):
        check_key(key)
        current = self.get(tid)
        history = self.tasks.history(tid)
        if not instruction.strip():
            raise HTTPException(422, "Empty feedback")
        for previous in history:
            if previous["request_key"] == key:
                if previous["instruction"] != instruction:
                    raise HTTPException(409, "Idempotency key already used")
                return current
        if (len(history) >= 2 or not current["session_id"]
                or current["status"] not in ("submitted", "failed")):
            raise HTTPException(409, "Task cannot be revised")
        body = self.tasks.original(tid)
        body["instruction"] = instruction
        job = self.reserve(body)
        self.tasks.revise(tid, key, instruction)
        return self.launch(tid, job, body, current["session_id"])

    def approve(self, tid):
        job = self.schedule.jobs.get(tid)
        if not job or not job.approval or self.get(tid)["status"] != "approval":
            raise HTTPException(409, "Not pending approval")
        self.tasks.update(tid, "queued")
        job.approval.set()
        return self.get(tid)

    def cancel(self, tid):
        self.get(tid)
        job = self.schedule.jobs.get(tid)
        if job:
            job.stop.set()
            if job.approval:
                job.approval.set()
            self.tasks.update(tid, "cancelling")
            self.schedule.notify()
        return self.get(tid)

    def accept(self, tid):
        task = self.get(tid)
        if task["status"] == "completed":
            return task
        if task["status"] != "submitted":
            raise HTTPException(409, "Task not submitted")
        self.tasks.accept(tid)
        return self.get(tid)

    def check_workspace(self, job, body):
        parent = self.pool.store.get_session(self.parent["session_id"])
        if (not parent or parent["profile"] != self.parent["profile"]
                or parent["workdir"] != self.parent["workdir"]
                or write_roots(parent["workdir"], body["allowed_paths"]) != job.roots):
            raise RuntimeError("Workspace or ownership changed")

    async def run(self, tid, job, body, child):
        try:
            if job.approval:
                await job.approval.wait()
            if not await self.schedule.acquire(job) or time.time() >= self.expires:
                self.tasks.update(tid, "cancelled")
                return
            cwd = self.parent["workdir"]
            self.check_workspace(job, body)
            manager, _ = await self.pool.ensure_profile_ready(job.profile)
            if not self.target(body["agent"], False)["delegation_enabled"]:
                raise RuntimeError("Agent became unavailable")
            if child:
                rt = await engine.resume(manager, child, cwd)
            else:
                rt = await engine.new_session(manager, cwd, body["title"])
            if job.stop.is_set():
                self.tasks.update(tid, "cancelled", child=rt.session_id)
                return
            self.check_workspace(job, body)
            self.tasks.update(tid, "running", child=rt.session_id)
            status, summary = await engine.execute(manager, rt, body, job.stop)
            self.tasks.update(tid, status, summary=summary)
        except asyncio.CancelledError:
            self.tasks.update(tid, "interrupted")
            raise
        except Exception as exc:
            logger.warning("Delegation %s failed (%s)", tid, type(exc).__name__)
            self.tasks.update(tid, "failed")
        finally:
            self.schedule.release(tid)

    async def wait(self, body, deadline):
        ids = body.task_ids
        if not 1 <= len(ids) <= 32 or len(set(ids)) != len(ids):
            raise HTTPException(422, "Provide 1 to 32 distinct task IDs")
        ready = any if body.mode == "any" else all
        end = time.monotonic() + min(body.timeout, max(0, deadline - time.time()))
        while True:
            tasks = [self.get(tid) for tid in ids]
            done = ready(t["status"] not in ("queued", "running", "cancelling", "approval") for t in tasks)
            remaining = end - time.monotonic()
            if done or remaining <= 0:
                return {"tasks": tasks, "timed_out": not done}
            try:
                await asyncio.wait_for(self.schedule.changed.wait(), remaining)
            except asyncio.TimeoutError:
                # Recheck terminal states at the deadline in case completion raced the timer.
                continue

    async def close(self):
        workers = [job.worker for job in self.schedule.jobs.values()]
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        for tid in self.schedule.jobs:
            self.tasks.update(tid, "interrupted")
        self.tasks.db.close()
