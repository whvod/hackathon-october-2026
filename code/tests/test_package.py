"""The submission archive: what it holds, what it must never hold, and that it runs on a clean machine."""
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))

import package  # noqa: E402
from contract import DATASET  # noqa: E402

SECRET = re.compile(r"AIza[0-9A-Za-z_\-]{30,}|AQ\.[0-9A-Za-z_\-]{30,}|GEMINI_API_KEY\s*=\s*[A-Za-z0-9_\-]{20,}")


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="package_test_")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.path = Path(cls.tmp.name) / "code.zip"
        cls.names = package.build(cls.path)

    def test_it_holds_what_the_submission_needs(self):
        for required in ("README.md", "requirements.txt", "code/main.py", "code/package.py", "code/evaluation/evaluation_report.md",
                         "code/evaluation/usage_report.md", "code/evaluation/custom_cases.py", "code/vision/prompt.py"):
            self.assertIn(required, self.names)

    def test_it_holds_every_screenshot_recording_the_run_replays(self):
        recordings = [n for n in self.names if n.startswith("code/vision/cache/") and n.endswith(".json")]
        self.assertGreaterEqual(len(recordings), 11)

    def test_it_holds_nothing_that_must_stay_out(self):
        for name in self.names:
            with self.subTest(name=name):
                self.assertNotIn("\\", name)
                self.assertFalse(name.startswith(("dataset/", "evidence/")), "the dataset is not submitted")
                self.assertNotIn("__pycache__", name)
                self.assertFalse(Path(name).name.startswith(".env"), "a credentials file")
                self.assertNotIn(Path(name).name, {"history.jsonl", ".last_eval_digests.json", "output.csv", "log.txt"})
                self.assertNotIn(Path(name).suffix.lower(), {".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".pyc"}, "nested archives are rejected")

    def test_no_file_in_it_contains_a_credential(self):
        with zipfile.ZipFile(self.path) as archive:
            for name in self.names:
                text = archive.read(name).decode("utf-8", errors="ignore")
                for match in SECRET.finditer(text):
                    with self.subTest(name=name):
                        self.assertIn("DUMMY", match.group(0), f"{name} holds something that looks like a credential")

    def test_the_names_are_unique_and_every_listed_file_is_in_the_archive(self):
        with zipfile.ZipFile(self.path) as archive:
            self.assertEqual(sorted(archive.namelist()), sorted(self.names))
        self.assertEqual(len(self.names), len(set(self.names)))


class ExclusionRuleTests(unittest.TestCase):
    """The rules, on a synthetic tree that holds one of every kind of file that must stay out."""

    KEEP = ["README.md", "requirements.txt", "code/main.py", "code/vision/cache/a.json", "code/evaluation/evaluation_report.md"]
    LEAVE_OUT = [
        "output.csv", "log.txt", ".env", "dataset/deletion_requests.csv", "evidence/x.pdf",
        "code/__pycache__/m.cpython-312.pyc", "code/tests/__pycache__/t.pyc", "code/stray.pyc",
        "code/.env", "code/.env.txt", "code/.env.local", "code/evaluation/history.jsonl", "code/evaluation/.last_eval_digests.json",
        "code/vendor.zip", "code/data.tar.gz", "code/a.7z", "code/.venv/lib.py", "code/venv/lib.py", "code/node_modules/x.js", "code/.git/config", "code/.DS_Store",
    ]

    def test_only_what_belongs_is_packaged(self):
        with tempfile.TemporaryDirectory(prefix="package_rules_") as tmp:
            root = Path(tmp)
            for name in self.KEEP + self.LEAVE_OUT:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")
            names = package.build(root / "out.zip", root)
        self.assertEqual(sorted(names), sorted(self.KEEP))


@unittest.skipUnless(
    (DATASET / "deletion_requests.csv").exists() and (package.ROOT / "output.csv").exists(),
    "needs the dataset and the repository's output.csv, which are not part of code.zip",
)
class CleanRunTests(unittest.TestCase):
    def test_a_clean_extraction_reproduces_output_csv_byte_for_byte(self):
        with tempfile.TemporaryDirectory(prefix="package_run_") as tmp:
            archive = Path(tmp) / "code.zip"
            package.build(archive)
            result = package.verify(archive)
            self.assertTrue(result.identical, "regenerate output.csv with python code/main.py")
            self.assertIsNone(result.tests_passed)  # the tests of the copy are run only on request


class VerificationTests(unittest.TestCase):
    def test_it_is_ok_only_when_the_output_is_identical_and_no_requested_test_failed(self):
        self.assertTrue(package.Verification(True).ok)
        self.assertTrue(package.Verification(True, tests_passed=True).ok)
        self.assertFalse(package.Verification(True, tests_passed=False).ok)
        self.assertFalse(package.Verification(False).ok)
        self.assertFalse(package.Verification(False, tests_passed=True).ok)


if __name__ == "__main__":
    unittest.main()
