"""Audit tests: classifier, policy rules, per-copy state, evidence choice, planning and the end-to-end pipeline."""
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from functools import lru_cache
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(CODE / "tests"))

from audit.accounts import AccountRow, assign_accounts  # noqa: E402
from audit.classify import classify  # noqa: E402
from audit.plan import build_plan  # noqa: E402
from audit.rules import Rules  # noqa: E402
from audit.state import Event, ResourceView, absence_proof, build_view  # noqa: E402
from contract import DATASET, OPERATIONS, read_rows, validate_output  # noqa: E402
from evaluation.custom_cases import inventory as full_inventory  # noqa: E402
from evidence import EvidenceStore  # noqa: E402
from pipeline import Pipeline  # noqa: E402
from support import write_dataset  # noqa: E402

NOT_DELETION = [
    "The mobile number on my profile is out of date. Please replace it with the new one and leave the account active.",
    "Please stop the promotional emails. I still need the account and my order history, so I am not asking for deletion.",
    "I'd like to download my account information in a portable format. Please keep the account as it is.",
    "I can't access my profile and need help resetting the login. Do not close the account.",
    "My surname is misspelled on the account. Can you correct it without removing any of my records?",
    "Please remove me from marketing lists only. I still want receipts and service messages for this account.",
    "Can you tell me what personal information you hold about me? This is an information request, not a request to erase it.",
    "I need a copy of last year's invoices for my records. Please leave my profile and purchase history in place.",
    "Please change the email address used for this account. I want to continue using the service.",
    "Could you send me a copy of the information held on my account? I still use it, so please don't delete or change anything.",
]

DELETION = [
    "Please treat this message as a request for permanent account deletion.",
    "Please erase the account linked to this email address.",
    "I am asking you to remove my account and the personal information linked to it.",
    "Please close my account and process the associated personal-data deletion.",
    "Solicito a exclusão permanente da conta associada a este e-mail.",
    "Solicito la eliminación permanente de la cuenta asociada a este correo.",
    "Je demande la suppression définitive du compte associé à cette adresse e-mail.",
    "이 이메일 주소에 연결된 계정의 영구 삭제를 요청합니다.",
    "このメールアドレスに関連するアカウントの完全な削除を依頼します。",
    # Audit-style requests: the deletion is already done or claimed, and the person wants it verified or finished.
    "Can you verify that my account was deleted? A search result with a similar email belongs to someone else.",
    "I was told that deletion was complete, but the account and its search result can still be found. Please finish the deletion.",
    "I found an old report saying my account still existed. Please confirm that the profile is gone.",
    "Please inspect the actual systems and tell me whether the account and identifiable analytics data have already been removed.",
    "Delete my account but don't delete my invoices.",
    "I did not receive confirmation that my account was deleted. Please check.",
]


# Refusals in every language the classifier reads, and with the typographic apostrophe phones type. Each one contains
# a deletion word, so a classifier that only spots keywords would authorize a deletion the person refused.
REFUSALS = [
    "I still use it, so please don\u2019t delete anything.",
    "Please don\u2019t close my account.",
    "Ne supprimez pas mon compte.",
    "Je ne veux pas que vous supprimiez mon compte.",
    "Merci de corriger mon nom sans supprimer mes donn\u00e9es.",
    "No eliminen mi cuenta, solo actualicen el tel\u00e9fono.",
    "N\u00e3o excluam a minha conta.",
    "Bitte l\u00f6schen Sie mein Konto nicht.",
    "Ich m\u00f6chte keine L\u00f6schung.",
    "\u041d\u0435 \u0443\u0434\u0430\u043b\u044f\u0439\u0442\u0435 \u043c\u043e\u0439 \u0430\u043a\u043a\u0430\u0443\u043d\u0442.",
    "\uacc4\uc815\uc744 \uc0ad\uc81c\ud558\uc9c0 \ub9c8\uc138\uc694.",
    "\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u524a\u9664\u3057\u306a\u3044\u3067\u304f\u3060\u3055\u3044\u3002",
    "\u8bf7\u4e0d\u8981\u5220\u9664\u6211\u7684\u8d26\u6237\u3002",
]

# Deletion requests near those refusals: a negation elsewhere in the sentence, a polite question, the curly apostrophe.
NEAR_REFUSALS = [
    "I\u2019d like my account deleted.",
    "Je ne souhaite plus utiliser ce compte, veuillez le supprimer.",
    "Bitte l\u00f6schen Sie mein Konto, ich brauche es nicht mehr.",
    "N\u00e3o uso mais esta conta e solicito a exclus\u00e3o dos dados.",
    "\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u524a\u9664\u3057\u3066\u3044\u305f\u3060\u3051\u307e\u305b\u3093\u304b\u3002",
    "\uacc4\uc815 \uc0ad\uc81c\ub97c \uc694\uccad\ud569\ub2c8\ub2e4.",
    # A negation in an earlier clause is not a refusal of the deletion asked for after the comma.
    "Ich nutze das Konto nicht mehr, bitte l\u00f6schen Sie es.",
    "Je ne peux plus acc\u00e9der au compte, veuillez le supprimer.",
]


class ClassifierTests(unittest.TestCase):
    def test_requests_that_decline_or_do_not_ask_for_deletion(self):
        for text in NOT_DELETION:
            self.assertFalse(classify(text).authorizes_deletion, text)

    def test_deletion_and_audit_requests_in_several_languages(self):
        for text in DELETION:
            self.assertTrue(classify(text).authorizes_deletion, text)

    def test_every_sample_request_authorizes_deletion(self):
        for row in read_rows(DATASET / "sample_deletion_requests.csv"):
            self.assertTrue(classify(row["request_text"]).authorizes_deletion, row["case_id"])

    def test_nothing_is_authorized_by_default(self):
        for text in ("", "Hello", "Please do not delete my account.", "Remove me from the newsletter."):
            self.assertFalse(classify(text).authorizes_deletion, text)

    def test_refusals_in_every_language_read_and_with_curly_apostrophes(self):
        for text in REFUSALS:
            self.assertFalse(classify(text).authorizes_deletion, text)
        for text in NEAR_REFUSALS:
            self.assertTrue(classify(text).authorizes_deletion, text)

    def test_a_language_the_classifier_does_not_read_authorizes_nothing(self):
        # Hindi: "Please delete my account." Not understood, so not authorized; no dataset request is in Hindi.
        text = "\u0915\u0943\u092a\u092f\u093e \u092e\u0947\u0930\u093e \u0916\u093e\u0924\u093e \u0939\u091f\u093e \u0926\u0947\u0902\u0964"
        self.assertEqual(classify(text).reason, "does not ask for deletion")
        for name in ("deletion_requests.csv", "sample_deletion_requests.csv"):
            for row in read_rows(DATASET / name):
                self.assertNotRegex(row["request_text"], "[\u0900-\u0dff]", row["case_id"])


class RulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = Rules(DATASET / "deletion_rules.csv")

    def test_treatments_follow_the_policy_file(self):
        expected = {
            "USER_PROFILE": "DELETE", "SEARCH_INDEX_ENTRY": "DELETE", "SECONDARY_IDENTIFIER": "DELETE", "USER_EXPORT": "DELETE",
            "MARKETING_PROFILE": "DELETE", "SUPPORT_ATTACHMENT": "DELETE", "SUPPORT_MESSAGE": "REDACT", "ACCOUNT_TOMBSTONE": "REDACT",
            "ANALYTICS_PROFILE": "ANONYMIZE", "SECURITY_AUDIT_LOG": "RETAIN", "LEGAL_HOLD_RECORD": "RETAIN",
            "BACKUP_ARCHIVE": "BLOCK_RESTORE", "DATA_FLOW": "DISABLE_FLOW",
        }
        for category, name in expected.items():
            self.assertEqual(self.rules.treatment(category).name, name, category)
        self.assertIsNone(self.rules.treatment("SOMETHING_ELSE"))

    def test_every_operation_a_treatment_names_exists_in_the_contract(self):
        for category in list(self.rules.actions) + ["BACKUP_ARCHIVE", "DATA_FLOW"]:
            t = self.rules.treatment(category)
            for op in (t.finding_op, t.remediation_op, t.verification_op):
                if op:
                    self.assertIn(op, OPERATIONS)

    def test_a_delete_rule_is_violated_by_any_surviving_copy_and_a_retain_rule_never(self):
        delete, retain = self.rules.treatment("USER_PROFILE"), self.rules.treatment("SECURITY_AUDIT_LOG")
        for state in ("PRESENT", "IDENTIFIABLE", "REDACTED", "ANONYMIZED"):
            self.assertIn(state, delete.violating)
        self.assertNotIn("ABSENT", delete.violating)
        self.assertEqual(retain.violating, frozenset())


# ---- synthetic world ---------------------------------------------------------------------------------------

FLOW_LOG = (
    "2026-09-15T11:58:00Z level=INFO service=integration_service trace_id=tr-1 resource_id=data_flow_1 "
    "event=connector_config_read_completed enabled=true last_delivery_status=delivered connector_name=c "
    "customer_email=a@x.com customer_reference=null\n"
)
OLD_LOG = (
    "2026-03-10T06:18:00Z level=DEBUG service=account_service trace_id=tr-9 event=profile_lookup_started "
    "resource_id=account_6 lookup_key=a@x.com\n"
    "2026-03-10T06:18:01Z level=INFO service=account_service trace_id=tr-9 event=profile_lookup_completed "
    "resource_id=account_6 rows=0 http_status=404\n"
)


def bundle(*snapshots, exported="2026-09-15T12:00:00Z"):
    return json.dumps({"exported_at": exported, "source": "t", "snapshots": [
        {"captured_at": at, "data_store": store, "collection": collection, "records": records}
        for at, store, collection, records in snapshots
    ]})


UNRELATED_BUNDLE = bundle(
    ("2026-09-15T12:00:00Z", "integration_service", "connector_configurations",
     [{"resource_id": "data_flow_77", "connector_name": "x", "destination": "d", "subject_selector": "other@x.com", "enabled": True, "mode": "m"}])
)
ABOUT_A_BUNDLE = bundle(
    ("2026-09-15T12:00:00Z", "account_service", "customer_profiles", []),
    ("2026-09-15T12:00:00Z", "integration_service", "connector_configurations", []),
    ("2026-09-15T12:00:00Z", "security_service", "security_audit_events",
     [{"resource_id": "audit_record_1", "subject_reference": "user_7", "event_name": "e", "actor_type": "a", "integrity_seal": "s"}]),
)


def inventory(captured, search_rows):
    return f"""-- Captured at: {captured}
BEGIN TRANSACTION;
CREATE TABLE snapshot_scope (origin_system TEXT PRIMARY KEY, captured_at TEXT NOT NULL);
CREATE TABLE customer_search_documents (resource_id TEXT PRIMARY KEY, customer_reference TEXT, display_name TEXT, email TEXT, phone TEXT, email_hash TEXT, index_name TEXT NOT NULL, updated_at TEXT NOT NULL);
INSERT INTO snapshot_scope VALUES ('search_service','{captured}');
{search_rows}
COMMIT;
"""


SEARCH_A = "INSERT INTO customer_search_documents VALUES ('search_1', NULL, NULL, 'a@x.com', NULL, NULL, 'dir', '2026-09-01T07:00:00Z');"
SEARCH_OTHER = "INSERT INTO customer_search_documents VALUES ('search_9', NULL, NULL, 'z@x.com', NULL, NULL, 'dir', '2026-09-05T07:00:00Z');"

