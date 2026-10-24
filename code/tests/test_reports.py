"""The submitted reports must be accurate and current: the usage report is rebuilt from the recordings, and the evaluation report's tables from a fresh run."""
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))

from contract import DATASET, read_rows, write_output  # noqa: E402
from evaluation import evaluation_report, usage_report  # noqa: E402
from evaluation.main import tally  # noqa: E402
from vision.cache import Recording, Recordings  # noqa: E402
from vision.prompt import PROMPT_VERSION  # noqa: E402
from vision.schema import SCHEMA_VERSION  # noqa: E402
from vision.usage import Usage  # noqa: E402


def recording(image, model="gemini-3.8-flash", provider="google", attempts=1, usage=Usage(1000, 200), seconds=2.0) -> Recording:
    return Recording(
        image=image,
        image_sha256="0" * 64,
        provider=provider,
        model=model,
        prompt_version=PROMPT_VERSION,
        schema_version=SCHEMA_VERSION,
        recorded_at="2026-10-24T00:00:00Z",
        attempts=attempts,
        latency_seconds=seconds,
        usage=usage,
        response_text="{}",
        reading={},
    )


class UsageReportContentTests(unittest.TestCase):
    def report(self, recordings, requests=10):
        return usage_report.build_report(recordings, requests, {"a.png": "evidence_02", "b.png": "evidence_01"})

    def test_it_states_every_figure_the_challenge_asks_for(self):
        text = self.report([recording("a.png", usage=Usage(1_000_000, 100_000)), recording("b.png", usage=Usage(1_000_000, 100_000))], requests=4)
        for expected in (
            "| Live model calls during the final run | **0**",
            "| Model providers | Google |",
            "| Models | `gemini-3.8-flash` |",
            "| Model calls behind `output.csv` | 2 ",
            "| Input tokens | 2,000,000 |",
            "| Output tokens | 200,000 ",
            "| Total tokens | 2,200,000 |",
            "| Average tokens per request | **550000.0**",  # 2,200,000 tokens over 4 requests
            "| Estimated total cost | **$2.2500**",  # 2M input x $0.75 + 0.2M output x $3.75, per million = 1.50 + 0.75
            "| Estimated cost per request | **$0.5625000** |",  # $2.25 over 4 requests
            "| **Overall** | | **2** | **2,000,000** | **200,000** | **2,200,000** | **$2.250000** |",
        ):
            self.assertIn(expected, text)

    def test_thinking_tokens_are_billed_as_output(self):
        text = self.report([recording("a.png", usage=Usage(0, 100, thought_tokens=900))])
        self.assertIn("| Output tokens | 1,000 (thinking tokens reported by the API: 900) |", text)

    def test_repair_calls_count_as_calls(self):
        text = self.report([recording("a.png", attempts=2)])
        self.assertIn("| Model calls behind `output.csv` | 2 ", text)

    def test_several_models_get_a_row_each_and_an_overall_row(self):
        text = self.report([recording("a.png"), recording("b.png", model="other-model", provider="acme", usage=Usage(10, 5))])
        self.assertIn("| Acme | `other-model` | 1 | 10 | 5 | 15 | unknown |", text)
        self.assertIn("| Google | `gemini-3.8-flash` | 1 |", text)
        self.assertIn("| Model providers | Acme, Google |", text)
        self.assertIn("| Estimated total cost | **unknown**", text)  # one model has no known price, so no total is invented

    def test_the_per_screenshot_table_is_ordered_by_evidence_id(self):
        text = self.report([recording("a.png"), recording("b.png")])
        self.assertLess(text.index("| evidence_01 | `b.png`"), text.index("| evidence_02 | `a.png`"))

    def test_no_recordings_does_not_crash(self):
        self.assertIn("| Model providers | none |", self.report([]))


@unittest.skipUnless(Recordings().all() and (DATASET / "deletion_requests.csv").exists(), "needs the recordings and the dataset")
class CommittedUsageReportTests(unittest.TestCase):
    def test_the_committed_report_matches_the_recordings(self):
        committed = usage_report.REPORT.read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(committed, usage_report.current_report(), "run python code/evaluation/usage_report.py")

    def test_the_report_never_contains_a_secret(self):
        text = usage_report.REPORT.read_text(encoding="utf-8")
        for marker in ("GEMINI_API_KEY=", "AIza", "AQ.", "Bearer "):
            self.assertNotIn(marker, text)


