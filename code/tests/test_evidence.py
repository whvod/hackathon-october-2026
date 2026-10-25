"""Evidence loader tests: real-data health, gold coverage, parser behaviour, linking and negative controls."""
import json
import logging
import re
import shutil
import sys
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(CODE / "tests"))

from contract import DATASET, read_rows  # noqa: E402
from evaluation import coverage  # noqa: E402
from evidence import EvidenceStore  # noqa: E402
from evidence.audit import dropped_identifiers, unsurfaced_mentions  # noqa: E402
from evidence.docsrc import PDF_AVAILABLE, parse_document  # noqa: E402
from evidence.linking import link_subject  # noqa: E402
from evidence.logsrc import parse_line  # noqa: E402
from evidence.model import STATES, Observation  # noqa: E402
from identity import Subject  # noqa: E402
from support import minimal_pdf, write_dataset  # noqa: E402

COVERAGE_BASELINE = CODE / "evaluation" / "coverage_baseline.json"
TRACE_RE = re.compile(r"\btr-\d+\b")


@lru_cache(maxsize=1)
def real_store() -> EvidenceStore:
    return EvidenceStore(DATASET)


def known_identifiers() -> set[tuple[str, str]]:
    """Every email, email hash and user reference of every person in the dataset, current or historical."""
    known = set()
    for row in read_rows(DATASET / "user_identities.csv"):
        known |= {("email", row["email"].lower()), ("hash", row["email_hash"].lower()), ("user", row["user_id"])}
    for row in read_rows(DATASET / "user_audit_log.csv"):
        kind = {"email": "email", "email_hash": "hash"}.get(row["field_name"])
        if kind:
            known |= {(kind, row["old_value"].lower()), (kind, row["new_value"].lower())}
    return known


class RealDataHealthTests(unittest.TestCase):
    def test_every_supported_file_loads_without_problems(self):
        store = real_store()
        self.assertEqual(store.problems(), {})
        for file_id, loaded in store.loaded.items():
            # A document can legitimately name no record (the legal register), but it must have been read.
            if store.files[file_id].suffix == ".pdf":
                self.assertTrue(store.files[file_id].text().strip(), f"{file_id} has no text")
            else:
                self.assertTrue(loaded.observations or loaded.scopes, f"{file_id} yielded nothing")

    def test_only_images_and_pdfs_are_unsupported(self):
        suffixes = {f.suffix for f in real_store().unsupported_files()}
        self.assertTrue(suffixes <= {".png", ".pdf"}, suffixes)

    @unittest.skipUnless(PDF_AVAILABLE, "pypdf is not installed")
    def test_with_pypdf_only_images_without_a_recording_are_left_unread(self):
        store = real_store()
        unrecorded = {f.file_id for f in store.files.values() if f.is_screenshot and f.recording is None}
        self.assertEqual({f.file_id for f in store.unsupported_files()}, unrecorded)

    def test_every_resource_mention_becomes_an_observation(self):
        self.assertEqual(unsurfaced_mentions(real_store()), {})

    def test_every_log_event_keeps_the_trace_id_it_carries(self):
        # The trace id is what joins a lookup's identifier, on its started line, to the resource on its completed line.
        for file in real_store().files.values():
            if file.suffix != ".log":
                continue
            for number, line in enumerate(file.text().splitlines(), 1):
                if TRACE_RE.search(line):
                    event = parse_line(line)
                    self.assertTrue(event and event.get("trace_id"), f"{file.file_id} line {number} has a trace id the parser does not read")

    def test_no_loader_drops_the_identifier_of_a_known_person(self):
        self.assertEqual(dropped_identifiers(real_store(), known_identifiers()), {})

    def test_observation_invariants(self):
        for o in real_store().observations:
            self.assertIn(o.state, STATES, o)
            self.assertTrue(o.system_id and o.resource_id and o.observed_at and o.captured_at, o)
            self.assertLessEqual(o.observed_at[:10], "2026-12-31")