REPLICA_SQL = """-- Captured at: 2026-09-10T10:00:00Z
BEGIN TRANSACTION;
CREATE TABLE customer_data_primary (resource_id TEXT PRIMARY KEY, origin_system TEXT, collection_name TEXT, record_json TEXT, updated_at TEXT);
CREATE TABLE customer_data_failover_replica (resource_id TEXT PRIMARY KEY, origin_system TEXT, collection_name TEXT, record_json TEXT, updated_at TEXT);
INSERT INTO customer_data_primary VALUES('account_900','account_service','customer_profiles','{"resource_id":"account_900","customer_reference":"user_900","email":"z@x.com"}','2026-09-10T09:00:00Z');
INSERT INTO customer_data_failover_replica VALUES('account_900','account_service','customer_profiles','{"resource_id":"account_900","customer_reference":"user_900","email":"z@x.com"}','2026-09-10T09:00:00Z');
INSERT INTO customer_data_failover_replica VALUES('account_5','account_service','customer_profiles','{"resource_id":"account_5","customer_reference":"user_7","email":"a@x.com"}','2026-09-10T09:00:00Z');
COMMIT;
"""

ENTRIES = [
    ("evidence_01", "evidence/flow.log", FLOW_LOG, "2026-09-15T11:59:00Z", "log_capture"),
    ("evidence_02", "evidence/unrelated.json", UNRELATED_BUNDLE, "2026-09-15T12:00:00Z", "bundle_capture"),
    ("evidence_03", "evidence/about_a.json", ABOUT_A_BUNDLE, "2026-09-15T12:00:00Z", "bundle_capture_b"),
    ("evidence_04", "evidence/inv1.sql", inventory("2026-09-01T08:00:00Z", SEARCH_A), "2026-09-01T08:00:00Z", "inv_capture"),
    ("evidence_05", "evidence/inv2.sql", inventory("2026-09-05T08:00:00Z", SEARCH_OTHER), "2026-09-05T08:00:00Z", "inv_capture"),
    ("evidence_06", "evidence/replica.sql", REPLICA_SQL, "2026-09-10T10:00:00Z", "replica_capture"),
    ("evidence_07", "evidence/old.log", OLD_LOG, "2026-03-10T07:00:00Z", "log_capture"),
]
AUDIT = "2026-09-15T12:30:00Z"


class SyntheticWorld(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="audit_"))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        digest = hashlib.sha256(b"a@x.com").hexdigest()
        write_dataset(
            cls.root,
            ENTRIES,
            identities=[["user_7", "A", "a@x.com", "+1 202 555 0100", digest, "2026-01-01T00:00:00Z"]],
            rules_from=DATASET / "deletion_rules.csv",
        )
        cls.store = EvidenceStore(cls.root)
        cls.rules = Rules(cls.root / "deletion_rules.csv")


class StateTests(SyntheticWorld):
    def test_unrelated_snapshot_does_not_override_an_explicit_state(self):
        view = build_view(self.store, "data_flow_1", AUDIT, co_files=set())
        self.assertEqual(view.latest["authoritative"].state, "ACTIVE")  # evidence_02 omits it, but is about someone else

    def test_a_snapshot_about_the_person_proves_deletion(self):
        view = build_view(self.store, "data_flow_1", AUDIT, co_files={"evidence_03"})
        self.assertEqual((view.latest["authoritative"].state, view.latest["authoritative"].file_id), ("ABSENT", "evidence_03"))

    def test_omission_from_the_same_series_of_dumps_counts(self):
        view = build_view(self.store, "search_1", "2026-09-06T00:00:00Z", co_files=set())
        self.assertEqual([e.state for e in sorted(view.events, key=lambda e: e.at)], ["PRESENT", "ABSENT"])
        self.assertEqual(view.latest["authoritative"].state, "ABSENT")

    def test_before_the_later_dump_the_record_is_still_present(self):
        view = build_view(self.store, "search_1", "2026-09-04T00:00:00Z", co_files=set())
        self.assertEqual(view.latest["authoritative"].state, "PRESENT")

    def test_a_replica_keeps_a_record_alive_after_the_primary_lost_it(self):
        view = build_view(self.store, "account_5", AUDIT, co_files={"evidence_06"})
        self.assertEqual(view.latest["authoritative"].state, "ABSENT")
        self.assertEqual(view.latest["replica:failover_replica"].state, "PRESENT")

    def test_category_comes_from_the_resource_and_last_seen_from_explicit_observations(self):
        view = build_view(self.store, "data_flow_1", AUDIT, co_files={"evidence_03"})
        self.assertEqual((view.system_id, view.category, view.last_seen), ("integration_service", "DATA_FLOW", "2026-09-15T11:58:00Z"))

    def test_resources_not_yet_observed_have_no_view(self):
        self.assertIsNone(build_view(self.store, "search_1", "2026-08-01T00:00:00Z"))


class AbsenceProofTests(unittest.TestCase):
    class Store:
        copies_by_file_system = {("single", "account_service"): {"snapshot"}, ("multi", "account_service"): {"primary", "failover_replica"}}

    def omission(self, file_id, captured):
        return Event(captured, "ABSENT", file_id, captured, "authoritative", False)

    def view(self, *omissions, explicit=None):
        v = ResourceView("account_1", "account_service", "USER_PROFILE", omissions=list(omissions))
        if explicit:
            v.events.append(explicit)
        return v

    def test_explicit_not_found_beats_any_omission(self):
        found = Event("2026-09-01T00:00:00Z", "ABSENT", "lookup", "2026-09-01T00:00:00Z", "authoritative", True)
        v = self.view(self.omission("multi", "2026-09-02T00:00:00Z"), explicit=found)
        self.assertEqual(absence_proof(self.Store, v, "2026-09-10T00:00:00Z", set()), "lookup")

    def test_file_about_the_person_then_several_copies_then_newest(self):
        v = self.view(self.omission("single", "2026-09-05T00:00:00Z"), self.omission("multi", "2026-09-02T00:00:00Z"))
        self.assertEqual(absence_proof(self.Store, v, "2026-09-10T00:00:00Z", set()), "multi")  # more copies, though older
        self.assertEqual(absence_proof(self.Store, v, "2026-09-10T00:00:00Z", {"single"}), "single")  # about the person wins

    def test_files_captured_after_the_audit_cannot_be_cited(self):
        v = self.view(self.omission("multi", "2026-09-20T00:00:00Z"))
        self.assertEqual(absence_proof(self.Store, v, "2026-09-10T00:00:00Z", set()), "")

    def test_a_not_found_captured_after_the_audit_does_not_hide_an_earlier_dump_that_omits_the_record(self):
        late_not_found = Event("2026-09-09T12:00:00Z", "ABSENT", "lookup", "2026-09-12T00:00:00Z", "authoritative", True)
        v = self.view(self.omission("multi", "2026-09-05T00:00:00Z"), explicit=late_not_found)
        self.assertEqual(absence_proof(self.Store, v, "2026-09-10T00:00:00Z", set()), "multi")

    def test_a_dump_older_than_the_last_sighting_proves_nothing(self):
        seen = Event("2026-09-07T00:00:00Z", "PRESENT", "listing", "2026-09-07T00:00:00Z", "authoritative", True)
        v = self.view(self.omission("multi", "2026-09-05T00:00:00Z"), explicit=seen)
        self.assertEqual(absence_proof(self.Store, v, "2026-09-10T00:00:00Z", set()), "")


