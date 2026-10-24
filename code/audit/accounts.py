"""Recover a record of a request that never appears in the evidence next to an identifier.

A deleted account leaves no profile to match by email, and an anonymized analytics record has had its identifiers removed
on purpose. In both cases the deletion worker's activity rows still name the resource. The activity stream is global, so a
row is attributed to a request only by an inference, not by content:

* the workflow's report (`reported_at`) follows the operation that produced it, so the row sits just before it;
* the row's result tends to agree with the reported status (SUCCESS for COMPLETE, PARTIAL, FAILED for NOT_STARTED);
* a record that appears in a file about the same person is preferred over one that appears nowhere near them;
* each record belongs to one request, so every assignment removes that record from the other requests.

A request is assigned only when exactly one record is left. Ambiguity leaves it unassigned rather than guessed.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from contract import case_key

CONSISTENT_RESULT = {"COMPLETE": "SUCCESS", "PARTIALLY_COMPLETE": "PARTIAL", "NOT_STARTED": "FAILED"}
BEFORE_REPORT = timedelta(minutes=90)
AFTER_REPORT = timedelta(minutes=15)


@dataclass(frozen=True)
class ActivityRow:
    resource_id: str
    at: datetime
    result: str


AccountRow = ActivityRow  # the rows of deleted accounts were the first use


def _time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")


def load_activity_rows(dataset_dir: Path, event_type: str, target_system: str) -> list[ActivityRow]:
    path = Path(dataset_dir) / "system_activity.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        return [
            ActivityRow(r["resource_id"], _time(r["event_time"]), r["reported_result"])
            for r in csv.DictReader(fh)
            if r["event_type"] == event_type and r["target_system"] == target_system
        ]


def load_account_rows(dataset_dir: Path) -> list[ActivityRow]:
    return load_activity_rows(dataset_dir, "DELETE_RECORD", "account_service")


def load_analytics_rows(dataset_dir: Path) -> list[ActivityRow]:
    return load_activity_rows(dataset_dir, "ANONYMIZE_RECORD", "analytics_platform")


def assign_accounts(
    cases: list[dict],
    rows: list[ActivityRow],
    taken: set[str],
    near_person: Callable[[str, str], bool],
) -> dict[str, str]:
    """Map case_id -> record id for the cases whose record is still unknown.

    `taken` holds records already tied to someone by content. `near_person(case_id, record)` says whether the
    record is listed in a file about the case's person where that listing is expected. It only breaks ties: plain
    elimination runs first, because a file that lists several people's records cannot say whose is whose.
    """
    candidates: dict[str, set[str]] = {}
    for case in cases:
        report = _time(case["reported_at"])
        window = [r for r in rows if r.resource_id not in taken and report - BEFORE_REPORT <= r.at <= report + AFTER_REPORT]
        agreeing = [r for r in window if r.result == CONSISTENT_RESULT.get(case["reported_status"])]
        candidates[case["case_id"]] = {r.resource_id for r in (agreeing or window)}

    assigned: dict[str, str] = {}

    def eliminate(pool: dict[str, set[str]]) -> None:
        changed = True
        while changed:
            changed = False
            used = set(assigned.values())
            for case_id in sorted(pool, key=case_key):
                if case_id in assigned:
                    continue
                remaining = pool[case_id] - used
                if len(remaining) == 1:
                    assigned[case_id] = next(iter(remaining))
                    used.add(assigned[case_id])
                    changed = True

    eliminate(candidates)
    unresolved = {c: candidates[c] for c in candidates if c not in assigned}
    eliminate({c: {a for a in accounts if near_person(c, a)} or accounts for c, accounts in unresolved.items()})
    return assigned
