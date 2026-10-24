"""Evidence-loader coverage against the gold answers.

For every gold step that cites evidence, is the cited resource surfaced from the cited file? For every
resource a case's gold mentions, can the loader attribute it to the subject by content alone?

python code/evaluation/coverage.py [--detail] [--case case_21] [--basis file|record] [--split sample]
"""
from __future__ import annotations

import argparse
import functools
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contract import DATASET, case_key, read_rows  # noqa: E402
from evidence import EvidenceStore  # noqa: E402
from evidence.linking import link_subject  # noqa: E402
from identity import IdentityIndex  # noqa: E402

IDENTITY_KINDS = {"email", "hash", "phone", "user"}

# What each cited step claims about the resource, as states a source can show.
EXPECTED_STATES = {
    "REPORT_REMAINING_RECORD": {"PRESENT", "IDENTIFIABLE"},
    "REPORT_EXPOSED_PII": {"IDENTIFIABLE"},
    "REPORT_ACTIVE_DATA_FLOW": {"ACTIVE"},
    "REPORT_RESTORE_RISK": {"ACTIVE"},
    "VERIFY_RECORD_ABSENT": {"ABSENT"},
    "VERIFY_RECORD_PRESENT": {"PRESENT"},
    "VERIFY_RECORD_REDACTED": {"REDACTED"},
    "VERIFY_RECORD_ANONYMIZED": {"ANONYMIZED"},
    "VERIFY_DATA_FLOW_DISABLED": {"DISABLED"},
    "VERIFY_RESTORE_BLOCKED": {"BLOCKED"},
}


@dataclass
class StepCoverage:
    case_id: str
    step_no: int
    phase: str
    operation: str
    system_id: str
    resource_id: str
    evidence_id: str
    surfaced: str  # listed | omitted-in-scope | unsupported-format | late-evidence | missing | no-evidence
    state_seen: str  # the cited file's states for the resource (comma-separated), "" when not listed
    state_ok: bool  # the cited file shows a state consistent with what the step claims
    linked: bool
    link_via: str
    link_gap: str  # "" when linked, else anonymous | other-identity | activity-only | unobserved


def surfaced_status(store: EvidenceStore, step: dict, audit_at: str) -> str:
    evidence_id = step["evidence_id"]
    if not evidence_id:
        return "no-evidence"
    captured = store.captured_at(evidence_id)
    if captured is None:
        return "missing"
    if captured > audit_at:
        return "late-evidence"
    file = store.files.get(evidence_id)
    if file is not None and not file.supported:
        return "unsupported-format"
    if any(o.resource_id == step["resource_id"] for o in store.by_file.get(evidence_id, [])):
        return "listed"
    if step["operation"] == "VERIFY_RECORD_ABSENT" and store.covers(evidence_id, step["system_id"]):
        return "omitted-in-scope"
    return "missing"


def states_seen(store: EvidenceStore, step: dict) -> set[str]:
    return {o.state for o in store.by_file.get(step["evidence_id"], []) if o.resource_id == step["resource_id"]}


def link_gap(store: EvidenceStore, resource_id: str, audit_at: str, activity_resources: set[str], basis: str) -> str:
    seen = [o for o in store.by_resource.get(resource_id, []) if (o.captured_at if basis == "file" else o.observed_at) <= audit_at]
    if not seen:
        return "activity-only" if resource_id in activity_resources else "unobserved"
    if any(kind in IDENTITY_KINDS for o in seen for kind, _ in o.tokens):
        return "other-identity"
    return "anonymous"


def analyze(store, identities, requests, gold, basis: str = "file") -> list[StepCoverage]:
    import csv

    with open(DATASET / "system_activity.csv", encoding="utf-8", newline="") as fh:
        activity_resources = {r["resource_id"] for r in csv.DictReader(fh)}
    rows: list[StepCoverage] = []
    for case in requests:
        status, steps_json = gold[case["case_id"]]
        steps = json.loads(steps_json)
        if status == "NOT_APPLICABLE" or not steps:
            continue
        subject = identities.resolve(case["email"], case["audit_at"])
        links = link_subject(store, subject, case["audit_at"], basis)
        for step in steps:
            link = links.resources.get(step["resource_id"])
            surfaced = surfaced_status(store, step, case["audit_at"])
            seen = states_seen(store, step) if surfaced == "listed" else set()
            expected = EXPECTED_STATES.get(step["operation"], set())
            state_ok = surfaced == "omitted-in-scope" or bool(seen & expected)
            rows.append(
                StepCoverage(
                    case_id=case["case_id"],
                    step_no=step["step_no"],
                    phase=step["phase"],
                    operation=step["operation"],
                    system_id=step["system_id"],
                    resource_id=step["resource_id"],
                    evidence_id=step["evidence_id"],
                    surfaced=surfaced,
                    state_seen=",".join(sorted(seen)),
                    state_ok=state_ok,
                    linked=link is not None,
                    link_via=link.via if link else "",
                    link_gap="" if link else link_gap(store, step["resource_id"], case["audit_at"], activity_resources, basis),
                )
            )
    return rows


