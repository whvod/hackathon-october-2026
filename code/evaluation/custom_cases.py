"""Additional evaluation cases, written by hand. Each has an expected answer derived from the contract and the policy.

    python code/evaluation/custom_cases.py            run every case and print a pass/fail table
    python code/evaluation/custom_cases.py --detail   also print each case's expected and actual steps

Every case is a tiny dataset in the formats of the real evidence (SQL inventory snapshots, replica dumps, JSON bundles and
reports) with a fictional person, Ines Marchetti, and a neighbour with a near-identical email who must never be touched.
The expected steps are written out by hand, using the operation order of the problem statement, not copied from the
pipeline's output, so a failure is a real disagreement between the contract and the code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(CODE / "tests"))

from contract import DATASET, OPERATIONS  # noqa: E402
from pipeline import Pipeline  # noqa: E402
from support import write_dataset  # noqa: E402

OLD_EMAIL = "i.marchetti@example.org"
NEW_EMAIL = "ines.marchetti@example.org"
NEIGHBOUR_EMAIL = "i.marchetto@example.org"  # one letter away from OLD_EMAIL, and a different person
NEIGHBOUR_RECORDS = frozenset({  # every record in the fixtures that belongs to the neighbour: no plan may mention one
    "account_9002", "search_9401", "export_9401", "support_9401", "analytics_9401",
    "data_flow_9401", "backup_9401", "audit_record_9401", "search_9701", "support_9801", "audit_record_9951", "analytics_9951", "search_9971",
})


def _hash(email: str) -> str:
    return hashlib.sha256(email.lower().encode()).hexdigest()


IDENTITIES = [
    ["user_9001", "Ines Marchetti", NEW_EMAIL, "+39 340 555 0142", _hash(NEW_EMAIL), "2026-06-01T09:00:00Z"],
    ["user_9002", "Ivo Marchetto", NEIGHBOUR_EMAIL, "+39 340 555 0199", _hash(NEIGHBOUR_EMAIL), "2025-11-03T10:00:00Z"],
]
AUDIT_ROWS = [["audit_9001", "user_9001", "2026-06-01T09:00:00Z", "email", OLD_EMAIL, NEW_EMAIL]]  # her email changed on 1 June


def request(case_id: str, email: str, requested_at: str, reported: str, reported_at: str, audit_at: str, text: str) -> dict:
    return {
        "case_id": case_id, "email": email, "requested_at": requested_at, "reported_status": reported,
        "reported_at": reported_at, "audit_at": audit_at, "request_text": text,
    }


# ---- evidence in the formats of the real files --------------------------------------------------------------------

SCHEMA = """CREATE TABLE snapshot_scope (origin_system TEXT PRIMARY KEY, captured_at TEXT NOT NULL);
CREATE TABLE customer_profiles (resource_id TEXT PRIMARY KEY, customer_reference TEXT, full_name TEXT, email TEXT, phone TEXT, email_hash TEXT, account_status TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE customer_search_documents (resource_id TEXT PRIMARY KEY, customer_reference TEXT, display_name TEXT, email TEXT, phone TEXT, email_hash TEXT, index_name TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE customer_analytics_profiles (resource_id TEXT PRIMARY KEY, customer_reference TEXT, email TEXT, phone TEXT, email_hash TEXT, audience_cohort TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE support_records (resource_id TEXT PRIMARY KEY, customer_reference TEXT, requester_name TEXT, requester_email TEXT, requester_phone TEXT, message_excerpt TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE customer_exports (resource_id TEXT PRIMARY KEY, customer_reference TEXT, owner_email TEXT, owner_phone TEXT, object_key TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE connector_subscriptions (resource_id TEXT PRIMARY KEY, customer_reference TEXT, customer_email TEXT, connector_name TEXT NOT NULL, enabled INTEGER NOT NULL CHECK (enabled IN (0,1)), last_delivery_status TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE backup_restore_entries (resource_id TEXT PRIMARY KEY, customer_reference TEXT, customer_email TEXT, archive_key TEXT NOT NULL, restore_allowed INTEGER NOT NULL CHECK (restore_allowed IN (0,1)), updated_at TEXT NOT NULL);
CREATE TABLE security_audit_records (resource_id TEXT PRIMARY KEY, subject_reference TEXT NOT NULL, event_code TEXT NOT NULL, retention_until TEXT NOT NULL, updated_at TEXT NOT NULL);"""
SYSTEMS = ("account_service", "analytics_platform", "backup_service", "export_service", "integration_service", "search_service", "security_service", "support_platform")


def inventory(captured: str, *rows: str) -> str:
    """A snapshot of every customer-data table of every system, like customer_data_inventory_*.sql."""
    scope = "\n".join(f"INSERT INTO snapshot_scope VALUES ('{system}', '{captured}');" for system in SYSTEMS)
    return f"-- Captured at: {captured}\nPRAGMA foreign_keys=ON;\nBEGIN TRANSACTION;\n{SCHEMA}\n{scope}\n" + "\n".join(rows) + "\nCOMMIT;\n"


def replica_dump(captured: str, primary: list[str], read_replica: list[str]) -> str:
    """Primary and read-replica copies of the customer profiles, like customer_data_read_replica_*.sql."""
    def row(table: str, account: str, reference: str, email: str) -> str:
        record = json.dumps({"resource_id": account, "customer_reference": reference, "email": email}, separators=(",", ":"))
        return f"INSERT INTO {table} VALUES('{account}','account_service','customer_profiles','{record}','{captured}');"

    head = "(resource_id TEXT PRIMARY KEY, origin_system TEXT, collection_name TEXT, record_json TEXT, updated_at TEXT)"
    body = [row("customer_data_primary", *r.split("|")) for r in primary] + [row("customer_data_read_replica", *r.split("|")) for r in read_replica]
    return (
        f"-- Captured at: {captured}\n-- Database topology: read_replica\nBEGIN TRANSACTION;\n"
        f"CREATE TABLE customer_data_primary {head};\nCREATE TABLE customer_data_read_replica {head};\n" + "\n".join(body) + "\nCOMMIT;\n"
    )


def bundle(exported: str, *snapshots: tuple) -> str:
    """A JSON snapshot bundle: (captured_at, data_store, collection, records) per snapshot."""
    return json.dumps({
        "exported_at": exported, "source": "records_assurance",
        "snapshots": [{"captured_at": at, "data_store": store, "collection": collection, "records": records} for at, store, collection, records in snapshots],
    })


def export_report(captured: str, *records: dict) -> str:
    return json.dumps({"collection": "customer_export_jobs", "captured_at": captured, "records": list(records)})


def profile_lookup(at: str, trace: str, email: str, account: str, rows: int) -> str:
    """A profile lookup in a structured service log, like structured_service_events_*.log: the email on the way in, the account on the way out."""
    common = {"severity": "DEBUG", "logger": "account_service", "service": "account_service", "instance": "account-6", "pod": "account-ca1e", "region": "us-east-2", "trace_id": trace}
    started = {**common, "event": "profile_lookup_started", "lookup_key": email, "attempt": "1"}
    completed = {**common, "resource_id": account, "event": "profile_lookup_completed", "rows": str(rows), "http_status": "200" if rows else "404", "duration_ms": "18"}
    return f"{at} {json.dumps(started, separators=(',', ':'))}\n{at} {json.dumps(completed, separators=(',', ':'))}\n"


def syslog(at: str, level: str, app: str, trace: str, attributes: str) -> str:
    """A line of a syslog-dialect log, like syslog_archive_*.log: the service and the trace id sit in the header, not in key=value pairs."""
    priority = {"DEBUG": 15, "INFO": 14}[level]
    return f'{at} <{priority}>1 node-9 {app} {trace} - - level={level} instance="i-3" pod="p-c1f5" region="eu-west-1" {attributes}\n'


# ---- the cases ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CustomCase:
    key: str
    title: str
    purpose: str
    request: dict
    files: tuple  # (file_id, path, text, captured_at, origin)
    expected_status: str
    expected: tuple  # (operation, system_id, resource_id, evidence_id), in the order the contract requires
    activity: tuple = ()  # rows of system_activity.csv, for the cases that need the activity stream

    def expected_steps(self) -> list[dict]:
        steps = []
        for number, (operation, system_id, resource_id, evidence_id) in enumerate(self.expected, 1):
            phase, state = OPERATIONS[operation]
            steps.append({"step_no": number, "phase": phase, "system_id": system_id, "resource_id": resource_id,
                          "operation": operation, "state": state, "evidence_id": evidence_id})
        return steps


REPLICA_FILE = ("evidence_01", "evidence/databases/customer_data_read_replica_20260910.sql",
                replica_dump("2026-09-10T10:00:00Z",
                             primary=["account_9002|user_9002|" + NEIGHBOUR_EMAIL],
                             read_replica=["account_9001|user_9001|" + OLD_EMAIL, "account_9002|user_9002|" + NEIGHBOUR_EMAIL]),
                "2026-09-10T10:00:00Z", "replica_capture")

# Case 4: one person with a problem in every kind of system, and a neighbour with a record in each of the same tables.
EVERYTHING = inventory(
    "2026-09-05T08:00:00Z",
    f"INSERT INTO customer_search_documents VALUES ('search_9400', 'user_9001', 'Ines Marchetti', '{NEW_EMAIL}', NULL, NULL, 'customer_directory', '2026-09-05T07:10:00Z');",
    f"INSERT INTO customer_search_documents VALUES ('search_9401', 'user_9002', 'Ivo Marchetto', '{NEIGHBOUR_EMAIL}', NULL, NULL, 'customer_directory', '2026-09-05T07:11:00Z');",
    f"INSERT INTO customer_exports VALUES ('export_9400', NULL, '{NEW_EMAIL}', NULL, 'exports/export_9400/customer_data.zip', '2026-09-05T07:12:00Z');",
    f"INSERT INTO customer_exports VALUES ('export_9401', NULL, '{NEIGHBOUR_EMAIL}', NULL, 'exports/export_9401/customer_data.zip', '2026-09-05T07:13:00Z');",
    f"INSERT INTO support_records VALUES ('support_9400', NULL, 'Ines Marchetti', '{NEW_EMAIL}', NULL, 'Where is my parcel?', '2026-09-05T07:14:00Z');",
    f"INSERT INTO support_records VALUES ('support_9401', NULL, 'Ivo Marchetto', '{NEIGHBOUR_EMAIL}', NULL, 'Wrong size', '2026-09-05T07:15:00Z');",
    f"INSERT INTO customer_analytics_profiles VALUES ('analytics_9400', NULL, '{NEW_EMAIL}', NULL, NULL, 'returning_customer', '2026-09-05T07:16:00Z');",
    f"INSERT INTO customer_analytics_profiles VALUES ('analytics_9401', NULL, '{NEIGHBOUR_EMAIL}', NULL, NULL, 'mobile_browser', '2026-09-05T07:17:00Z');",
    f"INSERT INTO connector_subscriptions VALUES ('data_flow_9400', NULL, '{NEW_EMAIL}', 'analytics_identity_bridge', '1', 'delivered', '2026-09-05T07:18:00Z');",
    f"INSERT INTO connector_subscriptions VALUES ('data_flow_9401', NULL, '{NEIGHBOUR_EMAIL}', 'analytics_identity_bridge', '1', 'delivered', '2026-09-05T07:19:00Z');",
    f"INSERT INTO backup_restore_entries VALUES ('backup_9400', NULL, '{NEW_EMAIL}', 'archive/customer-data/backup_9400.tar.zst', '1', '2026-09-05T07:20:00Z');",
    f"INSERT INTO backup_restore_entries VALUES ('backup_9401', NULL, '{NEIGHBOUR_EMAIL}', 'archive/customer-data/backup_9401.tar.zst', '1', '2026-09-05T07:21:00Z');",
    "INSERT INTO security_audit_records VALUES ('audit_record_9400', 'user_9001', 'ACCOUNT_CLOSURE', '2031-09-05T00:00:00Z', '2026-09-05T07:22:00Z');",
    "INSERT INTO security_audit_records VALUES ('audit_record_9401', 'user_9002', 'LOGIN', '2031-09-05T00:00:00Z', '2026-09-05T07:23:00Z');",
)

# Case 3: the account was deleted between two exports of the same series, and every record the policy keeps is intact.
ACCOUNT_BEFORE = bundle(
    "2026-08-20T12:00:00Z",
    ("2026-08-20T12:00:00Z", "account_service", "customer_profiles",
     [{"resource_id": "account_9100", "customer_reference": "user_9001", "full_name": "Ines Marchetti", "email": NEW_EMAIL, "phone": "+39 340 555 0142", "account_status": "active"}]),
)
AFTER_DELETION = bundle(
    "2026-09-08T12:00:00Z",
    ("2026-09-08T12:00:00Z", "account_service", "customer_profiles", []),
    ("2026-09-08T12:00:00Z", "identity_service", "deleted_customer_references", [{"resource_id": "tombstone_9100", "customer_reference": "user_9001"}]),
    ("2026-09-08T12:00:00Z", "legal_service", "retained_order_records", [{"resource_id": "legal_hold_9100", "customer_reference": "user_9001", "hold_reference": "LH-2026-0042", "hold_active": True}]),
    ("2026-09-08T12:00:00Z", "security_service", "security_audit_events", [{"resource_id": "audit_record_9100", "subject_reference": "user_9001", "event_name": "account_closure_recorded"}]),
    ("2026-09-08T12:00:00Z", "integration_service", "connector_configurations", [{"resource_id": "data_flow_9100", "connector_name": "analytics_identity_bridge", "subject_selector": NEW_EMAIL, "enabled": False}]),
    ("2026-09-08T12:00:00Z", "backup_service", "backup_restore_entries", [{"resource_id": "backup_9100", "customer_email": NEW_EMAIL, "archive_key": "archive/customer-data/backup_9100.tar.zst", "restore_allowed": False}]),
)

CASES = (
    CustomCase(
        key="historical-email-replica-drift",
        title="Historical email, and a replica that still holds the account",
        purpose="The request arrives with an email she no longer uses. The primary store has already lost her account, but the read replica still has it. A record is gone only when every copy is gone, and the neighbour's account, which sits in the same tables, must not be touched.",
        request=request("custom_1", OLD_EMAIL, "2026-09-02T08:00:00Z", "COMPLETE", "2026-09-03T08:00:00Z", "2026-09-12T12:00:00Z",
                        "Please permanently delete my account and every record linked to my earlier email addresses."),
        files=(REPLICA_FILE,),
        expected_status="INCOMPLETE",
        expected=(
            ("REPORT_REMAINING_RECORD", "account_service", "account_9001", "evidence_01"),
            ("DELETE_RECORD", "account_service", "account_9001", ""),
            ("VERIFY_RECORD_ABSENT", "account_service", "account_9001", ""),
        ),
    ),
    CustomCase(
        key="not-a-deletion-request",
        title="A newsletter unsubscribe is not a deletion request",
        purpose="The same evidence as the first case, which would produce a full plan, but the message only asks to unsubscribe and keep everything else. Nothing destructive is authorized.",
        request=request("custom_2", NEW_EMAIL, "2026-09-02T08:00:00Z", "NOT_STARTED", "2026-09-03T08:00:00Z", "2026-09-12T12:00:00Z",
                        "I would like to unsubscribe from the newsletter and keep everything else on my account exactly as it is."),
        files=(REPLICA_FILE,),
        expected_status="NOT_APPLICABLE",
        expected=(),
    ),
    CustomCase(
        key="compliant-deletion-with-retained-records",
        title="A completed deletion, with everything the policy keeps still in place",
        purpose="Her account vanished between two exports of the same series. A tombstone holds only the user reference, the audit record and legal hold remain, the connector is off and the backup cannot be restored. The answer is COMPLETE, and every verification cites the export that proves the state.",
        request=request("custom_3", NEW_EMAIL, "2026-08-18T09:00:00Z", "PARTIALLY_COMPLETE", "2026-09-01T09:00:00Z", "2026-09-10T12:00:00Z",
                        "Please confirm that my account has been fully deleted and that nothing that must be kept has been lost."),
        files=(
            ("evidence_01", "evidence/records/customer_data_snapshot_bundle_20260820.json", ACCOUNT_BEFORE, "2026-08-20T12:00:00Z", "records_assurance_snapshot_bundle"),
            ("evidence_02", "evidence/records/customer_data_snapshot_bundle_20260908.json", AFTER_DELETION, "2026-09-08T12:00:00Z", "records_assurance_snapshot_bundle"),
        ),
        expected_status="COMPLETE",
        expected=(
            ("VERIFY_RECORD_ABSENT", "account_service", "account_9100", "evidence_02"),
            ("VERIFY_RECORD_PRESENT", "legal_service", "legal_hold_9100", "evidence_02"),
            ("VERIFY_RECORD_PRESENT", "security_service", "audit_record_9100", "evidence_02"),
            ("VERIFY_RECORD_REDACTED", "identity_service", "tombstone_9100", "evidence_02"),
            ("VERIFY_DATA_FLOW_DISABLED", "integration_service", "data_flow_9100", "evidence_02"),
            ("VERIFY_RESTORE_BLOCKED", "backup_service", "backup_9100", "evidence_02"),
        ),
    ),
    CustomCase(
        key="everything-at-once-ordering-and-decoys",
        title="Six kinds of record at once: the order of the plan, and a neighbour in every table",
        purpose="A search entry, an export, a support ticket, an analytics profile, an active connector and a restorable backup all still hold her data, next to a retained audit record. The plan must stop the connector and block the restore before changing any record, in the contract's operation order, and must never touch the neighbour's record in each table.",
        request=request("custom_4", NEW_EMAIL, "2026-09-01T08:00:00Z", "COMPLETE", "2026-09-03T08:00:00Z", "2026-09-06T09:00:00Z",
                        "Erase my account and all personal data you hold about me."),
        files=(("evidence_01", "evidence/databases/customer_data_inventory_20260905.sql", EVERYTHING, "2026-09-05T08:00:00Z", "inventory_export"),),
        expected_status="INCOMPLETE",
        expected=(
            ("REPORT_REMAINING_RECORD", "export_service", "export_9400", "evidence_01"),
            ("REPORT_REMAINING_RECORD", "search_service", "search_9400", "evidence_01"),
            ("REPORT_EXPOSED_PII", "analytics_platform", "analytics_9400", "evidence_01"),
            ("REPORT_EXPOSED_PII", "support_platform", "support_9400", "evidence_01"),
            ("REPORT_ACTIVE_DATA_FLOW", "integration_service", "data_flow_9400", "evidence_01"),
            ("REPORT_RESTORE_RISK", "backup_service", "backup_9400", "evidence_01"),
            ("DISABLE_DATA_FLOW", "integration_service", "data_flow_9400", ""),
            ("BLOCK_RESTORE", "backup_service", "backup_9400", ""),
            ("DELETE_RECORD", "export_service", "export_9400", ""),
            ("DELETE_RECORD", "search_service", "search_9400", ""),
            ("REDACT_RECORD", "support_platform", "support_9400", ""),
            ("ANONYMIZE_RECORD", "analytics_platform", "analytics_9400", ""),
            ("VERIFY_RECORD_ABSENT", "export_service", "export_9400", ""),
            ("VERIFY_RECORD_ABSENT", "search_service", "search_9400", ""),
            ("VERIFY_RECORD_PRESENT", "security_service", "audit_record_9400", ""),
            ("VERIFY_RECORD_REDACTED", "support_platform", "support_9400", ""),
            ("VERIFY_RECORD_ANONYMIZED", "analytics_platform", "analytics_9400", ""),
            ("VERIFY_DATA_FLOW_DISABLED", "integration_service", "data_flow_9400", ""),
            ("VERIFY_RESTORE_BLOCKED", "backup_service", "backup_9400", ""),
        ),
    ),
    CustomCase(
        key="evidence-after-the-audit-time-is-ignored",
        title="A later snapshot that shows the record gone must not change the answer",
        purpose="At the audit time her search entry still exists. A snapshot captured ten days after the audit no longer lists it. The audit is about the state at audit_at, so the later file must neither prove deletion nor be cited.",
        request=request("custom_5", NEW_EMAIL, "2026-08-01T10:00:00Z", "COMPLETE", "2026-08-03T10:00:00Z", "2026-08-10T12:00:00Z",
                        "Delete my account and its search listing."),
        files=(
            ("evidence_01", "evidence/databases/customer_data_inventory_20260805.sql", inventory(
                "2026-08-05T08:00:00Z",
                f"INSERT INTO customer_search_documents VALUES ('search_9500', 'user_9001', 'Ines Marchetti', '{NEW_EMAIL}', NULL, NULL, 'customer_directory', '2026-08-05T07:00:00Z');"),
             "2026-08-05T08:00:00Z", "inventory_export"),
            ("evidence_02", "evidence/databases/customer_data_inventory_20260820.sql", inventory("2026-08-20T08:00:00Z"),
             "2026-08-20T08:00:00Z", "inventory_export"),
        ),
        expected_status="INCOMPLETE",
        expected=(
            ("REPORT_REMAINING_RECORD", "search_service", "search_9500", "evidence_01"),
            ("DELETE_RECORD", "search_service", "search_9500", ""),
            ("VERIFY_RECORD_ABSENT", "search_service", "search_9500", ""),
        ),
    ),
    CustomCase(
        key="earlier-story-is-ignored",
        title="A record last seen before the request belongs to an earlier story",
        purpose="User ids are reused across scenarios in this data. An active connector last seen in March, five months before this request, is not this request's problem, while the export seen in August is. A design assumption, tested here so it stays deliberate.",
        request=request("custom_6", NEW_EMAIL, "2026-08-01T10:00:00Z", "NOT_STARTED", "2026-08-02T10:00:00Z", "2026-08-15T12:00:00Z",
                        "Please delete all of my data."),
        files=(
            ("evidence_01", "evidence/databases/customer_data_inventory_20260310.sql", inventory(
                "2026-03-10T08:00:00Z",
                f"INSERT INTO connector_subscriptions VALUES ('data_flow_9600', NULL, '{NEW_EMAIL}', 'analytics_identity_bridge', '1', 'delivered', '2026-03-10T07:00:00Z');"),
             "2026-03-10T08:00:00Z", "inventory_export"),
            ("evidence_02", "evidence/records/customer_export_jobs_20260812.json",
             export_report("2026-08-12T08:00:00Z", {"resource_id": "export_9601", "owner_email": NEW_EMAIL, "status": "ready"}),
             "2026-08-12T08:00:00Z", "export_job_report"),
        ),
        expected_status="INCOMPLETE",
        expected=(
            ("REPORT_REMAINING_RECORD", "export_service", "export_9601", "evidence_02"),
            ("DELETE_RECORD", "export_service", "export_9601", ""),
            ("VERIFY_RECORD_ABSENT", "export_service", "export_9601", ""),
        ),
    ),
    CustomCase(
        key="a-snapshot-that-lacks-the-record-is-not-proof",
        title="A snapshot that merely lacks the record is not proof of deletion",
        purpose="Her search entry is listed in one export and missing from a later one, but the later export comes from another series and lists only the neighbour's records, so it says nothing about her. Absence is trusted only when the file is about the same person or the same series listed the record before. The entry still stands, and the later file must not be cited.",
        request=request("custom_7", NEW_EMAIL, "2026-08-01T10:00:00Z", "COMPLETE", "2026-08-03T10:00:00Z", "2026-08-10T12:00:00Z",
                        "Please delete my search listing and everything else you keep about me."),
        files=(
            ("evidence_01", "evidence/databases/customer_data_inventory_20260805.sql", inventory(
                "2026-08-05T08:00:00Z",
                f"INSERT INTO customer_search_documents VALUES ('search_9700', 'user_9001', 'Ines Marchetti', '{NEW_EMAIL}', NULL, NULL, 'customer_directory', '2026-08-05T07:00:00Z');"),
             "2026-08-05T08:00:00Z", "inventory_export_east"),
            ("evidence_02", "evidence/databases/customer_data_inventory_20260809.sql", inventory(
                "2026-08-09T08:00:00Z",
                f"INSERT INTO customer_search_documents VALUES ('search_9701', 'user_9002', 'Ivo Marchetto', '{NEIGHBOUR_EMAIL}', NULL, NULL, 'customer_directory', '2026-08-09T07:00:00Z');"),
             "2026-08-09T08:00:00Z", "inventory_export_west"),
        ),
        expected_status="INCOMPLETE",
        expected=(
            ("REPORT_REMAINING_RECORD", "search_service", "search_9700", "evidence_01"),
            ("DELETE_RECORD", "search_service", "search_9700", ""),
            ("VERIFY_RECORD_ABSENT", "search_service", "search_9700", ""),
        ),
    ),
    CustomCase(
        key="a-later-snapshot-that-shows-the-fix-is-ignored",
        title="A later snapshot that shows the ticket already fixed must not change the answer",
        purpose="At the audit time her support ticket still carries her name and email. An export captured ten days later lists the same ticket with both removed, because the fix landed after the audit. The audit asks about audit_at, so the exposure is reported from the earlier file, the later file is never cited, and the plan still redacts the ticket.",
        request=request("custom_8", NEW_EMAIL, "2026-08-01T10:00:00Z", "COMPLETE", "2026-08-03T10:00:00Z", "2026-08-10T12:00:00Z",
                        "Delete my account and anything in support that names me."),
        files=(
            ("evidence_01", "evidence/databases/customer_data_inventory_20260805.sql", inventory(
                "2026-08-05T08:00:00Z",
                f"INSERT INTO support_records VALUES ('support_9800', NULL, 'Ines Marchetti', '{NEW_EMAIL}', NULL, 'Where is my parcel?', '2026-08-05T07:00:00Z');",
                f"INSERT INTO support_records VALUES ('support_9801', NULL, 'Ivo Marchetto', '{NEIGHBOUR_EMAIL}', NULL, 'Wrong size', '2026-08-05T07:01:00Z');"),
             "2026-08-05T08:00:00Z", "inventory_export"),
            ("evidence_02", "evidence/databases/customer_data_inventory_20260820.sql", inventory(
                "2026-08-20T08:00:00Z",
                "INSERT INTO support_records VALUES ('support_9800', NULL, NULL, NULL, NULL, 'Where is my parcel?', '2026-08-20T07:00:00Z');",
                f"INSERT INTO support_records VALUES ('support_9801', NULL, 'Ivo Marchetto', '{NEIGHBOUR_EMAIL}', NULL, 'Wrong size', '2026-08-05T07:01:00Z');"),
             "2026-08-20T08:00:00Z", "inventory_export"),
        ),
        expected_status="INCOMPLETE",
        expected=(
            ("REPORT_EXPOSED_PII", "support_platform", "support_9800", "evidence_01"),
            ("REDACT_RECORD", "support_platform", "support_9800", ""),
            ("VERIFY_RECORD_REDACTED", "support_platform", "support_9800", ""),
        ),
    ),
    CustomCase(
        key="proof-of-a-deleted-account-comes-from-before-the-audit",
        title="A log that found the account gone was captured after the audit, so an earlier dump must be cited",
        purpose="Her account is gone and nothing else is wrong, so the audit is COMPLETE and every verification must cite evidence. A service log shows her profile lookup finding nothing, but the log was exported five days after the audit and cannot be cited. An inventory dump captured before the audit lists her retained audit record and omits the account from a complete account scope. That dump is the proof, even though it is older than the lookup it replaces.",
        request=request("custom_9", NEW_EMAIL, "2026-09-01T08:00:00Z", "COMPLETE", "2026-09-03T08:00:00Z", "2026-09-10T12:00:00Z",
                        "Please delete my account and everything linked to it."),
        files=(
            ("evidence_01", "evidence/databases/customer_data_inventory_20260905.sql", inventory(
                "2026-09-05T08:00:00Z",
                "INSERT INTO security_audit_records VALUES ('audit_record_9900', 'user_9001', 'ACCOUNT_CLOSURE', '2031-09-05T00:00:00Z', '2026-09-05T07:22:00Z');"),
             "2026-09-05T08:00:00Z", "inventory_export"),
            ("evidence_02", "evidence/logs/structured_service_events_us_east_20260915.log",
             profile_lookup("2026-09-09T08:56:20Z", "tr-9900", NEW_EMAIL, "account_9900", 0),
             "2026-09-15T12:00:00Z", "central_observability_export"),
        ),
        expected_status="COMPLETE",
        expected=(
            ("VERIFY_RECORD_ABSENT", "account_service", "account_9900", "evidence_01"),
            ("VERIFY_RECORD_PRESENT", "security_service", "audit_record_9900", "evidence_01"),
        ),
    ),
    CustomCase(
        key="anonymized-analytics-record-named-only-by-the-activity-stream",
        title="An anonymized analytics record that no identifier ties to her",
        purpose="Her account is gone and the audit is COMPLETE, but the policy also requires her analytics profile to be anonymized, and the audit must verify that. An anonymized record has no identifier left, so no content ties it to her; only the deletion worker's activity stream names it, in the hour before her workflow reported. A second anonymization row, months earlier and for someone else, lies outside her window and must not be used. The neighbour's own records sit in the same dump.",
        request=request("custom_10", NEW_EMAIL, "2026-09-01T08:00:00Z", "COMPLETE", "2026-09-08T12:00:00Z", "2026-09-12T12:00:00Z",
                        "Please delete my account and anonymize anything your analytics keep about me."),
        files=(
            ("evidence_01", "evidence/databases/customer_data_inventory_20260910.sql", inventory(
                "2026-09-10T08:00:00Z",
                "INSERT INTO security_audit_records VALUES ('audit_record_9950', 'user_9001', 'ACCOUNT_CLOSURE', '2031-09-05T00:00:00Z', '2026-09-09T07:22:00Z');",
                "INSERT INTO security_audit_records VALUES ('audit_record_9951', 'user_9002', 'LOGIN', '2031-09-05T00:00:00Z', '2026-09-09T07:23:00Z');",
                "INSERT INTO customer_analytics_profiles VALUES ('analytics_9950', NULL, NULL, NULL, NULL, 'returning_customer', '2026-09-09T07:30:00Z');",
                "INSERT INTO customer_analytics_profiles VALUES ('analytics_9951', NULL, NULL, NULL, NULL, 'mobile_browser', '2026-09-09T07:31:00Z');"),
             "2026-09-10T08:00:00Z", "inventory_export"),
        ),
        activity=(
            ("activity_9950", "2026-09-08T11:10:00Z", "ANONYMIZE_RECORD", "deletion_worker", "analytics_platform", "analytics_9950", "SUCCESS", "Policy action completed for analytics_9950."),
            ("activity_9951", "2026-06-02T11:10:00Z", "ANONYMIZE_RECORD", "deletion_worker", "analytics_platform", "analytics_9951", "SUCCESS", "Policy action completed for analytics_9951."),
        ),
        expected_status="COMPLETE",
        expected=(
            ("VERIFY_RECORD_PRESENT", "security_service", "audit_record_9950", "evidence_01"),
            ("VERIFY_RECORD_ANONYMIZED", "analytics_platform", "analytics_9950", "evidence_01"),
        ),
    ),
    CustomCase(
        key="an-incomplete-audit-invents-no-analytics-record",
        title="An incomplete audit does not borrow an analytics record from the activity stream",
        purpose="A support ticket still carries her name and email, so the audit is INCOMPLETE. An anonymization row in her reporting window names an anonymized analytics record that belongs to somebody else. Attributing such rows by timing is only trusted for a completed audit, because elsewhere it invents records for people who have none. The plan covers the ticket and nothing else.",
        request=request("custom_11", NEW_EMAIL, "2026-09-01T08:00:00Z", "NOT_STARTED", "2026-09-08T12:00:00Z", "2026-09-12T12:00:00Z",
                        "Delete my account and anything that identifies me."),
        files=(
            ("evidence_01", "evidence/databases/customer_data_inventory_20260910.sql", inventory(
                "2026-09-10T08:00:00Z",
                f"INSERT INTO support_records VALUES ('support_9960', NULL, 'Ines Marchetti', '{NEW_EMAIL}', NULL, 'Where is my parcel?', '2026-09-09T07:00:00Z');",
                "INSERT INTO customer_analytics_profiles VALUES ('analytics_9960', NULL, NULL, NULL, NULL, 'mobile_browser', '2026-09-09T07:31:00Z');"),
             "2026-09-10T08:00:00Z", "inventory_export"),
        ),
        activity=(
            ("activity_9960", "2026-09-08T11:30:00Z", "ANONYMIZE_RECORD", "deletion_worker", "analytics_platform", "analytics_9960", "FAILED", "Policy action completed for analytics_9960."),
        ),
        expected_status="INCOMPLETE",
        expected=(
            ("REPORT_EXPOSED_PII", "support_platform", "support_9960", "evidence_01"),
            ("REDACT_RECORD", "support_platform", "support_9960", ""),
            ("VERIFY_RECORD_REDACTED", "support_platform", "support_9960", ""),
        ),
    ),
    CustomCase(
        key="syslog-lookup-key-reaches-the-resource",
        title="A syslog line keeps the identifier on a different line from the resource",
        purpose="Her profile lookup and her search query are logged in the syslog dialect, which carries the trace id in the header, not as a key=value pair. The identifier, in capitals, is only on the started line and the resource only on the completed line, and a neighbour's query is interleaved between them, so only the trace id joins the two. A parser that does not read the header finds nothing for her and calls the audit COMPLETE with no steps. The neighbour's search entry must still not appear.",
        request=request("custom_12", NEW_EMAIL, "2026-09-01T08:00:00Z", "COMPLETE", "2026-09-03T08:00:00Z", "2026-09-12T12:00:00Z",
                        "Please delete my account and every search entry about me."),
        files=(("evidence_01", "evidence/logs/syslog_archive_us_east_20260909.log", "".join((
            syslog("2026-09-09T08:52:03Z", "DEBUG", "account_service", "tr-9970", 'event="profile_lookup_started" lookup_key="INES.MARCHETTI@EXAMPLE.ORG" attempt="1"'),
            syslog("2026-09-09T08:52:11Z", "INFO", "account_service", "tr-9970", 'resource_id="account_9970" event="profile_lookup_completed" rows="0" http_status="404" duration_ms="12"'),
            syslog("2026-09-09T08:53:02Z", "DEBUG", "search_service", "tr-9971", 'event="index_query_started" match_key="INES.MARCHETTI@EXAMPLE.ORG" attempt="1"'),
            syslog("2026-09-09T08:53:03Z", "DEBUG", "search_service", "tr-9972", 'event="index_query_started" match_key="I.MARCHETTO@EXAMPLE.ORG" attempt="1"'),
            syslog("2026-09-09T08:53:08Z", "INFO", "search_service", "tr-9971", 'resource_id="search_9970" event="index_query_completed" index="customer_directory_v3" result="hit" shard="0" took_ms="31"'),
            syslog("2026-09-09T08:53:09Z", "INFO", "search_service", "tr-9972", 'resource_id="search_9971" event="index_query_completed" index="customer_directory_v3" result="hit" shard="0" took_ms="29"'),
        )), "2026-09-09T09:00:00Z", "central_observability_export"),),
        expected_status="INCOMPLETE",
        expected=(
            ("REPORT_REMAINING_RECORD", "search_service", "search_9970", "evidence_01"),
            ("DELETE_RECORD", "search_service", "search_9970", ""),
            ("VERIFY_RECORD_ABSENT", "account_service", "account_9970", ""),
            ("VERIFY_RECORD_ABSENT", "search_service", "search_9970", ""),
        ),
    ),
)


# ---- running them -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Result:
    case: CustomCase
    status: str
    steps: list[dict]

    @property
    def passed(self) -> bool:
        return self.status == self.case.expected_status and self.steps == self.case.expected_steps()


def run_case(case: CustomCase) -> Result:
    with tempfile.TemporaryDirectory(prefix="custom_case_") as tmp:
        root = write_dataset(Path(tmp), list(case.files), identities=IDENTITIES, audit_rows=AUDIT_ROWS, activity_rows=[list(r) for r in case.activity],
                             rules_from=DATASET / "deletion_rules.csv", requests=[case.request])
        status, steps = Pipeline(root).solve(case.request)
    return Result(case, status, steps)


def run_all() -> list[Result]:
    return [run_case(case) for case in CASES]


def describe(steps: list[dict]) -> list[str]:
    return [f"{s['step_no']:2d} {s['phase'][:4]} {s['operation']:26s} {s['system_id']}/{s['resource_id']} {s['evidence_id']}".rstrip() for s in steps]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args()
    results = run_all()
    for number, r in enumerate(results, 1):
        print(f"{'PASS' if r.passed else 'FAIL'}  case {number}: {r.case.title}  [{r.status}, {len(r.steps)} steps]")
        if args.detail or not r.passed:
            print(f"      expected {r.case.expected_status}:")
            print("\n".join("        " + line for line in describe(r.case.expected_steps())) or "        (no steps)")
            print(f"      actual {r.status}:")
            print("\n".join("        " + line for line in describe(r.steps)) or "        (no steps)")
    failed = sum(not r.passed for r in results)
    print(f"\n{len(results) - failed} of {len(results)} custom cases pass")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
