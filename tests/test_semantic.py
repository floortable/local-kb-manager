import json
import os
import tempfile
import unittest
from array import array
from datetime import date
from pathlib import Path
from unittest.mock import patch

from vki import __main__ as cli
from vki.importer import scan
from vki.insights import product_and_return_insights
from vki.search import search
from vki.semantic import encoder, index_pending, watch_index
from vki.trends import topic_trends


class FixtureEncoder:
    def encode(self, texts, role):
        return [array("f", [float("migration" in text.lower())] + [0.0] * 383)
                for text in texts]


class SemanticSearchTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        path = patch.object(cli, "DB", self.root / "kb.sqlite3")
        path.start()
        self.addCleanup(path.stop)
        cli.migrate()
        self.db = cli.connect()
        self.addCleanup(self.db.close)
        self.add_article("101", "Network Manager", "2026-03-04", "Virtual machine migration",
                         "After live migration to another host, the virtual machine loses network connectivity. "
                         "Check the destination virtual switch and VLAN configuration.")
        self.add_article("102", "Storage Manager", "2025-02-03", "Storage capacity",
                         "An alert is raised when the snapshot datastore runs out of disk capacity.")
        self.add_article("103", "Network Manager", "2025-01-02", "Network certificate",
                         "Renew the web management certificate before it expires.")
        scan(self.db, self.incoming, None)

    def add_article(self, number, product, day, title, body, fetched="2026-04-01T10:00:00Z"):
        (self.incoming / f"{number}.json").write_text(json.dumps({
            "articleNumber": number, "url": f"https://example.org/kb/{number}", "title": title,
            "body": body, "products": [product], "status": "ok", "parsed": True,
            "updatedTime": day, "fetchedAt": fetched,
        }))

    def test_topic_trends_compare_two_complete_windows(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("Semantic dependencies unavailable")

        class TopicEncoder:
            def encode(self, texts, role):
                return [array("f", ([1, 0] if "certificate" in text else [0, 1]) + [0] * 382)
                        for text in texts]

        for index in range(22):
            recent = index >= 10
            certificate = index < 2 or 10 <= index < 18
            topic = "certificate" if certificate else "storage"
            self.add_article(str(200 + index), "Example", "2026-06-21" if recent else "2026-05-21",
                             topic + " maintenance", f"Check the {topic} settings for instance {index}.")
        self.add_article("300", "Example", "2026-07-01", "certificate maintenance", "Current partial day.")
        scan(self.db, self.incoming, None)
        today = date(2026, 7, 1)
        self.assertEqual(topic_trends(self.db, today)["status"], "insufficient")
        self.assertEqual(index_pending(self.db, TopicEncoder(), limit=50), 26)
        result = topic_trends(self.db, today)
        self.assertEqual(result["indexed"], [10, 12])
        self.assertEqual(len(result["items"]), 1)
        trend = result["items"][0]
        self.assertEqual((trend["before"], trend["after"]), (2, 8))
        self.assertEqual(sum(trend["weeks"]), 10)
        self.assertTrue(all("certificate" in row["title"] for row in trend["examples"]))
        insights = topic_trends(self.db, today, include_insights=True)
        self.assertEqual(len(insights["topics"]), 2)
        matrix_row = insights["matrix"][0]
        self.assertEqual(matrix_row["name"], "Example")
        self.assertIn([2, 8], matrix_row["counts"])
        self.assertEqual(len(insights["map"]), 22)
        self.assertNotIn("300", {point["article_number"] for point in insights["map"]})

    def test_product_insights_and_return_use_source_update_dates(self):
        self.add_article("400", "Storage Manager", "2022-06-21", "Older article", "Old text",
                         fetched="2026-06-25T10:00:00Z")
        self.add_article("401", "Storage Manager", "2020-05-21", "Old backfill", "Older source update",
                         fetched="2026-06-25T10:00:00Z")
        scan(self.db, self.incoming, None)
        self.add_article("400", "Storage Manager", "2026-06-21", "Revised article", "New text",
                         fetched="2026-06-26T10:00:00Z")
        scan(self.db, self.incoming, None)
        insights = product_and_return_insights(self.db, date(2026, 7, 1))
        self.assertEqual(len(insights["weeks"]), 13)
        self.assertEqual(len(insights["products"]), 1)
        counts = insights["products"][0]["counts"]
        self.assertEqual((sum(counts), counts[-2]), (1, 1))
        self.assertEqual([item["article_number"] for item in insights["returns"]], ["400"])
        self.assertEqual(insights["returns"][0]["previous_day"], "2022-06-21")


    def test_filters_and_current_version_apply_to_both_search_channels(self):
        model = FixtureEncoder()
        self.assertEqual(index_pending(self.db, model), 3)
        self.assertEqual(index_pending(self.db, model), 0)
        with patch("vki.search.similarity_function", return_value=lambda vector: array("f", vector)[0]):
            result = search(self.db, "certificate", mode="hybrid", limit="1")
            self.assertEqual(result["total_items"], 2)
            self.assertEqual(result["total_pages"], 2)
            self.assertEqual(result["items"][0]["article_number"], "103")
            self.assertTrue(result["items"][0]["body_match"])
            result = search(self.db, "certificate", mode="hybrid", page="2", limit="1")
            self.assertEqual(result["items"][0]["article_number"], "101")
            self.assertIn("migration", result["items"][0]["semantic_excerpt"])
            self.assertEqual(search(self.db, "certificate", mode="hybrid",
                                    updated_date_from="2026-01-01")["total_items"], 1)
            self.assertEqual(search(self.db, "certificate", mode="hybrid",
                                    product=["Storage Manager", "Unknown"])["total_items"], 0)
            for query, prefix in (("certif", "1"), ("certifciate", "0")):
                early = search(self.db, query, mode="auto", prefix=prefix)
                complete = search(self.db, query, mode="hybrid", prefix=prefix)
                self.assertEqual([item["article_number"] for item in early["items"]], ["103"])
                self.assertEqual([item["article_number"] for item in complete["items"]], ["103", "101"])
                self.assertEqual(early["approximate"], complete["approximate"])
            self.assertEqual(search(self.db, "KB 102", mode="hybrid")["items"][0]["article_number"], "102")
            self.assertEqual(search(self.db, "a", mode="hybrid")["semantic_status"], "active")
            self.add_article("101", "Network Manager", "2026-03-06", "Updated", "Retired article.",
                             fetched="2026-04-02T10:00:00Z")
            scan(self.db, self.incoming, None)
            self.assertEqual(search(self.db, "certificate", mode="hybrid")["total_items"], 1)
            self.assertEqual(index_pending(self.db, model), 1)

    def test_semantic_only_requires_absolute_and_relative_similarity(self):
        index_pending(self.db, FixtureEncoder())
        for nonmatching_score in (0.81, 0.85, 0.89):
            with self.subTest(score=nonmatching_score):
                def similarity(vector):
                    return 0.9 if array("f", vector)[0] else nonmatching_score

                with patch("vki.search.similarity_function", return_value=similarity):
                    result = search(self.db, "certificate", mode="hybrid")
                articles = {item["article_number"] for item in result["items"]}
                expected = {"101", "103"} if nonmatching_score < 0.89 else {"101", "102", "103"}
                self.assertEqual(articles, expected)
        with patch("vki.search.similarity_function", return_value=lambda _: 0.81):
            self.assertEqual(search(self.db, "unrelated question", mode="hybrid")["total_items"], 0)

    def test_index_worker_indexes_existing_articles_before_waiting(self):
        with patch("vki.semantic.encoder", return_value=FixtureEncoder()), \
                patch("vki.semantic.time.sleep", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                watch_index(self.db)

        with patch("vki.search.similarity_function", return_value=lambda _: 0.0):
            result = search(self.db, "certificate", mode="hybrid")
        self.assertEqual(result["semantic_status"], "active")

    def test_quoted_phrases_are_required_in_source_text(self):
        for mode in ("auto", "fulltext", "substring", "hybrid"):
            for query, expected in (
                ('"NETWORK connectivity"', ["101"]),
                ('"migration to" "VLAN configuration"', ["101"]),
                ('"network connectivity" migration', ["101"]),
                ('"network connectivity" certificate', []),
                ('"network  connectivity"', []),
                ('"network migration"', []),
            ):
                with self.subTest(mode=mode, query=query):
                    result = search(self.db, query, mode=mode)
                    self.assertEqual([item["article_number"] for item in result["items"]], expected)

    def test_hybrid_filters_semantic_candidates_by_quoted_phrase(self):
        index_pending(self.db, FixtureEncoder())
        with patch("vki.search.similarity_function", return_value=lambda _: 0.95) as similarity:
            result = search(self.db, '"network connectivity" connection loss', mode="hybrid")
        similarity.assert_called_once_with("connection loss")
        self.assertEqual(result["semantic_status"], "active")
        self.assertEqual([item["article_number"] for item in result["items"]], ["101"])
        self.assertIn("semantic_excerpt", result["items"][0])

    def test_hybrid_falls_back_to_keywords_before_indexing(self):
        result = search(self.db, "certificate", mode="hybrid")
        self.assertEqual(result["semantic_status"], "unavailable")
        self.assertEqual(result["items"][0]["article_number"], "103")

    @unittest.skipUnless(os.environ.get("VKI_EMBEDDING_MODEL_DIR"), "Local E5 model required")
    def test_japanese_query_retrieves_english_kb(self):
        index_pending(self.db, encoder())
        migration_question = "仮想マシンを別のホストに移動した後、ネットワークに接続できない"
        for question, expected, excerpt in (
            (migration_question, "101", "loses network connectivity"),
            ("スナップショットを保存する領域の容量が不足して警告が出る", "102", "runs out of disk capacity"),
            ("管理画面の証明書の有効期限が切れる前に更新する", "103", "management certificate"),
        ):
            with self.subTest(question=question):
                self.assertEqual(search(self.db, question)["total_items"], 0)
                result = search(self.db, question, mode="hybrid")
                self.assertEqual(result["semantic_status"], "active")
                self.assertEqual(result["items"][0]["article_number"], expected)
                self.assertIn(excerpt, result["items"][0]["semantic_excerpt"])
        result = search(self.db, migration_question, mode="hybrid", product=["Network Manager"],
                        updated_date_from="2026-03-01", updated_date_to="2026-03-31")
        self.assertEqual([item["article_number"] for item in result["items"]], ["101"])
