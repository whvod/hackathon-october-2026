"""Experiment: can anonymized analytics records be tied to a request the way deleted accounts are, for every request?

    python code/evaluation/analytics_recovery_experiment.py

Account recovery (audit/accounts.py) matches a request to the deletion worker's activity row near its report time and
eliminates across all requests. The same method is applied here to the worker's ANONYMIZE_RECORD rows for every authorized
request, and the result is compared with the sample gold. It names the right record for some of the cases that need one and
also invents records for cases that have none, all of them incomplete audits. The solution therefore applies it to completed
audits only (Pipeline._assign_unknown_analytics), where such a record belongs.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))

from audit.accounts import AccountRow, _time, assign_accounts  # noqa: E402
from audit.classify import classify  # noqa: E402
from contract import DATASET, case_key, read_rows  # noqa: E402
from pipeline import REQUEST_FILES, Pipeline  # noqa: E402

ANALYTICS = "ANALYTICS_PROFILE"


def main() -> None:
    pipeline = Pipeline(DATASET)
    cases = [c for name in REQUEST_FILES for c in read_rows(DATASET / name) if classify(c["request_text"]).authorizes_deletion]
    contexts = {c["case_id"]: pipeline.context(c) for c in cases}
    rows = [
        AccountRow(r["resource_id"], _time(r["event_time"]), r["reported_result"])
        for r in read_rows(DATASET / "system_activity.csv")
        if r["event_type"] == "ANONYMIZE_RECORD" and r["target_system"] == "analytics_platform"
    ]
    taken = {v.resource_id for ctx in contexts.values() for v in ctx.views if v.category == ANALYTICS}
    unknown = [c for c in cases if not any(v.category == ANALYTICS for v in contexts[c["case_id"]].views)]
    assigned = assign_accounts(unknown, rows, taken, lambda case_id, account: False)
    print(f"{len(rows)} anonymization rows; {len(taken)} analytics records already linked by content; "
          f"{len(unknown)} of {len(cases)} authorized requests have none; {len(assigned)} assigned by elimination\n")

    gold = {
        r["case_id"]: {s["resource_id"] for s in json.loads(r["steps_json"]) if s["operation"] == "VERIFY_RECORD_ANONYMIZED"}
        for r in read_rows(DATASET / "sample_output.csv")
    }
    right = wrong = needed = 0
    print("sample cases that have an analytics record the content does not link, or were assigned one:")
    for case_id in sorted({c["case_id"] for c in read_rows(DATASET / "sample_deletion_requests.csv")}, key=case_key):
        linked = {v.resource_id for v in contexts[case_id].views if v.category == ANALYTICS} if case_id in contexts else set()
        missing = gold.get(case_id, set()) - linked
        got = assigned.get(case_id)
        if not (got or missing):
            continue
        verdict = "RIGHT" if got in missing else ("WRONG OR INVENTED" if got else "not recovered")
        right, wrong, needed = right + (got in missing), wrong + bool(got and got not in missing), needed + (not got and bool(missing))
        print(f"  {case_id:8s} gold, not linked by content: {sorted(missing) or '-'}  assigned: {got or '-'}  {verdict}")
    print(f"\nright {right}, wrong or invented {wrong}, needed but not recovered {needed}")


if __name__ == "__main__":
    main()
