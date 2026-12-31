"""Browser-only controls for a bound device and read-only task timelines."""
from fastapi import HTTPException, Request

from .store import TaskStore
from .workspaces import Access
from .lifecycle import detach


def message_page(mgr, task, end):
    page = mgr.get_items_page(session_id=task["session_id"], before_offset=end if end >= 0 else None, limit=40)
    return dict(items=page["items"], before=page["items_offset"], status=task["status"])


def mount(api, selection):
    @api.post("/template")
    async def template(request: Request, body: selection):
        service = request.app.state.collaboration
        service.parent(body)
        members = service.members(body.session_id)
        if not members:
            raise HTTPException(409, "accounts")
        fields = ("name", "role", "model", "workdir", "device_id", "reuse", "access", "workspaces")
        saved = {name: {k: row[k] for k in fields if k in row} for name, row in members.items()}
        service.pool.store.set_meta("collab_template:" + body.profile, saved)
        return saved

    @api.get("/devices")
    async def devices(request: Request, profile: str, session_id: str):
        service = request.app.state.collaboration
        try:
            return await service.remote.discover(selection(profile=profile, session_id=session_id))
        except ConnectionError:
            raise HTTPException(503, "device") from None

    @api.post("/devices/{peer_id}")
    async def share(request: Request, peer_id: str, body: selection, enable: bool, access: Access = "write"):
        service = request.app.state.collaboration
        try:
            await service.remote.share(body, peer_id, enable, access)
            return {"ok": True}
        except ConnectionError:
            raise HTTPException(503, "device") from None

    @api.post("/tasks/{tid}/detach")
    async def release(request: Request, tid: str, body: selection):
        service = request.app.state.collaboration
        async with service.lock:
            service.parent(body)
            history = TaskStore(service.pool.store.db_path, body.session_id, recover=False)
            try:
                return detach(service, history, tid)
            finally:
                history.db.close()

    @api.get("/tasks/{tid}/items")
    async def items(request: Request, tid: str, profile: str, session_id: str, end: int = -1):
        service = request.app.state.collaboration
        ref = selection(profile=profile, session_id=session_id)
        service.parent(ref)
        history = TaskStore(service.pool.store.db_path, session_id, recover=False)
        try:
            task = next(history.read(tid), None)
            if not task:
                raise HTTPException(404, "task")
            destination = history.destination(tid)
            if destination:
                try:
                    data = await service.remote.call(destination, tid, session_id, "items",
                                                     **({"end": end} if end >= 0 else {}))
                except ConnectionError:
                    return dict(offline=True, items=[], summary=task["summary"])
                if data.get("error"):
                    raise HTTPException(403, "device")
                return {k: data.get(k) for k in ("items", "before", "status", "summary")}
            sid = task["session_id"]
            if not sid:
                raise HTTPException(409, "pending")
            mgr = service.pool.get_manager(task["agent"].split("/", 1)[-1])
            return message_page(mgr, task, end)
        finally:
            history.db.close()
