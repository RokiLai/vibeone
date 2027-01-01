"""Per-session calendar retention using the existing directory activity indexes."""
import asyncio
import os
import time
from collections import defaultdict
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta

from . import config, resident_workdirs
from .collaboration.lifecycle import mark_selected_children

KEEP_DAYS = 3
RETRY_DELAY = 60
STATE_KEYS = frozenset({
    resident_workdirs.KEY, "archived_sessions",
    "active_profile", "active_sessions_by_profile", "active_workdirs_by_profile",
    "unread_sessions_by_profile", "session_queues", "hidden_workdirs", "hidden_sessions",
})


def expires_at(stamp):
    """Local midnight after the activity date and two further calendar dates."""
    day = datetime.fromtimestamp(stamp).date() + timedelta(days=KEEP_DAYS)
    return datetime.combine(day, datetime.min.time()).timestamp()


def changed(store, key=None):
    # Archive additions can only remove candidates. Restores explicitly invalidate.
    if key != "archived_sessions":
        store._archive_heads = {}
    wake = getattr(store, "_wake_archive", None)
    if wake is not None:
        wake()


def profile_seen(mgr):
    # Cold profiles can join the pool after startup, including client-only switches.
    if not getattr(mgr, "_archive_seen", False):
        mgr._archive_seen = True
        changed(mgr.store)


def initialize(db):
    """Backfill existing histories once. Keep the index in the writer's transaction."""
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='archive_restores'").fetchone():
            return
        db.execute("""CREATE TABLE archive_restores(
            profile TEXT, session_id TEXT, restored REAL NOT NULL, PRIMARY KEY(profile,session_id))""")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='archive_dirs'").fetchone():
            # The legacy restore timestamp had no session ID. Honor existing grace
            # once for rows already in the affected directory, never for new rows.
            for table in ("sessions", "archive_remote"):
                db.execute(f"""INSERT INTO archive_restores
                    SELECT s.profile,s.session_id,d.restored FROM {table} s
                    JOIN archive_dirs d USING(profile,workdir) WHERE d.restored>0
                    ON CONFLICT(profile,session_id) DO UPDATE SET restored=MAX(restored,excluded.restored)""")
            return
        db.execute("""CREATE TABLE archive_dirs(
            profile TEXT, workdir TEXT, latest REAL, restored REAL DEFAULT 0,
            parked INTEGER DEFAULT 0, PRIMARY KEY(profile, workdir))""")
        db.execute("""CREATE TABLE archive_remote(
            profile TEXT, session_id TEXT, workdir TEXT, updated_at REAL, title TEXT,
            PRIMARY KEY(profile, session_id))""")
        db.execute("""CREATE TABLE archive_history(
            profile TEXT, session_id TEXT, PRIMARY KEY(profile, session_id))""")
        for table in ("sessions", "archive_remote"):
            stamp = "COALESCE(NULLIF(updated_at,0),created_at)" if table == "sessions" else "updated_at"
            db.execute(f"CREATE INDEX {table}_activity ON {table}(profile,workdir,{stamp} DESC)")
            # Changes affecting the old directory use two indexed maximum lookups.
            refresh = """UPDATE archive_dirs SET latest=MAX(
                COALESCE((SELECT MAX(COALESCE(NULLIF(updated_at,0),created_at)) FROM sessions
                          WHERE profile=OLD.profile AND workdir=OLD.workdir),0),
                COALESCE((SELECT MAX(updated_at) FROM archive_remote
                          WHERE profile=OLD.profile AND workdir=OLD.workdir),0))
                WHERE profile=OLD.profile AND workdir=OLD.workdir;"""
            new_ts = "COALESCE(NULLIF(NEW.updated_at,0),NEW.created_at)" if table == "sessions" else "NEW.updated_at"
            record = f"""INSERT INTO archive_dirs(profile,workdir,latest)
                VALUES(NEW.profile,NEW.workdir,{new_ts})
                ON CONFLICT(profile,workdir) DO UPDATE SET
                latest=MAX(latest,excluded.latest), parked=0;"""
            db.execute(f"CREATE TRIGGER {table}_added AFTER INSERT ON {table} BEGIN {record} END")
            db.execute(f"""CREATE TRIGGER {table}_changed AFTER UPDATE ON {table}
                WHEN NEW.updated_at != OLD.updated_at OR NEW.workdir != OLD.workdir
                     OR NEW.profile != OLD.profile
                BEGIN {refresh} {record} END""")
            db.execute(f"CREATE TRIGGER {table}_removed AFTER DELETE ON {table} BEGIN {refresh} END")
        db.execute("""INSERT INTO archive_dirs(profile,workdir,latest)
            SELECT profile,workdir,MAX(COALESCE(NULLIF(updated_at,0),created_at))
            FROM sessions GROUP BY profile,workdir""")


