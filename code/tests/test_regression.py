"""Regression tests: python -m unittest discover -s code/tests -v

Also records the run to code/evaluation/history.jsonl and prints the last runs side by side.
Set REGRESSION_NOTE="what changed" to label the run in that view.
"""
import atexit
import functools
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))

from contract import DATASET, OPERATIONS, ROOT, read_rows, validate_output  # noqa: E402
from evaluation import coverage, telemetry  # noqa: E402
from evaluation.main import score, score_detailed  # noqa: E402
from identity import IdentityIndex, email_hash  # noqa: E402
from main import run  # noqa: E402

BASELINE = CODE / "evaluation" / "baseline.json"


@functools.lru_cache(maxsize=1)
def context() -> dict:
    """Run both splits once per session; the tests and the telemetry share the results."""
    tmp = Path(tempfile.mkdtemp(prefix="regression_"))
    start = time.perf_counter()
    sample_out = run("sample", tmp / "sample.csv")
    eval_out = run("eval", tmp / "eval.csv")
    metrics, status_ok, seq_ok = score_detailed(sample_out, DATASET / "sample_output.csv")
    return {
        "tmp": tmp,
        "sample_out": sample_out,
        "eval_out": eval_out,
        "metrics": metrics,
        "status_ok": status_ok,
        "seq_ok": seq_ok,
        "coverage": coverage.cached()[0],
        "seconds": time.perf_counter() - start,
    }


def tearDownModule():
    if not context.cache_info().currsize:
        return  # the pipeline never ran (e.g. only the identity tests were selected)
    ctx = context()
    telemetry.record(
        ctx["metrics"],
        ctx["status_ok"],
        ctx["seq_ok"],
        ctx["eval_out"],
        ctx["seconds"],
        os.environ.get("REGRESSION_NOTE", ""),
        coverage=ctx["coverage"],
    )
    shutil.rmtree(ctx["tmp"], ignore_errors=True)
    context.cache_clear()
    atexit.register(show_telemetry)


def show_telemetry():
    """Printed at process exit so the dashboard is the last thing on screen, after unittest's own summary."""
    color, ascii_only = telemetry.terminal_options(sys.stderr)
    print("\n" + telemetry.render(telemetry.load_history(), 5, color, ascii_only, telemetry.load_floors()), file=sys.stderr)


class IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = IdentityIndex(DATASET)

    def test_every_request_resolves(self):
        for split in ("deletion_requests.csv", "sample_deletion_requests.csv"):
            for case in read_rows(DATASET / split):
                self.assertIsNotNone(self.index.resolve(case["email"], case["audit_at"]), case["case_id"])

    def test_hash_matches_snapshot(self):
        for uid, user in self.index.users.items():
            self.assertEqual(email_hash(user["email"]), user["email_hash"], uid)

    def test_historical_email_resolves_to_same_user(self):
        event = next(e for rows in self.index.events.values() for e in rows if e["field_name"] == "email")
        subject = self.index.resolve(event["old_value"].upper(), "2999-01-01T00:00:00Z")
        self.assertEqual(subject.user_id, event["user_id"])
        self.assertEqual(subject.matched_via, "historical")

    def test_changes_after_audit_at_are_ignored(self):
        event = next(e for rows in self.index.events.values() for e in rows if e["field_name"] == "email")
        before = self.index.subject_at(event["user_id"], "1999-01-01T00:00:00Z")
        self.assertNotIn(event["new_value"].lower(), before.emails)
        self.assertIn(event["old_value"].lower(), before.emails)


class OutputContractTests(unittest.TestCase):
    def test_full_run_is_valid_and_complete(self):
        ids = [r["case_id"] for r in read_rows(DATASET / "deletion_requests.csv")]
        self.assertEqual(len(ids), 518)
        self.assertEqual(validate_output(context()["eval_out"], ids), [])

    def test_run_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            again = run("sample", Path(tmp) / "again.csv").read_bytes()
        self.assertEqual(context()["sample_out"].read_bytes(), again)

    def test_gold_sample_output_passes_validator(self):
        ids = [r["case_id"] for r in read_rows(DATASET / "sample_deletion_requests.csv")]
        self.assertEqual(validate_output(DATASET / "sample_output.csv", ids), [])

    @unittest.skipUnless((ROOT / "problem_statement.md").exists(), "problem_statement.md is not part of code.zip")
    def test_the_operation_table_matches_the_problem_statement(self):
        # The validator and the planner both read contract.OPERATIONS, so a slip in it would be invisible to them.
        text = (ROOT / "problem_statement.md").read_text(encoding="utf-8")
        table = re.findall(r"^\| `(FINDING|REMEDIATION|VERIFICATION)` \| `(\w+)` \| `(\w+)` \|", text, re.M)
        self.assertEqual(len(table), 15)
        self.assertEqual([(operation, (phase, state)) for phase, operation, state in table], list(OPERATIONS.items()))


class ScoreRatchetTests(unittest.TestCase):
    """Fails if any sample metric drops below the committed baseline. Raise baseline.json as scores improve."""

    def test_sample_scores_do_not_regress(self):
        baseline = json.loads(BASELINE.read_text())
        result = context()["metrics"]
        for metric, floor in baseline.items():
            self.assertGreaterEqual(result[metric] + 1e-9, floor, f"{metric} regressed")

    def test_perfect_prediction_scores_one(self):
        gold = DATASET / "sample_output.csv"
        result = score(gold, gold)
        self.assertTrue(all(result[k] == 1.0 for k in ("status_accuracy", "step_f1", "field_accuracy", "sequence_accuracy")))


if __name__ == "__main__":
    unittest.main()
