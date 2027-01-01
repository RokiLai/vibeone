"""Regression tests for Round-2 performance and release optimizations."""

import asyncio
import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import build_web
from vibeone.routes.git_diff import _run_git_bounded
from vibeone.routes.telemetry import TelemetryLogStore, build_telemetry_router
from vibeone.store import SessionStore


class TestTelemetryQueryOpt(unittest.TestCase):
    def test_reverse_query_order_sparse_trace_and_async_route(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "telemetry.jsonl"
            rotated = Path(f"{log_path}.1")

            rotated_lines = [
                json.dumps({"ts": 1, "event": "e1", "trace_id": "t_old"}),
                json.dumps({"ts": 2, "event": "e2", "trace_id": "t_other"}),
            ]
            current_lines = [
                json.dumps({"ts": 3, "event": "e3", "trace_id": "t_cur"}),
                json.dumps({"ts": 4, "event": "e4", "trace_id": "t_cur"}),
                json.dumps({"ts": 5, "event": "e5", "trace_id": "t_last"}),
            ]
            rotated.write_text("\n".join(rotated_lines) + "\n", encoding="utf-8")
            log_path.write_text("\n".join(current_lines) + "\n", encoding="utf-8")

            store = TelemetryLogStore(log_path=log_path)
            latest_one = store.query_recent(limit=1)
            self.assertEqual([r["event"] for r in latest_one], ["e5"])

            latest_four = store.query_recent(limit=4)
            self.assertEqual([r["event"] for r in latest_four], ["e2", "e3", "e4", "e5"])

            sparse = store.query_recent(limit=5, trace_id="t_old")
            self.assertEqual([r["event"] for r in sparse], ["e1"])

            _, handlers = build_telemetry_router(lambda: "ok", telemetry_store=store)
            res = asyncio.run(
                handlers["get_recent_telemetry"](
                    limit=2,
                    trace_id=None,
                    cid=None,
                    session_id=None,
                    cat=None,
                    event=None,
                    level=None,
                    since_ts=None,
                )
            )
            self.assertTrue(res["ok"])
            self.assertEqual([r["event"] for r in res["items"]], ["e4", "e5"])


class TestGitDiffBounded(unittest.TestCase):
    def test_bounded_diff_truncates_cleanly_with_utf8_and_exact_total_chars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            target = repo / "big.txt"
            target.write_text("初始行\n", encoding="utf-8")
            subprocess.run(["git", "add", "big.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            # Produce a multi-KB UTF-8 Chinese diff
            lines = [f"第{i:04d}行：中文多字节边界测试内容ABC\n" for i in range(400)]
            target.write_text("".join(lines), encoding="utf-8")

            full_out = subprocess.run(
                ["git", "diff", "--", "big.txt"],
                cwd=repo,
                capture_output=True,
                check=True,
            ).stdout.decode("utf-8", errors="replace")

            code, kept, truncated, total_chars, err = asyncio.run(
                _run_git_bounded(["diff", "--", "big.txt"], str(repo), max_chars=512)
            )
            self.assertEqual(code, 0)
            self.assertEqual(err, "")
            self.assertTrue(truncated)
            self.assertEqual(total_chars, len(full_out))
            self.assertEqual(len(kept), 512)
            self.assertEqual(kept, full_out[:512])
            self.assertNotIn("\ufffd", kept)


class TestAtomicWebSync(unittest.TestCase):
    def test_sync_dir_preserves_previous_version_when_new_artifact_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_good = root / "src_good"
            src_bad = root / "src_bad"
            dst = root / "relay_dist"

            for base in (src_good, src_bad):
                (base / "static").mkdir(parents=True)
            (src_good / "index.html").write_text('<script src="/static/app.bundle.js"></script><link href="/static/app.css">', encoding="utf-8")
            (src_good / "sw.js").write_text("// sw v1", encoding="utf-8")
            (src_good / "static" / "app.bundle.js").write_text("console.log('v1');", encoding="utf-8")
            (src_good / "static" / "app.css").write_text("body{}", encoding="utf-8")

            build_web._sync_dir(src_good, dst)
            self.assertEqual((dst / "sw.js").read_text(encoding="utf-8"), "// sw v1")

            # src_bad is missing app.bundle.js -> sync must fail and keep v1 intact
            (src_bad / "index.html").write_text("broken", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                build_web._sync_dir(src_bad, dst)

            self.assertEqual((dst / "sw.js").read_text(encoding="utf-8"), "// sw v1")
            self.assertEqual((dst / "static" / "app.bundle.js").read_text(encoding="utf-8"), "console.log('v1');")


class TestRetiredIndex(unittest.TestCase):
    def test_removing_legacy_index_preserves_every_message_on_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            store = SessionStore(db_path)
            store.upsert_session("s1", workdir=tmp, title="Legacy", profile="default")
            entries = [
                ("s1", {"id": f"m{i}", "type": "assistant", "text": f"batch token_{i:04d}", "ts": float(i)})
                for i in range(1, 1201)
            ]
            store.upsert_items(entries)
            store.set_meta("fts5_items_version", 2)
            store._conn.execute("CREATE VIRTUAL TABLE items_fts USING fts5(content)")
            store._conn.execute("INSERT INTO items_fts(rowid,content) SELECT seq,payload FROM items")
            store._conn.commit()
            store._conn.close()

            reopened = SessionStore(db_path)
            try:
                self.assertIsNone(reopened.get_meta("fts5_items_version"))
                self.assertEqual(reopened.load_items("s1"), [item for _, item in entries])
                self.assertEqual(reopened.get_session("s1")["title"], "Legacy")
                self.assertEqual(reopened._conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                self.assertFalse(reopened._conn.execute(
                    "SELECT name FROM sqlite_master WHERE name GLOB 'items_fts*'"
                ).fetchall())
            finally:
                reopened._conn.close()


if __name__ == "__main__":
    unittest.main()