class GoldCoverageTests(unittest.TestCase):
    """Every gold step that cites evidence must be backed by what the loader reads from that file."""

    @classmethod
    def setUpClass(cls):
        cls.summary, cls.rows = coverage.cached()

    def cited(self):
        return [r for r in self.rows if r.evidence_id]

    def test_cited_resource_is_surfaced_from_the_cited_file(self):
        gaps = [
            (r.case_id, r.operation, r.resource_id, r.evidence_id, r.surfaced)
            for r in self.cited()
            if r.surfaced not in ("listed", "omitted-in-scope", "unsupported-format")
        ]
        self.assertEqual(gaps, [])

    def test_cited_file_shows_the_state_the_step_claims(self):
        wrong = [
            (r.case_id, r.operation, r.resource_id, r.evidence_id, r.state_seen)
            for r in self.cited()
            if r.surfaced in ("listed", "omitted-in-scope") and not r.state_ok
        ]
        self.assertEqual(wrong, [])

    def test_gold_never_cites_evidence_captured_after_audit_at(self):
        self.assertEqual([r.case_id for r in self.cited() if r.surfaced == "late-evidence"], [])

    def test_only_image_and_pdf_citations_are_unsupported(self):
        store = real_store()
        for r in self.cited():
            if r.surfaced == "unsupported-format":
                self.assertIn(store.files[r.evidence_id].suffix, (".png", ".pdf"))

    @unittest.skipUnless(PDF_AVAILABLE, "pypdf is not installed")
    def test_no_gold_citation_needs_an_unread_file(self):
        self.assertEqual([r.case_id for r in self.cited() if r.surfaced == "unsupported-format"], [])

    def test_content_reachability_does_not_regress(self):
        floors = json.loads(COVERAGE_BASELINE.read_text())
        for metric, floor in floors.items():
            self.assertGreaterEqual(self.summary[metric] + 1e-9, floor, f"{metric} dropped below {floor}")


# ---- synthetic dataset -------------------------------------------------------------------------------------

SEARCH_SQL = """-- Captured at: 2026-09-10T08:45:00Z
-- Database topology: primary_only
BEGIN TRANSACTION;
CREATE TABLE search_documents_primary (resource_id TEXT PRIMARY KEY, display_name TEXT, email TEXT, source_resource_id TEXT, indexed_at TEXT);
INSERT INTO search_documents_primary VALUES('search_1','Jonas Berg','jonas.berg@x.com','account_6','2026-09-09T22:12:00Z');
INSERT INTO search_documents_primary VALUES('search_2','Jonas Berglund','jonas.berglund@x.com','account_9','2026-09-09T22:13:00Z');
COMMIT;
"""

REPLICA_SQL = """-- Captured at: 2026-09-01T10:00:00Z
-- Database topology: read_replica
BEGIN TRANSACTION;
CREATE TABLE customer_data_primary (resource_id TEXT PRIMARY KEY, origin_system TEXT, collection_name TEXT, record_json TEXT, updated_at TEXT);
CREATE TABLE customer_data_read_replica (resource_id TEXT PRIMARY KEY, origin_system TEXT, collection_name TEXT, record_json TEXT, updated_at TEXT);
INSERT INTO customer_data_read_replica VALUES('account_5','account_service','customer_profiles','{"resource_id":"account_5","customer_reference":"user_7","email":"a@x.com"}','2026-09-01T09:00:00Z');
COMMIT;
"""

INVENTORY_SQL = """-- Captured at: 2026-09-01T08:30:00Z
BEGIN TRANSACTION;
CREATE TABLE snapshot_scope (origin_system TEXT PRIMARY KEY, captured_at TEXT NOT NULL);
CREATE TABLE connector_subscriptions (resource_id TEXT PRIMARY KEY, customer_reference TEXT, customer_email TEXT, connector_name TEXT NOT NULL, enabled INTEGER NOT NULL, last_delivery_status TEXT NOT NULL, updated_at TEXT NOT NULL);
INSERT INTO snapshot_scope VALUES ('integration_service','2026-09-01T08:00:00Z');
INSERT INTO connector_subscriptions VALUES ('data_flow_3', NULL, 'A@X.COM', 'c', 1, 'delivered', '2026-09-01T07:00:00Z');
COMMIT;
"""

