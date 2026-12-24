import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from vki.queue import enqueue


class SharedQueueTest(unittest.TestCase):
    def test_parallel_requests_append_each_missing_number_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pending-kb.txt"
            database = Path(directory) / "test.sqlite3"
            with closing(sqlite3.connect(database)) as db:
                db.executescript("""
                    CREATE TABLE articles(article_number TEXT, current_version_id INTEGER);
                    INSERT INTO articles VALUES ('100', 1);
                """)

            def request(number):
                with closing(sqlite3.connect(database)) as db:
                    return enqueue(db, path, number)

            with ThreadPoolExecutor(max_workers=12) as threads:
                results = list(threads.map(request, ["100", "200", "300"] * 20))
            self.assertCountEqual(path.read_text().splitlines(), ["200", "300"])
            self.assertEqual(results.count("imported"), 20)
            self.assertEqual(results.count("queued"), 2)
            self.assertEqual(results.count("pending"), 38)
