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
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS collaboration_tasks (
                    task_id TEXT PRIMARY KEY, parent TEXT NOT NULL,
                    request_key TEXT NOT NULL, payload TEXT NOT NULL,
                    agent TEXT NOT NULL, child TEXT UNIQUE, status TEXT NOT NULL,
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
            if not recover:
                return
            self.db.execute("""
                UPDATE collaboration_tasks SET status='interrupted', updated=?
                WHERE parent=? AND status IN ('queued','running','cancelling','approval')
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

    def create(self, key, payload, agent):
        tid = uuid.uuid4().hex
        now = time.time()
        with self.db:
            self.db.execute("""
                INSERT INTO collaboration_tasks
                (task_id,parent,request_key,payload,agent,status,created,updated)
                VALUES (?,?,?,?,?,'queued',?,?)
            """, (tid, self.parent, key, payload, agent, now, now))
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
                 summary,truncated,payload FROM collaboration_tasks WHERE parent=?"""
        if tid is None:
            rows = self.db.execute(sql + " ORDER BY created DESC LIMIT 100", (self.parent,))
        else:
            rows = self.db.execute(sql + " AND task_id=?", (self.parent, tid))
        for row in rows:
            item = dict(row)
            item["title"] = json.loads(item.pop("payload"))["title"]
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
