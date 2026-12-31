"""Durable task ownership and idempotency. One scheduler per VibeOne database."""
import json
import sqlite3
import time
import uuid


class TaskStore:
    def __init__(self, path, parent, *, recover=True):
        self.parent = parent
        self.db = sqlite3.connect(str(path), timeout=0.5)
        self.db.row_factory = sqlite3.Row
        with self.db:
            schema = self.db.execute("SELECT sql FROM sqlite_master WHERE name='collaboration_tasks'").fetchone()
            migrate = schema and "child TEXT UNIQUE" in schema[0]
            if migrate:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute("ALTER TABLE collaboration_tasks RENAME TO old_collaboration_tasks")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS collaboration_tasks (
                    task_id TEXT PRIMARY KEY, parent TEXT NOT NULL,
                    request_key TEXT NOT NULL, payload TEXT NOT NULL,
                    agent TEXT NOT NULL, child TEXT, status TEXT NOT NULL,
                    summary TEXT, truncated INTEGER DEFAULT 0, created REAL NOT NULL,
                    updated REAL NOT NULL, UNIQUE(parent, request_key)
                )
            """)
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS collaboration_revisions (
                    task_id TEXT NOT NULL, request_key TEXT NOT NULL, instruction TEXT NOT NULL,
                    prior_status TEXT NOT NULL, prior_summary TEXT, truncated INTEGER,
                    created REAL NOT NULL, PRIMARY KEY(task_id, request_key)
                )
            """)
            if migrate:
                self.db.execute("INSERT INTO collaboration_tasks SELECT * FROM old_collaboration_tasks")
                self.db.execute("DROP TABLE old_collaboration_tasks")
            self.db.execute("CREATE INDEX IF NOT EXISTS collab_child ON collaboration_tasks(child)")
            self.db.execute("""CREATE TABLE IF NOT EXISTS collaboration_targets (
                task_id TEXT PRIMARY KEY, workdir TEXT, context TEXT, device_id TEXT, model TEXT)""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS collaboration_remote (
                task_id TEXT PRIMARY KEY, destination TEXT NOT NULL)""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS collaboration_project_scope (
                task_id TEXT PRIMARY KEY, workspace_id TEXT, access TEXT, remote_child TEXT)""")
            if not recover:
                return
            self.db.execute("""
                UPDATE collaboration_tasks SET status='disconnected'
                WHERE parent=? AND status='running' AND task_id IN (SELECT task_id FROM collaboration_remote)
            """, (self.parent,))
            self.db.execute("""
                UPDATE collaboration_tasks SET status='interrupted', updated=?
                WHERE parent=? AND status IN ('queued','running','cancelling','approval')
                AND NOT (status='cancelling' AND task_id IN (SELECT task_id FROM collaboration_remote))
            """, (time.time(), self.parent))

    def is_child(self):
        return bool(self.db.execute(
            "SELECT 1 FROM collaboration_tasks WHERE child=?", (self.parent,)
        ).fetchone())

    def find(self, key):
        return self.db.execute(
            "SELECT task_id,payload FROM collaboration_tasks WHERE parent=? AND request_key=?",
            (self.parent, key),
        ).fetchone()

    def pending_remote(self):
        return self.db.execute("""
            SELECT task_id,substr(agent,7),device_id,status FROM collaboration_tasks
            JOIN collaboration_remote USING(task_id) JOIN collaboration_targets USING(task_id)
            WHERE parent=? AND status IN ('disconnected','cancelling')
        """, (self.parent,)).fetchall()

    def destination(self, tid):
        row = self.db.execute("""SELECT destination FROM collaboration_remote
            JOIN collaboration_tasks USING(task_id) WHERE task_id=? AND parent=?""", (tid, self.parent)).fetchone()
        return json.loads(row[0]) if row else None

    def record_remote_child(self, tid, sid):
        with self.db:
            self.db.execute("""UPDATE collaboration_project_scope SET remote_child=?
                WHERE task_id=? AND task_id IN (SELECT task_id FROM collaboration_tasks WHERE parent=?)""",
                            (sid, tid, self.parent))

    def reusable(self, agent, context, workdir, device_id="local", access="write"):
        row = self.db.execute("""
            SELECT child, status FROM collaboration_tasks JOIN collaboration_targets USING(task_id)
            LEFT JOIN collaboration_project_scope USING(task_id)
            WHERE parent=? AND agent=? AND context=? AND workdir=? AND child IS NOT NULL
            AND device_id=? AND COALESCE(access,'write')=?
            ORDER BY created DESC LIMIT 1
        """, (self.parent, agent, context, workdir, device_id, access)).fetchone()
        return row[0] if row and row[1] == "completed" else None

    def create(self, key, payload, agent, target=None):
        tid = uuid.uuid4().hex
        now = time.time()
        with self.db:
            self.db.execute("""
                INSERT INTO collaboration_tasks
                (task_id,parent,request_key,payload,agent,status,created,updated)
                VALUES (?,?,?,?,?,'queued',?,?)
            """, (tid, self.parent, key, payload, agent, now, now))
            if target and target.remote:
                self.db.execute("INSERT INTO collaboration_remote VALUES (?,?)", (tid, json.dumps(target.remote)))
            if target:
                self.db.execute("INSERT INTO collaboration_project_scope VALUES (?,?,?,NULL)",
                                (tid, target.workspace_id, target.access))
                self.db.execute("INSERT INTO collaboration_targets VALUES (?,?,?,?,?)",
                                (tid, target.workdir, target.context, target.device_id, target.model))
        return tid

    def update(self, tid, status, child=None, summary=""):
        with self.db:
            self.db.execute("""
                UPDATE collaboration_tasks
                SET status=?, child=COALESCE(?,child), summary=?, truncated=?, updated=?
                WHERE task_id=? AND parent=?
            """, (status, child, summary[:2000], len(summary) > 2000,
                  time.time(), tid, self.parent))

    def read(self, tid=None):
        sql = """SELECT task_id,agent,child AS session_id,status,created,updated,
                 summary,truncated,payload,workdir,device_id,model,workspace_id,access FROM collaboration_tasks
                 LEFT JOIN collaboration_targets USING(task_id) LEFT JOIN collaboration_project_scope USING(task_id) WHERE parent=?"""
        if tid is None:
            rows = self.db.execute(sql + " ORDER BY created DESC LIMIT 100", (self.parent,))
        else:
            rows = self.db.execute(sql + " AND task_id=?", (self.parent, tid))
        for row in rows:
            item = dict(row)
            item = {k: v for k, v in item.items() if k not in ("workdir", "model", "device_id", "workspace_id", "access") or v}
            parsed = json.loads(item.pop("payload"))
            item["title"] = parsed["title"]
            for field in ("model", "project", "group_id", "group_title"):
                if parsed.get(field):
                    item[field] = parsed[field]
            item["truncated"] = bool(item["truncated"])
            yield item

    def original(self, tid):
        row = self.db.execute("SELECT payload FROM collaboration_tasks WHERE parent=? AND task_id=?",
                              (self.parent, tid)).fetchone()
        return json.loads(row["payload"])

    def history(self, tid):
        rows = self.db.execute("""
            SELECT r.* FROM collaboration_revisions r JOIN collaboration_tasks t USING(task_id)
            WHERE t.parent=? AND t.task_id=? ORDER BY r.created
        """, (self.parent, tid))
        return [dict(row) for row in rows]

    def revise(self, tid, key, instruction):
        with self.db:
            self.db.execute("""
                INSERT INTO collaboration_revisions
                SELECT task_id,?,?,status,summary,truncated,? FROM collaboration_tasks
                WHERE parent=? AND task_id=?
            """, (key, instruction, time.time(), self.parent, tid))
            self.db.execute("""
                UPDATE collaboration_tasks SET status='queued',summary=NULL,truncated=0,updated=?
                WHERE parent=? AND task_id=?
            """, (time.time(), self.parent, tid))

    def accept(self, tid):
        with self.db:
            self.db.execute("""
                UPDATE collaboration_tasks SET status='completed',updated=?
                WHERE task_id=? AND parent=? AND status='submitted'
            """, (time.time(), tid, self.parent))
