"""Session-scoped delegation API. Never mount these routes on the public ASGI app."""
import asyncio
import hashlib
import hmac
import time
from pathlib import Path
from typing import List, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field, StrictStr

from .. import quota
from .dispatch import Dispatcher


class Assignment(BaseModel):
    agent: StrictStr = Field(min_length=1, max_length=128)
    title: StrictStr = Field(min_length=1, max_length=160)
    instruction: StrictStr = Field(min_length=1, max_length=16000)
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


def build_app(dispatcher, digest, expires, manager=None):
    async def authorize(request: Request):
        header = request.headers.get("authorization", "")
        value = hashlib.sha256(header[7:].encode()).hexdigest()
        binding = getattr(manager, "_delegation_binding", None)
        if (not header.startswith("Bearer ") or not header[7:] or time.time() >= expires
                or not (hmac.compare_digest(value, digest)
                        or (binding and binding.authorized(manager, value)))):
            raise HTTPException(401, "Invalid or expired delegation credential")
        parent = dispatcher.parent
        current = dispatcher.pool.store.get_session(parent["session_id"])
        if (not current or dispatcher.tasks.is_child()
                or any(current[k] != parent[k] for k in ("profile", "workdir"))
                or not Path(parent["workdir"]).is_dir()):
            raise HTTPException(403, "Invalid parent session")

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, dependencies=[Depends(authorize)])

    @app.get("/v1/agents")
    async def agents():
        return dispatcher.agents()

    @app.get("/v1/agents/{profile}")
    async def agent(profile: str, usage: bool = False):
        info = dispatcher.target("local/" + profile)
        if usage and info["engine"] == "antigravity" and info["status"] == "idle":
            try:
                data = await asyncio.to_thread(quota._fetch_quota_sync, profile)
                info["quota"] = data["summary"]
            except (ValueError, RuntimeError, OSError):
                info["quota"] = None
        return info

    @app.post("/v1/tasks", status_code=202)
    async def create(body: Assignment, idempotency_key: str = Header(...)):
        return dispatcher.submit(idempotency_key, dict(body))

    @app.get("/v1/tasks")
    async def tasks():
        return list(dispatcher.tasks.read())

    @app.post("/v1/tasks/wait")
    async def wait(body: WaitRequest, request: Request):
        result = await dispatcher.wait(body, expires)
        await authorize(request)
        return result

    @app.get("/v1/tasks/{tid}")
    @app.get("/v1/tasks/{tid}/result")
    async def task(tid: str):
        return dispatcher.get(tid)

    @app.post("/v1/tasks/{tid}/messages", status_code=202)
    async def revise(tid: str, body: Feedback, idempotency_key: str = Header(...)):
        return dispatcher.revise(tid, idempotency_key, body.instruction)

    @app.post("/v1/tasks/{tid}/cancel")
    async def cancel(tid: str):
        return dispatcher.cancel(tid)

    @app.post("/v1/tasks/{tid}/accept")
    async def accept(tid: str):
        return dispatcher.accept(tid)

    @app.get("/v1/tasks/{tid}/details")
    async def details(tid: str):
        current = dispatcher.get(tid)
        revisions = [{k: r[k] for k in (
            "instruction", "prior_status", "prior_summary", "truncated", "created"
        )} for r in dispatcher.tasks.history(tid)]
        return {"task": current, "revisions": revisions}

    return app