# ---- planning ----------------------------------------------------------------------------------------------

def ev(state, file_id="f", at="2026-09-10T00:00:00Z", copy="authoritative", captured=None):
    return Event(at, state, file_id, captured or at, copy, True)


def rv(resource_id, system, category, *events):
    view = ResourceView(resource_id, system, category, events=list(events))
    for e in events:
        view.latest[e.copy] = e
    return view


class StubStore:
    copies_by_file_system = {}


class PlanTests(unittest.TestCase):
    audit = "2026-09-20T00:00:00Z"

    @classmethod
    def setUpClass(cls):
        cls.rules = Rules(DATASET / "deletion_rules.csv")

    def plan(self, *views):
        return build_plan(StubStore, self.rules, list(views), self.audit, set())

    def rows(self, plan):
        return [(s["phase"][:4], s["operation"], f"{s['system_id']}/{s['resource_id']}", s["evidence_id"]) for s in plan.steps]

    def test_incomplete_plan_reports_fixes_then_verifies_in_the_documented_order(self):
        plan = self.plan(
            rv("account_1", "account_service", "USER_PROFILE", ev("PRESENT", "f_acc")),
            rv("search_1", "search_service", "SEARCH_INDEX_ENTRY", ev("PRESENT", "f_s")),
            rv("support_1", "support_platform", "SUPPORT_MESSAGE", ev("IDENTIFIABLE", "f_sup")),
            rv("analytics_1", "analytics_platform", "ANALYTICS_PROFILE", ev("IDENTIFIABLE", "f_an")),
            rv("data_flow_1", "integration_service", "DATA_FLOW", ev("ACTIVE", "f_flow")),
            rv("backup_1", "backup_service", "BACKUP_ARCHIVE", ev("ACTIVE", "f_bk")),
            rv("audit_record_1", "security_service", "SECURITY_AUDIT_LOG", ev("PRESENT", "f_aud")),
        )
        self.assertEqual(plan.status, "INCOMPLETE")
        self.assertEqual(
            self.rows(plan),
            [
                ("FIND", "REPORT_REMAINING_RECORD", "account_service/account_1", "f_acc"),
                ("FIND", "REPORT_REMAINING_RECORD", "search_service/search_1", "f_s"),
                ("FIND", "REPORT_EXPOSED_PII", "analytics_platform/analytics_1", "f_an"),
                ("FIND", "REPORT_EXPOSED_PII", "support_platform/support_1", "f_sup"),
                ("FIND", "REPORT_ACTIVE_DATA_FLOW", "integration_service/data_flow_1", "f_flow"),
                ("FIND", "REPORT_RESTORE_RISK", "backup_service/backup_1", "f_bk"),
                ("REME", "DISABLE_DATA_FLOW", "integration_service/data_flow_1", ""),
                ("REME", "BLOCK_RESTORE", "backup_service/backup_1", ""),
                ("REME", "DELETE_RECORD", "account_service/account_1", ""),
                ("REME", "DELETE_RECORD", "search_service/search_1", ""),
                ("REME", "REDACT_RECORD", "support_platform/support_1", ""),
                ("REME", "ANONYMIZE_RECORD", "analytics_platform/analytics_1", ""),
                ("VERI", "VERIFY_RECORD_ABSENT", "account_service/account_1", ""),
                ("VERI", "VERIFY_RECORD_ABSENT", "search_service/search_1", ""),
                ("VERI", "VERIFY_RECORD_PRESENT", "security_service/audit_record_1", ""),
                ("VERI", "VERIFY_RECORD_REDACTED", "support_platform/support_1", ""),
                ("VERI", "VERIFY_RECORD_ANONYMIZED", "analytics_platform/analytics_1", ""),
                ("VERI", "VERIFY_DATA_FLOW_DISABLED", "integration_service/data_flow_1", ""),
                ("VERI", "VERIFY_RESTORE_BLOCKED", "backup_service/backup_1", ""),
            ],
        )
        self.assertEqual([s["step_no"] for s in plan.steps], list(range(1, len(plan.steps) + 1)))

    def test_complete_plan_cites_the_evidence_that_proves_each_compliant_state(self):
        plan = self.plan(
            rv("account_1", "account_service", "USER_PROFILE", ev("ABSENT", "f_404")),
            rv("search_1", "search_service", "SEARCH_INDEX_ENTRY", ev("ABSENT", "f_s")),
            rv("audit_record_1", "security_service", "SECURITY_AUDIT_LOG", ev("PRESENT", "f_aud")),
            rv("support_1", "support_platform", "SUPPORT_MESSAGE", ev("REDACTED", "f_sup")),
            rv("analytics_1", "analytics_platform", "ANALYTICS_PROFILE", ev("ANONYMIZED", "f_an")),
            rv("data_flow_1", "integration_service", "DATA_FLOW", ev("DISABLED", "f_flow")),
            rv("backup_1", "backup_service", "BACKUP_ARCHIVE", ev("BLOCKED", "f_bk")),
        )
        self.assertEqual(plan.status, "COMPLETE")
        self.assertEqual(
            self.rows(plan),
            [
                ("VERI", "VERIFY_RECORD_ABSENT", "account_service/account_1", "f_404"),  # the deleted search entry is not listed
                ("VERI", "VERIFY_RECORD_PRESENT", "security_service/audit_record_1", "f_aud"),
                ("VERI", "VERIFY_RECORD_REDACTED", "support_platform/support_1", "f_sup"),
                ("VERI", "VERIFY_RECORD_ANONYMIZED", "analytics_platform/analytics_1", "f_an"),
                ("VERI", "VERIFY_DATA_FLOW_DISABLED", "integration_service/data_flow_1", "f_flow"),
                ("VERI", "VERIFY_RESTORE_BLOCKED", "backup_service/backup_1", "f_bk"),
            ],
        )

    def test_a_compliant_record_is_still_verified_when_another_is_not(self):
        plan = self.plan(
            rv("search_1", "search_service", "SEARCH_INDEX_ENTRY", ev("PRESENT", "f_s")),
            rv("analytics_1", "analytics_platform", "ANALYTICS_PROFILE", ev("ANONYMIZED", "f_an")),
        )
        self.assertEqual(plan.status, "INCOMPLETE")
        self.assertIn(("VERI", "VERIFY_RECORD_ANONYMIZED", "analytics_platform/analytics_1", ""), self.rows(plan))

    def test_a_replica_copy_makes_the_record_a_violation_even_if_the_primary_is_clean(self):
        plan = self.plan(rv("account_1", "account_service", "USER_PROFILE", ev("ABSENT", "f_p"), ev("PRESENT", "f_r", copy="replica:read_replica")))
        self.assertEqual(plan.status, "INCOMPLETE")
        self.assertEqual(self.rows(plan)[0], ("FIND", "REPORT_REMAINING_RECORD", "account_service/account_1", "f_r"))

    def test_nothing_found_means_nothing_violated(self):
        plan = self.plan()
        self.assertEqual((plan.status, plan.steps), ("COMPLETE", []))

    def test_evidence_captured_after_the_audit_is_not_cited(self):
        plan = self.plan(rv("search_1", "search_service", "SEARCH_INDEX_ENTRY", ev("PRESENT", "f_late", captured="2026-09-30T00:00:00Z")))
        self.assertEqual(self.rows(plan)[0], ("FIND", "REPORT_REMAINING_RECORD", "search_service/search_1", ""))

    def test_a_retained_record_that_is_missing_is_not_verified(self):
        plan = self.plan(rv("audit_record_1", "security_service", "SECURITY_AUDIT_LOG", ev("ABSENT", "f")))
        self.assertEqual(plan.steps, [])

    def test_steps_are_valid_against_the_output_contract(self):
        plan = self.plan(rv("account_1", "account_service", "USER_PROFILE", ev("PRESENT", "f")))
        for s in plan.steps:
            self.assertEqual(OPERATIONS[s["operation"]], (s["phase"], s["state"]))
        self.assertEqual({s["step_no"] for s in plan.steps}, {1, 2, 3})


