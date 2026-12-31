"""Virtual folder of session references, independent of the filesystem tree."""
import json
import sqlite3


def groups(store):
    db = getattr(store, "_conn", None)
    if not isinstance(db, sqlite3.Connection):
        return []
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'collaboration_%'")}
    if "collaboration_tasks" not in tables:
        return []
    remote = "collaboration_remote" in tables
    scope = "collaboration_project_scope" in tables
    remote_join = "LEFT JOIN collaboration_remote r USING(task_id)" if remote else ""
    scope_join = "LEFT JOIN collaboration_project_scope x USING(task_id)" if scope else ""
    rows = db.execute(f"""
        SELECT t.parent,p.profile,p.title,t.task_id,t.child,c.profile,c.workdir,t.status,
               json_extract(t.payload,'$.title'),{ 'r.destination' if remote else 'NULL' },
               { 'x.remote_child' if scope else 'NULL' }
        FROM collaboration_tasks t
        LEFT JOIN sessions p ON p.session_id=t.parent
        LEFT JOIN sessions c ON c.session_id=t.child
        {remote_join} {scope_join}
        WHERE c.session_id IS NOT NULL OR { 'r.destination IS NOT NULL' if remote else '0' }
        ORDER BY t.created DESC,t.task_id
    """)
    archived = set(store.get_meta("archived_sessions", {}))
    hidden = set(store.get_meta("hidden_sessions", []))
    seen, result = set(), {}
    for parent, lead, title, tid, sid, profile, path, status, task, destination, remote_sid in rows:
        if parent in archived or parent in hidden or sid in archived or sid in hidden:
            continue
        if not lead and not parent.startswith("inbound-"):
            continue
        device, name = "local", ""
        if destination:
            target = json.loads(destination)
            peer = target["peer"]
            device, name = peer["binding_id"], peer["name"]
            profile, path = target["profile"], target["workdir"]
            if not remote_sid and status in ("approval", "queued", "cancelled", "failed"):
                continue
        key = (parent, device, profile, remote_sid or sid or tid)
        if key in seen:
            continue
        seen.add(key)
        group = result.setdefault(parent, dict(parent_id=parent, parent_title=title or profile,
                                               parent_profile=lead or "", children=[]))
        group["children"].append(dict(task_id=tid, session_id=sid, profile=profile, device_id=device,
                                      device_name=name, workdir=path, title=task, status=status,
                                      remote=bool(destination)))
    return list(result.values())
