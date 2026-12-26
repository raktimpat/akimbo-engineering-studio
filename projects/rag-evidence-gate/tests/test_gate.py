"""Independent regression tests for deterministic citation integrity."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from gate import evaluate  # noqa: E402


def valid_payload():
    return {
        "sources": [
            {"id": "s1", "text": "Battery life reached twelve hours during testing."},
            {"id": "s2", "text": "The device supports offline operation without an account."},
        ],
        "claims": [
            {
                "id": "c1",
                "text": "Battery testing yielded twelve hours.",
                "citations": [
                    {"source_id": "s1", "quote": "twelve hours during testing"}
                ],
            },
            {
                "id": "c2",
                "text": "Offline use is available.",
                "citations": [
                    {"source_id": "s2", "quote": "supports offline operation"},
                    {"source_id": "s2", "quote": "without an account"},
                ],
            },
        ],
    }


class EvaluationTests(unittest.TestCase):
    def assert_status(self, payload, status):
        result = evaluate(payload)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["status"], status)
        for key in ("claim_count", "valid_claims", "citation_count", "valid_citations",
                    "claims", "errors", "limitation"):
            self.assertIn(key, result)
        return result

    def test_valid_payload_counts_and_stable_report(self):
        payload = valid_payload()
        report = self.assert_status(payload, "PASS")
        self.assertEqual(report["claim_count"], 2)
        self.assertEqual(report["valid_claims"], 2)
        self.assertEqual(report["citation_count"], 3)
        self.assertEqual(report["valid_citations"], 3)
        self.assertEqual(report, evaluate(deepcopy(payload)))
        self.assertEqual(payload, valid_payload(), "evaluator must not mutate input")
        self.assertEqual([c["claim_id"] for c in report["claims"]], ["c1", "c2"])

    def test_unknown_source_is_not_a_valid_citation(self):
        payload = valid_payload()
        payload["claims"][0]["citations"][0]["source_id"] = "missing"
        result = self.assert_status(payload, "FAIL")
        self.assertEqual(result["valid_claims"], 1)
        self.assertEqual(result["valid_citations"], 2)

    def test_quote_in_different_source_is_not_valid(self):
        payload = valid_payload()
        payload["claims"][0]["citations"][0]["source_id"] = "s2"
        self.assert_status(payload, "FAIL")

    def test_fabricated_quote_is_not_valid(self):
        payload = valid_payload()
        payload["claims"][0]["citations"][0]["quote"] = "ninety-nine hours in deep sleep"
        self.assert_status(payload, "FAIL")

    def test_case_sensitive_quote(self):
        payload = valid_payload()
        payload["claims"][0]["citations"][0]["quote"] = "TWELVE HOURS DURING TESTING"
        self.assert_status(payload, "FAIL")

    def test_no_noncontiguous_quote_match(self):
        payload = valid_payload()
        payload["claims"][0]["citations"][0]["quote"] = "Battery life twelve hours"
        self.assert_status(payload, "FAIL")

    def test_short_quote_fails_even_if_present(self):
        payload = valid_payload()
        payload["claims"][0]["citations"][0]["quote"] = "twelve"
        self.assert_status(payload, "FAIL")

    def test_quote_minimum_length_boundary(self):
        payload = valid_payload()
        payload["sources"][0]["text"] = "prefix abcdefghijkl suffix"
        payload["claims"][0]["citations"][0]["quote"] = "abcdefghijkl"
        self.assert_status(payload, "PASS")

    def test_unicode_nfc_and_whitespace_normalization(self):
        payload = valid_payload()
        payload["sources"][0]["text"] = "Cafe\u0301\tservice\nwas\r\nexcellent."
        payload["claims"][0]["citations"][0]["quote"] = "Café service was excellent."
        self.assert_status(payload, "PASS")

    def test_internal_whitespace_can_collapse(self):
        payload = valid_payload()
        payload["claims"][0]["citations"][0]["quote"] = "twelve\t hours\n during   testing"
        self.assert_status(payload, "PASS")

    def test_no_citation_blocks_claim_and_gate(self):
        payload = valid_payload()
        payload["claims"][0]["citations"] = []
        report = self.assert_status(payload, "FAIL")
        self.assertEqual(report["valid_claims"], 1)
        self.assertEqual(report["citation_count"], 2)

    def test_one_bad_citation_blocks_even_when_other_citation_valid(self):
        payload = valid_payload()
        payload["claims"][1]["citations"][1]["quote"] = "an unsupported fabricated quotation"
        report = self.assert_status(payload, "FAIL")
        self.assertEqual(report["valid_claims"], 1)
        self.assertEqual(report["valid_citations"], 2)

    def test_semantically_unrelated_claim_can_pass_provenance_only(self):
        payload = valid_payload()
        payload["claims"][0]["text"] = "All models are infallible."
        result = self.assert_status(payload, "PASS")
        self.assertTrue(result["limitation"])

    def test_report_does_not_reproduce_raw_payload_text(self):
        payload = valid_payload()
        serialized = json.dumps(evaluate(payload), ensure_ascii=False)
        for item in payload["sources"] + payload["claims"]:
            self.assertNotIn(item["text"], serialized)
        for claim in payload["claims"]:
            for citation in claim["citations"]:
                self.assertNotIn(citation["quote"], serialized)

    def test_invalid_input_shapes(self):
        cases = [
            None, [], 123, {}, {"sources": [], "claims": []},
            {"sources": "not-a-list", "claims": valid_payload()["claims"]},
            {"sources": valid_payload()["sources"], "claims": None},
            {"sources": [], "claims": valid_payload()["claims"]},
            {"sources": valid_payload()["sources"], "claims": []},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assert_status(case, "INVALID")

    def test_malformed_nested_fields(self):
        cases = [
            ("sources", 0, "id", ""),
            ("sources", 0, "id", " \t "),
            ("sources", 0, "id", 123),
            ("sources", 0, "text", " \n "),
            ("sources", 0, "text", False),
            ("claims", 0, "id", ""),
            ("claims", 0, "text", ""),
            ("claims", 0, "citations", {}),
            ("claims", 0, "citations", [None]),
            ("claims", 0, "citations", [{"source_id": "s1"}]),
            ("claims", 0, "citations", [{"source_id": " ", "quote": "twelve hours during testing"}]),
            ("claims", 0, "citations", [{"source_id": "s1", "quote": " "}]),
            ("claims", 0, "citations", [{"source_id": "s1", "quote": False}]),
        ]
        for collection, index, field, value in cases:
            with self.subTest(collection=collection, field=field, value=value):
                payload = valid_payload()
                payload[collection][index][field] = value
                self.assert_status(payload, "INVALID")

    def test_duplicate_source_claim_and_citation(self):
        source_dup = valid_payload()
        source_dup["sources"].append(deepcopy(source_dup["sources"][0]))
        claim_dup = valid_payload()
        claim_dup["claims"].append(deepcopy(claim_dup["claims"][0]))
        citation_dup = valid_payload()
        citation_dup["claims"][0]["citations"].append(
            deepcopy(citation_dup["claims"][0]["citations"][0])
        )
        for case in (source_dup, claim_dup, citation_dup):
            with self.subTest(case=case):
                self.assert_status(case, "INVALID")


class CLITests(unittest.TestCase):
    def run_input(self, data, expected_code, expected_status):
        proc = subprocess.run(
            [sys.executable, str(PROJECT / "gate.py"), "-"],
            input=data,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, expected_code, proc.stderr.decode(errors="replace"))
        report = json.loads(proc.stdout)
        self.assertEqual(report["status"], expected_status)
        return report

    def test_cli_pass_fail_invalid_exit_codes(self):
        payload = valid_payload()
        self.run_input(json.dumps(payload).encode(), 0, "PASS")
        payload["claims"][0]["citations"] = []
        self.run_input(json.dumps(payload).encode(), 1, "FAIL")
        self.run_input(b"{not json}", 2, "INVALID")

    def test_cli_duplicate_json_keys(self):
        self.run_input(b'{"sources":[],"sources":[],"claims":[]}', 2, "INVALID")

    def test_cli_nonstandard_json_constant(self):
        self.run_input(b'{"sources":NaN,"claims":[]}', 2, "INVALID")

    def test_cli_invalid_utf8(self):
        self.run_input(b"\xff\xfe\x00", 2, "INVALID")

    def test_cli_oversized_stdin(self):
        self.run_input(b" " * (1024 * 1024 + 1), 2, "INVALID")

    def test_cli_reads_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "case.json"
            path.write_text(json.dumps(valid_payload()), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(PROJECT / "gate.py"), str(path)],
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
            self.assertEqual(json.loads(proc.stdout)["status"], "PASS")

    def test_cli_unreadable_file(self):
        with tempfile.TemporaryDirectory() as directory:
            proc = subprocess.run(
                [sys.executable, str(PROJECT / "gate.py"), str(Path(directory) / "nonexistent.json")],
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 2, proc.stderr.decode(errors="replace"))
            self.assertEqual(json.loads(proc.stdout)["status"], "INVALID")


if __name__ == "__main__":
    unittest.main()
