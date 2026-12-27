import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from vki.analyses import (
    MissingAnalysisTarget, ReviewConflict, analysis_package, analysis_result, category_catalog,
    manage_category, review_field, submit_analysis, submit_text_analysis,
)
from vki.analysis_schema import AnalysisError, response_schema
from vki.attention import attention_changes
from vki.importer import scan
from vki.search import search
from vki.views import article


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        migrations = Path(__file__).resolve().parents[1] / "backend/vki"
        for path in sorted(migrations.glob("*.sql")):
            self.db.executescript(path.read_text())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.record = {
            "articleNumber": "101", "title": "Example issue", "url": "https://example.org/kb/101",
            "status": "ok", "parsed": True, "products": ["Example Stack"],
            "fetchedAt": "2026-01-01T00:00:00Z",
            "body": "Issue\nThe service stops. See CVE-2026-1234 and CVE-2026-1235. "
                    "Limited support replaces standard support at end of life.\n\nResolution\nRestart the service.",
        }
        self.import_article()
        self.package = analysis_package(self.db, "101")
        source = self.package["input"]["article"]
        self.version = source["article_version_id"]
        self.evidence = [{"section_id": source["sections"][0]["section_id"], "quote": "The service stops."}]
        legacy = response_schema(self.version, [item["section_id"] for item in source["sections"]],
                                 category_catalog(self.db), schema_version="1.1")
        self.result = {
            "schema_version": "1.1", "prompt_revision": "2", "article_version_id": self.version,
            "fields": {field: {"status": "unknown", "origin": None, "value": None, "evidence": []}
                       for field in legacy["properties"]["fields"]["required"]},
            "category_suggestions": [],
        }
        self.result["fields"]["summary"] = {
            "status": "known", "origin": "explicit", "value": "サービスが停止します。", "evidence": self.evidence,
        }

    def import_article(self):
        (self.root / "article.json").write_text(json.dumps(self.record))
        scan(self.db, self.root, None)

    def test_text_answer_requires_same_kb_and_verifiable_quote(self):
        answer = ("**KB:** 101\n**概要：** サービス停止の記事。\n検索補助: サービスが止まる；応答停止\n"
                  "重要度: 高\n変更: サービスが停止する問題。\n対象: 対象環境の運用者\n"
                  "注目理由: 利用者に影響するため。\n根拠: The service stops.")
        for invalid in (answer.replace("101", "102"), answer.replace("The service stops.", "A different article."),
                        answer.rsplit("\n", 1)[0]):
            with self.subTest(invalid=invalid), self.assertRaises(AnalysisError):
                submit_text_analysis(self.db, "101", self.version, invalid)
        self.assertEqual(self.db.execute("SELECT count(*) FROM kb_analyses").fetchone()[0], 0)
        saved = submit_text_analysis(self.db, "101", self.version, answer)
        self.assertEqual(saved["normalizations"], [])
        analysis = analysis_result(self.db, "101")["analysis"]
        self.assertEqual(analysis["fields"]["summary"]["value"]["value"], "サービス停止の記事。")
        self.assertEqual(analysis["fields"]["attention"]["value"]["value"]["priority"], "high")
        self.assertTrue(search(self.db, "サービスが止まる")["items"][0]["analysis_match"])
        self.assertEqual(attention_changes(self.db)["items"][0]["priority_source"], "analysis")

    def test_text_update_requires_changed_evidence_for_high_priority(self):
        self.record.update(body=self.record["body"] + "\nKeep a backup before continuing.",
                           fetchedAt="2026-02-01T00:00:00Z")
        self.import_article()
        kit = analysis_package(self.db, "101")
        current = kit["input"]["article"]["article_version_id"]
        answer = "KB: 101\n概要: 対象の更新。\n重要度: 高\n根拠: The service stops."
        saved = submit_text_analysis(self.db, "101", current, answer)
        self.assertIn("attention_needs_change_evidence", saved["normalizations"])
        self.assertNotIn("attention", analysis_result(self.db, "101")["analysis"]["fields"])
        saved = submit_text_analysis(self.db, "101", current,
                                     answer.replace("The service stops.", "Keep a backup before continuing."))
        self.assertEqual(saved["normalizations"], [])
        self.assertIn("attention", analysis_result(self.db, "101")["analysis"]["fields"])

    def test_discovery_analysis_feeds_search_and_promotes_only_its_change(self):
        kit = analysis_package(self.db, "101")
        self.assertEqual(set(kit["response_schema"]["properties"]["fields"]["properties"]),
                         {"summary", "search_terms", "attention"})
        self.assertEqual(kit["prompt_revision"], "6")
        self.assertIn("軽微な問題は、頻繁というだけで「高」にしません", kit["prompt"])
        event = kit["input"]["change"]["attention_event_id"]
        self.assertNotIn("category_catalog", kit["input"])
        self.assertEqual(attention_changes(self.db)["counts"]["high"], 1)  # Initial security reference.
        self.record.update(body="Issue\nThe service stops. Retain an offline copy before the transition.",
                           fetchedAt="2026-02-01T00:00:00Z")
        self.import_article()
        kit = analysis_package(self.db, "101")
        source = kit["input"]["article"]
        change = kit["input"]["change"]
        self.assertNotEqual(change["attention_event_id"], event)
        statement = "The service stops. Retain an offline copy before the transition."
        evidence = [{"section_id": source["sections"][0]["section_id"], "quote": statement}]
        claim = {"status": "known", "origin": "inferred"}
        result = {
            "schema_version": "1.3", "prompt_revision": "4", "article_version_id": source["article_version_id"],
            "attention_event_id": change["attention_event_id"],
            "fields": {
                "summary": {**claim, "value": "移行前の保管について説明しています。", "evidence": evidence},
                "search_terms": {**claim, "value": ["移行前バックアップ"], "evidence": evidence},
                "attention": {**claim, "value": {"priority": "high", "change": "移行前の保管が必要になった。",
                    "audience": "移行予定の利用者", "reason": "準備を見直すため。"},
                    "evidence": [{"section_id": "change-added", "quote": statement}]},
            },
        }
        with self.assertRaises(AnalysisError):
            submit_analysis(self.db, "101", {**result, "attention_event_id": event})
        bad = {**result, "fields": {**result["fields"], "attention": {**result["fields"]["attention"],
                                                                     "evidence": evidence}}}
        with self.assertRaises(AnalysisError):
            submit_analysis(self.db, "101", bad)
        saved = submit_analysis(self.db, "101", result)
        attention = attention_changes(self.db)["items"][0]
        self.assertEqual((attention["priority_source"], attention["impact"]), ("analysis", "移行予定の利用者"))
        hit = search(self.db, "移行前バックアップ")["items"][0]
        self.assertTrue(hit["analysis_match"])
        self.assertEqual(search(self.db, "移行前バックアップ", mode="fulltext")["total_items"], 0)
        review_field(self.db, "101", {"analysis_id": saved["analysis_id"], "field": "search_terms",
                                      "status": "incorrect", "note": "検索語を見直す"})
        self.assertEqual(search(self.db, "移行前バックアップ")["total_items"], 0)
        review_field(self.db, "101", {"analysis_id": saved["analysis_id"], "field": "attention",
                                      "status": "incorrect", "note": "判定を見直す"})
        self.assertEqual(attention_changes(self.db)["items"][0]["priority_source"], "rules")

    def test_accepts_incomplete_legacy_analysis_without_generating_legacy_kits(self):
        result = {**self.result, "schema_version": "1.2", "prompt_revision": "3",
                  "fields": {"summary": self.result["fields"]["summary"]}}
        del result["category_suggestions"]
        saved = submit_analysis(self.db, "101", result)
        stored = analysis_result(self.db, "101", analysis_id=saved["analysis_id"])["analysis"]
        self.assertEqual(set(stored["fields"]), {"summary"})
        with self.assertRaises(AnalysisError):
            review_field(self.db, "101", {"analysis_id": saved["analysis_id"], "field": "impact",
                                          "status": "confirmed", "note": ""})

    def test_search_uses_version_matched_analysis_summary_and_review(self):
        saved = submit_analysis(self.db, "101", self.result)
        hit = search(self.db, "service")["items"][0]
        self.assertEqual(hit["summary_source"], "analysis")
        self.assertEqual(hit["summary"], "サービスが停止します。")
        self.assertTrue(any(part["match"] for part in hit["body_match"]))
        self.assertTrue(search(self.db, "サービスが停止")["items"][0]["analysis_match"])
        self.assertEqual(search(self.db, "サービスが停止", mode="fulltext")["total_items"], 0)

        replacement = {**self.result["fields"]["summary"], "value": "確認済みのサービス停止。"}
        reviewed = review_field(self.db, "101", {
            "analysis_id": saved["analysis_id"], "field": "summary", "status": "corrected",
            "note": "表現を更新", "replacement": replacement,
        })
        self.assertEqual(article(self.db, "101")["analysis_summary"], replacement["value"])
        self.assertEqual(search(self.db, "service")["items"][0]["summary"], replacement["value"])
        self.assertEqual(search(self.db, "サービスが停止")["total_items"], 0)
        self.assertTrue(search(self.db, "確認済み")["items"][0]["analysis_match"])
        review_field(self.db, "101", {
            "analysis_id": saved["analysis_id"], "field": "summary", "status": "incorrect",
            "note": "再確認が必要", "base_review_id": reviewed["review_id"],
        })
        self.assertNotIn("summary_source", search(self.db, "service")["items"][0])
        self.assertIsNone(article(self.db, "101")["analysis_summary"])
        self.assertEqual(search(self.db, "確認済み")["total_items"], 0)

        self.record.update(fetchedAt="2026-02-01T00:00:00Z", body="Issue\nNew service symptoms.")
        self.import_article()
        self.assertNotIn("summary_source", search(self.db, "service")["items"][0])

    def test_raw_json_round_trip_and_version_isolation(self):
        self.assertNotIn(self.version, self.package["prompt_text"])
        self.assertIn("KB: 101", self.package["prompt_text"])
        self.assertNotIn("raw_json", self.package["input"]["article"])
        first = submit_analysis(self.db, "101", self.result, "test-model")
        self.assertEqual(first["validation_status"], "validated")
        self.assertTrue(submit_analysis(self.db, "101", self.result, "test-model")["duplicate"])
        summary = analysis_result(self.db, "101")["analysis"]["fields"]["summary"]
        self.assertEqual(summary["value"]["value"], "サービスが停止します。")
        self.assertIsNone(summary["review"])
        self.record.update(fetchedAt="2026-02-01T00:00:00Z", body="Issue\nA revised article.")
        self.import_article()
        self.assertIsNone(analysis_result(self.db, "101")["analysis"])
        self.assertIsNotNone(analysis_result(self.db, "101", self.version)["analysis"])
        with self.assertRaises(MissingAnalysisTarget):
            submit_analysis(self.db, "999", self.result)

    def test_validates_claims_categories_and_multiple_security_ids(self):
        fields = self.result["fields"]
        fields["keywords"]["value"] = ["fabricated"]
        with self.assertRaisesRegex(AnalysisError, "keywords"):
            submit_analysis(self.db, "101", self.result)
        fields["keywords"]["value"] = None
        fields["article_types"] = {"status": "known", "origin": "explicit",
                                   "value": ["type.invented"], "evidence": self.evidence}
        with self.assertRaisesRegex(AnalysisError, "article_types"):
            submit_analysis(self.db, "101", self.result)
        fields["article_types"]["value"] = ["type.troubleshooting", "type.security"]
        fields["security_references"] = {
            "status": "known", "origin": "explicit",
            "value": [{"type": "CVE", "identifier": identifier, "relation": "mentioned"}
                      for identifier in ("CVE-2026-1234", "CVE-2026-1235")],
            "evidence": [{"section_id": self.evidence[0]["section_id"], "quote": "CVE-2026-1234"}],
        }
        with self.assertRaisesRegex(AnalysisError, "CVE-2026-1235"):
            submit_analysis(self.db, "101", self.result)
        fields["security_references"]["evidence"][0]["quote"] = "CVE-2026-1234 and CVE-2026-1235"
        self.assertFalse(submit_analysis(self.db, "101", self.result)["duplicate"])
        fields["summary"]["evidence"] = [{"section_id": self.evidence[0]["section_id"], "quote": "Invented text."}]
        with self.assertRaisesRegex(AnalysisError, "summary"):
            submit_analysis(self.db, "101", self.result)

    def test_review_preserves_original_and_rejects_stale_edits(self):
        key = submit_analysis(self.db, "101", self.result)["analysis_id"]
        payload = {"analysis_id": key, "field": "summary", "status": "incorrect",
                   "note": "影響範囲が広すぎる", "base_review_id": None}
        bad = review_field(self.db, "101", payload)
        with self.assertRaises(ReviewConflict):
            review_field(self.db, "101", payload)
        fix = review_field(self.db, "101", {**payload, "status": "corrected",
                           "base_review_id": bad["review_id"], "replacement": {
                               "status": "known", "origin": "human", "value": "一部のサービスが停止します。",
                               "evidence": [],
                           }})
        review_field(self.db, "101", {**payload, "status": "confirmed", "note": "",
                                     "base_review_id": fix["review_id"]})
        field = analysis_result(self.db, "101")["analysis"]["fields"]["summary"]
        self.assertEqual(field["review"]["status"], "confirmed")
        self.assertEqual(field["original"]["value"], "サービスが停止します。")
        self.assertEqual(field["value"]["value"], "一部のサービスが停止します。")

    def test_candidate_casefold_alias_and_human_approval(self):
        suggestion = {"axis": "features", "label": "Example Feature", "reason": "分類候補", "evidence": self.evidence}
        self.result["category_suggestions"] = [suggestion, {**suggestion, "label": "EXAMPLE FEATURE"}]
        submit_analysis(self.db, "101", self.result)
        candidates = analysis_result(self.db, "101")["analysis"]["category_candidates"]
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["status"], "pending")
        manage_category(self.db, {"action": "accept", "candidate_id": candidates[0]["id"],
                                  "category_id": "feature.example", "label": "Example Technology"})
        catalog = category_catalog(self.db)
        entry = next(row for row in catalog if row["id"] == "feature.example")
        self.assertIn("Example Feature", entry["aliases"])
        self.result["fields"]["features"] = {"status": "known", "origin": "inferred",
                                              "value": ["feature.example"], "evidence": self.evidence}
        submit_analysis(self.db, "101", self.result)
        self.assertEqual(analysis_result(self.db, "101")["analysis"]["category_candidates"][0]["status"], "accepted")

    def test_article_importance_can_be_high_without_incident_ratings(self):
        fields = self.result["fields"]
        fields["importance"] = {
            "status": "known", "origin": "inferred",
            "value": {"level": "high", "reason_codes": ["support_policy", "lifecycle_change"],
                      "rationale": "標準サポートの終了に備えた運用判断が必要になる。"},
            "evidence": [{"section_id": self.evidence[0]["section_id"],
                          "quote": "Limited support replaces standard support at end of life."}],
        }
        key = submit_analysis(self.db, "101", self.result)["analysis_id"]
        result = analysis_result(self.db, "101")["analysis"]["fields"]
        self.assertEqual(result["impact"]["value"]["status"], "unknown")
        self.assertEqual(result["reproducibility"]["value"]["status"], "unknown")
        self.assertEqual(result["importance"]["value"]["value"]["level"], "high")
        review_field(self.db, "101", {
            "analysis_id": key, "field": "importance", "status": "corrected", "note": "条件の適用範囲を確認",
            "base_review_id": None, "replacement": {
                "status": "known", "origin": "human", "evidence": [],
                "value": {"level": "medium", "reason_codes": ["support_policy"], "rationale": "限定された対象向け"},
            },
        })
        reviewed = analysis_result(self.db, "101")["analysis"]["fields"]["importance"]
        self.assertEqual(reviewed["value"]["value"]["level"], "medium")
        self.assertEqual(reviewed["original"]["value"]["level"], "high")

    def test_schema_one_remains_importable_without_article_importance(self):
        legacy = {**self.result, "schema_version": "1.0", "prompt_revision": "1",
                  "fields": {key: value for key, value in self.result["fields"].items() if key != "importance"}}
        old = submit_analysis(self.db, "101", legacy)
        data = analysis_result(self.db, "101")["analysis"]
        self.assertEqual(data["schema_version"], "1.0")
        self.assertNotIn("importance", data["fields"])
        with self.assertRaisesRegex(AnalysisError, "重要度"):
            review_field(self.db, "101", {"analysis_id": old["analysis_id"], "field": "importance",
                         "status": "confirmed", "note": "", "base_review_id": None})
