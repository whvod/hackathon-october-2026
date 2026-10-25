"""Vision tests: the schema contract, the recording store, extraction against a fake model, the provider adapter against
a mock server, and how a transcription becomes observations and a plan. None of them calls a real model."""
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(CODE / "tests"))

from contract import DATASET  # noqa: E402
from evidence import EvidenceStore  # noqa: E402
from evidence.audit import unsurfaced_mentions  # noqa: E402
from evidence.screensrc import load_screenshot, reading_text, review, screen_state  # noqa: E402
from pipeline import Pipeline  # noqa: E402
from support import write_dataset  # noqa: E402
from vision import extract  # noqa: E402
from vision.cache import Recording, Recordings, image_digest  # noqa: E402
from vision.client import GeminiClient, ModelError, Reply, TransientError, api_key_problem, load_env_file  # noqa: E402
from vision.extract import ExtractionError, read_image  # noqa: E402
from vision.prompt import PROMPT_VERSION  # noqa: E402
from vision.schema import READING_SCHEMA, SCHEMA_VERSION, Reading, ReadingError, parse_reading  # noqa: E402
from vision.usage import PRICES, Usage, estimate_cost, summarize  # noqa: E402

def sdk_available() -> bool:
    """Whether google-genai is installed. find_spec raises, instead of returning None, when the parent package is missing."""
    try:
        return importlib.util.find_spec("google.genai") is not None
    except ModuleNotFoundError:
        return False


SDK_AVAILABLE = sdk_available()


def reading_dict(**fields) -> dict:
    return {"title": "", "subtitle": "", "badges": [], "cards": [], "columns": [], "rows": [], "panel_title": "", "panel_fields": [], **fields}


def pair(label, value) -> dict:
    return {"label": label, "value": value}


def recording(image=b"png-bytes", name="console.png", reading=None, **overrides) -> Recording:
    reading = reading_dict(title="T") if reading is None else reading
    values = dict(
        image=name,
        image_sha256=image_digest(image),
        provider="fake",
        model="fake-1",
        prompt_version=PROMPT_VERSION,
        schema_version=SCHEMA_VERSION,
        recorded_at="2026-10-01T00:00:00Z",
        attempts=1,
        latency_seconds=1.5,
        usage=Usage(1000, 200),
        response_text=json.dumps(reading),
        reading=reading,
    )
    values.update(overrides)
    return Recording(**values)


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vision_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.recordings = Recordings(self.dir / "cache")


# ---- the contract ------------------------------------------------------------------------------------------


class SchemaTests(unittest.TestCase):
    def test_a_complete_answer_parses_and_round_trips(self):
        data = reading_dict(
            title="Archives", subtitle="Prod", badges=["Healthy"], cards=[pair("Health", "OK")],
            columns=["ID", "Account"], rows=[["backup_1", "a@x.com"], ["backup_2", "—"]],
            panel_title="backup_1", panel_fields=[pair("Region", "eu")],
        )
        reading = parse_reading(data)
        self.assertEqual(reading.rows[1], ("backup_2", "—"))
        self.assertEqual(reading.to_dict(), data)
        self.assertEqual(parse_reading(json.dumps(data)), reading)

    def test_whitespace_is_normalized_and_a_fenced_answer_is_accepted(self):
        fenced = "```json\n" + json.dumps(reading_dict(title="  Two   words ")) + "\n```"
        self.assertEqual(parse_reading(fenced).title, "Two words")

    def test_the_schema_and_the_reading_describe_the_same_fields(self):
        self.assertEqual(set(READING_SCHEMA["properties"]), set(READING_SCHEMA["required"]))
        self.assertEqual(set(READING_SCHEMA["required"]), set(Reading.__slots__))

    def test_bad_answers_are_rejected_with_a_message_the_model_can_act_on(self):
        cases = {
            "not json": "not valid JSON",
            "[1, 2]": "single JSON object",
            json.dumps({"title": "x"}): "missing keys",
            json.dumps(reading_dict(columns=["A", "B"], rows=[["only one"]])): "row 1 has 1 cells but the table has 2 columns",
            json.dumps(reading_dict(title=7)): "title must be a string",
            json.dumps(reading_dict(rows="nope")): "rows must be a list",
            json.dumps(reading_dict(cards=[{"label": "x"}])): "label and a value",
            json.dumps(reading_dict(badges="Live")): "badges must be a list",
        }
        for text, expected in cases.items():
            with self.subTest(text=text[:40]), self.assertRaises(ReadingError) as raised:
                parse_reading(text)
            self.assertIn(expected, str(raised.exception))


# ---- the recording store -----------------------------------------------------------------------------------


