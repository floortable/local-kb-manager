import json
import sqlite3
import unittest
from datetime import datetime, timezone
from pathlib import Path

from vki.attention import attention_changes
from vki.importer import ingest, prepare


class AttentionTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        for migration in sorted((Path(__file__).resolve().parents[1] / "backend/vki").glob("*.sql")):
            self.db.executescript(migration.read_text())
        self.now = datetime(2026, 1, 30, tzinfo=timezone.utc)

    def save(self, number, body, source_date, *, observed="2026-01-27", title="Example KB"):
        timestamp = observed + "T12:00:00+00:00"
        record = {"articleNumber": number, "title": title, "url": f"https://example.test/kb/{number}",
                  "body": body, "products": ["Example Platform"], "fetchedAt": timestamp,
                  "updatedTime": source_date + "T00:00:00Z", "status": "ok", "parsed": True}
        raw = json.dumps(record).encode()
        _, digest = prepare(raw)
        with self.db:
            ingest(self.db, "test", raw, record, digest, None)
            self.db.execute("UPDATE fetch_events SET ingested_at=? WHERE raw_hash=?", (timestamp, digest))

    def test_high_priority_sorted_by_source_update_and_cosmetic_changes_excluded(self):
        self.save("101", "The service may be unavailable after an upgrade.", "2026-01-20")
        self.save("102", "Support policy\nThe end of support date has changed.", "2026-01-24",
                  observed="2026-01-26")
        self.save("103", "Issue\nThe service may be unavailable.", "2025-12-01", observed="2025-12-02")
        self.save("103", "Issue\nThe service may be unavailable.\n\nGeneral wording revised.",
                  "2026-01-28", observed="2026-01-28")
        self.save("104", "Resolution\nRestart the service.\nKeep a log.", "2025-12-01", observed="2025-12-02")
        self.save("104", "Resolution\nKeep a log.", "2026-01-21", observed="2026-01-28")
        result = attention_changes(self.db, now=self.now)
        self.assertEqual([item["article_number"] for item in result["items"]], ["102", "104", "101"])
        self.assertEqual(result["counts"], {"high": 3, "other": 1, "pending": 0})
        self.assertEqual(result["items"][0]["impact"], "Example Platform")

    def test_failures_are_visible_and_later_success_clears_pending(self):
        with self.db:
            self.db.execute("""
                INSERT INTO fetch_events(raw_hash,article_number,path,ingested_at,error)
                VALUES('failed','101','test','2026-01-25T00:00:00+00:00','parse error')
            """)
        data = attention_changes(self.db, priority="pending", now=self.now)
        self.assertEqual((data["judged"], data["counts"]["pending"]), (0, 1))
        self.assertEqual(data["items"][0]["article_number"], "101")
        self.save("101", "A vulnerability requires applying a patch.", "2026-01-27")
        data = attention_changes(self.db, now=self.now)
        self.assertEqual((data["judged"], data["counts"]["pending"]), (1, 0))
        self.assertEqual(data["items"][0]["priority"], "high")
