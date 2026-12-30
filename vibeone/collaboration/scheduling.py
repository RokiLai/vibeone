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

    def eligible(self, job):
        if sum(j.active for j in self.jobs.values()) >= self.limit:
            return False
        # A later disjoint task can pass a queued one, but never a conflicting writer.
        for other in self.jobs.values():
            if other is job:
                break
            if overlaps(other.roots, job.roots):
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
