"""User-selected execution targets. Assignment payloads cannot select arbitrary directories."""
import uuid
from typing import List

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictStr


from .workspaces import Access, Grant, remote_options, workspace


class Member(BaseModel):
    access: Access = "write"
    workspaces: List[Grant] = Field(default_factory=list, max_length=200)
    name: StrictStr = Field(default="", max_length=100)
    role: StrictStr = Field(default="", max_length=500)
    model: StrictStr = Field(default="", max_length=128)
    workdir: StrictStr = Field(default="", max_length=4096)
    device_id: StrictStr = Field(default="local", max_length=128)
    reuse: bool = True
    reset: bool = False


def configure_members(body, previous, catalog=None):
    if body.members is None:
        return {k: v for k, v in previous.items() if k in body.agents}
    if set(body.members) - set(body.agents):
        raise HTTPException(422, "accounts")
    result = {}
    for profile, member in body.members.items():
        row = member.model_dump(exclude={"reset"})
        target = (catalog or {}).get(profile)
        if target:
            choices = remote_options(target)
            selected = row["workdir"] or (choices[0]["workdir"] if len(choices) == 1 else "")
            if selected and selected not in {item["workdir"] for item in choices}:
                raise HTTPException(403, "workdir")
            row.update(target=target, device_id=target["peer"]["binding_id"], workdir=selected,
                       workspaces=[], access=next((o["access"] for o in choices if o["workdir"] == selected), "read"))
        elif row["device_id"] != "local" or profile.startswith("peer-"):
            raise HTTPException(422, "device")
        else:
            if row["workdir"]:
                row["workdir"] = workspace(row["workdir"])
            seen = set()
            for grant in row["workspaces"]:
                path = workspace(grant["workdir"])
                if path in seen:
                    raise HTTPException(422, "workdir")
                seen.add(path)
                grant["workdir"] = path
        old = previous.get(profile, {})
        changed = any(old.get(k) != row[k] for k in ("device_id", "role", "reuse"))
        row["context"] = uuid.uuid4().hex if changed or member.reset else old["context"]
        result[profile] = row
    return result
