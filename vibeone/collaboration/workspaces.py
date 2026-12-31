"""Resolve a task against a member's authorized workspaces on the executing device."""
import hashlib
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictStr

Access = Literal["read", "write"]


class Grant(BaseModel):
    workdir: StrictStr = Field(min_length=1, max_length=4096)
    access: Access = "read"


def workspace(value):
    try:
        path = Path(value).expanduser()
        if path.is_absolute() and path.is_dir():
            return str(path.resolve(strict=True))
    except (OSError, RuntimeError, ValueError):
        pass
    raise HTTPException(422, "workdir")


def local_id(path):
    return "ws-" + hashlib.sha256(path.encode()).hexdigest()[:32]


def local_options(member, parent):
    default = member.get("workdir") or parent
    paths = {parent: member.get("access", "write"), default: member.get("access", "write")}
    for grant in member.get("workspaces", []):
        path = grant["workdir"]
        if paths.get(path) != "read":
            paths[path] = grant["access"]
    return [dict(id=local_id(path), workdir=path, access=access, default=path == default)
            for path, access in paths.items()]


def remote_options(target):
    return target.get("workspaces") or [dict(id=target["grant"], workdir=target["workdir"],
                                             access=target.get("access", "write"))]


def options(member, parent):
    target = member.get("target")
    if not target:
        return local_options(member, parent)
    return [dict(row, default=row["workdir"] == member.get("workdir")) for row in remote_options(target)]


def resolve(member, parent, requested, paths):
    choices = options(member, parent)
    if requested is None:
        matches = [o for o in choices if o["default"]]
    else:
        matches = [o for o in choices if o["id"] == requested]
    if len(matches) != 1:
        raise HTTPException(403 if requested else 422, "workspace_id")
    selected = matches[0]
    if selected["access"] == "read" and paths:
        raise HTTPException(403, "readonly")
    remote = member.get("target")
    cwd = selected["workdir"]
    if remote:
        remote = {k: v for k, v in remote.items() if k != "workspaces"}
        remote.update(grant=selected["id"], workdir=cwd, access=selected["access"])
    elif workspace(cwd) != cwd:
        raise HTTPException(403, "workdir")
    return selected, remote


def same_destination(a, b):
    if not a or not b:
        return a == b
    return (a["peer"]["binding_id"] == b["peer"]["binding_id"]
            and all(a[k] == b[k] for k in ("grant", "profile", "workdir", "local")))
