"""Policy rules: what each data category requires, and the operations that report, fix and verify it."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

# States in which a copy of a record still exists. Used to decide whether a DELETE rule is violated.
EXISTING = frozenset({"PRESENT", "IDENTIFIABLE", "ANONYMIZED", "REDACTED", "ACTIVE", "DISABLED", "BLOCKED"})


@dataclass(frozen=True)
class Treatment:
    """How one kind of record is reported when non-compliant, fixed, and verified afterwards."""

    name: str
    finding_op: str | None
    remediation_op: str | None
    verification_op: str
    violating: frozenset  # states that break the rule
    compliant: frozenset  # states that satisfy it


DELETE = Treatment("DELETE", "REPORT_REMAINING_RECORD", "DELETE_RECORD", "VERIFY_RECORD_ABSENT", EXISTING, frozenset({"ABSENT"}))
REDACT = Treatment(
    "REDACT", "REPORT_EXPOSED_PII", "REDACT_RECORD", "VERIFY_RECORD_REDACTED", frozenset({"IDENTIFIABLE", "PRESENT"}), frozenset({"REDACTED"})
)
ANONYMIZE = Treatment(
    "ANONYMIZE", "REPORT_EXPOSED_PII", "ANONYMIZE_RECORD", "VERIFY_RECORD_ANONYMIZED", frozenset({"IDENTIFIABLE", "PRESENT"}), frozenset({"ANONYMIZED"})
)
RETAIN = Treatment("RETAIN", None, None, "VERIFY_RECORD_PRESENT", frozenset(), frozenset({"PRESENT", "IDENTIFIABLE"}))
# Not in deletion_rules.csv as such: a retained backup must have restore blocked, and an active flow must be stopped.
BLOCK_RESTORE = Treatment(
    "BLOCK_RESTORE", "REPORT_RESTORE_RISK", "BLOCK_RESTORE", "VERIFY_RESTORE_BLOCKED", frozenset({"ACTIVE"}), frozenset({"BLOCKED"})
)
DISABLE_FLOW = Treatment(
    "DISABLE_FLOW", "REPORT_ACTIVE_DATA_FLOW", "DISABLE_DATA_FLOW", "VERIFY_DATA_FLOW_DISABLED", frozenset({"ACTIVE"}), frozenset({"DISABLED"})
)

BY_ACTION = {"DELETE": DELETE, "REDACT": REDACT, "ANONYMIZE": ANONYMIZE, "RETAIN": RETAIN}
BY_CATEGORY = {"DATA_FLOW": DISABLE_FLOW, "BACKUP_ARCHIVE": BLOCK_RESTORE}


class Rules:
    def __init__(self, path: Path):
        with open(path, encoding="utf-8", newline="") as fh:
            self.rows = list(csv.DictReader(fh))
        self.actions = {}
        for row in self.rows:
            self.actions.setdefault(row["data_category"], row["required_action"])

    def treatment(self, category: str) -> Treatment | None:
        """The treatment for a data category, or None when the policy says nothing about it."""
        if category in BY_CATEGORY:
            return BY_CATEGORY[category]
        action = self.actions.get(category)
        return BY_ACTION.get(action) if action else None
