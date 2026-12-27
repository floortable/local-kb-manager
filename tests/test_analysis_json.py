import unittest

from vki.analysis_json import AnalysisJSONError, parse_analysis_json


class AnalysisJSONTest(unittest.TestCase):
    def test_preserves_string_data_while_unwrapping_and_correcting_delimiters(self):
        fence = b"\x60" * 3
        raw = (b"\xef\xbb\xbf" + fence + b'json\n{"body":"first\nsecond\tC:\\\\logs,]",'
               b'"steps":["keep ,}",],}\n' + fence)
        result, fixes = parse_analysis_json(raw)
        self.assertEqual(result, {"body": "first\nsecond\tC:\\logs,]", "steps": ["keep ,}"]})
        self.assertEqual(fixes, ["utf8_bom", "markdown_fence", "trailing_commas", "literal_string_whitespace"])

    def test_valid_escapes_are_preserved_without_normalization(self):
        result, fixes = parse_analysis_json(br'{"body":"\"quoted\" \\path \r\n"}')
        self.assertEqual(result["body"], '"quoted" \\path \r\n')
        self.assertEqual(fixes, [])

    def test_repairs_wrapped_lines_and_unescaped_evidence_quotes_without_altering_value(self):
        slash_newline = bytes([92, 13, 10])
        raw = slash_newline.join([
            b'{', b'  "evidence": [', b'    {',
            b'      "quote": "Error "Step example failed"" ,', b'    },', b'  ]', b'}',
        ])
        result, fixes = parse_analysis_json(raw)
        self.assertEqual(result, {"evidence": [{"quote": 'Error "Step example failed"'}]})
        self.assertEqual(fixes, ["trailing_commas", "line_continuations", "unescaped_evidence_quotes"])

    def test_does_not_repair_ambiguous_evidence_or_backslashes_in_strings(self):
        for raw in (
            b'{\n"quote":"Unclosed "quote"\n}',
            b'{\n"quote":"line' + bytes([92, 10]) + b'break"\n}',
            b'{\n"quote":"one","other":"two "quoted""\n}',
        ):
            with self.subTest(raw=raw), self.assertRaises(AnalysisJSONError):
                parse_analysis_json(raw)

    def test_rejects_invalid_escape_and_reports_original_fenced_coordinates(self):
        fence = b"\x60" * 3
        with self.assertRaisesRegex(AnalysisJSONError, "エスケープ") as failure:
            parse_analysis_json(fence + b'json\n{\n  "body":"C:\\Program Files"\n}\n' + fence)
        self.assertEqual((failure.exception.line, failure.exception.column), (3, 13))

    def test_never_guesses_missing_content_or_duplicate_fields(self):
        for raw in (b'{"term":"unfinished', b'{"term":}', b'{"term":,}', b'[,]',
                    b'{"term":"first","term":"second"}', b'{"term":NaN}', b'{} {}',
                    b'{"term":"invalid\x00"}', b'Explanation before {"term":1}'):
            with self.subTest(raw=raw), self.assertRaises(AnalysisJSONError):
                parse_analysis_json(raw)