def observe_remote(mgr, rows):
    """Record changes only on fresh engine replies, never on sidebar cache hits."""
    updates = []
    previous = getattr(mgr, "_archive_snapshot", {})
    snapshot = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("sessionId") or row.get("id") or "").strip()
        cwd = str(row.get("cwd") or mgr.workdir).strip()
        raw = row.get("updatedAt") or row.get("createdAt")
        if not sid or sid in mgr._btw_sessions or not cwd or raw is None:
            continue
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp() if isinstance(raw, str) else float(raw)
        except (ValueError, TypeError, OverflowError):
            continue
        if ts <= 0:
            continue
        title = str(row.get("title") or row.get("name") or row.get("preview") or sid)[:60]
        snapshot[sid] = (cwd, ts, title)
        if previous.get(sid) != snapshot[sid]:
            updates.append((mgr.current_profile, sid, cwd, ts, title))
    if updates:
        with mgr.store._conn as db:
            db.executemany("""INSERT INTO archive_remote VALUES(?,?,?,?,?)
                ON CONFLICT(profile,session_id) DO UPDATE SET workdir=excluded.workdir,
                updated_at=excluded.updated_at,title=excluded.title
                WHERE excluded.updated_at >= archive_remote.updated_at AND
                (excluded.updated_at != archive_remote.updated_at OR excluded.workdir != archive_remote.workdir
                 OR excluded.title != archive_remote.title)""", updates)
        changed(mgr.store)
    mgr._archive_snapshot = snapshot


def load_history(db):
    """Read fallback metadata at startup and after a batch, outside sidebar refreshes."""
    history = defaultdict(dict)
    rows = db.execute("""
        SELECT h.profile,h.session_id,COALESCE(s.workdir,r.workdir),COALESCE(s.title,r.title),
               MAX(COALESCE(s.updated_at,0),COALESCE(r.updated_at,0))
        FROM archive_history h
        LEFT JOIN sessions s ON s.session_id=h.session_id AND s.profile=h.profile
        LEFT JOIN archive_remote r ON r.session_id=h.session_id AND r.profile=h.profile
        WHERE s.session_id IS NOT NULL OR r.session_id IS NOT NULL""")
    for profile, sid, cwd, title, stamp in rows:
        history[profile][sid] = (cwd, title, stamp)
    return history


def extra_history(mgr, merged, hidden, hidden_dir):
    """Keep auto-archived and restored sessions reachable past the engine list limit."""
    for sid, (cwd, title, stamp) in mgr.store._archive_history[mgr.current_profile].items():
        if cwd and sid not in merged and sid not in hidden and not hidden_dir(cwd):
            yield sid, cwd, title, stamp


def _sidebar_path(mgr, local, remote):
    if local and remote and local != remote:
        return remote if os.path.isdir(mgr._canonical_workdir(remote)) else local
    return remote or local


def restored(mgr, ids):
    if not ids:
        return
    now = time.time()
    with mgr.store._conn as db:
        db.executemany("INSERT OR REPLACE INTO archive_restores VALUES(?,?,?)",
                       [(mgr.current_profile, sid, now) for sid in ids])
    changed(mgr.store)


def restore_linked_children(store, previous, current):
    """The manual route restores linked children after the parent's own restore."""
    linked = store.get_meta("collab_auto_archived", {})
    removed = [sid for sid, stamp in linked.items()
               if previous.get(sid) == stamp and sid not in current]
    if removed:
        now = time.time()
        store._conn.executemany("""INSERT OR REPLACE INTO archive_restores
            SELECT profile,session_id,? FROM sessions WHERE session_id=?""",
            [(now, sid) for sid in removed])
        store._archive_heads.clear()


