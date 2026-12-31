"""A receiving Host exports only explicitly shared project/agent pairs."""
import asyncio
import hashlib
import time
import uuid

from fastapi import HTTPException

from .api import Assignment
from .dispatch import Dispatcher
from .workspaces import options, remote_options, workspace
from .transport import PeerTransport
from .views import message_page


class Remote:
    def __init__(self, app, control):
        self.control = control
        self.store = control.pool.store
        self.transport = PeerTransport(app, self.handle)
        self.workers = {}

    async def close(self):
        for worker in self.workers.values():
            await worker.close()

    def grants(self, local):
        return self.store.get_meta("collab_exports:" + local, {})

    async def share(self, ref, peer_id, enable, access="write"):
        row = self.control.parent(ref)
        if self.control.view(ref, compact=True)["child"]:
            raise HTTPException(403, "child")
        _, binding = self.transport.identity()
        local = binding["binding_id"]
        grants = self.grants(local)
        key = peer_id + ":" + ref.session_id
        if enable:
            peers = await self.transport.request()
            peer = next((p for p in peers if p["binding_id"] == peer_id), None)
            if not peer:
                raise HTTPException(403, "device")
            grants = self.grants(local)
            grants[key] = dict(id=uuid.uuid4().hex, source=peer_id, public=peer["host_pubkey"],
                               session=ref.session_id, profile=ref.profile, access=access, workdir=workspace(row["workdir"]),
                               expires=time.time() + 86400)
        else:
            grants.pop(key, None)
        self.store.set_meta("collab_exports:" + local, grants)
        for owner, worker in list(self.workers.items()):
            if not worker.valid_grant():
                self.workers.pop(owner)
                await worker.close()

    def valid(self, local, grant):
        row = self.store.get_session(grant["session"])
        try:
            current = workspace(row["workdir"]) if row else None
        except HTTPException:
            return False
        return bool(row and row["profile"] == grant["profile"] and grant["session"] not in self.store.get_meta("archived_sessions", {})
                    and grant["expires"] > time.time() and grant in self.grants(local).values()
                    and current == grant["workdir"])

    def catalog(self, local, peer):
        return [g for g in self.grants(local).values()
                if g["source"] == peer["binding_id"] and g["public"] == peer["host_pubkey"]
                and self.valid(local, g)]

    def handle(self, local, peer, data):
        try:
            grants = self.catalog(local, peer)
            if data["op"] == "list":
                profiles = {p["name"]: p for p in self.control.pool.get_profiles_info()
                            if p["logged_in"] and p["backend"] in ("agy", "codex")}
                return [dict(grant=g["id"], access=g.get("access", "write"), workdir=g["workdir"], profile=g["profile"],
                             engine=profiles[g["profile"]]["backend"],
                             models=Dispatcher.profile_models(self.control.pool, g["profile"],
                                                              profiles[g["profile"]]["backend"])[0])
                        for g in grants if g["profile"] in profiles]
            grant = next(g for g in grants if g["id"] == data["grant"])
            return self.execute(local, grant, data)
        except HTTPException as exc:
            return dict(error=exc.status_code)
        except (StopIteration, KeyError, ValueError, TypeError):
            return dict(error=403)

    def execute(self, local, grant, data):
        profile = grant["profile"]
        owner = "inbound-" + hashlib.sha256((grant["id"] + ":" + data["parent"]).encode()).hexdigest()
        if owner not in self.workers:
            parent = dict(session_id=owner, profile="", workdir=grant["workdir"])
            worker = Dispatcher(self.control.pool, parent, {profile}, schedule=self.control.schedule)
            worker.valid_grant = lambda: self.valid(local, grant)
            worker.expires = grant["expires"]
            self.workers[owner] = worker
        worker = self.workers[owner]
        key = data["task"]
        if data["op"] == "submit":
            body = Assignment(**data["body"]).model_dump()
            body["agent"] = "local/" + profile
            # The grant is the only authority on the receiving Host.
            body.pop("workspace_id", None)
            if grant.get("access") == "read" and body["allowed_paths"]:
                raise HTTPException(403, "readonly")
            worker.members = {profile: dict(name=profile, role="", workdir=grant["workdir"], model="",
                                            access=grant.get("access", "write"),
                                            context=data["context"], reuse=bool(data["context"]))}
            return worker.submit(key, body)
        found = worker.tasks.find(key)
        if not found:
            return dict(error=404)
        tid = found["task_id"]
        if data["op"] == "cancel":
            return worker.cancel(tid)
        if data["op"] == "accept":
            return worker.accept(tid)
        if data["op"] == "revise":
            worker.members.setdefault(profile, dict(name=profile, role="", model="", workdir=grant["workdir"],
                                                    access=grant.get("access", "write"), reuse=False))
            return worker.revise(tid, data["key"], data["instruction"])
        task = worker.get(tid)
        if data["op"] == "items" and task["session_id"]:
            mgr = self.control.pool.get_manager(profile)
            return message_page(mgr, task, int(data.get("end", -1)))
        return task

    async def discover(self, ref):
        self.control.parent(ref)
        _, binding = self.transport.identity()
        local = binding["binding_id"]
        peers = await self.transport.request()

        async def options(peer):
            if not peer["online"]:
                return []
            try:
                rows = await self.transport.request(peer, op="list")
                return [dict(row, peer=peer, local=local) for row in rows] if isinstance(rows, list) else []
            except ConnectionError:
                return []
        groups = await asyncio.gather(*(options(peer) for peer in peers))
        # Retain the selected member key across upgrades from per-grant catalogs.
        previous = {}
        for key, member in self.control.members(ref.session_id).items():
            target = member.get("target")
            if target:
                previous[(target["peer"]["binding_id"], target["profile"])] = key
        entries = {}
        for group in groups:
            for row in group:
                identity = row["peer"]["binding_id"] + "/" + row["profile"]
                name = "peer-" + hashlib.sha256(identity.encode()).hexdigest()[:32]
                name = previous.get((row["peer"]["binding_id"], row["profile"]), name)
                entry = entries.setdefault(name, dict(row, workspaces=[]))
                if any(w["workdir"] == row["workdir"] for w in entry["workspaces"]):
                    continue
                entry["workspaces"].append(dict(id=row["grant"], workdir=row["workdir"],
                                                access=row.get("access", "write")))
        for entry in entries.values():
            if len(entry["workspaces"]) > 1:
                entry["workdir"] = ""
        self.store.set_meta("collab_catalog:" + ref.session_id, entries)
        grants = self.grants(local)
        return dict(devices=[dict(id=p["binding_id"], name=p["name"], online=p["online"],
                                  access=grants.get(p["binding_id"] + ":" + ref.session_id, {}).get("access", "write"),
                                  shared=grants.get(p["binding_id"] + ":" + ref.session_id, {}).get(
                                      "expires", 0) > time.time()) for p in peers],
                    choices=self.choices(ref))

    def choices(self, ref):
        entries = self.store.get_meta("collab_catalog:" + ref.session_id, {})
        return [dict(name=k, engine=v["engine"], models=v["models"], busy=False,
                     device_id=v["peer"]["binding_id"], workdir=v["workdir"],
                     workspaces=remote_options(v), label=" · ".join((v["peer"]["name"], v["profile"])))
                for k, v in entries.items()]

    async def call(self, target, tid, parent, op, **data):
        _, binding = self.transport.identity()
        if target["local"] != binding["binding_id"]:
            raise ConnectionError("Binding changed")
        return await self.transport.request(target["peer"], op=op, grant=target["grant"],
                                            task=tid, parent=parent, **data)


