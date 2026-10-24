"""The fault-injection check (code/evaluation/mutation_check.py): every fault is noticed, and no case is dead weight."""
import sys
import unittest
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))

from evaluation import custom_cases, mutation_check  # noqa: E402


class FaultListTests(unittest.TestCase):
    def test_every_fault_still_targets_exactly_one_line(self):
        for fault in mutation_check.FAULTS:
            with self.subTest(fault=fault.label):
                source = (CODE / fault.path).read_text(encoding="utf-8")
                self.assertEqual(source.count(fault.old), 1)
                self.assertNotEqual(fault.old, fault.new)

    def test_fault_labels_are_unique(self):
        labels = [f.label for f in mutation_check.FAULTS]
        self.assertEqual(len(labels), len(set(labels)))


class FaultInjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = mutation_check.check()

    def test_every_injected_fault_is_noticed_by_a_case(self):
        for fault, failing in self.results:
            with self.subTest(fault=fault.label):
                self.assertIsNotNone(failing, "no custom case fails when this fault is injected")
                self.assertTrue(failing, "the fault broke something outside any single case")

    def test_every_case_is_the_one_that_notices_at_least_one_fault(self):
        noticing = {case for _, failing in self.results for case in failing or ()}
        self.assertEqual({c.key for c in custom_cases.CASES} - noticing, set(), "these cases never fail, whatever is broken")


if __name__ == "__main__":
    unittest.main()
