"""Tests for the regression telemetry (synthetic histories in a temp dir; the real history is untouched)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))

from contract import write_output  # noqa: E402
from evaluation import telemetry  # noqa: E402


def metrics(value: float) -> dict:
    return {"cases": 4, **{m: value for m in telemetry.SAMPLE_METRICS}}


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="telemetry_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.history = self.tmp / "history.jsonl"
        self.digests = self.tmp / "digests.json"

    def eval_file(self, name: str, rows: dict) -> Path:
        path = self.tmp / name
        write_output(path, rows)
        return path

    def record(self, eval_path, value=0.5, status_ok=(), seq_ok=(), keep=100, coverage=None):
        return telemetry.record(
            metrics(value), set(status_ok), set(seq_ok), eval_path, 1.0, "", self.history, self.digests, keep, coverage
        )

    @staticmethod
    def coverage(linked=0.75, reachable=("case_1",), surfaced=1.0):
        return {
            "surfaced_ratio": surfaced,
            "state_ratio": 1.0,
            "linked_ratio": linked,
            "cases_reachable": len(reachable),
            "observations": 100,
            "cases": 4,
            "reachable_case_ids": list(reachable),
        }

    def render(self, **kwargs):
        return telemetry.render(telemetry.load_history(self.history), **kwargs)

    def test_run_ids_increase_and_history_is_trimmed(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        for _ in range(4):
            self.record(path, keep=3)
        self.assertEqual([r["run"] for r in telemetry.load_history(self.history)], [2, 3, 4])

    def test_eval_churn_counts_changed_rows(self):
        a = self.eval_file("a.csv", {"case_1": ("COMPLETE", []), "case_2": ("INCOMPLETE", [])})
        b = self.eval_file("b.csv", {"case_1": ("COMPLETE", []), "case_2": ("NOT_APPLICABLE", [])})
        first, second = self.record(a), self.record(b)
        self.assertIsNone(first["eval"]["rows_changed"])
        self.assertEqual(second["eval"]["rows_changed"], 1)
        self.assertEqual(second["eval"]["NOT_APPLICABLE"], 1)

    def test_regression_is_flagged_with_the_cases_that_broke(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        self.record(path, 0.75, {"case_1", "case_2", "case_3"}, {"case_1"})
        self.record(path, 0.5, {"case_1", "case_2"}, set())
        text = self.render()
        self.assertIn("REGRESSION vs #1", text)
        self.assertIn("status   vs #1: broke 1: case_3", text)
        self.assertIn("sequence vs #1: broke 1: case_1", text)

    def test_improvement_lists_fixed_cases(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        self.record(path, 0.5, {"case_1"}, set())
        self.record(path, 0.75, {"case_1", "case_2"}, {"case_2"})
        text = self.render()
        self.assertIn("improved vs #1", text)
        self.assertNotIn("REGRESSION vs", text)
        self.assertIn("status   vs #1: fixed 1: case_2", text)

    def test_below_floor_is_flagged(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        self.record(path, 0.5)
        text = self.render(floors={"status_accuracy": 0.9})
        self.assertIn("BELOW FLOOR 0.900", text)
        self.assertIn("BELOW FLOOR (baseline files): status_accuracy 0.500 < 0.900", text)
        self.assertNotIn("BELOW FLOOR", self.render(floors={"status_accuracy": 0.4}))

    def test_only_the_last_n_runs_are_shown(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        for _ in range(7):
            self.record(path)
        text = self.render(n=5)
        self.assertIn("last 5 of 7 runs", text)
        self.assertNotIn("#2 ", text.split("trend")[0])

    def test_ascii_mode_is_pure_ascii_and_color_adds_escapes(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        self.record(path, 0.75)
        self.record(path, 0.5)
        self.render(ascii_only=True).encode("ascii")
        self.assertIn("\x1b[31m", self.render(color=True))
        self.assertNotIn("\x1b[", self.render(color=False))

    def test_loader_regression_and_reachability_flips(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        self.record(path, coverage=self.coverage(0.75, ["case_1", "case_2"]))
        self.record(path, coverage=self.coverage(0.5, ["case_1"]))
        text = self.render(floors={"linked_ratio": 0.7})
        self.assertIn("evidence loader vs the same gold (4 cases)", text)
        self.assertIn("LOADER REGRESSION vs #1: linked_ratio 75.0% -> 50.0%, cases_reachable 2 -> 1", text)
        self.assertIn("reachable vs #1: broke 1: case_2", text)
        self.assertIn("BELOW FLOOR (baseline files): linked_ratio 50.0% < 70.0%", text)
        self.assertNotIn("LOADER REGRESSION", self.render(n=1))

    def test_loader_improvement_is_not_a_regression(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        self.record(path, coverage=self.coverage(0.5, ["case_1"]))
        self.record(path, coverage=self.coverage(0.75, ["case_1", "case_2"]))
        text = self.render()
        self.assertNotIn("LOADER REGRESSION", text)
        self.assertIn("reachable vs #1: fixed 1: case_2", text)

    def test_history_without_coverage_still_renders(self):
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        self.record(path)  # a run recorded before the loader existed
        self.assertNotIn("evidence loader", self.render())
        self.record(path, coverage=self.coverage())
        text = self.render()
        self.assertIn("surfaced_ratio", text)
        self.assertNotIn("LOADER REGRESSION", text)

    def test_empty_and_single_run_do_not_crash(self):
        self.assertIn("No regression runs", telemetry.render([]))
        path = self.eval_file("e.csv", {"case_1": ("COMPLETE", [])})
        self.record(path)
        self.assertIn("first recorded run", self.render())

    def test_terminal_options_fall_back_on_limited_streams(self):
        class Stream:
            encoding = "ascii"

            def isatty(self):
                return False

        self.assertEqual(telemetry.terminal_options(Stream()), (False, True))


if __name__ == "__main__":
    unittest.main()
