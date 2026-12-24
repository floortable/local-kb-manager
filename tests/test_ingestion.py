import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from vki.importer import scan
from vki.search import search
from vki.views import article, overview

ROOT = Path(__file__).resolve().parents[1]


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript((ROOT / "backend/vki/001.sql").read_text())
        self.addCleanup(self.db.close)

    def count(self, table):
        return self.db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def test_duplicate_local_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = {"articleNumber": "101", "title": "Example", "url": "https://example.org/101",
                      "products": ["Example Product"], "Status": "ok", "parsed": True,
                      "body": "Resolution\nExample steps.\n\nAttachments\nexample-guide.txt\nDownload\n01-02-2026 03:04"}
            (root / "first.json").write_text(json.dumps(record), encoding="utf-8")
            scan(self.db, root, None)
            (root / "duplicate.json").write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
            scan(self.db, root, None)
        for table in ("articles", "fetch_events", "article_versions", "article_changes"):
            self.assertEqual(self.count(table), 1)
        self.assertEqual(tuple(self.db.execute(
            "SELECT filename, display_updated_time, updated_at FROM article_attachments").fetchone()),
            ("example-guide.txt", "01-02-2026 03:04", None))

    def test_history_restore_and_late_arrival(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "article.json"
            record = {"articleNumber": "123", "title": "Example", "url": "https://example.org/123",
                      "products": ["Example Product"], "Status": "ok", "parsed": True}
            sequence = [(1, "A", True), (3, "B", True), (4, "A", True),
                        (2, "Late", True), (5, "Private fallback", False), (6, "A", True)]
            for day, body, parsed in sequence:
                record.update(body="Resolution\n" + body, parsed=parsed,
                              fetchedAt=f"2026-01-{day:02d}T00:00:00Z")
                path.write_text(json.dumps(record), encoding="utf-8")
                scan(self.db, root, None)
            rows = self.db.execute(
                "SELECT kind, from_version_id, to_version_id FROM article_changes ORDER BY id").fetchall()
            self.assertEqual([r["kind"] for r in rows], ["initial", "content", "content", "metadata"])
            self.assertEqual(rows[0]["to_version_id"], rows[2]["to_version_id"])
            self.assertEqual(self.count("article_versions"), 3)
            self.assertEqual(self.count("fetch_events"), 6)
            failure = self.db.execute("SELECT error,raw_json FROM fetch_events WHERE error IS NOT NULL").fetchone()
            self.assertEqual(tuple(failure), ("unsuccessful_scrape", None))
            self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_attachment_changes_and_partial_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "article.json"
            record = {"articleNumber": "123", "title": "Example", "url": "https://example.org/123",
                      "products": [], "Status": "ok", "parsed": True}
            text = "Resolution\nReview existing attachments before proceeding."
            tails = ["", "\n\nAttachments\nfirst file.zip\nDownload\nsecond.log\nDownload",
                     "\n\nAttachments\n(unavailable)\nDownload"]
            for day, tail in enumerate(tails, 1):
                record.update(body=text + tail, fetchedAt=f"2026-01-0{day}T00:00:00Z")
                path.write_text(json.dumps(record), encoding="utf-8")
                scan(self.db, root, None)
            rows = self.db.execute("SELECT attachment_state,body_text FROM article_versions ORDER BY id").fetchall()
            self.assertEqual([tuple(row) for row in rows],
                             [(state, text) for state in ("unreported", "confirmed", "partial")])
            change = self.db.execute("SELECT diff_json FROM article_changes WHERE id=2").fetchone()[0]
            self.assertEqual(json.loads(change)["attachments"], [[], [["first file.zip", None], ["second.log", None]]])

    def test_migration_backfill_and_current_search(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "article.json"
            record = {"articleNumber": "123", "title": "Kernel Event", "url": "https://example.org/123",
                      "products": ["Example Platform"], "Status": "ok", "parsed": True,
                      "body": "Resolution\nobsolete /tmp/old.log", "fetchedAt": "2026-01-01T00:00:00Z"}
            path.write_text(json.dumps(record), encoding="utf-8")
            scan(self.db, root, None)
            self.db.executescript((ROOT / "backend/vki/002.sql").read_text())
            self.assertEqual(len(search(self.db, "obsolete")["items"]), 1)
            record.update(body="Resolution\ncurrent /var/log/new.log\n\nAttachments\ntrace.tar.gz\nDownload",
                          fetchedAt="2026-01-02T00:00:00Z")
            path.write_text(json.dumps(record), encoding="utf-8")
            scan(self.db, root, None)
            self.assertFalse(search(self.db, "obsolete")["items"])
            self.assertFalse(search(self.db, "/tmp/old", mode="substring")["items"])
            for options in ({"q": "KB 123"}, {"q": "Kernel current", "product": "Example Platform"},
                            {"q": "/var/log/new", "mode": "substring"},
                            {"filename": "trace.tar", "attachment_state": "confirmed",
                             "fetched_from": "2026-01-02T00:00:00Z"}):
                self.assertEqual(search(self.db, **options)["items"][0]["article_number"], "123")
            self.assertFalse(search(self.db, 'unrelated" OR Kernel')["items"])
            self.assertEqual(self.count("article_versions"), 2)
            dashboard = overview(self.db)
            self.assertEqual(dashboard["metrics"]["changes"], 1)
            self.assertEqual(dashboard["products"], [{"name": "Example Platform", "articles": 1}])
            current = article(self.db, "123")
            self.assertEqual(current["attachments"][0]["filename"], "trace.tar.gz")
            self.assertEqual(current["changes"][0]["kind"], "content")
            old = article(self.db, "123", current["changes"][0]["from_version_id"])
            self.assertIn("obsolete", old["sections"][0]["text"])
            self.assertEqual(old["attachments"], [])
            self.assertIsNone(article(self.db, "999", current["current_version_id"]))