EXPORT_JSON = {
    "exported_at": "2026-09-10T09:30:00Z",
    "region": "global",
    "source": "test",
    "service_exports": {
        "account_service": {
            "profile_lookups": [
                {"observed_at": "2026-09-10T09:00:00Z", "resource_id": "account_6", "profile": None, "status_code": 404},
                {"observed_at": "2026-09-10T09:00:00Z", "resource_id": "account_9", "profile": None, "status_code": 404},
            ]
        }
    },
}

# Exported after the audit, but the snapshot inside was taken before it.
BUNDLE_JSON = {
    "exported_at": "2026-09-17T12:00:00Z",
    "source": "test",
    "snapshots": [
        {
            "captured_at": "2026-09-09T12:00:00Z",
            "data_store": "account_service",
            "collection": "customer_profiles",
            "records": [
                {"resource_id": "account_8", "customer_reference": None, "full_name": None, "email": "old@x.com", "phone": None, "account_status": "ACTIVE"}
            ],
        },
        {
            "captured_at": "2026-09-16T12:00:00Z",
            "data_store": "account_service",
            "collection": "customer_profiles",
            "records": [
                {"resource_id": "account_10", "customer_reference": "user_7", "full_name": "A", "email": "a@x.com", "phone": None, "account_status": "ACTIVE"}
            ],
        },
    ],
}

LOG_LINES = """2026-09-01T10:00:00Z level=INFO service=search_service trace_id=tr-1 resource_id=search_5 event=index_query_completed result=hit total_hits=1 email=a@x.com
2026-09-01T10:00:00Z {"severity":"INFO","service":"search_service","trace_id":"tr-1","resource_id":"search_5","event":"index_query_completed","result":"hit","total_hits":"1","email":"a@x.com"}
2026-09-01T10:00:00Z [INFO] [search_service] [tr-1] index_query_completed: resource_id="search_5" result="hit" total_hits="1" email="a@x.com"
2026-09-01T10:00:00Z | INFO | search_service | tr-1 | index_query_completed | resource_id="search_5" result="hit" total_hits="1" email="a@x.com"
2026-09-01T10:00:00Z requestId=tr-1 level=INFO function=search_service message="event=\\"index_query_completed\\" resource_id=\\"search_5\\" result=\\"hit\\" total_hits=\\"1\\" email=\\"a@x.com\\""
2026-09-01T11:00:00Z level=DEBUG service=search_service trace_id=tr-2 event=index_query_started match_key="who@x.com"
2026-09-01T11:00:01Z level=INFO service=search_service trace_id=tr-2 resource_id=search_9 event=index_query_completed result=hit shard=2
2026-09-01T12:00:00Z level=INFO service=export_service trace_id=tr-3 event=export_note object_key="exports/export_77/customer_data.zip"
2026-09-01T13:00:00Z <15>1 node-9 search_service tr-4 - - level=DEBUG instance="search-3" pod="search-c09d" region="eu-west-1" event="index_query_started" match_key="UPPER@X.COM" attempt="1"
2026-09-01T13:00:08Z <14>1 node-6 search_service tr-4 - [meta@1 zone="a"] level=INFO instance="search-3" resource_id="search_10" event="index_query_completed" index="customer_directory_v3" result="hit" shard="0" took_ms="31"
2026-09-01T13:00:09Z <15>1 node-1 log_router 4242 - - level=DEBUG event="export_started" sources="platform_services"
"""

HANDOVER_TXT = """CUSTOMER PLATFORM - SHIFT HANDOVER
Snapshot: 2026-10-01T12:00:00Z

- 2026-10-01T12:00:00Z | account_service | account_1 | USER_PROFILE | NOT_FOUND | a@x.com
- 2026-10-01T12:00:00Z | analytics_platform | analytics_2 | ANALYTICS_PROFILE | ANONYMIZED | no direct identifier
"""


