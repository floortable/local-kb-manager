import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from zoneinfo import ZoneInfo

from vki.queue import enqueue, prune_imported, queue_status


class SharedQueueTest(unittest.TestCase):
    def setup_queue_db(self, db):
        db.executescript("""
            CREATE TABLE articles(article_number TEXT, current_version_id INTEGER, current_fetch_id INTEGER);
            CREATE TABLE fetch_events(id INTEGER, updated_at TEXT, updated_raw TEXT);
            INSERT INTO articles VALUES ('100', 1, 1);
            INSERT INTO fetch_events VALUES (1, NULL, '01-02-2026 12:00');
        """)
        migration = Path(__file__).resolve().parents[1] / "backend/vki/004.sql"
        db.executescript(migration.read_text())

    def test_parallel_requests_append_each_missing_number_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pending-kb.txt"
            database = Path(directory) / "test.sqlite3"
            with closing(sqlite3.connect(database)) as db:
                self.setup_queue_db(db)

            def request(item):
                number, updated = item
                with closing(sqlite3.connect(database)) as db:
                    return enqueue(db, path, number, updated, ZoneInfo("UTC"))

            with ThreadPoolExecutor(max_workers=12) as threads:
                results = list(threads.map(request, [("100", None), ("200", None), ("300", None),
                                                     ("100", "2026-01-02T13:00:00Z")] * 20))
            self.assertCountEqual(path.read_text().splitlines(), ["100", "200", "300"])
            self.assertEqual(results.count("imported"), 20)
            self.assertEqual(results.count("queued"), 2)
            self.assertEqual(results.count("pending"), 38)
            self.assertEqual(results.count("refresh_queued"), 1)
            self.assertEqual(results.count("refresh_pending"), 19)

    def test_update_identity_and_restart_recovery(self):
        with tempfile.TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            self.setup_queue_db(db)
            path = Path(directory) / "pending-kb.txt"
            path.write_bytes(b"100\n")
            zone = ZoneInfo("UTC")
            self.assertEqual(enqueue(db, path, "100", "01-02-2026 12:00", zone), "imported")
            self.assertEqual(enqueue(db, path, "100", "01-02-2026 13:00"), "not_comparable")
            self.assertEqual(enqueue(db, path, "100", "01-02-2026 13:00", zone), "refresh_queued")
            self.assertEqual(enqueue(db, path, "100", "2026-01-02T13:00:00Z", zone), "refresh_pending")
            # Simulate termination after the append, but before marking delivery.
            with db:
                db.execute("UPDATE queue_requests SET delivered=0")
            self.assertEqual(enqueue(db, path, "100", "01-02-2026 13:00", zone), "refresh_pending")
            self.assertEqual(enqueue(db, path, "100", "01-02-2026 14:00", zone), "refresh_queued")
            self.assertEqual(path.read_text().splitlines(), ["100"] * 3)

    def test_prune_keeps_newer_requests_and_serializes_with_append(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pending-kb.txt"
            database = Path(directory) / "test.sqlite3"
            zone = ZoneInfo("UTC")
            with closing(sqlite3.connect(database)) as db:
                self.setup_queue_db(db)
                path.write_text("100\n")
                self.assertEqual(enqueue(db, path, "100", "01-02-2026 13:00", zone), "refresh_queued")
                self.assertEqual(enqueue(db, path, "100", "01-02-2026 14:00", zone), "refresh_queued")
                with db:
                    db.execute("UPDATE fetch_events SET updated_raw='01-02-2026 13:00'")
                prune_imported(db, path, zone)
                self.assertEqual(path.read_text(), "100\n")
                self.assertEqual(enqueue(db, path, "100", "01-02-2026 14:00", zone), "refresh_pending")
                with db:
                    db.execute("UPDATE fetch_events SET updated_raw='01-02-2026 14:00'")

            def clean_or_append(index):
                with closing(sqlite3.connect(database)) as db:
                    if index % 2:
                        enqueue(db, path, "200", zone=zone)
                    else:
                        prune_imported(db, path, zone)

            with ThreadPoolExecutor(max_workers=12) as threads:
                list(threads.map(clean_or_append, range(60)))
            self.assertEqual(path.read_text(), "200\n")
            with closing(sqlite3.connect(database)) as db:
                with db:
                    db.execute("INSERT INTO articles VALUES ('200', 2, NULL)")
                prune_imported(db, path, zone)
                self.assertEqual(path.read_text(), "")

    def test_queue_statuses(self):
        with tempfile.TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            self.setup_queue_db(db)
            path = Path(directory) / "pending-kb.txt"
            zone = ZoneInfo("UTC")
            item = {"updated_at": None, "updated_raw": "01-02-2026 12:00"}
            self.assertEqual(queue_status(db, path, "200", None), "missing")
            path.write_text("201\n")
            self.assertEqual(queue_status(db, path, "201", None), "queued")
            enqueue(db, path, "200")
            self.assertEqual(queue_status(db, path, "200", None), "queued")
            self.assertEqual(queue_status(db, path, "100", item), "imported")
            self.assertEqual(queue_status(db, path, "100", item, "invalid", zone), "update_unknown")
            self.assertEqual(queue_status(db, path, "100", item, "01-02-2026 12:00", zone), "imported")
            self.assertEqual(queue_status(db, path, "100", item, "01-02-2026 13:00", zone), "update_available")
            enqueue(db, path, "100", "01-02-2026 13:00", zone)
            self.assertEqual(queue_status(db, path, "100", item, "01-02-2026 13:00", zone), "update_queued")
            self.assertEqual(queue_status(db, path, "100", item, "01-02-2026 14:00", zone), "update_available")
