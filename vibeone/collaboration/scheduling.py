"""Coordinate declared writes within one parent workspace; this is not a sandbox."""
import asyncio
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import HTTPException


def write_roots(workdir, paths):
    base = Path(workdir).resolve()
    roots = set()
    for pattern in paths:
        if (not pattern.strip() or pattern.startswith(("/", "~")) or "\\" in pattern
                or ".." in pattern.split("/") or "\x00" in pattern):
            raise HTTPException(422, "Expected project-relative paths")
        # Arbitrary globs lock the whole directory before the first wildcard.
        prefix = base
        for part in Path(pattern).parts:
            if any(c in part for c in "*?[{"):
                break
            prefix /= part
        try:
            parts = prefix.resolve().relative_to(base).parts
        except (ValueError, OSError, RuntimeError):
            raise HTTPException(422, "Path escapes the workspace or cannot be resolved")
        roots.add(tuple(unicodedata.normalize("NFC", p).casefold() for p in parts))
    return roots


def overlaps(left, right):
    return any(a[:len(b)] == b or b[:len(a)] == a for a in left for b in right)


@dataclass
class Job:
    profile: str
    roots: set
    parent: str = ""
    workdir: str = ""
    context: str = ""
    model: str = ""
    device_id: str = "local"
    remote: dict = None
    workspace_id: str = ""
    access: str = "write"
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    worker: asyncio.Task = None
    active: bool = False
    approval: asyncio.Event = None


class Schedule:
    def __init__(self, limit=2):
        self.limit = limit
        self.jobs = {}
        self.changed = asyncio.Event()

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()

    def busy(self, profile):
        return any(j.profile == profile for j in self.jobs.values())

    @staticmethod
    def absolute(job):
        prefix = tuple(unicodedata.normalize("NFC", p).casefold() for p in Path(job.workdir).parts)
        return {prefix + root for root in job.roots}

    def eligible(self, job):
        if sum(j.active for j in self.jobs.values()) >= self.limit:
            return False
        if any(j.active and j.profile == job.profile for j in self.jobs.values()):
            return False
        # A later disjoint task can pass a queued one, but never a conflicting writer.
        for other in self.jobs.values():
            if other is job:
                break
            if other.device_id == job.device_id and overlaps(self.absolute(other), self.absolute(job)):
                return False
        return True

    async def acquire(self, job):
        while not job.stop.is_set():
            if self.eligible(job):
                job.active = True
                return True
            await self.changed.wait()
        return False

    def release(self, tid):
        self.jobs.pop(tid)
        self.notify()