def build_dataset(root: Path) -> Path:
    evidence = [
        ("evidence_01", "evidence/search.sql", SEARCH_SQL, "2026-09-10T08:45:00Z"),
        ("evidence_02", "evidence/export.json", json.dumps(EXPORT_JSON), "2026-09-10T09:30:00Z"),
        ("evidence_03", "evidence/bundle.json", json.dumps(BUNDLE_JSON), "2026-09-17T12:00:00Z"),
        ("evidence_04", "evidence/events.log", LOG_LINES, "2026-09-01T13:00:00Z"),
        ("evidence_05", "evidence/replica.sql", REPLICA_SQL, "2026-09-01T10:00:00Z"),
        ("evidence_06", "evidence/handover.txt", HANDOVER_TXT, "2026-10-01T12:00:00Z"),
        ("evidence_07", "evidence/scan.png", b"\x89PNG\r\n\x1a\n", "2026-09-01T09:00:00Z"),
        ("evidence_08", "evidence/inventory.sql", INVENTORY_SQL, "2026-09-01T08:30:00Z"),
    ]
    link = ["activity_1", "2026-09-05T07:07:01Z", "LINK_RESOURCE_IDENTITY", "data_catalog", "account_service", "account_11", "SUCCESS",
            "Data catalog linked account_11 (account_11) to c@x.com and user_7."]
    return write_dataset(root, evidence, activity_rows=[link])


def subject(user_id="user_7", emails=("a@x.com", "old@x.com"), phones=("12025550100",)) -> Subject:
    return Subject(user_id=user_id, name="A", current={}, emails=set(emails), phones=set(phones), hashes=set())


class DocumentParsingTests(unittest.TestCase):
    """Text of a document to observations: pure functions, no PDF library needed."""

    @staticmethod
    def link(resource_id, system, category):
        return Observation("activity_1", system, resource_id, category, "PRESENT", "t", "t", "x")

    def parse(self, text, labels=None):
        return parse_document("evidence_01", text, "2026-09-12T07:30:00Z", labels or {}).observations

    def test_a_document_about_an_uploaded_file_names_the_attachment_record(self):
        (obs,) = self.parse("DELIVERY REQUEST\nSupport reference CS-1 / support_9\npriya@x.com\n+91 98765 73142\nAttachment properties")
        self.assertEqual((obs.resource_id, obs.system_id, obs.category, obs.state), ("support_9", "support_platform", "SUPPORT_ATTACHMENT", "PRESENT"))
        self.assertEqual({("email", "priya@x.com"), ("phone", "919876573142")}, set(obs.tokens))

    def test_a_support_record_in_a_document_with_no_attachment_stays_a_message(self):
        (obs,) = self.parse("Support reference CS-1 / support_9\npriya@x.com")
        self.assertEqual(obs.category, "SUPPORT_MESSAGE")

    def test_a_catalog_label_binds_the_document_to_the_resource_it_identifies(self):
        labels = {"NST-2026-9999-5": self.link("export_5", "export_service", "USER_EXPORT")}
        (obs,) = self.parse("CUSTOMER STATEMENT\nStatement NST-2026-9999-5\nuser_5\nkim@x.com", labels)
        self.assertEqual((obs.resource_id, obs.category), ("export_5", "USER_EXPORT"))
        self.assertEqual({("user", "user_5"), ("email", "kim@x.com")}, set(obs.tokens))

    def test_a_label_must_match_whole(self):
        labels = {"NST-2026-9": self.link("export_5", "export_service", "USER_EXPORT")}
        self.assertEqual(self.parse("Statement NST-2026-99", labels), [])

    def test_table_rows_keep_their_own_identifiers(self):
        observations = self.parse("support_5 | a@x.com | note\nsupport_6 | b@x.com | note")
        tokens = {o.resource_id: {v for k, v in o.tokens if k == "email"} for o in observations}
        self.assertEqual(tokens, {"support_5": {"a@x.com"}, "support_6": {"b@x.com"}})

    def test_a_document_that_names_no_record_yields_nothing(self):
        self.assertEqual(self.parse("REGISTER\nORD-1 | user_8 | dispute\nORD-2 | user_9 | dispute"), [])


