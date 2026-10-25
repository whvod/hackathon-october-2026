"""The trace stager: it removes every credential from the copy, changes nothing else, and never copies what must stay out."""
import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))

import stage_trace as st  # noqa: E402

GOOGLE_STYLE = "AQ." + "DUMMY" * 10  # 53 characters, shaped like the key in .env
OTHER_SHAPES = [
    "AIza" + "DUMMY" * 7,
    "ghp_" + "DUMMY" * 8,
    "github_pat_" + "DUMMY" * 8,
    "sk-" + "DUMMY" * 5,
    "AKIA" + "DUMMY" * 3 + "XYZ",
    "Bearer " + "DUMMY" * 6,
]
PLAIN_SECRET = "a-secret-that-has-no-key-shape-" + "7" * 12


class RedactionTests(unittest.TestCase):
    def test_a_key_shaped_string_becomes_a_marker_of_the_same_length_and_json_stays_valid(self):
        data = json.dumps({"text": f"the key is {GOOGLE_STYLE}, thanks"}).encode()
        clean, count = st.redact(data, [])
        self.assertEqual(count, 1)
        self.assertEqual(len(clean), len(data))
        self.assertNotIn(GOOGLE_STYLE.encode(), clean)
        self.assertIn(b"[REDACTED_", clean)
        self.assertTrue(json.loads(clean)["text"].endswith(", thanks"))

    def test_every_known_shape_is_found(self):
        for sample in OTHER_SHAPES:
            with self.subTest(shape=sample[:6]):
                clean, count = st.redact(f"x {sample} y".encode(), [])
                self.assertEqual(count, 1)
                self.assertNotIn(sample.encode(), clean)

    def test_a_value_known_from_the_env_file_is_found_even_when_it_has_no_key_shape(self):
        clean, count = st.redact(f"password={PLAIN_SECRET}!".encode(), [PLAIN_SECRET.encode()])
        self.assertEqual(count, 1)
        self.assertNotIn(PLAIN_SECRET.encode(), clean)

    def test_text_without_a_secret_is_untouched(self):
        data = b'{"tokens": 15140, "note": "set GEMINI_API_KEY=your-key in .env"}'
        self.assertEqual(st.redact(data, []), (data, 0))

    def test_leftovers_counts_what_is_still_there(self):
        self.assertEqual(st.leftovers(GOOGLE_STYLE.encode(), []), 1)
        self.assertEqual(st.leftovers(PLAIN_SECRET.encode(), [PLAIN_SECRET.encode()]), 1)
        self.assertEqual(st.leftovers(b"-----BEGIN RSA PRIVATE KEY-----", []), 1)
        self.assertEqual(st.leftovers(b"nothing here", [PLAIN_SECRET.encode()]), 0)


