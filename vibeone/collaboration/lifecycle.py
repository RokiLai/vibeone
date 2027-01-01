"""Sidebar lifecycle changes never touch a project's filesystem."""
import time

from fastapi import HTTPException


def mark_children(store, parents, archived):
    mark_selected_children(store, parents, archived, None)


def mark_selected_children(store, parents, archived, exempt):
    if not hasattr(store, "_conn") or not parents:
        return
    db = store._conn
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='collaboration_tasks'").fetchone():
        return
    records = store.get_meta("archived_sessions", {})
    if isinstance(records, list):
        records = dict.fromkeys(records, 0)
    linked = store.get_meta("collab_auto_archived", {})
    for parent in parents:
        rows = db.execute("SELECT DISTINCT child FROM collaboration_tasks WHERE parent=? AND child IS NOT NULL",
                          (parent,))
        for (child,) in rows:
            if exempt and exempt(child):
                continue
            if archived and child not in records:
                records[child] = time.time()
                linked[child] = records[child]
            elif not archived and child in linked:
                if records.get(child) == linked[child]:
                    records.pop(child, None)
                linked.pop(child)
    store.set_meta("archived_sessions", records)
    store.set_meta("collab_auto_archived", linked)


def detach(service, history, tid):
    row = next(history.read(tid), None)
    if not row or not row["session_id"]:
        raise HTTPException(404, "child")
    sid = row["session_id"]
    if any(job.parent == history.parent for job in service.schedule.jobs.values()):
        raise HTTPException(409, "busy")
    with history.db:
        if history.db.execute("""SELECT 1 FROM collaboration_tasks WHERE child=?
                                AND status NOT IN ('completed','cancelled','failed','timed_out','interrupted')""",
                              (sid,)).fetchone():
            raise HTTPException(409, "busy")
        history.db.execute("UPDATE collaboration_tasks SET child=NULL WHERE child=? AND parent=?",
                           (sid, history.parent))
    return {"session_id": sid}
