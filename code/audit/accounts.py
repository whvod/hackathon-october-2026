"""Recover the account of a request whose account never appears in the evidence next to an identifier.

A deleted account leaves no profile to match by email, but the deletion worker's activity rows still name it.
The activity stream is global, so a row is attributed to a request only by an inference, not by content:

* the workflow's report (`reported_at`) follows the operation that produced it, so the row sits just before it;
* the row's result tends to agree with the reported status (SUCCESS for COMPLETE, PARTIAL, FAILED for NOT_STARTED);
* an account that appears in a file about the same person is preferred over one that appears nowhere near them;
* each account belongs to one request, so every assignment removes that account from the other requests.

A request is assigned only when exactly one account is left. Ambiguity leaves it unassigned rather than guessed.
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
class AccountRow:
    resource_id: str
    at: datetime
    result: str


def _time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")


def load_account_rows(dataset_dir: Path) -> list[AccountRow]:
    path = Path(dataset_dir) / "system_activity.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        return [
            AccountRow(r["resource_id"], _time(r["event_time"]), r["reported_result"])
            for r in csv.DictReader(fh)
            if r["event_type"] == "DELETE_RECORD" and r["target_system"] == "account_service"
        ]


def assign_accounts(
    cases: list[dict],
    rows: list[AccountRow],
    taken: set[str],
    near_person: Callable[[str, str], bool],
) -> dict[str, str]:
    """Map case_id -> account id for the cases whose account is still unknown.

    `taken` holds accounts already tied to someone by content. `near_person(case_id, account)` says whether the
    account is listed in a file about the case's person where that listing is expected. It only breaks ties: plain
    elimination runs first, because a file that lists several people's accounts cannot say whose is whose.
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