class SecretValueTests(unittest.TestCase):
    def values(self, env_text, environ=None, encoding="utf-8"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_bytes(env_text.encode(encoding))
            return st.secret_values(path, environ or {})

    def test_values_come_from_the_env_file_and_the_environment(self):
        long_a, long_b, long_c = "A" * 20, "B" * 20, "C" * 20
        values = self.values(f"# a comment\nGEMINI_API_KEY={long_a}\nexport OTHER_TOKEN=\"{long_b}\"\nNAME=not-a-secret-name-but-long-enough\n", {"MY_SECRET": long_c, "PATH": "/usr/bin" * 5})
        self.assertEqual(sorted(values), sorted(v.encode() for v in (long_a, long_b, long_c)))

    def test_short_values_are_ignored(self):
        self.assertEqual(self.values("API_KEY=short\n"), [])

    def test_a_utf16_env_file_is_read_like_the_program_reads_it(self):
        self.assertEqual(self.values("\ufeffGEMINI_API_KEY=" + "Z" * 20 + "\n", encoding="utf-16"), [("Z" * 20).encode()])

    def test_a_missing_env_file_is_fine(self):
        self.assertEqual(st.secret_values(Path("does-not-exist"), {}), [])


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="stage_trace_test_")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.sessions = self.base / "session-state"
        self.repo = self.base / "the-challenge-repo"
        self.session = self.make_session("session-a", mentions_repo=True)
        self.make_session("session-b", mentions_repo=False)

    def make_session(self, name, mentions_repo):
        folder = self.sessions / name
        (folder / "checkpoints").mkdir(parents=True)
        (folder / "workspace.yaml").write_text(f"cwd: C:/work/{self.repo.name if mentions_repo else 'something-else'}\n", encoding="utf-8")
        lines = [json.dumps({"n": i, "text": f"line {i}"}) for i in range(3)] + [json.dumps({"text": f"diff of .env: {GOOGLE_STYLE} and {PLAIN_SECRET}"})]
        (folder / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (folder / "checkpoints" / "001.md").write_text(f"summary mentions {OTHER_SHAPES[0]}\n", encoding="utf-8")
        for left_out in (".workspace-fork.lock", "inuse.1.lock", "inuse.1.hold", "config.json", "auth.json", ".env", "session-store.db"):
            (folder / left_out).write_text("must not be copied", encoding="utf-8")
        with closing(sqlite3.connect(folder / "session.db")) as db:
            db.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
            db.executemany("INSERT INTO notes (body) VALUES (?)", [(f"the key {GOOGLE_STYLE}",), ("ordinary text",)])
            db.commit()
        return folder

    def stage(self, secrets=None):
        destination = self.base / "agent-trace"
        found = st.find_sessions(self.sessions, self.repo)
        return destination, st.stage(found, destination, [PLAIN_SECRET.encode()] if secrets is None else secrets)

    def test_only_the_session_that_names_the_repository_is_found(self):
        self.assertEqual([p.name for p in st.find_sessions(self.sessions, self.repo)], ["session-a"])
        self.assertEqual(st.find_sessions(self.base / "missing", self.repo), [])

    def test_the_copy_holds_the_trace_and_nothing_that_must_stay_out(self):
        destination, report = self.stage()
        names = sorted(p.relative_to(destination / "copilot" / "session-a").as_posix() for p in (destination / "copilot").rglob("*") if p.is_file())
        self.assertEqual(names, ["checkpoints/001.md", "events.jsonl", "session.db", "workspace.yaml"])
        self.assertEqual(report["problems"], [])
        self.assertFalse((destination / "copilot" / "session-b").exists())

    def test_no_credential_is_left_and_everything_else_is_unchanged(self):
        destination, report = self.stage()
        copied = destination / "copilot" / "session-a"
        events = (copied / "events.jsonl").read_bytes()
        for secret in (GOOGLE_STYLE, PLAIN_SECRET, *OTHER_SHAPES[:1]):
            for path in copied.rglob("*"):
                if path.is_file():
                    self.assertNotIn(secret.encode(), path.read_bytes(), path.name)
        original = (self.session / "events.jsonl").read_bytes()
        self.assertEqual(len(events), len(original))
        rows = [json.loads(line) for line in events.splitlines()]
        self.assertEqual([r.get("text") for r in rows[:3]], ["line 0", "line 1", "line 2"])
        self.assertEqual(report["redactions"], {"session-a/events.jsonl": 2, "session-a/checkpoints/001.md": 1, "session-a/session.db": 1})

    def test_the_database_is_still_a_valid_database_without_the_key(self):
        destination, report = self.stage()
        with closing(sqlite3.connect(destination / "copilot" / "session-a" / "session.db")) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            bodies = [row[0] for row in db.execute("SELECT body FROM notes ORDER BY id")]
        self.assertTrue(bodies[0].startswith("the key [REDACTED_"))
        self.assertEqual(bodies[1], "ordinary text")

    def test_the_originals_are_never_changed(self):
        before = {p.name: p.read_bytes() for p in self.session.rglob("*") if p.is_file()}
        self.stage()
        self.assertEqual({p.name: p.read_bytes() for p in self.session.rglob("*") if p.is_file()}, before)

    def test_anything_left_behind_stops_the_run(self):
        with mock.patch.object(st, "redact", lambda data, secrets: (data, 0)):
            _, report = self.stage()
        self.assertTrue(report["problems"])
        self.assertTrue(all("credential-like" in line for line in report["problems"] if "events.jsonl" in line))

    def test_the_archive_uses_forward_slashes_and_one_top_level_folder(self):
        destination, _ = self.stage()
        archive = self.base / "agent-trace.zip"
        self.assertEqual(st.zip_folder(destination, archive), 4)
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
        self.assertTrue(all(n.startswith("agent-trace/copilot/session-a/") and "\\" not in n for n in names))

    def test_staging_twice_does_not_keep_stale_files(self):
        destination, _ = self.stage()
        (destination / "copilot" / "stale.txt").write_text("old", encoding="utf-8")
        self.stage()
        self.assertFalse((destination / "copilot" / "stale.txt").exists())


if __name__ == "__main__":
    unittest.main()