def step(phase, operation, state, resource, evidence="", system="account_service"):
    return {"step_no": 0, "phase": phase, "system_id": system, "resource_id": resource, "operation": operation, "state": state, "evidence_id": evidence}


def numbered(steps):
    return [{**s, "step_no": i} for i, s in enumerate(steps, 1)]


class TallyTests(unittest.TestCase):
    """The raw counts behind every metric, on two cases small enough to count by hand."""

    def counts(self, gold, pred):
        with tempfile.TemporaryDirectory() as tmp:
            write_output(Path(tmp) / "gold.csv", gold)
            write_output(Path(tmp) / "pred.csv", pred)
            return tally(Path(tmp) / "pred.csv", Path(tmp) / "gold.csv")

    def test_counts_by_hand(self):
        finding = step("FINDING", "REPORT_REMAINING_RECORD", "PRESENT", "a1", "evidence_01")
        remedy = step("REMEDIATION", "DELETE_RECORD", "ABSENT", "a1")
        check = step("VERIFICATION", "VERIFY_RECORD_ABSENT", "ABSENT", "a1")
        gold = {"c1": ("INCOMPLETE", numbered([finding, remedy, check])), "c2": ("COMPLETE", numbered([check]))}
        pred = {"c1": ("INCOMPLETE", numbered([finding, check])), "c2": ("INCOMPLETE", numbered([check]))}
        t = self.counts(gold, pred)
        self.assertEqual((t["cases"], t["status_ok"], t["seq_ok"]), (2, {"c1"}, set()))
        self.assertEqual((t["gold"], t["predicted"], t["matched"]), (4, 3, 3))
        # c1: step 1 matches (7 of 7 fields); step 2 compares the remedy with the check (only phase and operation differ, 5 of 7); step 3 is missing (0 of 7)
        # c2: the single step matches all 7 fields
        self.assertEqual((t["field_ok"], t["field_total"]), (7 + 5 + 0 + 7, 28))
        self.assertEqual(dict(t["gold_by_phase"]), {"FINDING": 1, "REMEDIATION": 1, "VERIFICATION": 2})
        self.assertEqual(dict(t["matched_by_phase"]), {"FINDING": 1, "VERIFICATION": 2})
        self.assertEqual(t["confusion"], Counter({("INCOMPLETE", "INCOMPLETE"): 1, ("COMPLETE", "INCOMPLETE"): 1}))

    def test_a_case_missing_from_the_predictions_counts_as_wrong_everywhere(self):
        gold = {"c1": ("INCOMPLETE", numbered([step("VERIFICATION", "VERIFY_RECORD_ABSENT", "ABSENT", "a1")]))}
        t = self.counts(gold, {})
        self.assertEqual((t["status_ok"], t["matched"], t["field_ok"], t["field_total"]), (set(), 0, 0, 7))
        self.assertEqual(t["confusion"], Counter({("INCOMPLETE", None): 1}))