def summarize(rows: list[StepCoverage]) -> dict:
    cited = [r for r in rows if r.evidence_id]
    unsupported = [r for r in cited if r.surfaced == "unsupported-format"]
    surfaced = [r for r in cited if r.surfaced in ("listed", "omitted-in-scope")]
    resources = {(r.case_id, r.resource_id): r.linked for r in rows}
    cases = sorted({r.case_id for r in rows}, key=case_key)
    reachable = [
        c
        for c in cases
        if all(r.linked for r in rows if r.case_id == c)
        and all(r.surfaced in ("listed", "omitted-in-scope", "no-evidence") for r in rows if r.case_id == c)
    ]
    supported = len(cited) - len(unsupported)
    stated = [r for r in cited if r.surfaced in ("listed", "omitted-in-scope")]
    return {
        "cited_steps": len(cited),
        "surfaced_steps": len(surfaced),
        "unsupported_steps": len(unsupported),
        "surfaced_ratio": len(surfaced) / supported if supported else 1.0,
        "state_agreeing_steps": sum(r.state_ok for r in stated),
        "state_ratio": sum(r.state_ok for r in stated) / len(stated) if stated else 1.0,
        "resources": len(resources),
        "linked_resources": sum(resources.values()),
        "linked_ratio": sum(resources.values()) / len(resources) if resources else 1.0,
        "cases": len(cases),
        "cases_reachable": len(reachable),
        "reachable_case_ids": reachable,
    }


def compute(split: str = "sample", basis: str = "record", dataset=DATASET) -> tuple[dict, list[StepCoverage]]:
    files = {"sample": ("sample_deletion_requests.csv", "sample_output.csv")}[split]
    requests = read_rows(dataset / files[0])
    gold = {r["case_id"]: (r["deletion_status"], r["steps_json"]) for r in read_rows(dataset / files[1])}
    store = EvidenceStore(dataset)
    rows = analyze(store, IdentityIndex(dataset), requests, gold, basis)
    summary = summarize(rows)
    summary.update(
        observations=len(store.observations),
        files_loaded=len(store.loaded),
        files_unsupported=len(store.unsupported_files()),
        loader_problems=sum(len(p) for p in store.problems().values()),
    )
    return summary, rows


@functools.lru_cache(maxsize=None)
def cached(split: str = "sample", basis: str = "record") -> tuple[dict, list[StepCoverage]]:
    """Shared by the regression run and the evidence tests so the dataset is analysed once per process."""
    return compute(split, basis)


def render(rows: list[StepCoverage], summary: dict, detail: bool = False, only_case: str | None = None) -> str:
    lines = []
    cases = sorted({r.case_id for r in rows}, key=case_key)
    for case in [c for c in cases if only_case in (None, c)]:
        mine = [r for r in rows if r.case_id == case]
        resources = {}
        for r in mine:
            resources.setdefault((r.system_id, r.resource_id), r)
        cited = [r for r in mine if r.evidence_id]
        ok = sum(r.surfaced in ("listed", "omitted-in-scope") for r in cited)
        linked = sum(r.linked for r in resources.values())
        gaps = ", ".join(f"{k[1]}[{r.link_gap}]" for k, r in resources.items() if not r.linked)
        bad = ", ".join(f"{r.resource_id}[{r.surfaced}]" for r in cited if r.surfaced not in ("listed", "omitted-in-scope"))
        bad = ", ".join(f"{r.resource_id}[{r.surfaced}]" for r in cited if r.surfaced not in ("listed", "omitted-in-scope"))
        wrong = ", ".join(
            f"{r.resource_id}[{r.operation} but file shows {r.state_seen or '?'}]" for r in cited if not r.state_ok and r.surfaced in ("listed", "omitted-in-scope")
        )
        flag = "REACHABLE" if case in summary["reachable_case_ids"] else "         "
        lines.append(
            f"{case:8s} {flag} surfaced {ok}/{len(cited)}  linked {linked}/{len(resources)}"
            + (f"  unlinked: {gaps}" if gaps else "")
            + (f"  NOT-SURFACED: {bad}" if bad else "")
            + (f"  STATE-MISMATCH: {wrong}" if wrong else "")
        )
        if detail:
            for r in mine:
                lines.append(
                    f"           {r.step_no:2d} {r.phase[:4]} {r.operation:26s} {r.system_id}/{r.resource_id:18s} "
                    f"{r.evidence_id or '-':12s} {r.surfaced:18s} {r.state_seen or '-':14s} {'linked via ' + r.link_via if r.linked else 'UNLINKED ' + r.link_gap}"
                )
    gaps = Counter(r.link_gap for r in {(r.case_id, r.resource_id): r for r in rows}.values() if not r.linked)
    surf = Counter(r.surfaced for r in rows if r.evidence_id)
    lines += [
        "",
        f"surfaced from cited file: {summary['surfaced_steps']}/{summary['cited_steps'] - summary['unsupported_steps']} steps "
        f"({summary['surfaced_ratio']:.1%}); not loadable yet (pdf/png): {summary['unsupported_steps']}",
        f"cited-step outcomes: {dict(surf)}",
        f"cited file shows the state the step claims: {summary['state_agreeing_steps']}/{summary['surfaced_steps']} ({summary['state_ratio']:.1%})",
        f"resources linked to the subject by content: {summary['linked_resources']}/{summary['resources']} ({summary['linked_ratio']:.1%})",
        f"why the rest are unlinked: {dict(gaps)}",
        f"cases reachable by content: {summary['cases_reachable']}/{summary['cases']}",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="sample", choices=["sample"])
    parser.add_argument("--basis", default="record", choices=["file", "record"])
    parser.add_argument("--detail", action="store_true")
    parser.add_argument("--case")
    args = parser.parse_args()
    summary, rows = compute(args.split, args.basis)
    print(render(rows, summary, args.detail, args.case))


if __name__ == "__main__":
    main()