class DocumentLoadingTests(unittest.TestCase):
    """The PDF path end to end on tiny generated PDFs."""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="docs_"))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        pypdf_log = logging.getLogger("pypdf")
        quiet = pypdf_log.level
        pypdf_log.setLevel(logging.CRITICAL)  # the deliberately broken PDF would otherwise warn on stderr
        cls.addClassCleanup(pypdf_log.setLevel, quiet)
        entries = [
            ("evidence_01", "evidence/attachment.pdf", minimal_pdf(["DELIVERY REQUEST", "Support reference CS-1 / support_9", "priya@x.com", "Attachment properties"]), "2026-09-12T07:30:00Z"),
            ("evidence_02", "evidence/statement.pdf", minimal_pdf(["CUSTOMER STATEMENT", "Statement NST-2026-9999-5", "kim@x.com"]), "2026-07-18T11:00:00Z"),
            ("evidence_03", "evidence/user_label.pdf", minimal_pdf(["Journal for user_17 recorded"]), "2026-05-29T08:00:00Z"),
            ("evidence_04", "evidence/broken.pdf", b"this is not a pdf", "2026-05-29T08:00:00Z"),
        ]
        links = [
            ["activity_1", "2026-07-18T11:07:01Z", "LINK_RESOURCE_IDENTITY", "data_catalog", "export_service", "export_5", "SUCCESS",
             "Data catalog linked export_5 (NST-2026-9999-5) to kim@x.com and user_5."],
            ["activity_2", "2026-03-10T06:07:01Z", "LINK_RESOURCE_IDENTITY", "data_catalog", "identity_service", "tombstone_17", "SUCCESS",
             "Data catalog linked tombstone_17 (user_17) to z@x.com and user_17."],
        ]
        write_dataset(cls.root, entries, activity_rows=links)
        cls.store = EvidenceStore(cls.root)

    @unittest.skipUnless(PDF_AVAILABLE, "pypdf is not installed")
    def test_text_layer_becomes_observations(self):
        (attachment,) = self.store.by_file["evidence_01"]
        self.assertEqual((attachment.resource_id, attachment.category), ("support_9", "SUPPORT_ATTACHMENT"))
        self.assertIn(("email", "priya@x.com"), attachment.tokens)

    @unittest.skipUnless(PDF_AVAILABLE, "pypdf is not installed")
    def test_statement_number_binds_to_the_catalogued_export(self):
        (statement,) = self.store.by_file["evidence_02"]
        self.assertEqual((statement.resource_id, statement.category), ("export_5", "USER_EXPORT"))

    @unittest.skipUnless(PDF_AVAILABLE, "pypdf is not installed")
    def test_a_label_that_is_only_a_user_reference_does_not_bind(self):
        self.assertEqual(self.store.by_file.get("evidence_03", []), [])

    @unittest.skipUnless(PDF_AVAILABLE, "pypdf is not installed")
    def test_an_unreadable_pdf_is_reported_and_does_not_stop_the_run(self):
        self.assertIn("unreadable PDF", self.store.problems()["evidence_04"][0])
        self.assertTrue(self.store.by_file["evidence_01"])  # the other files still loaded

    def test_without_pypdf_pdfs_are_left_unread_not_failed(self):
        from unittest import mock

        with mock.patch("evidence.loader.PDF_AVAILABLE", False):
            store = EvidenceStore(self.root)
            self.assertEqual({f.file_id for f in store.unsupported_files()}, {"evidence_01", "evidence_02", "evidence_03", "evidence_04"})
        self.assertEqual(store.problems(), {})


