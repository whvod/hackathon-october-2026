"""The hand-written evaluation cases (code/evaluation/custom_cases.py) must keep passing, and their expectations must be valid."""
import sys
import tempfile
import unittest
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))

from contract import validate_output, write_output  # noqa: E402
from evaluation import custom_cases  # noqa: E402


class CustomCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = custom_cases.run_all()

    def test_every_case_matches_its_expected_answer(self):
        for result in self.results:
            with self.subTest(case=result.case.key):
                self.assertEqual(result.status, result.case.expected_status)
                self.assertEqual(result.steps, result.case.expected_steps())

    def test_there_are_at_least_three_cases_and_all_three_outcomes_occur(self):
        self.assertGreaterEqual(len(self.results), 3)
        self.assertEqual({r.case.expected_status for r in self.results}, {"COMPLETE", "INCOMPLETE", "NOT_APPLICABLE"})

    def test_case_keys_and_request_ids_are_unique(self):
        self.assertEqual(len({c.key for c in custom_cases.CASES}), len(custom_cases.CASES))
        self.assertEqual(len({c.request["case_id"] for c in custom_cases.CASES}), len(custom_cases.CASES))

    def test_the_expected_answers_are_valid_under_the_output_contract(self):
        results = {c.request["case_id"]: (c.expected_status, c.expected_steps()) for c in custom_cases.CASES}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "expected.csv"
            write_output(path, results)
            self.assertEqual(validate_output(path, list(results)), [])

    def test_the_expected_answers_follow_the_evidence_rules(self):
        for case in custom_cases.CASES:
            steps = case.expected_steps()
            with self.subTest(case=case.key):
                if case.expected_status == "COMPLETE":
                    self.assertTrue(steps and all(s["evidence_id"] for s in steps), "a COMPLETE case cites evidence for every step")
                if case.expected_status == "INCOMPLETE":
                    for s in steps:
                        self.assertEqual(bool(s["evidence_id"]), s["phase"] == "FINDING", s)
                if case.expected_status == "NOT_APPLICABLE":
                    self.assertEqual(steps, [])

    def test_the_neighbour_is_never_touched(self):
        for result in self.results:
            with self.subTest(case=result.case.key):
                self.assertEqual({s["resource_id"] for s in result.steps} & custom_cases.NEIGHBOUR_RECORDS, set())


if __name__ == "__main__":
    unittest.main()