class EvaluationReportRenderingTests(unittest.TestCase):
    def test_the_headline_shows_every_measure_with_its_counts(self):
        t = {"cases": 4, "status_ok": {"a", "b", "c"}, "seq_ok": {"a", "b"}, "matched": 8, "predicted": 10, "gold": 16, "field_ok": 70, "field_total": 100}
        text = evaluation_report.render_headline(t)
        for expected in ("**75.0%** | 3 of 4 cases", "precision **80.0%**, recall **50.0%**, F1 **61.5%**", "8 of 16 gold steps found; 2 steps that are not in the gold",
                         "**70.0%** | 70 of 100 step fields", "**50.0%** | 2 of 4 cases are exactly right"):
            self.assertIn(expected, text)

    def test_a_table_cell_cannot_break_the_table(self):
        self.assertEqual(evaluation_report.table(["a"], [["x | y\nz"]]).splitlines()[-1], "| x \\| y z |")

    def test_only_generated_blocks_are_replaced(self):
        text = "intro\n<!-- generated:a -->\nold\n<!-- /generated:a -->\nprose\n<!-- generated:b -->\n\n<!-- /generated:b -->\n"
        self.assertEqual(
            evaluation_report.splice(text, {"a": "new A", "b": "new B"}),
            "intro\n<!-- generated:a -->\nnew A\n<!-- /generated:a -->\nprose\n<!-- generated:b -->\nnew B\n<!-- /generated:b -->\n",
        )

    def test_a_block_without_a_marker_or_a_marker_without_a_block_is_an_error(self):
        with self.assertRaises(SystemExit):
            evaluation_report.splice("no markers here", {"a": "x"})
        with self.assertRaises(SystemExit):
            evaluation_report.splice("<!-- generated:b -->\n\n<!-- /generated:b -->", {"a": "x"})

    def test_the_contract_checks_count_each_kind_of_violation(self):
        requests = [{"case_id": "c1", "audit_at": "2026-09-10T00:00:00Z"}, {"case_id": "c2", "audit_at": "2026-09-10T00:00:00Z"}]
        manifest = {"evidence_01": "2026-09-01T00:00:00Z", "evidence_02": "2026-09-20T00:00:00Z"}
        results = {
            "c1": ("INCOMPLETE", [
                step("FINDING", "REPORT_REMAINING_RECORD", "PRESENT", "a", ""),  # a finding without evidence
                step("FINDING", "REPORT_REMAINING_RECORD", "PRESENT", "b", "evidence_09"),  # an id that is not in the manifest
                step("VERIFICATION", "VERIFY_RECORD_ABSENT", "ABSENT", "a", "evidence_01"),  # a future check that cites evidence
            ]),
            "c2": ("COMPLETE", [
                step("VERIFICATION", "VERIFY_RECORD_ABSENT", "ABSENT", "c", ""),  # a completed audit that proves nothing
                step("VERIFICATION", "VERIFY_RECORD_PRESENT", "PRESENT", "d", "evidence_02"),  # evidence captured after the audit
            ]),
        }
        counts = {label.split(" that")[0].split(" captured")[0]: n for label, n, _ in evaluation_report.contract_checks(results, requests, manifest)}
        self.assertEqual(
            list(counts.values()),
            [1, 1, 1, 1, 1],
            "one violation of each kind: " + str(counts),
        )


@unittest.skipUnless((DATASET / "deletion_requests.csv").exists(), "needs the dataset")
class CommittedEvaluationReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = evaluation_report.REPORT.read_text(encoding="utf-8").replace("\r\n", "\n")

    def test_the_generated_tables_match_a_fresh_run(self):
        self.assertEqual(self.text, evaluation_report.current_report(), "run python code/evaluation/evaluation_report.py")

    def test_every_generated_block_is_filled_in(self):
        blocks = list(evaluation_report.MARKER.finditer(self.text))
        self.assertTrue(blocks)
        for block in blocks:
            self.assertTrue(block.group("body").strip(), block.group("name"))

    def test_it_covers_everything_the_challenge_asks_for(self):
        for required in ("Case-level status accuracy", "Step-level accuracy", "Field-level accuracy", "Sequence accuracy",
                         "Additional evaluation cases", "Failures found and improvements made"):
            self.assertIn(required, self.text)
        self.assertGreaterEqual(self.text.count("\n#### Case "), 3)

    def test_it_never_contains_a_secret(self):
        for marker in ("GEMINI_API_KEY=", "AIza", "AQ.", "Bearer "):
            self.assertNotIn(marker, self.text)

    def test_the_evaluation_answers_break_no_contract_rule(self):
        run = evaluation_report.fresh_run()
        manifest = {r["file_id"]: r["captured_at"] for r in read_rows(DATASET / "evidence_files.csv")}
        self.assertEqual(run["validator_errors"], 0)
        checks = evaluation_report.contract_checks(run["eval_pred"], read_rows(DATASET / "deletion_requests.csv"), manifest) + run["grounding"]
        self.assertEqual(len(checks), 7)
        for label, violations, _ in checks:
            with self.subTest(check=label):
                self.assertEqual(violations, 0)


if __name__ == "__main__":
    unittest.main()