@unittest.skipUnless(PDF_AVAILABLE, "pypdf is not installed")
class RealDocumentTests(unittest.TestCase):
    def only(self, file_id):
        return real_store().by_file.get(file_id, [])

    def test_the_support_attachment_pdf_names_the_record_and_its_owner(self):
        (obs,) = self.only("evidence_58")
        self.assertEqual((obs.resource_id, obs.category), ("support_001", "SUPPORT_ATTACHMENT"))
        self.assertIn(("email", "priya.raman@gmail.com"), obs.tokens)

    def test_the_compliance_journal_names_the_retained_audit_record(self):
        (obs,) = self.only("evidence_55")
        self.assertEqual((obs.resource_id, obs.category), ("audit_record_003", "SECURITY_AUDIT_LOG"))
        self.assertIn(("user", "user_03"), obs.tokens)

    def test_the_customer_statement_binds_to_the_catalogued_export(self):
        (obs,) = self.only("evidence_18")
        self.assertEqual((obs.resource_id, obs.category), ("export_1842", "USER_EXPORT"))
        self.assertIn(("email", "ingrid.dahl@outlook.com"), obs.tokens)

    def test_the_legal_register_names_no_resource_so_nothing_is_invented(self):
        # Its order references (ORD-2026NNNN) resemble legal_hold_NNNN ids elsewhere, but that is a naming convention,
        # not a link the data states. If this ever changes it should be a deliberate decision.
        self.assertEqual(self.only("evidence_27"), [])


class SyntheticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="evidence_"))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        build_dataset(cls.root)
        cls.store = EvidenceStore(cls.root)

    def obs(self, file_id, resource_id=None):
        return [o for o in self.store.by_file[file_id] if resource_id in (None, o.resource_id)]

    # -- parsers
    def test_five_log_dialects_normalize_to_the_same_event(self):
        events = [parse_line(line) for line in LOG_LINES.splitlines()[:5]]
        for event in events:
            self.assertEqual(
                (event["event"], event["resource_id"], event["trace_id"], event["email"], event["service"]),
                ("index_query_completed", "search_5", "tr-1", "a@x.com", "search_service"),
            )

    def test_trace_lookup_key_is_attached_to_the_resource_found_in_the_same_trace(self):
        (found,) = self.obs("evidence_04", "search_9")
        self.assertIn(("email", "who@x.com"), found.tokens)
        self.assertEqual(found.state, "PRESENT")

    def test_a_syslog_header_carries_the_service_and_the_trace_id(self):
        started, completed, other = (parse_line(line) for line in LOG_LINES.splitlines()[8:11])
        self.assertEqual((started["event"], started["service"], started["trace_id"], started["match_key"]), ("index_query_started", "search_service", "tr-4", "UPPER@X.COM"))
        # a bracketed structured-data field in the header does not hide the message behind it
        self.assertEqual((completed["event"], completed["resource_id"], completed["trace_id"]), ("index_query_completed", "search_10", "tr-4"))
        self.assertEqual((other["event"], other["service"]), ("export_started", "log_router"))
        self.assertNotIn("trace_id", other)  # a process id that is not a trace id

    def test_a_syslog_lookup_key_is_attached_to_the_resource_found_in_the_same_trace(self):
        (found,) = self.obs("evidence_04", "search_10")
        self.assertIn(("email", "upper@x.com"), found.tokens)  # the identifier is upper-case on the started line
        self.assertEqual(found.state, "PRESENT")

    def test_a_syslog_line_with_a_broken_header_is_reported_not_dropped(self):
        self.assertIsNone(parse_line('2026-09-01T10:00:00Z <15>1 only-two-fields event="x"'))

    def test_log_without_a_parsable_event_is_reported_not_dropped(self):
        path = self.root / "evidence" / "bad.log"
        path.write_text("not a log line\n", encoding="utf-8")
        from evidence.logsrc import load_log

        self.assertEqual(len(load_log("evidence_99", path, "2026-01-01T00:00:00Z").problems), 1)

    def test_replica_only_row_is_kept_with_its_role(self):
        (row,) = self.obs("evidence_05", "account_5")
        self.assertEqual((row.role, row.system_id, row.category, row.state), ("read_replica", "account_service", "USER_PROFILE", "PRESENT"))
        self.assertIn(("user", "user_7"), row.tokens)

    def test_typed_table_uses_snapshot_scope_time_and_derives_flow_state(self):
        (row,) = self.obs("evidence_08")
        self.assertEqual((row.state, row.observed_at, row.captured_at), ("ACTIVE", "2026-09-01T08:00:00Z", "2026-09-01T08:30:00Z"))
        self.assertIn(("email", "a@x.com"), row.tokens)  # mixed-case email is normalized

    def test_json_snapshot_time_is_separate_from_file_time(self):
        (row,) = self.obs("evidence_03", "account_8")
        self.assertEqual((row.observed_at, row.captured_at), ("2026-09-09T12:00:00Z", "2026-09-17T12:00:00Z"))

    def test_service_export_404_is_absent_and_carries_no_identifier(self):
        (row,) = self.obs("evidence_02", "account_6")
        self.assertEqual(row.state, "ABSENT")
        self.assertEqual(row.tokens, frozenset())

    def test_handover_states_are_normalized(self):
        states = {o.resource_id: o.state for o in self.obs("evidence_06")}
        self.assertEqual(states, {"account_1": "ABSENT", "analytics_2": "ANONYMIZED"})

    def test_activity_link_rows_become_observations(self):
        (row,) = [o for o in self.store.link_rows if o.resource_id == "account_11"]
        self.assertEqual({("email", "c@x.com"), ("user", "user_7")}, set(row.tokens))

    def test_images_are_unsupported_not_silently_empty(self):
        self.assertEqual([f.file_id for f in self.store.unsupported_files()], ["evidence_07"])

    # -- linking
    def test_exact_identifier_links_and_a_near_duplicate_decoy_does_not(self):
        jonas = subject("user_99", emails=("jonas.berg@x.com",), phones=())
        links = link_subject(self.store, jonas, "2026-09-15T12:00:00Z")
        self.assertTrue(links.linked("search_1"))
        self.assertFalse(links.linked("search_2"))
        self.assertFalse(links.linked("account_9"))

    def test_shared_resource_id_links_identifier_less_records(self):
        jonas = subject("user_99", emails=("jonas.berg@x.com",), phones=())
        links = link_subject(self.store, jonas, "2026-09-15T12:00:00Z")
        self.assertTrue(links.linked("account_6"))  # via search_1.source_resource_id; its 404 lookup has no identifier
        self.assertEqual(links.resources["account_6"].via, "resource")

    def test_historical_email_and_user_reference_link(self):
        links = link_subject(self.store, subject(), "2026-09-15T12:00:00Z", "record")
        self.assertEqual(links.resources["account_8"].via, "email")  # old@x.com
        self.assertEqual(links.resources["account_5"].via, "email")

    def test_activity_catalog_link(self):
        links = link_subject(self.store, subject(), "2026-09-15T12:00:00Z")
        self.assertEqual(links.resources["account_11"].via, "catalog")

    def test_snapshot_time_not_export_time_decides_record_basis(self):
        audit = "2026-09-15T12:00:00Z"
        by_file = link_subject(self.store, subject(), audit, "file")
        by_record = link_subject(self.store, subject(), audit, "record")
        self.assertFalse(by_file.linked("account_8"))  # file exported 09-17, after the audit
        self.assertTrue(by_record.linked("account_8"))  # but its snapshot was taken 09-09
        self.assertFalse(by_record.linked("account_10"))  # snapshot of 09-16 is after the audit either way

    def test_other_users_records_are_not_linked(self):
        links = link_subject(self.store, subject("user_55", emails=("nobody@x.com",), phones=()), "2026-12-01T00:00:00Z")
        self.assertEqual(set(links.resources), set())

    # -- audit and coverage negative controls
    def test_audit_flags_a_resource_mentioned_but_not_surfaced(self):
        self.assertEqual(unsurfaced_mentions(self.store), {"evidence_04": {"export_77"}})

    def step(self, evidence_id, resource_id, system_id="account_service", operation="REPORT_REMAINING_RECORD"):
        return {"evidence_id": evidence_id, "resource_id": resource_id, "system_id": system_id, "operation": operation}

    def test_surfaced_status_outcomes(self):
        audit = "2026-09-15T12:00:00Z"
        status = lambda *a, **k: coverage.surfaced_status(self.store, self.step(*a, **k), audit)
        self.assertEqual(status("evidence_05", "account_5"), "listed")
        self.assertEqual(status("evidence_05", "account_404"), "missing")
        self.assertEqual(status("evidence_05", "account_404", operation="VERIFY_RECORD_ABSENT"), "omitted-in-scope")
        self.assertEqual(status("evidence_05", "search_404", "search_service", "VERIFY_RECORD_ABSENT"), "missing")  # scope does not cover search
        self.assertEqual(status("evidence_03", "account_8"), "late-evidence")
        self.assertEqual(status("evidence_07", "account_5"), "unsupported-format")
        self.assertEqual(status("evidence_77", "account_5"), "missing")
        self.assertEqual(status("", "account_5"), "no-evidence")

    def test_state_agreement_detects_a_wrong_claim(self):
        seen = coverage.states_seen(self.store, self.step("evidence_05", "account_5"))
        self.assertEqual(seen, {"PRESENT"})
        self.assertTrue(seen & coverage.EXPECTED_STATES["REPORT_REMAINING_RECORD"])
        self.assertFalse(seen & coverage.EXPECTED_STATES["VERIFY_RECORD_ABSENT"])


