import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vki.__main__ import serve_search
from vki.search_runtime import SearchCancelled, SearchRuntime


class SearchRuntimeTest(unittest.TestCase):
    def test_new_generation_cancels_old_requests_and_ignores_late_arrivals(self):
        runtime = SearchRuntime()

        def request(sequence):
            return runtime.request({"search_client": "ab" * 16, "search_sequence": str(sequence)})

        first = request(1)
        self.assertIs(first, request(1))
        latest = request(3)
        self.assertTrue(first.is_set())
        self.assertFalse(latest.is_set())
        with self.assertRaises(SearchCancelled):
            request(2)
        self.assertIs(latest, request(3))

    def test_sqlite_progress_handler_cancels_running_search(self):
        runtime = SearchRuntime()
        client = "ab" * 16
        token = runtime.request({"search_client": client, "search_sequence": "1"})
        db = sqlite3.connect(":memory:")

        def interrupted_search(connection, **_options):
            runtime.request({"search_client": client, "search_sequence": "2"})
            connection.execute("""
                WITH RECURSIVE count(n) AS (
                    VALUES (1) UNION ALL SELECT n+1 FROM count WHERE n < 10000
                ) SELECT sum(n) FROM count
            """).fetchone()
            self.fail("The query should have been interrupted")

        try:
            with patch("vki.__main__.search", side_effect=interrupted_search):
                with self.assertRaises(SearchCancelled):
                    serve_search(db, {"q": "VMware"}, token)
            self.assertEqual(db.execute("SELECT 1").fetchone(), (1,))
        finally:
            db.close()

    def test_database_commit_invalidates_results_and_ignores_late_store(self):
        runtime = SearchRuntime()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "kb.sqlite3"
            writer = sqlite3.connect(path)
            try:
                writer.execute("CREATE TABLE changes (id INTEGER)")
                old = runtime.generation(path)
                key = (old, "query")
                runtime.store(key, {"items": []})
                self.assertIsNotNone(runtime.lookup(key))
                writer.execute("INSERT INTO changes VALUES (1)")
                writer.commit()
                self.assertNotEqual(runtime.generation(path), old)
                runtime.store(key, {"items": []})
                self.assertIsNone(runtime.lookup(key))
            finally:
                writer.close()
                if runtime.monitor is not None:
                    runtime.monitor.close()