def _protected(mgr, excluded):
    ids = mgr._viewed_session_ids() | set(mgr.get_unread_map()) | set(mgr._pending_resume_tasks)
    ids.update(mgr.store.get_meta("session_queues", {}))
    ids.difference_update(excluded)
    for sid, rt in mgr._runtimes.items():
        if (rt.is_busy or rt.pending_permissions or rt.queued_prompts
                or (rt.prompt_task and not rt.prompt_task.done())):
            ids.add(sid)
    db = mgr.store._conn
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='collaboration_tasks'").fetchone():
        for parent, child, status in db.execute("SELECT parent,child,status FROM collaboration_tasks"):
            if status not in ("completed", "cancelled", "failed", "timed_out", "interrupted"):
                ids.update((parent, child))
    return ids


def _visible_rows(mgr, path, excluded, cutoff, restored_at):
    """Stop when the source timestamp itself bounds all remaining deadlines."""
    profile = mgr.current_profile
    db = mgr.store._conn
    sources = (
        """SELECT s.session_id,COALESCE(NULLIF(s.updated_at,0),s.created_at),
                  r.updated_at,s.workdir,r.workdir,s.profile
           FROM sessions s LEFT JOIN archive_remote r
             ON r.profile=s.profile AND r.session_id=s.session_id
           WHERE s.profile=? AND s.workdir=?
           ORDER BY COALESCE(NULLIF(s.updated_at,0),s.created_at) ASC""",
        """SELECT r.session_id,r.updated_at,COALESCE(NULLIF(s.updated_at,0),s.created_at),
                  s.workdir,r.workdir,s.profile
           FROM archive_remote r LEFT JOIN sessions s ON s.session_id=r.session_id
           WHERE r.profile=? AND r.workdir=? ORDER BY r.updated_at ASC""",
    )
    for sql in sources:
        for sid, stamp, other, local, remote, owner in db.execute(sql, (profile, path)):
            if sid in excluded or (owner is not None and owner != profile):
                continue
            if _sidebar_path(mgr, local, remote) == path:
                effective = max(stamp, other or 0, restored_at.get(sid, 0))
                yield sid, effective
                if stamp >= cutoff and effective == stamp:
                    break


def _eligible(mgr, now):
    db = mgr.store._conn
    profile = mgr.current_profile
    cutoff = datetime.combine(datetime.fromtimestamp(now).date() - timedelta(days=KEEP_DAYS - 1),
                              datetime.min.time()).timestamp()
    restored_at = dict(db.execute("""SELECT session_id,restored FROM archive_restores
        WHERE profile=? AND restored>=?""", (profile, cutoff)))
    resident = resident_workdirs.paths(mgr)
    excluded = set(mgr._get_archived_sessions()) | mgr._get_hidden_sessions() | set(mgr._btw_sessions)
    hidden_dir = mgr._build_hidden_workdir_matcher(mgr._get_hidden_workdirs())
    current = mgr._canonical_workdir(mgr.workdir)
    resume_candidate = None
    heads = mgr.store._archive_heads
    targets = set()
    protected = None
    next_due = None
    for path, latest in db.execute("""SELECT workdir,latest FROM archive_dirs
            WHERE profile=? AND latest>0""", (profile,)):
        cwd = mgr._canonical_workdir(path)
        if not cwd or cwd in resident or config.is_general_workdir(cwd) or hidden_dir(cwd):
            continue
        key = (profile, path)
        head = heads.get(key)
        if head and head[0] == latest and head[1] not in excluded and (not head[2] or head[2] > now):
            deadline = head[2]
        else:
            earliest = deadline = None
            blocked = False
            for sid, effective in _visible_rows(mgr, path, excluded, cutoff, restored_at):
                if effective >= cutoff:
                    due = expires_at(effective)
                    if deadline is None or due < deadline:
                        earliest, deadline = sid, due
                    continue
                if protected is None:
                    protected = _protected(mgr, excluded)
                # Before the engine has selected a session, keep its current
                # workspace's latest entry available for initial resume.
                if not mgr.session_id and cwd == current and effective == latest and not resume_candidate:
                    resume_candidate = sid
                if sid in protected or sid == resume_candidate:
                    blocked = True
                    continue
                targets.add(sid)
            if not blocked:
                heads[key] = (latest, earliest, deadline)
            else:
                heads.pop(key, None)
        if deadline is not None:
            next_due = deadline if next_due is None else min(next_due, deadline)
    return targets, next_due