class PipelineTests(SyntheticWorld):
    """The whole chain on the synthetic world: classify, resolve, link, filter stale records, judge, plan."""

    # Audited just before the 12:00 snapshots, so only the flow log and the old log are visible.
    def case(self, requested_at, text="Please delete my account and all of my data.", audit_at="2026-09-15T11:59:30Z"):
        return {
            "case_id": "case_x", "email": "A@X.com", "requested_at": requested_at, "reported_status": "COMPLETE",
            "reported_at": "2026-09-02T00:00:00Z", "audit_at": audit_at, "request_text": text,
        }

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pipeline = Pipeline(cls.root)

    def test_active_flow_becomes_findings_remediation_and_verification(self):
        status, steps = self.pipeline.solve(self.case("2026-08-19T00:00:00Z"))
        self.assertEqual(status, "INCOMPLETE")
        flow = [(s["operation"], s["evidence_id"]) for s in steps if s["resource_id"] == "data_flow_1"]
        self.assertEqual(flow, [("REPORT_ACTIVE_DATA_FLOW", "evidence_01"), ("DISABLE_DATA_FLOW", ""), ("VERIFY_DATA_FLOW_DISABLED", "")])

    def test_a_record_last_seen_before_the_request_belongs_to_an_earlier_story(self):
        _, steps = self.pipeline.solve(self.case("2026-08-19T00:00:00Z"))
        self.assertNotIn("account_6", {s["resource_id"] for s in steps})  # last seen in March
        _, earlier = self.pipeline.solve(self.case("2026-03-01T00:00:00Z"))
        self.assertIn(("VERIFY_RECORD_ABSENT", "account_6"), {(s["operation"], s["resource_id"]) for s in earlier})

    def test_a_snapshot_about_the_person_that_lacks_the_record_means_it_was_deleted(self):
        _, steps = self.pipeline.solve(self.case("2026-08-19T00:00:00Z", audit_at="2026-09-15T12:30:00Z"))
        self.assertNotIn("data_flow_1", {s["resource_id"] for s in steps if s["phase"] == "FINDING"})

    def test_a_request_that_declines_deletion_is_not_applicable(self):
        self.assertEqual(self.pipeline.solve(self.case("2026-08-19T00:00:00Z", NOT_DELETION[1])), ("NOT_APPLICABLE", []))

    def test_unknown_person_cannot_be_audited(self):
        case = self.case("2026-08-19T00:00:00Z")
        case["email"] = "nobody@x.com"
        self.assertEqual(self.pipeline.solve(case), ("INCOMPLETE", []))


