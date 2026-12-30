"""Authenticated browser controls. The agent API stays on its own loopback socket."""
import asyncio
import os
import time
from contextlib import asynccontextmanager
from typing import List, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StrictStr

from ..config import is_codex_profile, is_muse_profile
from .http_server import listener
from .store import TaskStore

SETTING = "collaboration_settings_v1"


class Selection(BaseModel):
    session_id: StrictStr = Field(min_length=1)
    profile: StrictStr = Field(min_length=1)


class Settings(Selection):
    mode: Literal["off", "requested", "auto", "confirm"]
    agents: List[StrictStr]


class Action(Selection):
    action: Literal["approve", "cancel", "accept", "revise"]
    instruction: StrictStr = Field(default="", max_length=16000)
    key: StrictStr = ""


class Control:
    def __init__(self, pool, env=os.environ):
        self.pool = pool
        self.env = env
        self.fixed = bool(env.get("VIBEONE_DELEGATION_SESSION"))
        self.dispatcher = self.manager = self.context = None
        self.lock = asyncio.Lock()

    async def start(self):
        if self.fixed:
            await self.open(self.env, "requested")
            return
        saved = self.pool.store.get_meta(SETTING, {})
        if isinstance(saved, dict) and saved.get("expires", 0) > time.time():
            parent = self.pool.store.get_session(saved["session_id"])
            if parent and parent["profile"] == saved["profile"]:
                await self.open(self.environment(saved), saved["mode"])

    def environment(self, saved):
        return dict(VIBEONE_DELEGATION_SESSION=saved["session_id"],
                    VIBEONE_DELEGATION_AGENTS=",".join(saved["agents"]),
                    VIBEONE_DELEGATION_SKILL="1",
                    VIBEONE_DELEGATION_PORT=self.env.get("VIBEONE_DELEGATION_PORT", "8776"),
                    VIBEONE_DELEGATION_EXPIRES=str(saved["expires"]))

    async def open(self, env, mode):
        self.context = listener(self.pool, env, control=self)
        await self.context.__aenter__()
        if self.dispatcher:
            self.dispatcher.mode = mode

    async def close(self):
        if self.context:
            ctx, self.context = self.context, None
            await ctx.__aexit__(None, None, None)

    def parent(self, ref):
        row = self.pool.store.get_session(ref.session_id)
        if not row or row["profile"] != ref.profile or is_muse_profile(ref.profile):
            raise HTTPException(404, "session")
        return row

    def choices(self, ref):
        return [{"name": p["name"], "engine": p["backend"], "busy": bool(p["busy_count"])}
                for p in self.pool.get_profiles_info() if p["name"] != ref.profile
                and p["backend"] in ("agy", "codex") and p["logged_in"]]

    def current(self, ref):
        d = self.dispatcher
        return d if d and d.parent["session_id"] == ref.session_id and d.parent["profile"] == ref.profile else None

    def view(self, ref, *, compact=False):
        self.parent(ref)
        d = self.current(ref)
        history = d.tasks if d else TaskStore(self.pool.store.db_path, ref.session_id, recover=False)
        try:
            tasks = list(history.read())
            link = history.db.execute(
                "SELECT parent FROM collaboration_tasks WHERE child=?", (ref.session_id,)
            ).fetchone()
            parent = self.pool.store.get_session(link[0]) if link else None
            if not compact:
                for task in tasks:
                    tid = task["task_id"]
                    prior = history.history(tid)
                    task["revisions"] = len(prior)
                    if task["status"] == "approval":
                        original = history.original(tid)
                        task["instruction"] = (prior[-1] if prior else original)["instruction"]
                        task["allowed_paths"] = original["allowed_paths"]
                        task["criteria"] = original["acceptance_criteria"]
            else:
                tasks = [{k: t[k] for k in ("task_id", "status", "title", "agent")} for t in tasks[:8]]
            return dict(mode=d.mode if d and d.expires > time.time() else "off",
                        owner=bool(d), fixed=self.fixed, other=bool(self.dispatcher and not d),
                        parent=parent, child=bool(link), tasks=tasks,
                        expires=d.expires if d else None, agents=sorted(d.allowed) if d else [],
                        choices=[] if compact else self.choices(ref))
        finally:
            if not d:
                history.db.close()

    async def configure(self, body):
        row = self.parent(body)
        if self.fixed:
            raise HTTPException(409, "fixed")
        current = self.current(body)
        if self.dispatcher and not current:
            if self.dispatcher.expires > time.time() or self.dispatcher.schedule.jobs:
                raise HTTPException(409, "other")
            await self.close()
        if current and current.schedule.jobs:
            raise HTTPException(409, "busy")
        if body.mode == "off":
            await self.close()
            self.pool.store.set_meta(SETTING, {})
            return
        allowed = set(body.agents)
        if not allowed or not allowed.issubset({p["name"] for p in self.choices(body)}):
            raise HTTPException(422, "accounts")
        if self.view(body, compact=True)["child"]:
            raise HTTPException(403, "child")
        manager = self.pool.get_manager(body.profile)
        rt = manager._runtimes.get(body.session_id)
        if rt and rt.is_busy:
            raise HTTPException(409, "busy")
        codex = is_codex_profile(body.profile)
        if codex and not self.pool.store.count_items(body.session_id):
            raise HTTPException(409, "empty")
        saved = dict(body, expires=int(time.time()) + 86400)
        if current and current.expires > time.time():
            saved["expires"] = current.expires
            current.mode = body.mode
            current.allowed = allowed
        else:
            await self.close()
            await self.open(self.environment(saved), body.mode)
            if not self.dispatcher or not self.manager:
                await self.close()
                raise HTTPException(503, "unavailable")
            if codex and rt and rt.loaded_in_acp:
                try:
                    async with manager._session_lock:
                        if rt.is_busy:
                            raise RuntimeError("busy")
                        await manager._send_request("thread/unsubscribe", {"threadId": body.session_id}, timeout=5)
                        rt.loaded_in_acp = False
                        await manager._load_or_resume_session(body.session_id, row["workdir"])
                        if not manager._delegation_binding.ready:
                            raise RuntimeError("resume failed")
                        rt.loaded_in_acp = True
                except Exception:
                    await self.close()
                    raise HTTPException(503, "resume") from None
        self.pool.store.set_meta(SETTING, saved)

    def act(self, ref, tid):
        self.parent(ref)
        d = self.current(ref)
        if not d:
            raise HTTPException(409, "inactive")
        if ref.action == "revise":
            return d.revise(tid, ref.key, ref.instruction)
        return {"cancel": d.cancel, "accept": d.accept, "approve": d.approve}[ref.action](tid)


@asynccontextmanager
async def controls(app, pool):
    service = Control(pool)
    app.state.collaboration = service
    try:
        await service.start()
        yield
    finally:
        await service.close()


def router(auth):
    api = APIRouter(prefix="/api/collaboration", dependencies=[Depends(auth)])

    @api.get("")
    async def status(request: Request, profile: str, session_id: str, compact: bool = False):
        service = request.app.state.collaboration
        async with service.lock:
            return service.view(Selection(profile=profile, session_id=session_id), compact=compact)

    @api.post("/settings")
    async def settings(request: Request, body: Settings):
        service = request.app.state.collaboration
        async with service.lock:
            await service.configure(body)
            return service.view(body)

    @api.post("/tasks/{tid}")
    async def action(request: Request, tid: str, body: Action):
        service = request.app.state.collaboration
        async with service.lock:
            return service.act(body, tid)

    return api
