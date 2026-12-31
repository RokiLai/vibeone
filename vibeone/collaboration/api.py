"""Session-scoped delegation API. Never mount these routes on the public ASGI app."""
import asyncio
import hashlib
import hmac
import time
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field, StrictStr

from .. import quota
from .dispatch import Dispatcher


class Assignment(BaseModel):
    workspace_id: Optional[StrictStr] = Field(default=None, min_length=1, max_length=128)
    agent: StrictStr = Field(min_length=1, max_length=128)
    title: StrictStr = Field(min_length=1, max_length=160)
    instruction: StrictStr = Field(min_length=1, max_length=16000)
    model: Optional[StrictStr] = Field(default=None, min_length=1, max_length=128)
    project: Optional[StrictStr] = Field(default=None, min_length=1, max_length=120)
    group_id: Optional[StrictStr] = Field(default=None, min_length=1, max_length=64)
    group_title: Optional[StrictStr] = Field(default=None, min_length=1, max_length=120)
    depends_on: List[StrictStr] = Field(default_factory=list, max_length=32)
    allowed_paths: List[StrictStr] = Field(default_factory=list)
    acceptance_criteria: List[StrictStr] = Field(default_factory=list)
    timeout_seconds: int = Field(default=1800, ge=1, le=7200, strict=True)

    class Config:
        extra = "forbid"


class WaitRequest(BaseModel):
    task_ids: List[StrictStr]
    mode: Literal["any", "all"] = "all"
    timeout: int = Field(default=60, ge=0, le=300, strict=True)

    class Config:
        extra = "forbid"


class Feedback(BaseModel):
    instruction: StrictStr = Field(min_length=1, max_length=16000)

    class Config:
        extra = "forbid"


def _validate_parent(dispatcher):
    parent = dispatcher.parent
    current = dispatcher.pool.store.get_session(parent["session_id"])
    if (not current or dispatcher.tasks.is_child()
            or any(current[k] != parent[k] for k in ("profile", "workdir"))
            or not Path(parent["workdir"]).is_dir()):
        raise HTTPException(403, "Invalid parent session")


def _mount_routes(authorize):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, dependencies=[Depends(authorize)])

    @app.get("/v1/agents")
    async def agents(request: Request):
        return request.state.dispatcher.agents()

    @app.get("/v1/agents/{profile}")
    async def agent(request: Request, profile: str, usage: bool = False):
        info = request.state.dispatcher.target("local/" + profile)
        if usage and info["node_id"] == "local" and info["engine"] == "antigravity" and info["status"] == "idle":
            try:
                data = await asyncio.to_thread(quota._fetch_quota_sync, profile)
                info["quota"] = data["summary"]
            except (ValueError, RuntimeError, OSError):
                info["quota"] = None
        return info

    @app.post("/v1/tasks", status_code=202)
    async def create(request: Request, body: Assignment, idempotency_key: str = Header(...)):
        return request.state.dispatcher.submit(idempotency_key, dict(body))

    @app.get("/v1/tasks")
    async def tasks(request: Request):
        return list(request.state.dispatcher.tasks.read())

    @app.post("/v1/tasks/wait")
    async def wait(body: WaitRequest, request: Request):
        result = await request.state.dispatcher.wait(body, request.state.expires)
        await authorize(request)
        return result

    @app.get("/v1/tasks/{tid}")
    @app.get("/v1/tasks/{tid}/result")
    async def task(request: Request, tid: str):
        return request.state.dispatcher.get(tid)

    @app.post("/v1/tasks/{tid}/messages", status_code=202)
    async def revise(request: Request, tid: str, body: Feedback, idempotency_key: str = Header(...)):
        return request.state.dispatcher.revise(tid, idempotency_key, body.instruction)

    @app.post("/v1/tasks/{tid}/cancel")
    async def cancel(request: Request, tid: str):
        return request.state.dispatcher.cancel(tid)

    @app.post("/v1/tasks/{tid}/accept")
    async def accept(request: Request, tid: str):
        from .remote import accept_remote
        return await accept_remote(request.state.dispatcher, tid)

    @app.get("/v1/tasks/{tid}/details")
    async def details(request: Request, tid: str):
        dispatcher = request.state.dispatcher
        current = dispatcher.get(tid)
        revisions = [{k: r[k] for k in (
            "instruction", "prior_status", "prior_summary", "truncated", "created"
        )} for r in dispatcher.tasks.history(tid)]
        return {"task": current, "revisions": revisions}

    return app


def build_app(dispatcher, digest, expires, manager=None):
    async def authorize(request: Request):
        header = request.headers.get("authorization", "")
        value = hashlib.sha256(header[7:].encode()).hexdigest()
        binding = getattr(manager, "_delegation_binding", None)
        if (not header.startswith("Bearer ") or not header[7:] or time.time() >= expires
                or not (hmac.compare_digest(value, digest)
                        or (binding and binding.authorized(manager, value)))):
            raise HTTPException(401, "Invalid or expired delegation credential")
        _validate_parent(dispatcher)
        request.state.dispatcher = dispatcher
        request.state.expires = expires

    return _mount_routes(authorize)


def build_hub_app(resolve):
    async def authorize(request: Request):
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer ") or not header[7:]:
            raise HTTPException(401, "Invalid or expired delegation credential")
        value = hashlib.sha256(header[7:].encode()).hexdigest()
        found = resolve(value)
        if not found:
            raise HTTPException(401, "Invalid or expired delegation credential")
        dispatcher, expires = found
        if time.time() >= expires:
            raise HTTPException(401, "Invalid or expired delegation credential")
        _validate_parent(dispatcher)
        request.state.dispatcher = dispatcher
        request.state.expires = expires

    return _mount_routes(authorize)