def acct(resource_id, at, result="SUCCESS"):
    return AccountRow(resource_id, datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ"), result)


def req(case_id, reported_at="2026-09-02T12:00:00Z", status="COMPLETE"):
    return {"case_id": case_id, "reported_at": reported_at, "reported_status": status}


NEVER = lambda case_id, account: False  # noqa: E731


class AccountAssignmentTests(unittest.TestCase):
    def test_the_row_just_before_the_report_is_attributed_and_a_day_old_one_is_not(self):
        rows = [acct("account_a", "2026-09-02T11:00:00Z"), acct("account_b", "2026-09-01T10:00:00Z")]
        self.assertEqual(assign_accounts([req("case_1")], rows, set(), NEVER), {"case_1": "account_a"})

    def test_rows_outside_the_window_are_ignored(self):
        too_early = acct("account_a", "2026-09-02T09:00:00Z")  # three hours before the report
        too_late = acct("account_b", "2026-09-02T12:40:00Z")
        self.assertEqual(assign_accounts([req("case_1")], [too_early, too_late], set(), NEVER), {})

    def test_agreeing_result_is_preferred_but_not_required(self):
        both = [acct("account_a", "2026-09-02T11:00:00Z", "SUCCESS"), acct("account_b", "2026-09-02T11:10:00Z", "FAILED")]
        self.assertEqual(assign_accounts([req("case_1")], both, set(), NEVER), {"case_1": "account_a"})
        only_disagreeing = [acct("account_b", "2026-09-02T11:10:00Z", "FAILED")]
        self.assertEqual(assign_accounts([req("case_1")], only_disagreeing, set(), NEVER), {"case_1": "account_b"})

    def test_ambiguity_is_left_unassigned(self):
        rows = [acct("account_a", "2026-09-02T11:00:00Z"), acct("account_b", "2026-09-02T11:10:00Z")]
        self.assertEqual(assign_accounts([req("case_1")], rows, set(), NEVER), {})

    def test_accounts_tied_to_someone_by_content_are_never_offered(self):
        rows = [acct("account_a", "2026-09-02T11:00:00Z"), acct("account_b", "2026-09-02T11:10:00Z")]
        self.assertEqual(assign_accounts([req("case_1")], rows, {"account_a"}, NEVER), {"case_1": "account_b"})

    def test_an_assignment_removes_the_account_from_other_requests(self):
        rows = [acct("account_a", "2026-09-02T11:00:00Z"), acct("account_b", "2026-09-02T11:10:00Z")]
        # case_2 reported earlier, so only account_a is in its window; case_1 then has account_b left.
        cases = [req("case_1"), req("case_2", reported_at="2026-09-02T11:30:00Z")]
        rows[1] = acct("account_b", "2026-09-02T11:50:00Z")  # after case_2's window, inside case_1's
        self.assertEqual(assign_accounts(cases, rows, set(), NEVER), {"case_2": "account_a", "case_1": "account_b"})

    def test_a_file_about_the_person_only_breaks_ties_after_elimination(self):
        # case_1 can only be account_a. case_2 could be either, and a file about case_2's person happens to list
        # account_a (it lists other people's accounts too). Elimination must settle case_2 as account_b first.
        rows = [acct("account_a", "2026-09-02T11:00:00Z"), acct("account_b", "2026-09-02T11:50:00Z")]
        cases = [req("case_1", reported_at="2026-09-02T11:30:00Z"), req("case_2", reported_at="2026-09-02T12:00:00Z")]
        listed = lambda case_id, account: (case_id, account) == ("case_2", "account_a")  # noqa: E731
        self.assertEqual(assign_accounts(cases, rows, set(), listed), {"case_1": "account_a", "case_2": "account_b"})

    def test_the_tie_break_decides_when_elimination_cannot(self):
        rows = [acct("account_a", "2026-09-02T11:00:00Z"), acct("account_b", "2026-09-02T11:10:00Z")]
        listed = lambda case_id, account: (case_id, account) == ("case_2", "account_a")  # noqa: E731
        self.assertEqual(assign_accounts([req("case_1"), req("case_2")], rows, set(), listed), {"case_2": "account_a", "case_1": "account_b"})

    def test_every_assignment_is_deterministic(self):
        rows = [acct("account_a", "2026-09-02T11:00:00Z"), acct("account_b", "2026-09-02T11:10:00Z")]
        cases = [req("case_2"), req("case_1")]
        first = assign_accounts(cases, rows, set(), NEVER)
        self.assertEqual(first, assign_accounts(list(reversed(cases)), rows, set(), NEVER))


class GuessedAccountPipelineTests(unittest.TestCase):
    """A deleted account with no identifier in the evidence is recovered from the activity stream and cited."""

    REPLICA = """-- Captured at: 2026-09-10T10:00:00Z
BEGIN TRANSACTION;
CREATE TABLE customer_data_primary (resource_id TEXT PRIMARY KEY, origin_system TEXT, collection_name TEXT, record_json TEXT, updated_at TEXT);
CREATE TABLE customer_data_failover_replica (resource_id TEXT PRIMARY KEY, origin_system TEXT, collection_name TEXT, record_json TEXT, updated_at TEXT);
INSERT INTO customer_data_primary VALUES('account_900','account_service','customer_profiles','{"resource_id":"account_900","customer_reference":"user_900","email":"z@x.com"}','2026-09-10T09:00:00Z');
INSERT INTO customer_data_failover_replica VALUES('account_900','account_service','customer_profiles','{"resource_id":"account_900","customer_reference":"user_900","email":"z@x.com"}','2026-09-10T09:00:00Z');
COMMIT;
"""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="guess_"))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        case = {
            "case_id": "case_1", "email": "a@x.com", "requested_at": "2026-09-05T09:00:00Z", "reported_status": "COMPLETE",
            "reported_at": "2026-09-08T12:00:00Z", "audit_at": "2026-09-12T12:00:00Z", "request_text": "Please delete my account.",
        }
        activity = [
            ["activity_1", "2026-09-08T11:10:00Z", "DELETE_RECORD", "deletion_worker", "account_service", "account_77", "SUCCESS", "x"],
            ["activity_2", "2026-09-01T11:10:00Z", "DELETE_RECORD", "deletion_worker", "account_service", "account_88", "SUCCESS", "x"],
        ]
        digest = hashlib.sha256(b"a@x.com").hexdigest()
        write_dataset(
            cls.root,
            [("evidence_01", "evidence/replica.sql", cls.REPLICA, "2026-09-10T10:00:00Z", "replica_capture")],
            activity_rows=activity,
            identities=[["user_7", "A", "a@x.com", "+1 202 555 0100", digest, "2026-01-01T00:00:00Z"]],
            rules_from=DATASET / "deletion_rules.csv",
            requests=[case],
        )
        cls.case = case
        cls.pipeline = Pipeline(cls.root)

    def test_the_account_is_assigned_and_verified_with_the_best_absence_proof(self):
        self.assertEqual(self.pipeline.guessed_accounts, {"case_1": "account_77"})
        status, steps = self.pipeline.solve(self.case)
        self.assertEqual(status, "COMPLETE")
        self.assertEqual(
            [(s["operation"], s["system_id"], s["resource_id"], s["evidence_id"]) for s in steps],
            [("VERIFY_RECORD_ABSENT", "account_service", "account_77", "evidence_01")],  # a dump of primary and replica
        )