class IdentifierAuditTests(unittest.TestCase):
    """dropped_identifiers: a known person's identifier that a loader let fall on the floor."""

    ODD_LOG = "2026-09-01T10:00:00Z this shape is no dialect of ours, but it names a@x.com and b@x.com and user_7\n"

    def store_for(self, text, name="odd.log"):
        root = Path(tempfile.mkdtemp(prefix="identifier_audit_"))
        self.addCleanup(shutil.rmtree, root, True)
        write_dataset(root, [("evidence_01", f"evidence/{name}", text, "2026-09-01T10:00:00Z")])
        return EvidenceStore(root)

    def test_an_identifier_in_a_line_no_loader_understands_is_reported(self):
        store = self.store_for(self.ODD_LOG)
        known = {("email", "a@x.com"), ("user", "user_7")}
        self.assertEqual(dropped_identifiers(store, known), {"evidence_01": known})

    def test_only_the_identifiers_of_known_people_count(self):
        store = self.store_for(self.ODD_LOG)
        self.assertEqual(dropped_identifiers(store, {("email", "a@x.com")}), {"evidence_01": {("email", "a@x.com")}})
        self.assertEqual(dropped_identifiers(store, {("email", "someone-else@x.com")}), {})

    def test_an_identifier_an_observation_carries_is_not_reported(self):
        line = '2026-09-01T10:00:00Z level=INFO service=search_service trace_id=tr-1 resource_id=search_5 event=index_query_completed result=hit total_hits=1 email=A@X.COM\n'
        self.assertEqual(dropped_identifiers(self.store_for(line), {("email", "a@x.com")}), {})

    def test_the_identifier_on_a_started_line_counts_once_the_trace_joins_it_to_a_resource(self):
        syslog = (
            '2026-09-01T10:00:00Z <15>1 node-9 search_service tr-4 - - level=DEBUG event="index_query_started" match_key="A@X.COM"\n'
            '2026-09-01T10:00:08Z <14>1 node-6 search_service tr-4 - - level=INFO resource_id="search_10" event="index_query_completed" result="hit"\n'
        )
        self.assertEqual(dropped_identifiers(self.store_for(syslog), {("email", "a@x.com")}), {})

    def test_a_lookup_key_with_no_resource_in_its_trace_is_reported(self):
        started_only = '2026-09-01T10:00:00Z <15>1 node-9 search_service tr-4 - - level=DEBUG event="index_query_started" match_key="A@X.COM"\n'
        self.assertEqual(dropped_identifiers(self.store_for(started_only), {("email", "a@x.com")}), {"evidence_01": {("email", "a@x.com")}})

    def test_images_and_pdfs_are_not_text_and_are_left_out(self):
        store = self.store_for(b"\x89PNG\r\n\x1a\n", name="screen.png")
        self.assertEqual(dropped_identifiers(store, {("email", "a@x.com")}), {})


if __name__ == "__main__":
    unittest.main()