class RecordingStoreTests(TempDirTestCase):
    def test_a_saved_recording_is_found_by_the_image_content(self):
        saved = recording()
        path = self.recordings.save(saved)
        self.assertTrue(path.name.startswith("console.") and path.name.endswith(".fake-1.json"), path.name)
        self.assertEqual(self.recordings.find(image_digest(b"png-bytes")), saved)
        self.assertIsNone(self.recordings.find(image_digest(b"other bytes")))

    def test_the_newest_recording_wins(self):
        self.recordings.save(recording(recorded_at="2026-10-01T00:00:00Z", model="a"))
        newer = recording(recorded_at="2026-10-02T00:00:00Z", model="b")
        self.recordings.save(newer)
        self.assertEqual(self.recordings.find(image_digest(b"png-bytes")), newer)

    def test_a_recording_made_with_another_prompt_or_schema_is_stale(self):
        self.recordings.save(recording())
        digest = image_digest(b"png-bytes")
        with mock.patch("vision.cache.PROMPT_VERSION", "screen-v2"):
            self.assertIsNone(self.recordings.find(digest))
        with mock.patch("vision.cache.SCHEMA_VERSION", SCHEMA_VERSION + 1):
            self.assertIsNone(self.recordings.find(digest))
        self.assertIsNotNone(self.recordings.find(digest))

    def test_damaged_files_are_skipped_not_fatal(self):
        good = recording()
        self.recordings.save(good)
        directory = self.recordings.directory
        (directory / "garbage.json").write_text("{not json", encoding="utf-8")
        (directory / "partial.json").write_text(json.dumps({"image": "x"}), encoding="utf-8")
        broken = recording(model="broken").to_json()
        broken["reading"] = {"title": "x"}  # fails the schema when loaded
        (directory / "broken.json").write_text(json.dumps(broken), encoding="utf-8")
        self.assertEqual(self.recordings.all(), [good])

    def test_a_missing_directory_has_no_recordings(self):
        self.assertEqual(Recordings(self.dir / "nowhere").all(), [])


# ---- asking a model ----------------------------------------------------------------------------------------


class FakeClient:
    provider, model = "fake", "fake-1"

    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def read(self, image, mime_type, system, instruction, schema):
        self.calls.append({"mime": mime_type, "system": system, "instruction": instruction, "schema": schema})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


GOOD = reading_dict(title="Archives", columns=["ID"], rows=[["backup_1"]])


def answer(text=None, input_tokens=1000, output_tokens=200) -> Reply:
    return Reply(json.dumps(GOOD) if text is None else text, Usage(input_tokens, output_tokens))


class ExtractionTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.image = self.dir / "console.png"
        self.image.write_bytes(b"png-bytes")
        self.sleeps, self.logs = [], []

    def read(self, client, **kwargs):
        return read_image(self.image, client, self.recordings, sleep=self.sleeps.append, log=self.logs.append, **kwargs)

    def test_a_first_read_asks_the_model_and_records_the_answer(self):
        client = FakeClient(answer())
        recorded, fresh = self.read(client)
        self.assertTrue(fresh)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual((client.calls[0]["mime"], client.calls[0]["schema"]), ("image/png", READING_SCHEMA))
        self.assertEqual((recorded.model, recorded.attempts, recorded.usage, recorded.reading), ("fake-1", 1, Usage(1000, 200), GOOD))
        self.assertEqual(self.recordings.find(image_digest(b"png-bytes")), recorded)

    def test_a_second_read_replays_without_calling_the_model(self):
        self.read(FakeClient(answer()))
        client = FakeClient()
        _, fresh = self.read(client)
        self.assertFalse(fresh)
        self.assertEqual(client.calls, [])

    def test_refresh_asks_again(self):
        self.read(FakeClient(answer()))
        client = FakeClient(answer())
        _, fresh = self.read(client, refresh=True)
        self.assertTrue(fresh)
        self.assertEqual(len(client.calls), 1)

    def test_a_changed_image_needs_a_new_reading(self):
        self.read(FakeClient(answer()))
        self.image.write_bytes(b"different bytes")
        client = FakeClient(answer())
        _, fresh = self.read(client)
        self.assertTrue(fresh)

    def test_a_rejected_answer_gets_one_retry_that_says_why(self):
        client = FakeClient(answer("not json", 1000, 10), answer())
        recorded, _ = self.read(client)
        self.assertEqual((recorded.attempts, recorded.usage), (2, Usage(2000, 210)))
        self.assertIn("not valid JSON", client.calls[1]["instruction"])
        self.assertNotIn("rejected", client.calls[0]["instruction"])

    def test_two_rejected_answers_record_nothing(self):
        with self.assertRaises(ExtractionError):
            self.read(FakeClient(answer("nope"), answer("{}")))
        self.assertEqual(self.recordings.all(), [])

    def test_a_temporary_failure_is_retried_with_growing_pauses(self):
        client = FakeClient(TransientError("busy"), TransientError("busy"), answer())
        recorded, _ = self.read(client)
        self.assertEqual(self.sleeps, [extract.FIRST_BACKOFF_SECONDS, extract.FIRST_BACKOFF_SECONDS * 2])
        self.assertEqual(recorded.attempts, 1)  # a failed request is not a billed answer

    def test_the_providers_retry_after_is_honoured_up_to_a_limit(self):
        self.read(FakeClient(TransientError("slow down", retry_after=7), TransientError("slow", retry_after=9999), answer()))
        self.assertEqual(self.sleeps, [7, extract.MAX_WAIT_SECONDS])

    def test_a_failure_that_never_clears_is_raised(self):
        client = FakeClient(*[TransientError("busy")] * extract.MAX_TRANSIENT_TRIES)
        with self.assertRaises(TransientError):
            self.read(client)
        self.assertEqual(len(self.sleeps), extract.MAX_TRANSIENT_TRIES - 1)

    def test_a_permanent_failure_is_not_retried(self):
        client = FakeClient(ModelError("invalid key"))
        with self.assertRaises(ModelError):
            self.read(client)
        self.assertEqual((len(client.calls), self.sleeps), (1, []))

    def test_the_manifest_lists_only_images(self):
        root = self.dir / "ds"
        root.mkdir()
        write_dataset(root, [("evidence_01", "evidence/images/a.png", b"x", "2026-01-01T00:00:00Z"), ("evidence_02", "evidence/logs/a.log", "x", "2026-01-01T00:00:00Z")])
        self.assertEqual([(i, p.name) for i, p in extract.manifest_images(root)], [("evidence_01", "a.png")])