class GuessedAnalyticsPipelineTests(unittest.TestCase):
    """An anonymized analytics record has no identifier left, so a completed audit finds it through the activity stream."""

    AUDIT = "INSERT INTO security_audit_records VALUES ('audit_record_{n}', 'user_{n}', 'ACCOUNT_CLOSURE', '2031-09-05T00:00:00Z', '2026-09-09T07:22:00Z');"
    ANONYMOUS = "INSERT INTO customer_analytics_profiles VALUES ('{record}', NULL, NULL, NULL, NULL, 'returning_customer', '2026-09-09T07:30:00Z');"
    SUPPORT = "INSERT INTO support_records VALUES ('support_{n}', NULL, 'Person {n}', 'p{n}@x.com', NULL, 'Where is my parcel?', '2026-09-09T07:00:00Z');"
    NAMED_BY_ACTIVITY = [("2026-09-08T11:10:00Z", "analytics_55")]

    @staticmethod
    def request(n: int) -> dict:
        return {
            "case_id": f"case_{n}", "email": f"p{n}@x.com", "requested_at": "2026-09-05T09:00:00Z", "reported_status": "COMPLETE",
            "reported_at": "2026-09-08T12:00:00Z", "audit_at": "2026-09-12T12:00:00Z", "request_text": "Please delete my account.",
        }

    def world(self, rows, activity, people=(1,), event="ANONYMIZE_RECORD", late_rows=()):
        root = Path(tempfile.mkdtemp(prefix="guess_analytics_"))
        self.addCleanup(shutil.rmtree, root, True)
        cases = [self.request(n) for n in people]
        entries = [("evidence_01", "evidence/databases/customer_data_inventory_20260910.sql", full_inventory("2026-09-10T08:00:00Z", *rows), "2026-09-10T08:00:00Z", "inventory_export")]
        if late_rows:  # a snapshot taken before the audit, in a file that was captured after it
            entries.append(("evidence_02", "evidence/databases/customer_data_inventory_20260920.sql", full_inventory("2026-09-10T08:00:00Z", *late_rows), "2026-09-20T08:00:00Z", "inventory_export_late"))
        write_dataset(
            root,
            entries,
            activity_rows=[[f"activity_{i}", at, event, "deletion_worker", "analytics_platform", record, "SUCCESS", "x"] for i, (at, record) in enumerate(activity, 1)],
            identities=[[f"user_{n}", f"Person {n}", f"p{n}@x.com", f"+1 202 555 01{n:02d}", hashlib.sha256(f"p{n}@x.com".encode()).hexdigest(), "2026-01-01T00:00:00Z"] for n in people],
            rules_from=DATASET / "deletion_rules.csv",
            requests=cases,
        )
        return Pipeline(root), cases

    @staticmethod
    def operations(steps):
        return [(s["operation"], s["resource_id"], s["evidence_id"]) for s in steps]

    def test_a_completed_audit_verifies_the_anonymized_record_the_activity_stream_names(self):
        pipeline, (case,) = self.world([self.AUDIT.format(n=1), self.ANONYMOUS.format(record="analytics_55")], self.NAMED_BY_ACTIVITY)
        self.assertEqual(pipeline.guessed_analytics, {"case_1": "analytics_55"})
        status, steps = pipeline.solve(case)
        self.assertEqual(status, "COMPLETE")
        self.assertEqual(
            self.operations(steps),
            [("VERIFY_RECORD_PRESENT", "audit_record_1", "evidence_01"), ("VERIFY_RECORD_ANONYMIZED", "analytics_55", "evidence_01")],
        )

    def test_an_incomplete_audit_does_not_invent_one(self):
        pipeline, (case,) = self.world([self.AUDIT.format(n=1), self.SUPPORT.format(n=1), self.ANONYMOUS.format(record="analytics_55")], self.NAMED_BY_ACTIVITY)
        status, steps = pipeline.solve(case)
        self.assertEqual(status, "INCOMPLETE")
        self.assertEqual(pipeline.guessed_analytics, {})
        self.assertNotIn("analytics_55", [s["resource_id"] for s in steps])

    def test_two_requests_competing_for_two_records_are_both_left_unassigned(self):
        rows = [self.AUDIT.format(n=1), self.AUDIT.format(n=2), self.ANONYMOUS.format(record="analytics_55"), self.ANONYMOUS.format(record="analytics_56")]
        pipeline, cases = self.world(rows, [("2026-09-08T11:10:00Z", "analytics_55"), ("2026-09-08T11:11:00Z", "analytics_56")], people=(1, 2))
        self.assertEqual(pipeline.guessed_analytics, {})
        for case in cases:
            self.assertNotIn("VERIFY_RECORD_ANONYMIZED", [s["operation"] for s in pipeline.solve(case)[1]])

    def test_a_row_outside_the_reporting_window_names_nobody(self):
        pipeline, (case,) = self.world([self.AUDIT.format(n=1), self.ANONYMOUS.format(record="analytics_55")], [("2026-09-02T11:10:00Z", "analytics_55")])
        self.assertEqual(pipeline.guessed_analytics, {})

    def test_a_record_the_evidence_shows_identifiable_is_never_used_and_never_changes_the_status(self):
        stranger = "INSERT INTO customer_analytics_profiles VALUES ('analytics_55', NULL, 'z@x.com', NULL, NULL, 'returning_customer', '2026-09-09T07:30:00Z');"
        pipeline, (case,) = self.world([self.AUDIT.format(n=1), stranger], self.NAMED_BY_ACTIVITY)
        self.assertEqual(pipeline.guessed_analytics, {"case_1": "analytics_55"})  # the activity stream names it
        status, steps = pipeline.solve(case)
        self.assertEqual(status, "COMPLETE")  # a guess must not turn a completed audit into an incomplete one
        self.assertNotIn("analytics_55", [s["resource_id"] for s in steps])

    def test_a_record_that_appears_in_no_evidence_gets_no_step_because_it_could_not_cite_a_file(self):
        pipeline, (case,) = self.world([self.AUDIT.format(n=1)], [("2026-09-08T11:10:00Z", "analytics_77")])
        self.assertEqual(pipeline.guessed_analytics, {"case_1": "analytics_77"})
        self.assertEqual(self.operations(pipeline.solve(case)[1]), [("VERIFY_RECORD_PRESENT", "audit_record_1", "evidence_01")])

    def test_a_record_shown_anonymized_only_by_a_file_captured_after_the_audit_gets_no_step(self):
        late = [self.ANONYMOUS.format(record="analytics_55")]
        pipeline, (case,) = self.world([self.AUDIT.format(n=1)], self.NAMED_BY_ACTIVITY, late_rows=late)
        self.assertEqual(pipeline.guessed_analytics, {"case_1": "analytics_55"})
        status, steps = pipeline.solve(case)
        self.assertEqual(status, "COMPLETE")
        self.assertEqual(self.operations(steps), [("VERIFY_RECORD_PRESENT", "audit_record_1", "evidence_01")])  # the late file cannot be cited

    def test_a_record_already_linked_by_content_is_not_offered_to_another_request(self):
        linked = "INSERT INTO customer_analytics_profiles VALUES ('analytics_55', NULL, 'p2@x.com', NULL, NULL, 'returning_customer', '2026-09-09T07:30:00Z');"
        pipeline, _ = self.world([self.AUDIT.format(n=1), self.AUDIT.format(n=2), linked], self.NAMED_BY_ACTIVITY, people=(1, 2))
        self.assertNotIn("case_1", pipeline.guessed_analytics)

    def test_a_request_whose_record_is_already_linked_does_not_compete_for_the_activity_rows(self):
        exposed = "INSERT INTO customer_analytics_profiles VALUES ('analytics_11', NULL, 'p1@x.com', NULL, NULL, 'returning_customer', '2026-09-09T07:30:00Z');"
        rows = [self.AUDIT.format(n=1), self.AUDIT.format(n=2), exposed, self.ANONYMOUS.format(record="analytics_55")]
        pipeline, _ = self.world(rows, self.NAMED_BY_ACTIVITY, people=(1, 2))
        self.assertEqual(pipeline.guessed_analytics, {"case_2": "analytics_55"})

    def test_only_a_record_of_the_analytics_kind_is_ever_added(self):
        redacted_ticket = "INSERT INTO support_records VALUES ('support_9', NULL, NULL, NULL, NULL, 'Where is my parcel?', '2026-09-09T07:00:00Z');"
        pipeline, (case,) = self.world([self.AUDIT.format(n=1), redacted_ticket], [("2026-09-08T11:10:00Z", "support_9")])
        self.assertEqual(pipeline.guessed_analytics, {"case_1": "support_9"})  # the activity stream names it, but it is a support ticket
        self.assertEqual(self.operations(pipeline.solve(case)[1]), [("VERIFY_RECORD_PRESENT", "audit_record_1", "evidence_01")])

    def test_only_anonymization_rows_name_an_analytics_record(self):
        pipeline, _ = self.world([self.AUDIT.format(n=1), self.ANONYMOUS.format(record="analytics_55")], self.NAMED_BY_ACTIVITY, event="DELETE_RECORD")
        self.assertEqual(pipeline.guessed_analytics, {})


