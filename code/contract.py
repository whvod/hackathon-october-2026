"""Shared helpers for reading cases and writing/validating output.csv."""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "dataset"

PHASE_ORDER = {"FINDING": 0, "REMEDIATION": 1, "VERIFICATION": 2}
OPERATIONS = {
    "REPORT_REMAINING_RECORD": ("FINDING", "PRESENT"),
    "REPORT_EXPOSED_PII": ("FINDING", "PRESENT"),
    "REPORT_ACTIVE_DATA_FLOW": ("FINDING", "ACTIVE"),
    "REPORT_RESTORE_RISK": ("FINDING", "ACTIVE"),
    "DISABLE_DATA_FLOW": ("REMEDIATION", "DISABLED"),
    "BLOCK_RESTORE": ("REMEDIATION", "BLOCKED"),
    "DELETE_RECORD": ("REMEDIATION", "ABSENT"),
    "REDACT_RECORD": ("REMEDIATION", "REDACTED"),
    "ANONYMIZE_RECORD": ("REMEDIATION", "ANONYMIZED"),
    "VERIFY_RECORD_ABSENT": ("VERIFICATION", "ABSENT"),
    "VERIFY_RECORD_PRESENT": ("VERIFICATION", "PRESENT"),
    "VERIFY_RECORD_REDACTED": ("VERIFICATION", "REDACTED"),
    "VERIFY_RECORD_ANONYMIZED": ("VERIFICATION", "ANONYMIZED"),
    "VERIFY_DATA_FLOW_DISABLED": ("VERIFICATION", "DISABLED"),
    "VERIFY_RESTORE_BLOCKED": ("VERIFICATION", "BLOCKED"),
}
STEP_FIELDS = ("step_no", "phase", "system_id", "resource_id", "operation", "state", "evidence_id")
STATUSES = {"COMPLETE", "INCOMPLETE", "NOT_APPLICABLE"}


def case_key(case_id: str):
    """Natural sort so case_33 < case_100, matching the input and sample files."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", case_id)]


def read_rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def write_output(path: Path, results: dict[str, tuple[str, list[dict]]]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["case_id", "deletion_status", "steps_json"])
        for case_id in sorted(results, key=case_key):
            status, steps = results[case_id]
            writer.writerow([case_id, status, json.dumps(steps, separators=(",", ":"), sort_keys=True)])


def validate_output(path: Path, expected_ids: list[str]) -> list[str]:
    """Return a list of contract violations (empty means the file is valid)."""
    errors = []
    rows = read_rows(path)
    ids = [r["case_id"] for r in rows]
    if ids != sorted(expected_ids, key=case_key):
        errors.append("case_ids missing, extra, duplicated or not in sorted order")
    for r in rows:
        cid, status = r["case_id"], r["deletion_status"]
        if status not in STATUSES:
            errors.append(f"{cid}: bad status {status!r}")
        try:
            steps = json.loads(r["steps_json"])
        except json.JSONDecodeError:
            errors.append(f"{cid}: steps_json is not valid JSON")
            continue
        if status == "NOT_APPLICABLE" and steps != []:
            errors.append(f"{cid}: NOT_APPLICABLE must have empty steps")
        last_phase = 0
        for i, s in enumerate(steps, 1):
            if set(s) != set(STEP_FIELDS):
                errors.append(f"{cid} step {i}: wrong fields")
                continue
            if s["step_no"] != i:
                errors.append(f"{cid} step {i}: step_no {s['step_no']}")
            if OPERATIONS.get(s["operation"]) != (s["phase"], s["state"]):
                errors.append(f"{cid} step {i}: illegal operation/phase/state")
            if PHASE_ORDER.get(s["phase"], -1) < last_phase:
                errors.append(f"{cid} step {i}: phase out of order")
            last_phase = max(last_phase, PHASE_ORDER.get(s["phase"], 0))
            if s["phase"] == "REMEDIATION" and s["evidence_id"] != "":
                errors.append(f"{cid} step {i}: remediation must have empty evidence_id")
    return errors
