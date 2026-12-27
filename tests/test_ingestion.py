import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch

from vki.capture import capture_article
from vki.importer import archive_file, scan
from vki.normalize import canonical, digest
from vki.queue import enqueue, prune_imported
from vki.related import queue_related, related_numbers
from vki.search import search
from vki.sources import recent_sources, record_notice, save_nickname
from vki.views import article, inventory, overview, registration_activity, update_activity

ROOT = Path(__file__).resolve().parents[1]


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript((ROOT / "backend/vki/001.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/005.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/006.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/009.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/012.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/013.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/015.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/016.sql").read_text())
        self.addCleanup(self.db.close)

    def count(self, table):
        return self.db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def test_browser_capture_uses_import_history_and_records_client_nickname(self):
        origin = {"installation_id": "e2488668-1bd8-48ec-8cfa-cf45d6fc9960",
                  "extension_version": "2.0.0", "nickname": "検証Chrome"}
        request = {**origin, "number": "101", "title": "Example", "url": "https://example.org/kb/101",
                   "body": "First article revision", "products": ["Example Platform"],
                   "updated_at": "2026-01-01T10:00:00Z"}
        peer = "192.0.2.5"
        self.assertEqual(capture_article(self.db, request, peer, None), "initial")
        self.assertEqual(capture_article(self.db, request, peer, None), "unchanged")
        revised = {**request, "body": "Issue/Introduction\nCurrent article revision\nResolution\nExample action",
                   "products": None,
                   "nickname": "別の表示名", "updated_at": "2026-01-02T10:00:00Z"}
        self.db.execute("""
            INSERT INTO recapture_requests(article_id, requested_at)
            SELECT id, '2026-01-02T00:00:00Z' FROM articles WHERE article_number='101'
        """)
        self.db.commit()
        with self.assertRaises(ValueError):
            capture_article(self.db, {**revised, "title": "ExamplePortal | Support"}, peer, None)
        self.assertEqual(self.count("recapture_requests"), 1)
        self.assertEqual(capture_article(self.db, revised, peer, None), "updated")
        self.assertEqual(self.count("recapture_requests"), 0)
        self.assertEqual(capture_article(self.db, request, peer, None), "stale")
        self.assertEqual(capture_article(self.db, {**request, "updated_at": None}, peer, None),
                         "unverified_update")
        with self.assertRaises(ValueError):
            capture_article(self.db, {**request, "url": "file:///example"}, peer, None)
        self.assertEqual(self.count("article_versions"), 2)
        self.assertEqual(self.count("fetch_events"), 2)
        self.assertEqual(self.count("import_files"), 0)
        self.assertEqual(overview(self.db)["sources"]["chrome_matched"], 1)
        self.assertEqual(article(self.db, "101")["products"], ["Example Platform"])
        self.assertEqual([item["heading"] for item in article(self.db, "101")["sections"]],
                         ["Issue/Introduction", "Resolution"])
        save_nickname(self.db, peer, "管理者の名前")
        notices = recent_sources(self.db)["items"]
        self.assertEqual([note["status"] for note in notices],
                         ["capture_updated", "capture_unchanged", "capture_initial"])
        self.assertEqual(notices[0]["client_nickname"], "別の表示名")
        self.assertEqual(notices[-1]["client_nickname"], "検証Chrome")
        self.assertEqual(notices[0]["nickname"], "管理者の名前")

    def test_related_numbers_require_explicit_labels_or_same_host_links(self):
        body = """
KB123とKB #456を参照。Article Number: 789
関連KB: 234、567
https://example.org/article?articleId=345
https://example.org/articles/678).
https://example.org/kb/901?articleNumber=902
https://example.net/kb/903
https://example.net/docs/KB904
2026 and CVE-2026-1234 and KB 3.14 and XKB905 and KB #999
"""
        self.assertEqual(related_numbers(body, "https://example.org/kb/999", "999"),
                         ["123", "234", "345", "456", "567", "678", "789"])

    def test_related_discovery_shares_queue_and_pruning_with_chrome(self):
        for migration in ("004", "010"):
            self.db.executescript((ROOT / f"backend/vki/{migration}.sql").read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            queue = root / "pending-kb.txt"
            self.assertEqual(enqueue(self.db, queue, "201"), "queued")

            def write_article(number, body):
                record = {"articleNumber": number, "title": "Example", "products": [],
                          "url": f"https://example.org/kb/{number}", "body": body,
                          "status": "ok", "parsed": True}
                (root / f"{number}.json").write_text(json.dumps(record))

            write_article("101", "KB 101, KB 102, KB 201, KB 202")
            write_article("102", "See KB 202")
            scan(self.db, root, None)
            queue_related(self.db, queue)
            queue_related(self.db, queue)
            self.assertEqual(queue.read_text(), "201\n202\n")
            results = self.db.execute(
                "SELECT article_number, queue_result FROM related_kb_references"
            )
            self.assertCountEqual(map(tuple, results), [
                ("102", "imported"), ("201", "pending"), ("202", "queued"), ("202", "pending"),
            ])
            write_article("202", "Follow up in KB 203")
            scan(self.db, root, None)
            prune_imported(self.db, queue)
            queue_related(self.db, queue)
            self.assertEqual(queue.read_text(), "201\n203\n")

    def test_registration_activity_counts_articles_on_first_seen_day(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "example.json"
            record = {"articleNumber": "101", "title": "Example", "url": "https://example.org/kb",
                      "products": [], "body": "Example", "status": "ok", "parsed": True,
                      "fetchedAt": "2026-01-01T10:00:00Z"}
            path.write_text(json.dumps(record))
            with patch("vki.importer.now", return_value="2026-01-02T23:59:00.000000+00:00"):
                scan(self.db, root, None)
            record.update(body="Updated", fetchedAt="2026-01-03T01:00:00Z")
            path.write_text(json.dumps(record))
            with patch("vki.importer.now", return_value="2026-01-03T01:15:00.000000+00:00"):
                scan(self.db, root, None)
        activity = registration_activity(self.db, today=date(2026, 1, 4))
        self.assertEqual(activity["timezone"], "UTC")
        self.assertEqual(len(activity["days"]), 30)
        self.assertEqual(activity["days"][-3:], [
            {"date": "2026-01-02", "count": 1},
            {"date": "2026-01-03", "count": 0},
            {"date": "2026-01-04", "count": 0},
        ])
        self.assertEqual(self.count("article_versions"), 2)

    def test_chrome_source_correlation_and_ip_nickname(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for article_number in ("101", "102"):
                record = {"articleNumber": article_number, "title": "Example", "url": "https://example.org/kb",
                          "products": [], "status": "ok", "parsed": True, "body": "Example"}
                (root / f"{article_number}.json").write_text(json.dumps(record))
            installation = "e2488668-1bd8-48ec-8cfa-cf45d6fc9960"
            record_notice(self.db, "101", "2020-01-01", "192.0.2.5", installation, "1.7.0", "queued")
            scan(self.db, root, None)
            record_notice(self.db, "102", "2999-01-01", "192.0.2.5", installation, "1.7.0", "refresh_queued")
            self.assertEqual(overview(self.db)["sources"], {"chrome_matched": 1, "other_or_unknown": 1})
            save_nickname(self.db, "192.0.2.5", "検証PC")
            notices = recent_sources(self.db)["items"]
            self.assertEqual({item["nickname"] for item in notices}, {"検証PC"})
            self.assertEqual(notices[0]["installation_id"], installation)
            save_nickname(self.db, "192.0.2.5", "")
            self.assertIsNone(recent_sources(self.db)["items"][0]["nickname"])

    def test_chrome_pending_metric_counts_distinct_pending_numbers(self):
        self.db.executescript((ROOT / "backend/vki/004.sql").read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            queue = root / "pending-kb.txt"
            self.assertEqual(overview(self.db, queue)["metrics"]["chrome_pending"], 0)
            queue.write_text("101\n101\n102\n103\n")
            for number, installation, status in (
                ("101", "extension-one", "queued"), ("101", "extension-two", "pending"),
                ("102", None, "queued"), ("103", "extension-one", "refresh_queued"),
                ("104", "extension-one", "queued"),
            ):
                record_notice(self.db, number, "2026-01-01", "192.0.2.5", installation, "1.7.0", status)
            self.assertEqual(overview(self.db, queue)["metrics"]["chrome_pending"], 2)
            record = {"articleNumber": "101", "title": "Example", "url": "https://example.org/kb",
                      "products": [], "status": "ok", "parsed": True, "body": "Example"}
            (root / "101.json").write_text(json.dumps(record))
            scan(self.db, root, None)
            prune_imported(self.db, queue)
            self.assertEqual(overview(self.db, queue)["metrics"]["chrome_pending"], 1)

    def test_search_pagination_counts_all_matches(self):
        self.db.executescript((ROOT / "backend/vki/002.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/008.sql").read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(54):
                record = {"articleNumber": str(1000 + index), "title": "Example",
                          "url": "https://example.org/kb", "body": "Common keyword",
                          "products": ["Selected" if index < 51 else "Selected Plus"],
                          "status": "ok", "parsed": True}
                (root / f"{index}.json").write_text(json.dumps(record))
            scan(self.db, root, None)
        first = search(self.db, "keyword", product="Selected")
        last = search(self.db, "keyword", product="Selected", page="2")
        self.assertEqual((first["limit"], first["total_items"], first["total_pages"]), (50, 51, 2))
        self.assertEqual((len(first["items"]), len(last["items"])), (50, 1))
        self.assertEqual((last["total_items"], last["total_pages"], last["has_more"]), (51, 2, False))
        self.assertEqual(search(self.db, "keyword", product=" select ")["total_items"], 54)
        self.assertEqual(search(self.db, product="plus")["total_items"], 3)
        self.assertEqual(search(self.db, "keyword", product=["Selected", "Selected Plus"])["total_items"], 54)
        self.assertEqual(search(self.db, product=["Selected Plus", "Unknown"])["total_items"], 3)
        self.assertEqual(search(self.db, "missing")["total_pages"], 0)

    def test_search_and_top_order_by_source_update_before_fetch_time(self):
        self.db.executescript((ROOT / "backend/vki/002.sql").read_text())
        self.db.executescript((ROOT / "backend/vki/008.sql").read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for number, fetched_at, updated in (
                ("110", "2026-01-01T01:00:00Z", "12-31-2025 10:00"),
                ("120", "2026-01-02T01:00:00Z", "01-01-2026 09:00"),
                ("130", "2026-01-03T01:00:00Z", "12-30-2025 08:00"),
                ("140", "2026-01-04T01:00:00Z", ""),
            ):
                record = {"articleNumber": number, "title": "Shared keyword", "url": "https://example.org/kb",
                          "products": [], "status": "ok", "parsed": True, "body": "Example",
                          "fetchedAt": fetched_at, "updatedTime": updated}
                (root / f"{number}.json").write_text(json.dumps(record))
            scan(self.db, root, None)
            record.update(articleNumber="120", fetchedAt="2026-01-05T01:00:00Z",
                          updatedTime="01-02-2026 09:00")
            (root / "120.json").write_text(json.dumps(record))
            scan(self.db, root, None)
        expected = ["120", "110", "130", "140"]
        self.assertEqual([row["article_number"] for row in search(self.db, "keyword")["items"]], expected)
        recent = overview(self.db)["recent"]
        self.assertEqual([row["article_number"] for row in recent], expected)
        self.assertEqual(recent[0]["updated_raw"], "01-02-2026 09:00")
        filtered = search(self.db, "keyword", updated_date_from="2025-12-31", updated_date_to="2026-01-02")
        self.assertEqual([row["article_number"] for row in filtered["items"]], ["120", "110"])
        self.assertEqual(search(self.db, updated_date_to="2025-12-30")["total_items"], 1)
        self.assertEqual(overview(self.db)["update_dates"], [
            {"date": "2025-12-30", "count": 1},
            {"date": "2025-12-31", "count": 1},
            {"date": "2026-01-02", "count": 1},
        ])
        activity = update_activity(overview(self.db)["update_dates"], today=date(2026, 1, 3))
        self.assertEqual(activity["days"][-5:], [
            {"date": "2025-12-30", "count": 1},
            {"date": "2025-12-31", "count": 1},
            {"date": "2026-01-01", "count": 0},
            {"date": "2026-01-02", "count": 1},
            {"date": "2026-01-03", "count": 0},
        ])
        with self.assertRaises(ValueError):
            search(self.db, updated_date_from="2026-01-02", updated_date_to="2026-01-01")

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

    def test_archive_only_committed_successes_and_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            success = root / "success.json"
            failure = root / "failure.json"
            invalid = root / "invalid.json"
            record = {"articleNumber": "101", "title": "Example", "url": "https://example.org/101",
                      "products": [], "Status": "ok", "parsed": True, "body": "Example body"}
            payload = json.dumps(record).encode()
            success.write_bytes(payload)
            failure.write_text(json.dumps({**record, "Status": "error"}))
            invalid.write_text("{")
            scan(self.db, root, None)
            self.assertTrue(success.exists())
            self.assertFalse((root / "Archive").exists())
            scan(self.db, root, None, archive=True)
            self.assertFalse(success.exists())
            self.assertTrue(failure.exists())
            self.assertTrue(invalid.exists())
            archived = list((root / "Archive").glob("*/*.json"))
            self.assertEqual([file.read_bytes() for file in archived], [payload])
            self.assertEqual(self.count("fetch_events"), 2)

    def test_archive_rechecks_replaced_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "article.json"
            archive = root / "Archive"
            archive.mkdir()
            source.write_bytes(b"saved version")
            original_rename = os.rename

            def publish_before_claim(old, claimed):
                replacement = root / "new.tmp"
                replacement.write_bytes(b"new version")
                os.replace(replacement, old)
                original_rename(old, claimed)

            with patch("vki.importer.os.rename", side_effect=publish_before_claim):
                archive_file(source, archive, digest(b"saved version"))
            self.assertEqual(source.read_bytes(), b"new version")
            self.assertEqual(list(archive.iterdir()), [])

    def test_archive_waits_for_database_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "article.json"
            source.write_text(json.dumps({
                "articleNumber": "101", "title": "Example", "url": "https://example.org/101",
                "products": [], "Status": "ok", "parsed": True, "body": "Example body",
            }))
            self.db.executescript("""
                CREATE TRIGGER fail_import BEFORE INSERT ON import_files
                BEGIN SELECT raise(ABORT, 'simulated write failure'); END;
            """)
            with self.assertRaises(sqlite3.IntegrityError):
                scan(self.db, root, None, archive=True)
            self.assertTrue(source.exists())
            self.assertEqual(self.count("fetch_events"), 0)
            self.assertEqual(list((root / "Archive").iterdir()), [])
            self.db.execute("DROP TRIGGER fail_import")
            scan(self.db, root, None, archive=True)
            self.assertFalse(source.exists())
            self.assertEqual(self.count("fetch_events"), 1)
            self.assertEqual(len(list((root / "Archive").glob("*/*.json"))), 1)

    def test_archive_publish_does_not_require_hard_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "article.json"
            archive = root / "Archive"
            archive.mkdir()
            source.write_bytes(b"saved version")
            with patch("vki.importer.os.link", side_effect=PermissionError(1, "Operation not permitted")):
                archive_file(source, archive, digest(b"saved version"))
            self.assertFalse(source.exists())
            saved, = archive.glob("*/article.json")
            self.assertEqual(saved.read_bytes(), b"saved version")

    def test_lowercase_status_retries_previous_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "article.json"
            record = {"articleNumber": "101", "title": "Example", "url": "https://example.org/101",
                      "products": [], "status": "ok", "parsed": True, "body": "Example body",
                      "firstFetchedAt": "2026-01-01T00:00:00Z"}
            path.write_text(json.dumps(record))
            old_hash = digest(canonical(record).encode())
            with patch("vki.importer.record_status", return_value=None):
                scan(self.db, root, None)
            self.assertEqual(self.db.execute("SELECT raw_hash FROM fetch_events").fetchone()[0], old_hash)
            self.assertEqual(self.count("articles"), 0)
            self.db.executescript((ROOT / "backend/vki/003.sql").read_text())
            scan(self.db, root, None)
            self.assertEqual(self.count("articles"), 1)
            success = self.db.execute("SELECT raw_json,first_fetched_at FROM fetch_events WHERE error IS NULL").fetchone()
            self.assertEqual(json.loads(success["raw_json"]), record)
            self.assertIsNotNone(success["first_fetched_at"])
            path.write_text(json.dumps({**record, "Status": "error"}))
            scan(self.db, root, None)
            self.assertEqual(self.count("article_versions"), 1)
            self.assertEqual(self.db.execute("SELECT count(*) FROM fetch_events WHERE error IS NOT NULL").fetchone()[0], 2)

    def test_current_file_errors_clear_but_fetch_history_remains(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corrected, moved = root / "corrected.json", root / "moved.json"
            record = {"articleNumber": "101", "title": "Example", "url": "https://example.org/101",
                      "products": [], "status": "error", "parsed": False, "body": "Example"}
            corrected.write_text(json.dumps(record))
            moved.write_text(json.dumps({**record, "articleNumber": "102"}))
            scan(self.db, root, None)
            dashboard = overview(self.db)
            self.assertEqual(dashboard["metrics"]["files_with_errors"], 2)
            self.assertCountEqual(
                [(item["article_number"], item["filename"], item["error"]) for item in dashboard["import_issues"]],
                [("101", "corrected.json", "unsuccessful_scrape"), ("102", "moved.json", "unsuccessful_scrape")],
            )
            corrected.write_text(json.dumps({**record, "status": "ok", "parsed": True}))
            moved.rename(root / "moved.off")
            scan(self.db, root, None)
            metrics = overview(self.db)["metrics"]
            self.assertEqual(metrics["files_with_errors"], 0)
            self.assertEqual(metrics["failed_fetches"], 2)
            self.assertEqual(metrics["articles"], 1)
            self.assertEqual(overview(self.db)["import_issues"], [])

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
            self.db.executescript((ROOT / "backend/vki/008.sql").read_text())
            self.assertEqual(len(search(self.db, "obsolete")["items"]), 1)
            record.update(body="Issue\nService stops unexpectedly.\n\nResolution\nCheck current /var/log/new.log before restarting.\n\nAttachments\ntrace.tar.gz\nDownload",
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
            for query, mode in (("Kern", "auto"), ("Kernel curr", "fulltext"), ("KB 12", "auto")):
                self.assertFalse(search(self.db, query, mode=mode)["items"])
                self.assertEqual(search(self.db, query, mode=mode, prefix="1")["items"][0]["article_number"], "123")
            self.assertFalse(search(self.db, "Kernel curr ", mode="fulltext", prefix="1")["items"])
            self.assertFalse(search(self.db, 'unrelated" OR Kern', prefix="1")["items"])
            self.assertFalse(search(self.db, "Kernel current")["approximate"])
            for typo in ("curent", "currnet", "currxnt", "currentt"):
                match = search(self.db, "Kernel " + typo, product="Example Platform")
                self.assertTrue(match["approximate"], typo)
                self.assertEqual(match["items"][0]["article_number"], "123")
                self.assertIn("current", [part["text"] for part in match["items"][0]["body_match"]
                                          if part["match"]])
                self.assertFalse(search(self.db, typo, mode="fulltext")["items"])
            self.assertFalse(search(self.db, "Kernel curent", product="Other")["items"])
            self.assertFalse(search(self.db, "KB 124")["approximate"])
            result = search(self.db, "Kernel curr", mode="fulltext", prefix="1")["items"][0]
            self.assertEqual(result["summary"], "Service stops unexpectedly.")
            self.assertEqual([part["text"] for part in result["title_match"] if part["match"]], ["Kernel"])
            self.assertEqual([part["text"] for part in result["body_match"] if part["match"]], ["current"])
            self.assertIn("Check current /var/log/new.log before restarting.", "".join(
                part["text"] for part in result["body_match"]))
            literal = search(self.db, "/var/log/new", mode="substring")["items"][0]
            self.assertEqual([part["text"] for part in literal["body_match"] if part["match"]], ["/var/log/new"])
            self.assertEqual(search(self.db, "KB 123")["items"][0]["body_match"], [])
            self.assertEqual(self.count("article_versions"), 2)
            self.assertEqual(inventory(self.db)["items"][0]["article_number"], "123")
            self.assertTrue(inventory(self.db, number="123")["imported"])
            self.assertFalse(inventory(self.db, number="999")["imported"])
            self.assertEqual(inventory(self.db, after="123")["items"], [])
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
