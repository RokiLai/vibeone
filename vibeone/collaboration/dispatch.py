"""Resource reservations and session-bound assignment lifecycle."""
import asyncio
import json
import logging
import re
import time
from pathlib import Path

from fastapi import HTTPException

from . import engine
from .workspaces import options, resolve, same_destination, workspace
from .scheduling import Job, Schedule, write_roots
from .store import TaskStore

logger = logging.getLogger(__name__)

_STAGE_PREFIX_RE = re.compile(
    r"^\s*[\[(【（]?\s*(?:P\s?|Phase\s*|阶段\s*)(\d+[A-Za-z]?)\s*[\]\)】）]?(?=[\s:：·\-–—.、]|$)",
    re.IGNORECASE,
)


def _ensure_group_metadata(body):
    if body.get("group_id") or body.get("group_title"):
        return
    title = " ".join(body["title"].split())
    match = _STAGE_PREFIX_RE.match(title)
    if match:
        body["group_id"] = "P" + match.group(1).upper()
        return
    body["group_title"] = (title[:39].rstrip() + "…") if len(title) > 40 else title


def scope_context(base_context, body):
    """Derive a structured project+group scoped reuse key from a member context."""
    if not base_context:
        return ""
    project = body.get("project") or ""
    if body.get("group_id"):
        group = ["id", body["group_id"]]
    else:
        group = ["title", body.get("group_title") or ""]
    return json.dumps(
        {"v": 1, "context": base_context, "project": project, "group": group},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def check_key(key):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", key):
        raise HTTPException(422, "Invalid idempotency key")


class Dispatcher:
    def __init__(self, pool, parent, allowed, schedule=None):
        self.pool = pool
        self.parent = parent
        self.parent_dir = str(Path(parent["workdir"]).expanduser().resolve())
        self.allowed = allowed
        self.members = {}
        self.remote = self.valid_grant = None
        self.tasks = TaskStore(pool.store.db_path, parent["session_id"])
        self.schedule = schedule if schedule is not None else Schedule()
        self.mode = "requested"
        self.expires = float("inf")

    def own_jobs(self):
        sid = self.parent["session_id"]
        return {tid: job for tid, job in self.schedule.jobs.items() if job.parent == sid}

    @staticmethod
    def profile_models(pool, name, backend):
        raw_models = []
        default_model = None
        managers = getattr(pool, "_managers", None)
        mgr = managers.get(name) if isinstance(managers, dict) else None
        if mgr is not None:
            avail = getattr(mgr, "available_models", None)
            if isinstance(avail, list) and avail:
                raw_models = avail
            cur = getattr(mgr, "current_model", None)
            if isinstance(cur, str) and cur.strip():
                default_model = cur.strip()
        store = getattr(pool, "store", None)
        if not raw_models and store is not None and hasattr(store, "get_meta"):
            if backend == "agy":
                cache = store.get_meta("profile_models_cache", {})
                if isinstance(cache, dict) and isinstance(cache.get(name), list):
                    raw_models = cache[name]
            elif backend == "codex":
                cache = store.get_meta("codex_account_cache", {})
                if isinstance(cache, dict):
                    for entry in cache.values():
                        if isinstance(entry, dict) and isinstance(entry.get("available_models"), list):
                            raw_models = entry["available_models"]
                            break
        if not default_model and store is not None and hasattr(store, "get_meta"):
            if backend == "codex":
                pref = store.get_meta("codex_preferred_model")
                if isinstance(pref, str) and pref.strip():
                    default_model = pref.strip()
            else:
                prefs = store.get_meta("profile_preferred_models", {})
                pref = prefs.get(name) if isinstance(prefs, dict) else None
                if not pref:
                    pref = store.get_meta("preferred_model")
                if isinstance(pref, str) and pref.strip():
                    default_model = pref.strip()
        models = []
        for m in raw_models[:32]:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("modelId") or m.get("id") or "").strip()
            if not mid:
                continue
            label = str(m.get("name") or mid).strip()
            models.append({"id": mid, "name": label})
        return models, default_model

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
            models, default_model = self.profile_models(self.pool, name, p["backend"])
            row = {"id": "local/" + name, "node_id": "local", "profile": name,
                   "engine": "codex" if p["backend"] == "codex" else "antigravity",
                   "status": status, "delegation_enabled": status == "idle"}
            member = self.members.get(name, {})
            if member:
                row.update({k: member[k] for k in ("name", "role", "workdir")})
                default_model = member["model"] or default_model
            row["workspaces"] = options(member, self.parent_dir)
            row["workdir"] = member.get("workdir") or self.parent_dir
            if models:
                row["models"] = models
            if default_model:
                row["default_model"] = default_model
            rows.append(row)
        if self.remote:
            from .remote import remote_agents
            rows.extend(remote_agents(self, include_reservations))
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
        member = self.members.get(target["profile"], {})
        selected, remote = resolve(member, self.parent_dir, body.get("workspace_id"), body["allowed_paths"])
        cwd = selected["workdir"]
        if not body.get("model") and member.get("model"):
            body["model"] = member["model"]
        if body.get("model") is not None:
            req_model = str(body["model"]).strip()
            if not req_model:
                raise HTTPException(422, "Empty model")
            if target.get("models"):
                resolved = engine.resolve_model_id(target["models"], req_model)
                if resolved is None:
                    raise HTTPException(422, "Unsupported model for agent")
                body["model"] = resolved
            else:
                body["model"] = req_model
        raw_context = member.get("context", "") if member.get("reuse") else ""
        context = raw_context if remote else scope_context(raw_context, body)
        return Job(
            target["profile"],
            set() if remote else write_roots(cwd, body["allowed_paths"]),
            remote=remote, device_id=target["node_id"],
            workspace_id=selected["id"], access=selected["access"],
            parent=self.parent["session_id"],
            workdir=cwd, model=body.get("model") or "",
            context=context,
        )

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
        for field in ("project", "group_id", "group_title"):
            if body.get(field) is not None:
                cleaned = body[field].strip()
                if not cleaned:
                    raise HTTPException(422, f"Empty {field}")
                body[field] = cleaned
        _ensure_group_metadata(body)
        payload = json.dumps(body, sort_keys=True)
        if len(payload) > 131072:
            raise HTTPException(413, "Task too large")
        old = self.tasks.find(key)
        if old:
            if old["payload"] != payload:
                raise HTTPException(409, "Idempotency key already used")
            return self.get(old["task_id"])
        for prerequisite in body.get("depends_on", []):
            if self.get(prerequisite)["status"] != "completed":
                raise HTTPException(409, "Prerequisite not accepted")
        job = self.reserve(body)
        child = (self.tasks.reusable(body["agent"], job.context, job.workdir, job.device_id, job.access)
                 if job.context and not job.remote else None)
        if child and (not self.pool.store.get_session(child)
                      or child in self.pool.store.get_meta("archived_sessions", {})):
            child = None
        tid = self.tasks.create(key, payload, body["agent"], job)
        return self.launch(tid, job, body, child)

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
        if (len(history) >= 2 or not (current["session_id"] or self.tasks.destination(tid))
                or current["status"] not in ("submitted", "failed")):
            raise HTTPException(409, "Task cannot be revised")
        body = self.tasks.original(tid)
        body["instruction"] = instruction
        if current.get("workspace_id"):
            body["workspace_id"] = current["workspace_id"]
        job = self.reserve(body)
        if (current.get("workdir", job.workdir) != job.workdir
                or current.get("access", job.access) != job.access
                or not same_destination(self.tasks.destination(tid), job.remote)):
            raise HTTPException(409, "Workspace changed")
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
        if self.valid_grant:
            parent = self.parent if self.valid_grant() else None
        else:
            parent = self.pool.store.get_session(self.parent["session_id"])
        if (not parent or parent["profile"] != self.parent["profile"]
                or parent["workdir"] != self.parent["workdir"]
                or workspace(job.workdir) != job.workdir
                or write_roots(job.workdir, body["allowed_paths"]) != job.roots):
            raise RuntimeError("Workspace or ownership changed")

    def recover_remote(self):
        for tid, profile, device, status in self.tasks.pending_remote():
            job = Job(profile, set(), parent=self.parent["session_id"], device_id=device,
                      remote=self.tasks.destination(tid))
            if status == "cancelling":
                job.stop.set()
            self.schedule.jobs[tid] = job
            job.worker = asyncio.create_task(self.run(tid, job, {}, None, recovering=True))

    async def run(self, tid, job, body, child, recovering=False):
        try:
            if recovering:
                from .remote import monitor
                return await monitor(self, tid, job, body, "cancel" if job.stop.is_set() else "status")
            if job.approval:
                await job.approval.wait()
            if not await self.schedule.acquire(job) or time.time() >= self.expires:
                self.tasks.update(tid, "cancelled")
                return
            if job.remote:
                from .remote import monitor
                op = "revise" if self.tasks.history(tid) else "submit"
                self.tasks.update(tid, "running")
                return await monitor(self, tid, job, body, op)
            cwd = job.workdir
            self.check_workspace(job, body)
            manager, _ = await self.pool.ensure_profile_ready(job.profile)
            if not self.target(body["agent"], False)["delegation_enabled"]:
                raise RuntimeError("Agent became unavailable")
            mode = engine.DEFAULT_DELEGATION_MODE
            if job.access == "read":
                mode = "read-only" if manager.backend == "codex" else "plan"
            if child:
                rt = await engine.resume(manager, child, cwd, mode=mode)
                if body.get("model"):
                    await engine.apply_model(manager, rt, body["model"])
            else:
                rt = await engine.new_session(manager, cwd, body["title"], model=body.get("model"), mode=mode)
            if job.stop.is_set():
                self.tasks.update(tid, "cancelled", child=rt.session_id)
                return
            self.check_workspace(job, body)
            self.tasks.update(tid, "running", child=rt.session_id)
            status, summary = await engine.execute(manager, rt, body, job.stop)
            self.tasks.update(tid, status, summary=summary)
        except asyncio.CancelledError:
            if job.remote and self.get(tid)["status"] in ("running", "disconnected", "cancelling"):
                self.tasks.update(tid, "cancelling" if job.stop.is_set() else "disconnected")
            else:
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
            done = ready(t["status"] not in ("queued", "running", "cancelling", "approval", "disconnected") for t in tasks)
            remaining = end - time.monotonic()
            if done or remaining <= 0:
                return {"tasks": tasks, "timed_out": not done}
            try:
                await asyncio.wait_for(self.schedule.changed.wait(), remaining)
            except asyncio.TimeoutError:
                # Recheck terminal states at the deadline in case completion raced the timer.
                continue

    async def close(self):
        own = self.own_jobs()
        workers = [job.worker for job in own.values() if job.worker is not None]
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        for tid, job in own.items():
            if not job.remote or self.get(tid)["status"] in ("queued", "approval"):
                self.tasks.update(tid, "interrupted")
            if tid in self.schedule.jobs:
                self.schedule.release(tid)
        self.tasks.db.close()
