"""Authenticated browser controls supporting multiple concurrent parent sessions."""
import asyncio
import os
import time
from contextlib import asynccontextmanager
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StrictStr

from ..config import is_codex_profile, is_muse_profile
from .api import build_hub_app
from .binding import SessionBinding, register_binding, unregister_binding
from .dispatch import Dispatcher
from .members import Member, configure_members
from .http_server import HubServer, listener
from .policy import DEFAULT_STRATEGY, Strategy, strategy_for
from .scheduling import Schedule
from .store import TaskStore

SETTING_V1 = "collaboration_settings_v1"
SETTING = "collaboration_settings_v2"


class Selection(BaseModel):
    session_id: StrictStr = Field(min_length=1)
    profile: StrictStr = Field(min_length=1)


class Settings(Selection):
    mode: Literal["off", "requested", "auto", "confirm"]
    strategy: Strategy = DEFAULT_STRATEGY
    agents: List[StrictStr]
    members: Optional[Dict[StrictStr, Member]] = None


class Action(Selection):
    action: Literal["approve", "cancel", "accept", "revise"]
    instruction: StrictStr = Field(default="", max_length=16000)
    key: StrictStr = ""


class Control:
    def __init__(self, pool, env=os.environ):
        self.pool = pool
        self.remote = None
        self.env = env
        self.fixed = bool(env.get("VIBEONE_DELEGATION_SESSION"))
        self.dispatcher = self.manager = self.context = None
        self.schedule = Schedule(limit=4)
        self.sessions = {}
        self.hub = None
        self.lock = asyncio.Lock()

    def _port_setting(self):
        try:
            port = int(self.env.get("VIBEONE_DELEGATION_PORT", "8776"))
            return port if 0 <= port <= 65535 else 8776
        except ValueError:
            return 8776

    def _resolve_bearer(self, digest):
        for dispatcher, manager, binding in list(self.sessions.values()):
            if binding.authorized(manager, digest):
                return dispatcher, dispatcher.expires
        return None

    async def _ensure_hub(self):
        if self.hub is None:
            self.hub = HubServer(build_hub_app(self._resolve_bearer), port=self._port_setting())
        return await self.hub.start()

    def _load_saved_map(self):
        saved = self.pool.store.get_meta(SETTING, None)
        if isinstance(saved, dict):
            return dict(saved)
        legacy = self.pool.store.get_meta(SETTING_V1, {})
        if isinstance(legacy, dict) and legacy.get("session_id"):
            return {legacy["session_id"]: legacy}
        return {}

    def _persist_entry(self, sid, entry=None):
        data = self._load_saved_map()
        now = time.time()
        data = {k: v for k, v in data.items() if isinstance(v, dict) and v.get("expires", 0) > now}
        if entry is None:
            data.pop(sid, None)
        else:
            data[sid] = entry
        self.pool.store.set_meta(SETTING, data)

    async def _activate_session(self, row, mode, allowed, expires, strategy=DEFAULT_STRATEGY):
        sid = row["session_id"]
        profile = row["profile"]
        try:
            manager = self.pool.get_manager(profile)
        except ValueError:
            return None
        port = await self._ensure_hub()
        if port is None:
            return None
        dispatcher = Dispatcher(self.pool, row, allowed, schedule=self.schedule)
        dispatcher.members = self.members(sid)
        dispatcher.remote = self.remote
        dispatcher.mode = mode
        dispatcher.strategy = strategy
        dispatcher.expires = expires
        if dispatcher.tasks.is_child():
            await dispatcher.close()
            return None
        if dispatcher.remote:
            dispatcher.recover_remote()
        binding = SessionBinding(dispatcher, port, expires, acp=not is_codex_profile(profile))
        register_binding(manager, binding)
        self.sessions[sid] = (dispatcher, manager, binding)
        return dispatcher, manager, binding

    async def _deactivate_session(self, sid):
        entry = self.sessions.pop(sid, None)
        if not entry:
            return
        dispatcher, manager, _ = entry
        unregister_binding(manager, sid)
        await dispatcher.close()
        if not self.sessions and self.hub is not None:
            await self.hub.stop()

    async def start(self):
        if self.fixed:
            await self.open(self.env, "requested")
            return
        now = time.time()
        for sid, item in list(self._load_saved_map().items()):
            if not isinstance(item, dict) or item.get("expires", 0) <= now:
                continue
            parent = self.pool.store.get_session(sid)
            agents = set(item.get("agents") or [])
            if parent and parent["profile"] == item.get("profile") and agents:
                await self._activate_session(parent, item.get("mode", "requested"), agents,
                                             item["expires"], item.get("strategy", DEFAULT_STRATEGY))

    async def open(self, env, mode):
        self.context = listener(self.pool, env, control=self)
        await self.context.__aenter__()
        if self.dispatcher:
            self.dispatcher.mode = mode

    async def close(self):
        if self.context:
            ctx, self.context = self.context, None
            await ctx.__aexit__(None, None, None)
        for sid in list(self.sessions):
            await self._deactivate_session(sid)
        if self.hub is not None:
            await self.hub.stop()

    def parent(self, ref):
        row = self.pool.store.get_session(ref.session_id)
        if not row or row["profile"] != ref.profile or is_muse_profile(ref.profile):
            raise HTTPException(404, "session")
        return row

    def members(self, sid):
        return self.pool.store.get_meta("collab_members:" + sid, {})

    def choices(self, ref):
        local = [{"name": p["name"], "engine": p["backend"], "busy": bool(p["busy_count"])}
                for p in self.pool.get_profiles_info() if p["name"] != ref.profile
                and p["backend"] in ("agy", "codex") and p["logged_in"]]

        return local + (self.remote.choices(ref) if self.remote else [])

    def current(self, ref):
        if self.fixed:
            d = self.dispatcher
            return d if d and d.parent["session_id"] == ref.session_id and d.parent["profile"] == ref.profile else None
        entry = self.sessions.get(ref.session_id)
        if entry and entry[0].parent["profile"] == ref.profile:
            return entry[0]
        return None

    @staticmethod
    def _links(db, ref, root):
        # Browser navigation only. Never send instructions, paths or results to siblings.
        rows = db.execute("""
            SELECT t.parent, t.task_id, t.agent, s.session_id, t.status,
                   EXISTS(SELECT 1 FROM collaboration_remote m WHERE m.task_id=t.task_id) AS remote, t.created, t.updated,
                   json_extract(t.payload, '$.title') AS title,
                   json_extract(t.payload, '$.project') AS project,
                   json_extract(t.payload, '$.group_id') AS group_id,
                   json_extract(t.payload, '$.group_title') AS group_title,
                   EXISTS(SELECT 1 FROM collaboration_revisions r WHERE r.task_id=t.task_id) AS revised
            FROM collaboration_tasks t JOIN sessions p ON p.session_id=t.parent
            LEFT JOIN sessions s ON s.session_id=t.child
            WHERE t.parent=? OR p.profile=?
            ORDER BY (t.parent=?) DESC, (t.child=?) DESC, t.created DESC LIMIT 200
        """, (root, ref.profile, root, ref.session_id))
        return [dict(row) for row in rows]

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
            links = self._links(history.db, ref, parent["session_id"] if parent else ref.session_id)
            if not compact:
                for task in tasks:
                    task["remote"] = bool(task.get("device_id") and task["device_id"] != "local")
                    tid = task["task_id"]
                    prior = history.history(tid)
                    task["revisions"] = len(prior)
                    if task["status"] == "approval":
                        original = history.original(tid)
                        task["instruction"] = (prior[-1] if prior else original)["instruction"]
                        task["allowed_paths"] = original["allowed_paths"]
                        task["criteria"] = original["acceptance_criteria"]
            else:
                tasks = [
                    {k: t[k] for k in ("task_id", "session_id", "status", "title", "agent", "model",
                                       "project", "group_id", "group_title") if k in t}
                    for t in tasks
                ]
            choices = [] if compact else self.choices(ref)
            if choices:
                projects = [row[0] for row in history.db.execute(
                    "SELECT workdir FROM sessions WHERE workdir<>'' GROUP BY workdir ORDER BY MAX(updated_at) DESC LIMIT 200"
                )]
                for choice in choices:
                    choice["reuse"] = True
                    if "device_id" in choice:
                        continue
                    choice["projects"] = projects
                    choice["models"] = Dispatcher.profile_models(self.pool, choice["name"], choice["engine"])[0]
            members = self.members(ref.session_id)
            for task in tasks:
                name = task["agent"].split("/", 1)[-1]
                task["member_name"] = members.get(name, {}).get("name", "")
            return dict(mode=d.mode if d and d.expires > time.time() else "off",
                        strategy=strategy_for(d),
                        owner=bool(d), fixed=self.fixed,
                        other=bool(self.fixed and self.dispatcher and not d),
                        active_sessions=1 if (self.fixed and self.dispatcher) else len(self.sessions),
                        parent=parent, child=bool(link), tasks=tasks, links=links,
                        expires=d.expires if d else None, agents=sorted(d.allowed) if d else [],
                        template={} if compact else self.pool.store.get_meta("collab_template:" + ref.profile, {}),
                        members={} if compact else members, choices=choices)
        finally:
            if not d:
                history.db.close()

    async def configure(self, body):
        row = self.parent(body)
        if self.fixed:
            raise HTTPException(409, "fixed")
        current = self.current(body)
        if current and current.own_jobs():
            raise HTTPException(409, "busy")
        if body.mode == "off":
            await self._deactivate_session(body.session_id)
            self._persist_entry(body.session_id, None)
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
        empty_codex = codex and not self.pool.store.count_items(body.session_id)
        if empty_codex and not (rt and rt.loaded_in_acp):
            raise HTTPException(409, "empty")
        catalog = self.pool.store.get_meta("collab_catalog:" + body.session_id, {})
        members = configure_members(body, self.members(body.session_id), catalog)
        if (allowed & set(catalog)) - set(members):
            raise HTTPException(422, "device")
        saved = dict(body.model_dump(exclude={"members"}), expires=int(time.time()) + 86400)
        if current and current.expires > time.time():
            saved["expires"] = current.expires
            if "strategy" not in body.model_fields_set:
                saved["strategy"] = strategy_for(current)
            current.strategy = saved["strategy"]
            current.mode = body.mode
            current.allowed = allowed
        else:
            await self._deactivate_session(body.session_id)
            activated = await self._activate_session(row, body.mode, allowed, saved["expires"], body.strategy)
            if not activated:
                raise HTTPException(503, "unavailable")
            _, active_manager, binding = activated
            if codex and rt and rt.loaded_in_acp:
                try:
                    async with active_manager._session_lock:
                        if rt.is_busy:
                            raise RuntimeError("busy")
                        if empty_codex:
                            # Persist the rollout before detaching, without creating a user turn.
                            await active_manager._send_request(
                                "thread/name/set", {"threadId": body.session_id, "name": row["title"] or "新会话"},
                                timeout=5,
                            )
                        await active_manager._send_request("thread/unsubscribe", {"threadId": body.session_id}, timeout=5)
                        rt.loaded_in_acp = False
                        await active_manager._load_or_resume_session(body.session_id, row["workdir"])
                        if not binding.ready:
                            raise RuntimeError("resume failed")
                        rt.loaded_in_acp = True
                except Exception:
                    await self._deactivate_session(body.session_id)
                    raise HTTPException(503, "resume") from None
        self.pool.store.set_meta("collab_members:" + body.session_id, members)
        self.current(body).members = members
        self._persist_entry(body.session_id, saved)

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
    from .remote import Remote
    service = Control(pool)
    service.remote = Remote(app, service)
    app.state.collaboration = service
    try:
        await service.start()
        yield
    finally:
        await service.remote.close()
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
            if body.action == "accept" and service.current(body):
                from .remote import accept_remote
                return await accept_remote(service.current(body), tid)
            return service.act(body, tid)

    from .views import mount
    mount(api, Selection)
    return api