def _cold_child_exemption(mgr, now):
    """Loaded profiles run their own checks. Only cascade to expired, idle cold children."""
    store = mgr.store
    managers = getattr(store, "_archive_managers", {})
    pinned = resident_workdirs.child_exemption(mgr)
    protected = _protected(mgr, set()) | mgr._get_hidden_sessions()
    protected.update(store.get_meta("active_sessions_by_profile", {}).values())
    protected.add(store.get_meta("active_session_id"))
    for unread in mgr._get_all_unread_map().values():
        protected.update(unread)
    hidden_dir = mgr._build_hidden_workdir_matcher(mgr._get_hidden_workdirs())

    def exempt(sid):
        if sid in protected or (pinned and pinned(sid)):
            return True
        row = store._conn.execute("""SELECT s.profile,s.workdir,r.workdir,
                MAX(COALESCE(NULLIF(s.updated_at,0),s.created_at),COALESCE(r.updated_at,0),
                    COALESCE(g.restored,0))
            FROM sessions s LEFT JOIN archive_remote r USING(profile,session_id)
            LEFT JOIN archive_restores g USING(profile,session_id) WHERE s.session_id=?""", (sid,)).fetchone()
        if not row or row[0] == mgr.current_profile or row[0] in managers:
            return True
        cwd = _sidebar_path(mgr, row[1], row[2])
        return not cwd or hidden_dir(cwd) or config.is_general_workdir(cwd) or expires_at(row[3]) > now

    return exempt


async def archive_due(mgr):
    # No await between the final checks and marking the batch. The manual API
    # cancels busy turns, which is never appropriate for background retention.
    async with mgr._session_lock:
        now = time.time()
        targets, next_due = _eligible(mgr, now)
        if not targets:
            return next_due
        with mgr.store._conn as db:
            db.executemany("INSERT OR IGNORE INTO archive_history VALUES(?,?)",
                           [(mgr.current_profile, sid) for sid in targets])
        mgr.store._archive_history = load_history(mgr.store._conn)
        mgr._add_archived_sessions(targets)
        mark_selected_children(mgr.store, targets, True, _cold_child_exemption(mgr, now))
        closing = []
        for sid in targets:
            rt = mgr._runtimes.pop(sid, None)
            if rt:
                mgr._cancel_unsolicited_push(rt)
                closing.append(sid)
        for sid in closing:
            await mgr._close_background_session(sid)
    await mgr.broadcast({"type": "sessions_changed"})
    return next_due


class _Scheduler:
    """Coalesce writes and share a single one-shot timer across all profiles."""

    def __init__(self, pool):
        self.pool = pool
        self.loop = asyncio.get_running_loop()
        self.event = asyncio.Event()
        self.watched = set()
        self.timer = None

    def wake(self):
        self.loop.call_soon_threadsafe(self.event.set)

    def _finished(self, task):
        self.watched.discard(task)
        self.event.set()

    def watch(self, task):
        if task and not task.done() and task not in self.watched:
            self.watched.add(task)
            task.add_done_callback(self._finished)

    async def check(self):
        deadlines = []
        warming = getattr(self.pool, "_prewarm_tasks", {})
        for task in warming.values():
            self.watch(task)
        for profile, mgr in list(self.pool._managers.items()):
            if profile in warming and not warming[profile].done():
                continue
            try:
                deadline = await archive_due(mgr)
                if deadline is not None:
                    deadlines.append(deadline)
                # Expired directories held back by live work need no retry timer.
                for rt in mgr._runtimes.values():
                    self.watch(rt.prompt_task)
                for task in mgr._pending_resume_tasks.values():
                    self.watch(task)
            except Exception:
                # Eligibility can cache a deadline before the archive write fails.
                self.pool.store._archive_heads.clear()
                config.logger.exception("Session auto-archive failed for %s", mgr.current_profile)
                deadlines.append(time.time() + RETRY_DELAY)
        return min(deadlines, default=None)

    async def run(self):
        try:
            while True:
                self.event.clear()
                deadline = await self.check()
                if deadline is not None:
                    self.timer = self.loop.call_later(max(0, deadline - time.time()), self.event.set)
                await self.event.wait()
                if self.timer:
                    self.timer.cancel()
                    self.timer = None
        finally:
            if self.timer:
                self.timer.cancel()
            for task in self.watched:
                task.remove_done_callback(self._finished)


@asynccontextmanager
async def auto_archive(pool):
    scheduler = _Scheduler(pool)
    pool.store._archive_managers = pool._managers
    pool.store._wake_archive = scheduler.wake
    task = asyncio.create_task(scheduler.run(), name="session-auto-archive")
    try:
        yield scheduler
    finally:
        pool.store._archive_managers = {}
        pool.store._wake_archive = None
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