@lru_cache(maxsize=1)
def real_pipeline() -> Pipeline:
    return Pipeline(DATASET)


class RealAccountAssignmentTests(unittest.TestCase):
    def test_assigned_accounts_on_the_samples_are_never_wrong(self):
        gold = {r["case_id"]: json.loads(r["steps_json"]) for r in read_rows(DATASET / "sample_output.csv")}
        wrong, right = [], 0
        for case_id, account in real_pipeline().guessed_accounts.items():
            if case_id not in gold:
                continue
            truth = [s["resource_id"] for s in gold[case_id] if s["system_id"] == "account_service"]
            if truth == [account]:
                right += 1
            else:
                wrong.append((case_id, account, truth))
        self.assertEqual(wrong, [])
        self.assertGreaterEqual(right, 16)


class RealAnalyticsAssignmentTests(unittest.TestCase):
    def test_assigned_analytics_records_on_the_samples_are_never_wrong(self):
        gold = {r["case_id"]: json.loads(r["steps_json"]) for r in read_rows(DATASET / "sample_output.csv")}
        wrong, right = [], 0
        for case_id, record in real_pipeline().guessed_analytics.items():
            if case_id not in gold:
                continue
            verified = {s["resource_id"] for s in gold[case_id] if s["operation"] == "VERIFY_RECORD_ANONYMIZED"}
            if record in verified:
                right += 1
            else:
                wrong.append((case_id, record, sorted(verified)))
        self.assertEqual(wrong, [])
        self.assertGreaterEqual(right, 2)


class RealOutputTests(unittest.TestCase):
    def test_real_run_produces_a_valid_file_with_the_expected_split_of_non_deletion_requests(self):
        from contract import ROOT  # noqa: F401
        from main import run

        with tempfile.TemporaryDirectory() as tmp:
            out = run("eval", Path(tmp) / "eval.csv")
            ids = [r["case_id"] for r in read_rows(DATASET / "deletion_requests.csv")]
            self.assertEqual(validate_output(out, ids), [])
            rows = read_rows(out)
            not_applicable = [r for r in rows if r["deletion_status"] == "NOT_APPLICABLE"]
            self.assertTrue(all(r["steps_json"] == "[]" for r in not_applicable))
            for request in read_rows(DATASET / "deletion_requests.csv"):
                declined = not classify(request["request_text"]).authorizes_deletion
                self.assertEqual(declined, any(r["case_id"] == request["case_id"] for r in not_applicable))


if __name__ == "__main__":
    unittest.main()