class CommandTests(unittest.TestCase):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = extract.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_lists_the_images_and_sends_nothing(self):
        with mock.patch.object(extract, "GeminiClient", side_effect=AssertionError("a dry run must not start a client")):
            code, out, _ = self.run_main("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("dry run: nothing was sent", out)

    def test_an_unknown_image_name_is_an_error(self):
        self.assertEqual(self.run_main("--only", "no-such-image")[0], 1)

    def test_a_live_run_without_a_key_stops_before_calling_anything_and_says_why(self):
        nowhere = Path(tempfile.gettempdir()) / "no-such-directory" / ".env"  # never the real .env, which may hold a real key
        with mock.patch.dict(os.environ), mock.patch.object(extract, "ENV_FILE", nowhere), mock.patch.object(
            extract, "GeminiClient", side_effect=AssertionError("must not start a client without a key")
        ):
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("GOOGLE_API_KEY", None)
            code, _, err = self.run_main("--refresh", "--only", "marketing")
        self.assertEqual(code, 2)
        self.assertIn(f"there is no .env file at {nowhere}", err)


class EnvFileTests(TempDirTestCase):
    def test_the_env_file_fills_missing_variables_and_never_overrides(self):
        path = self.dir / ".env"
        path.write_text("# comment\n\nVISION_TEST_NEW=from-file\nVISION_TEST_QUOTED='quoted value'\nVISION_TEST_KEPT=from-file\nnot a pair\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"VISION_TEST_KEPT": "from-env"}):
            load_env_file(path)
            self.assertEqual(
                (os.environ["VISION_TEST_NEW"], os.environ["VISION_TEST_QUOTED"], os.environ["VISION_TEST_KEPT"]),
                ("from-file", "quoted value", "from-env"),
            )
        self.assertNotIn("VISION_TEST_NEW", os.environ)
        load_env_file(self.dir / "missing.env")  # a missing file is fine

    def load(self, content: bytes) -> dict:
        path = self.dir / ".env"
        path.write_bytes(content)
        with mock.patch.dict(os.environ):
            load_env_file(path)
            return {k: v for k, v in os.environ.items() if k.startswith("VISION_TEST_")}

    def test_a_byte_order_mark_utf16_and_export_lines_are_understood(self):
        self.assertEqual(self.load("\ufeffVISION_TEST_A=one\r\n".encode("utf-8")), {"VISION_TEST_A": "one"})  # Notepad
        self.assertEqual(self.load("VISION_TEST_B=two\r\n".encode("utf-16")), {"VISION_TEST_B": "two"})  # PowerShell >
        self.assertEqual(self.load(b"export VISION_TEST_C=three\n"), {"VISION_TEST_C": "three"})  # copied from a bash guide
        self.assertEqual(self.load(b"  VISION_TEST_D = 'four'  \n"), {"VISION_TEST_D": "four"})

    def test_lines_that_are_not_name_value_pairs_are_ignored(self):
        content = b"just-a-bare-value\nbad name=1\n=empty-name\nVISION_TEST_OK=1\n"
        self.assertEqual(self.load(content), {"VISION_TEST_OK": "1"})

    def test_a_file_that_cannot_be_decoded_is_skipped_not_fatal(self):
        self.assertEqual(self.load(b"\x80\x81\x82\nVISION_TEST_X=1\n"), {})


class ApiKeyProblemTests(TempDirTestCase):
    """The explanation printed when no key is found: specific enough to fix, and never a leak of the key."""

    SECRET = "AIzaSyDUMMYDUMMYDUMMYDUMMYDUMMY1234567"

    def problem(self, content=None, *, load=True, env=None, name=".env") -> str | None:
        path = self.dir / name
        if content is not None:
            path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        with mock.patch.dict(os.environ, env or {}):
            if not env:
                os.environ.pop("GEMINI_API_KEY", None)
                os.environ.pop("GOOGLE_API_KEY", None)
            if load:
                load_env_file(self.dir / ".env")  # what the program loads, whatever the content was saved as
            return api_key_problem(self.dir / ".env")

    def test_no_problem_when_a_key_is_available(self):
        self.assertIsNone(self.problem(f"GEMINI_API_KEY={self.SECRET}\n"))
        self.assertIsNone(self.problem(f"GOOGLE_API_KEY={self.SECRET}\n"))
        self.assertIsNone(self.problem(None, env={"GEMINI_API_KEY": self.SECRET}))  # the real environment needs no file

    def test_a_misspelled_name_is_pointed_out(self):
        message = self.problem(f"GEMENI_API_KEY={self.SECRET}\n")
        self.assertIn("defines GEMENI_API_KEY", message)
        self.assertIn("reads GEMINI_API_KEY (or GOOGLE_API_KEY)", message)
        self.assertNotIn(self.SECRET, message)

    def test_wrong_capital_letters_are_pointed_out(self):
        self.assertIn("defines gemini_api_key", self.problem(f"gemini_api_key={self.SECRET}\n", load=False))

    def test_an_empty_value_is_pointed_out(self):
        self.assertIn("nothing after the = sign", self.problem("GEMINI_API_KEY=\n"))

    def test_unrelated_variables_are_counted_but_not_named(self):
        message = self.problem(f"OPENAI_API_KEY={self.SECRET}\nTHING=2\n")
        self.assertIn("defines 2 variable(s)", message)
        self.assertNotIn("OPENAI_API_KEY", message)
        self.assertNotIn(self.SECRET, message)

    def test_a_key_pasted_without_a_name_is_never_echoed(self):
        message = self.problem(f"{self.SECRET}\n")
        self.assertIn("defines 0 variable(s)", message)
        self.assertNotIn(self.SECRET, message)

    def test_a_key_used_as_the_name_is_never_echoed(self):
        message = self.problem(f"{self.SECRET}=\n")
        self.assertIn("defines 1 variable(s)", message)
        self.assertNotIn(self.SECRET, message)

    def test_a_missing_file_is_reported_with_its_path(self):
        message = self.problem()
        self.assertIn(f"there is no .env file at {self.dir / '.env'}", message)
        self.assertIn("GEMINI_API_KEY=your-key", message)

    def test_a_file_saved_with_a_txt_extension_is_recognised(self):
        message = self.problem("GEMINI_API_KEY=x\n", name=".env.txt")
        self.assertIn("Rename .env.txt to .env", message)

    def test_an_undecodable_file_is_reported(self):
        self.assertIn("could not be read (UnicodeDecodeError)", self.problem(b"\x80\x81\x82"))

    def test_without_a_file_the_message_is_generic(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("GOOGLE_API_KEY", None)
            self.assertEqual(api_key_problem(), "No API key found: set GEMINI_API_KEY (or GOOGLE_API_KEY) in the environment.")


# ---- the provider adapter, against a mock server ----------------------------------------------------------


@unittest.skipUnless(SDK_AVAILABLE, "google-genai is not installed")
class GeminiClientTests(unittest.TestCase):
    KEY = "test-key-not-real"
    OK = {
        "id": "i1",
        "status": "completed",
        "model": "gemini-3.8-flash",
        "steps": [{"type": "model_output", "content": [{"type": "text", "text": '{"title": "T"}'}]}],
        "usage": {"total_input_tokens": 1500, "total_output_tokens": 40, "total_thought_tokens": 7, "total_tokens": 1547},
    }

    def ask(self, handler):
        import httpx

        client = GeminiClient(api_key=self.KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        return client.read(b"\x89PNG-bytes", "image/png", "SYSTEM", "Transcribe.", READING_SCHEMA)

    def respond(self, status, body, **headers):
        import httpx

        return lambda request: httpx.Response(status, headers=headers, json=body)

    def test_the_request_carries_the_image_the_schema_and_the_settings(self):
        import httpx

        seen = {}

        def handler(request):
            seen.update(url=str(request.url), key=request.headers["x-goog-api-key"], body=json.loads(request.content))
            return httpx.Response(200, json=self.OK)

        self.ask(handler)
        body = seen["body"]
        self.assertTrue(seen["url"].endswith("/v1beta/interactions"))
        self.assertEqual(seen["key"], self.KEY)
        self.assertEqual((body["model"], body["system_instruction"], body["store"]), ("gemini-3.8-flash", "SYSTEM", False))
        self.assertEqual(body["response_format"], {"type": "text", "mime_type": "application/json", "schema": READING_SCHEMA})
        self.assertEqual((body["generation_config"]["temperature"], body["generation_config"]["seed"]), (0, 0))
        self.assertEqual(body["generation_config"]["thinking_level"], "low")  # "minimal" is rejected by this model
        text, image = body["input"][0]["content"]
        self.assertEqual(text, {"type": "text", "text": "Transcribe."})
        self.assertEqual(
            image,
            {"type": "image", "mime_type": "image/png", "resolution": "high", "data": base64.b64encode(b"\x89PNG-bytes").decode()},
        )

    def test_the_answer_and_the_token_usage_are_read_back(self):
        reply = self.ask(self.respond(200, self.OK))
        self.assertEqual(reply.text, '{"title": "T"}')
        self.assertEqual(reply.usage, Usage(input_tokens=1500, output_tokens=40, thought_tokens=7))

    def test_a_thought_step_before_the_answer_is_not_part_of_it(self):
        thought = {"type": "thought", "signature": "abc", "summary": [{"type": "text", "text": "**Reading the table** first"}]}
        body = {**self.OK, "steps": [thought, *self.OK["steps"]]}
        self.assertEqual(self.ask(self.respond(200, body)).text, '{"title": "T"}')

    def test_failures_are_classified_and_never_leak_the_key(self):
        for status, temporary in ((429, True), (503, True), (400, False), (401, False)):
            with self.subTest(status=status), self.assertRaises(ModelError) as raised:
                self.ask(self.respond(status, {"error": {"code": status, "message": f"key {self.KEY}", "status": "X"}}))
            self.assertEqual(isinstance(raised.exception, TransientError), temporary)
            self.assertNotIn(self.KEY, str(raised.exception))

    def test_the_providers_retry_after_is_passed_on(self):
        with self.assertRaises(TransientError) as raised:
            self.ask(self.respond(429, {"error": {"code": 429, "message": "slow", "status": "RESOURCE_EXHAUSTED"}}, **{"retry-after": "7"}))
        self.assertEqual(raised.exception.retry_after, 7.0)

    def test_a_dropped_connection_or_a_timeout_is_temporary(self):
        import httpx

        for failure in (httpx.ConnectError("down"), httpx.ReadTimeout("slow")):

            def handler(request, failure=failure):
                raise failure

            with self.subTest(failure=type(failure).__name__), self.assertRaises(TransientError):
                self.ask(handler)

    def test_an_unfinished_or_empty_answer_is_an_error(self):
        unfinished = {**self.OK, "status": "incomplete"}
        empty = {**self.OK, "steps": []}
        for body in (unfinished, empty):
            with self.subTest(status=body["status"], steps=len(body["steps"])), self.assertRaises(ModelError) as raised:
                self.ask(self.respond(200, body))
            self.assertNotIsInstance(raised.exception, TransientError)

    def test_a_missing_key_is_reported_before_anything_else(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("GOOGLE_API_KEY", None)
            with self.assertRaisesRegex(ModelError, "no API key"):
                GeminiClient()

    def test_the_sdks_own_retries_are_off_so_the_caller_controls_them(self):
        import httpx

        hits = []

        def handler(request):
            hits.append(1)
            return httpx.Response(503, json={"error": {"code": 503, "message": "x", "status": "UNAVAILABLE"}})

        with self.assertRaises(TransientError):
            self.ask(handler)
        self.assertEqual(len(hits), 1)


class UsageTests(unittest.TestCase):
    def test_cost_is_the_list_price_with_thinking_billed_as_output(self):
        price_in, price_out = PRICES["gemini-3.8-flash"]
        usage = Usage(input_tokens=2_000_000, output_tokens=500_000, thought_tokens=500_000)
        self.assertAlmostEqual(estimate_cost("gemini-3.8-flash", usage), 2 * price_in + 1 * price_out)
        self.assertIsNone(estimate_cost("unpriced-model", usage))

    def test_totals_add_up_per_model_and_count_every_billed_answer(self):
        first = recording(model="m1", usage=Usage(10, 2))
        second = recording(model="m1", attempts=2, usage=Usage(30, 4, 1))
        other = recording(model="m2", usage=Usage(5, 1))
        totals = {t.model: t for t in summarize([first, second, other])}
        self.assertEqual((totals["m1"].images, totals["m1"].calls, totals["m1"].usage), (2, 3, Usage(40, 6, 1)))
        self.assertEqual((totals["m2"].images, totals["m2"].calls), (1, 1))


# ---- from a transcription to observations and a plan -------------------------------------------------------


def link_row(number, system, resource, label, email, user, exclusive=False):
    details = (
        f"Attachment catalog confirmed {resource} ({label}) belongs only to {email} and {user}; no other subject is linked."
        if exclusive
        else f"Data catalog linked {resource} ({label}) to {email} and {user}."
    )
    return [f"activity_{number}", "2026-09-10T09:07:00Z", "LINK_RESOURCE_IDENTITY", "data_catalog", system, resource, "SUCCESS", details]


LINKS = [
    link_row(1, "backup_service", "backup_700", "backup_700", "a@x.com", "user_7"),
    link_row(2, "export_service", "export_810", "export_810", "a@x.com", "user_7"),
    link_row(3, "export_service", "export_811", "export_811", "b@x.com", "user_8"),
    link_row(4, "identity_service", "tombstone_31", "user_31", "c@x.com", "user_31"),
    link_row(5, "object_storage", "object_44", "invoice_44.pdf", "a@x.com", "user_7", exclusive=True),
    link_row(6, "marketing_platform", "marketing_77", "marketing_77", "a@x.com", "user_7"),
]


class ScreenInterpretationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(tempfile.mkdtemp(prefix="screens_"))
        cls.addClassCleanup(shutil.rmtree, root, True)
        write_dataset(root, [], activity_rows=LINKS)
        cls.catalog = EvidenceStore(root).catalog

    def observe(self, **fields):
        loaded = load_screenshot("evidence_01", recording(reading=reading_dict(**fields)), "2026-09-10T09:00:00Z", self.catalog)
        return {o.resource_id: o for o in loaded.observations}

    def test_only_anchored_records_are_observed_and_decoy_rows_are_ignored(self):
        seen = self.observe(
            columns=["Archive ID", "Account"],
            rows=[["backup_701", "other@x.com"], ["backup_700", "a@x.com"]],
            panel_title="backup_700",
            panel_fields=[pair("Account", "a@x.com")],
        )
        self.assertEqual(set(seen), {"backup_700"})
        o = seen["backup_700"]
        self.assertEqual((o.system_id, o.category, o.collection), ("backup_service", "BACKUP_ARCHIVE", "screenshot"))
        self.assertEqual(o.tokens, frozenset({("email", "a@x.com")}))  # the decoy's address never attached
        self.assertEqual(o.where, "table row 2, detail panel")
        self.assertEqual((o.observed_at, o.captured_at), ("2026-09-10T09:00:00Z", "2026-09-10T09:00:00Z"))

    def test_a_record_takes_identifiers_only_from_the_regions_that_name_it(self):
        seen = self.observe(columns=["Export", "Owner"], rows=[["export_810", "a@x.com"], ["export_811", "b@x.com"]])
        self.assertEqual(seen["export_810"].tokens, frozenset({("email", "a@x.com")}))
        self.assertEqual(seen["export_811"].tokens, frozenset({("email", "b@x.com")}))

    def test_a_user_reference_label_binds_only_as_a_heading(self):
        heading = self.observe(title="user_31", subtitle="Customer key", badges=["Retained reference"])
        self.assertEqual((heading["tombstone_31"].category, heading["tombstone_31"].state), ("ACCOUNT_TOMBSTONE", "REDACTED"))
        in_passing = self.observe(title="Other", columns=["Ref"], rows=[["user_31"]], panel_title="Linked to user_31")
        self.assertEqual(in_passing, {})

    def test_a_file_name_label_binds_the_attachment(self):
        seen = self.observe(columns=["Name", "Size"], rows=[["invoice_44.pdf", "1 MB"], ["invoice_45.pdf", "2 MB"]], panel_title="invoice_44.pdf")
        self.assertEqual(set(seen), {"object_44"})
        o = seen["object_44"]
        self.assertEqual((o.category, o.state, o.tokens), ("SUPPORT_ATTACHMENT", "PRESENT", frozenset()))

    def test_a_mention_inside_a_value_is_not_a_record(self):
        self.assertEqual(self.observe(title="Customer", panel_title="Customer details", panel_fields=[pair("Export", "export_810")]), {})

    def test_nothing_anchored_yields_nothing(self):
        self.assertEqual(self.observe(title="Overview", columns=["A"], rows=[["export_999"]]), {})

    def test_state_follows_what_the_screen_shows(self):
        email, user = frozenset({("email", "a@x.com")}), frozenset({("user", "user_7")})
        cases = [
            ("DATA_FLOW", "Sync mode Continuous sync", frozenset(), "ACTIVE"),
            ("DATA_FLOW", "Sync mode Paused", frozenset(), "DISABLED"),
            ("DATA_FLOW", "Status Inactive", frozenset(), "DISABLED"),
            ("DATA_FLOW", "Status Healthy", frozenset(), "UNKNOWN"),
            ("BACKUP_ARCHIVE", "Region eu-west-1", frozenset(), "ACTIVE"),
            ("BACKUP_ARCHIVE", "Restore blocked", frozenset(), "BLOCKED"),
            ("ANALYTICS_PROFILE", "profile", email, "IDENTIFIABLE"),
            ("ANALYTICS_PROFILE", "profile", user, "IDENTIFIABLE"),
            ("ANALYTICS_PROFILE", "profile", frozenset(), "ANONYMIZED"),
            ("SUPPORT_MESSAGE", "ticket", email, "IDENTIFIABLE"),
            ("SUPPORT_MESSAGE", "ticket", frozenset(), "REDACTED"),
            ("ACCOUNT_TOMBSTONE", "reference", user, "REDACTED"),
            ("ACCOUNT_TOMBSTONE", "reference", email, "IDENTIFIABLE"),
            ("USER_EXPORT", "export", frozenset(), "PRESENT"),
        ]
        for category, text, tokens, expected in cases:
            with self.subTest(category=category, text=text, tokens=len(tokens)):
                self.assertEqual(screen_state(category, text, tokens), expected)

    def test_review_flags_what_a_person_should_look_at(self):
        agree = parse_reading(reading_dict(title="Marketing", subtitle="marketing_77 · a@x.com"))
        conflict = parse_reading(reading_dict(title="Marketing", subtitle="marketing_77 · z@x.com"))
        nothing = parse_reading(reading_dict(title="Overview"))
        self.assertEqual(review(agree, self.catalog), [])
        self.assertEqual(review(conflict, self.catalog), ["marketing_77 is linked to a@x.com but the screen shows z@x.com"])
        self.assertIn("no catalog-anchored record", review(nothing, self.catalog)[0])

    def test_the_transcription_text_keeps_every_region(self):
        reading = parse_reading(
            reading_dict(
                title="T", subtitle="S", badges=["B"], cards=[pair("Email", "a@x.com")], columns=["C1", "C2"], rows=[["r1", "r2"]],
                panel_title="P", panel_fields=[pair("Region", "eu")],
            )
        )
        text = reading_text(reading)
        for expected in ("T", "S", "B", "Email: a@x.com", "C1 | C2", "r1 | r2", "P", "Region: eu"):
            self.assertIn(expected, text.splitlines())


class ScreenPipelineTests(TempDirTestCase):
    """A person whose only evidence is a screenshot: from a recording to an ordered, cited plan."""

    CASE = {
        "case_id": "case_1", "email": "a@x.com", "requested_at": "2026-09-05T09:00:00Z", "reported_status": "COMPLETE",
        "reported_at": "2026-09-08T12:00:00Z", "audit_at": "2026-09-12T12:00:00Z", "request_text": "Please delete my account.",
    }
    IMAGE = b"\x89PNG screenshot bytes"

    def world(self, reading=None):
        root = self.dir / "dataset"
        root.mkdir()
        digest = hashlib.sha256(b"a@x.com").hexdigest()
        write_dataset(
            root,
            [("evidence_01", "evidence/images/console.png", self.IMAGE, "2026-09-10T09:00:00Z", "backup_service")],
            activity_rows=LINKS,
            identities=[["user_7", "A", "a@x.com", "+1 202 555 0100", digest, "2026-01-01T00:00:00Z"]],
            rules_from=DATASET / "deletion_rules.csv",
        )
        if reading is not None:
            self.recordings.save(recording(image=self.IMAGE, reading=reading))
        return root

    def solve(self, reading=None):
        root = self.world(reading)
        with mock.patch("evidence.screensrc.CACHE_DIR", self.recordings.directory):
            pipeline = Pipeline(root)
            status, steps = pipeline.solve(self.CASE)
            return pipeline, status, [(s["phase"][:4], s["operation"], s["resource_id"], s["evidence_id"]) for s in steps]

    def test_a_restorable_archive_becomes_findings_remediation_and_verification(self):
        reading = reading_dict(
            columns=["Archive ID", "Account"], rows=[["backup_701", "other@x.com"], ["backup_700", "a@x.com"]],
            panel_title="backup_700", panel_fields=[pair("Account", "a@x.com")],
        )
        pipeline, status, steps = self.solve(reading)
        self.assertEqual(pipeline.store.unsupported_files(), [])  # a screenshot with a recording counts as read
        self.assertEqual(status, "INCOMPLETE")
        self.assertEqual(
            steps,
            [
                ("FIND", "REPORT_RESTORE_RISK", "backup_700", "evidence_01"),
                ("REME", "BLOCK_RESTORE", "backup_700", ""),
                ("VERI", "VERIFY_RESTORE_BLOCKED", "backup_700", ""),
            ],
        )

    def test_an_archive_the_screen_shows_blocked_is_verified_with_the_screenshot(self):
        reading = reading_dict(columns=["Archive ID", "Account"], rows=[["backup_700", "a@x.com"]], panel_title="backup_700", panel_fields=[pair("Restore", "Restore blocked")])
        _, status, steps = self.solve(reading)
        self.assertEqual((status, steps), ("COMPLETE", [("VERI", "VERIFY_RESTORE_BLOCKED", "backup_700", "evidence_01")]))

    def test_someone_elses_anchored_record_on_the_same_screen_is_not_attributed(self):
        reading = reading_dict(columns=["Export", "Owner"], rows=[["export_810", "a@x.com"], ["export_811", "b@x.com"]])
        _, status, steps = self.solve(reading)
        self.assertEqual(status, "INCOMPLETE")
        self.assertEqual({resource for _, _, resource, _ in steps}, {"export_810"})
        self.assertEqual(steps[0], ("FIND", "REPORT_REMAINING_RECORD", "export_810", "evidence_01"))

    def test_an_unread_screenshot_contributes_nothing(self):
        pipeline, status, steps = self.solve(None)
        self.assertEqual((status, steps), ("COMPLETE", []))
        self.assertEqual([f.file_id for f in pipeline.store.unsupported_files()], ["evidence_01"])

    def test_the_self_audit_expects_anchored_mentions_to_surface_but_not_decoys(self):
        decoys = reading_dict(columns=["Archive ID"], rows=[["backup_701"], ["backup_700"]], panel_title="backup_700")
        with mock.patch("evidence.screensrc.CACHE_DIR", self.recordings.directory):
            self.recordings.save(recording(image=self.IMAGE, reading=decoys))
            store = EvidenceStore(self.world())
        self.assertEqual(unsurfaced_mentions(store), {})

        mention_only = reading_dict(title="Archives", cards=[pair("Linked", "backup_700")])
        self.recordings.save(recording(image=self.IMAGE, reading=mention_only, recorded_at="2026-10-02T00:00:00Z"))
        with mock.patch("evidence.screensrc.CACHE_DIR", self.recordings.directory):
            store = EvidenceStore(self.dir / "dataset")
        self.assertEqual(unsurfaced_mentions(store), {"evidence_01": {"backup_700"}})


# ---- the real recordings (present once python code/vision/extract.py has been run) --------------------------


@unittest.skipUnless(Recordings().all(), "no recordings yet: run python code/vision/extract.py")
class RealRecordingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = EvidenceStore(DATASET)
        cls.screens = [f for f in cls.store.files.values() if f.is_screenshot]

    def test_every_screenshot_has_a_current_recording(self):
        self.assertEqual([f.file_id for f in self.screens if f.recording is None], [])

    def test_every_recording_validates_and_has_plausible_accounting(self):
        for f in self.screens:
            r = f.recording
            with self.subTest(file=f.path.name):
                parse_reading(r.reading)
                self.assertEqual((r.prompt_version, r.schema_version), (PROMPT_VERSION, SCHEMA_VERSION))
                self.assertGreater(r.usage.input_tokens, 0)
                self.assertGreater(r.usage.billable_output_tokens, 0)
                self.assertGreaterEqual(r.attempts, 1)

    def test_every_screenshot_anchors_at_least_one_catalog_record(self):
        for f in self.screens:
            with self.subTest(file=f.path.name):
                self.assertTrue(self.store.loaded[f.file_id].observations, "the transcription named no catalog-anchored record")

    def test_screenshot_observations_are_never_captured_after_the_file(self):
        for f in self.screens:
            for o in self.store.loaded[f.file_id].observations:
                self.assertEqual((o.captured_at, o.observed_at), (f.captured_at, f.captured_at))


if __name__ == "__main__":
    unittest.main()