def remote_agents(dispatcher, include_reservations):
    for name in dispatcher.allowed:
        member = dispatcher.members.get(name, {})
        if not member.get("target"):
            continue
        target = member["target"]
        busy = include_reservations and dispatcher.schedule.busy(name)
        yield dict(id="local/" + name, profile=name, node_id=member["device_id"],
                   name=member["name"], role=member["role"], workdir=member["workdir"],
                   workspaces=options(member, dispatcher.parent_dir),
                   engine="codex" if target["engine"] == "codex" else "antigravity",
                   models=target["models"], default_model=member["model"],
                   status="busy" if busy else "idle", delegation_enabled=not busy)


async def monitor(dispatcher, tid, job, body, op):
    """On an ambiguous delivery only query the original task. Never replay the prompt."""
    tasks = dispatcher.tasks
    parent = dispatcher.parent["session_id"]
    target = tasks.destination(tid)
    args = {}
    if op == "submit":
        args = dict(body={k: v for k, v in body.items() if k not in ("depends_on", "workspace_id")}, context=job.context)
    elif op == "revise":
        revision = tasks.history(tid)[-1]
        args = dict(instruction=revision["instruction"], key=revision["request_key"])
    while True:
        if time.time() >= dispatcher.expires:
            tasks.update(tid, "cancelling" if job.stop.is_set() else "disconnected")
            return
        try:
            reply = await dispatcher.remote.call(target, tid, parent, op, **args)
            if "error" in reply:
                tasks.update(tid, "interrupted" if op == "status" else "failed")
                return
            if reply.get("session_id"):
                tasks.record_remote_child(tid, reply["session_id"])
            status = reply["status"]
            if status in ("queued", "running") and job.stop.is_set():
                status = "cancelling"
            elif status == "queued":
                status = "running"
            tasks.update(tid, status, summary=reply.get("summary") or "")
            if status not in ("queued", "running", "cancelling"):
                return
        except ConnectionError:
            tasks.update(tid, "cancelling" if job.stop.is_set() else "disconnected")
        if not job.stop.is_set():
            try:
                await asyncio.wait_for(job.stop.wait(), 3)
            except asyncio.TimeoutError:
                pass
        else:
            await asyncio.sleep(2)
        op, args = ("cancel" if job.stop.is_set() else "status"), {}


async def accept_remote(dispatcher, tid):
    target = dispatcher.tasks.destination(tid)
    if target and dispatcher.get(tid)["status"] == "submitted":
        try:
            result = await dispatcher.remote.call(target, tid, dispatcher.parent["session_id"], "accept")
        except ConnectionError:
            raise HTTPException(503, "device") from None
        if result.get("status") != "completed":
            raise HTTPException(409, "device")
    return dispatcher.accept(tid)
