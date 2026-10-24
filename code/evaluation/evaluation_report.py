"""Keeps the numbers in evaluation_report.md current.

The report is hand-written prose around tables that are rendered here from a fresh run of the solution. Each generated
table sits between <!-- generated:NAME --> and <!-- /generated:NAME --> markers, so the prose can be edited freely.

    python code/evaluation/evaluation_report.py            rewrite the generated tables in place
    python code/evaluation/evaluation_report.py --check    exit 1 when the committed report is out of date
"""
from __future__ import annotations

import argparse
import functools
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = HERE.parent
sys.path.insert(0, str(CODE))

from contract import DATASET, read_rows, validate_output  # noqa: E402
from evaluation import coverage, custom_cases, diff, mutation_check  # noqa: E402
from evaluation.main import _load, tally  # noqa: E402
from evidence.loader import EvidenceStore  # noqa: E402
from identity import IdentityIndex  # noqa: E402
from main import run  # noqa: E402

REPORT = HERE / "evaluation_report.md"
STATUS_ORDER = ("COMPLETE", "INCOMPLETE", "NOT_APPLICABLE")
PHASES = ("FINDING", "REMEDIATION", "VERIFICATION")

# Why a gold step cannot be found, by the kind of step. Anything else is flagged so that it gets a written explanation.
CAUSES = {
    "VERIFY_RECORD_ANONYMIZED": "the anonymized analytics record carries no identifier, and the activity stream does not name it uniquely",
    "VERIFY_RECORD_PRESENT": "the retained record appears in no evidence file",
    "VERIFY_RECORD_ABSENT": "the deleted account has no profile left to match, and the activity stream does not identify it uniquely",
}


def pct(part: int, whole: int) -> str:
    return f"{part / whole:.1%}" if whole else "n/a"


def cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def table(header: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


# ---- the labelled samples -----------------------------------------------------------------------------------------


def render_headline(t: dict) -> str:
    n, p, r = t["cases"], t["matched"] / t["predicted"], t["matched"] / t["gold"]
    return table(["Measure", "Result", "What was counted"], [
        ["**Case-level status accuracy**", f"**{pct(len(t['status_ok']), n)}**", f"{len(t['status_ok'])} of {n} cases have the right `deletion_status`"],
        ["**Step-level accuracy**", f"precision **{p:.1%}**, recall **{r:.1%}**, F1 **{2 * p * r / (p + r):.1%}**",
         f"{t['matched']} of {t['gold']} gold steps found; {t['predicted'] - t['matched']} steps that are not in the gold"],
        ["**Field-level accuracy**", f"**{pct(t['field_ok'], t['field_total'])}**", f"{t['field_ok']:,} of {t['field_total']:,} step fields equal the gold field at the same position"],
        ["**Sequence accuracy**", f"**{pct(len(t['seq_ok']), n)}**", f"{len(t['seq_ok'])} of {n} cases are exactly right: status, every step, every evidence id, and the order"],
    ])


def render_status(t: dict) -> str:
    rows = []
    for gold in STATUS_ORDER:
        total = sum(c for (g, _), c in t["confusion"].items() if g == gold)
        right = t["confusion"][(gold, gold)]
        wrong = ", ".join(f"{p} x{c}" for (g, p), c in sorted(t["confusion"].items(), key=str) if g == gold and p != gold) or "none"
        rows.append([f"`{gold}`", total, right if total else "n/a", wrong if total else "n/a"])
    return table(["Gold status", "Cases", "Predicted correctly", "Predicted as something else"], rows)


def render_phases(t: dict) -> str:
    rows = [[f"`{p}`", t["gold_by_phase"][p], t["matched_by_phase"][p], pct(t["matched_by_phase"][p], t["gold_by_phase"][p])] for p in PHASES]
    rows.append(["**All steps**", t["gold"], t["matched"], pct(t["matched"], t["gold"])])
    return table(["Phase", "Gold steps", "Found by the solution", "Recall"], rows)


def render_inexact(rows: list[dict], t: dict) -> str:
    inexact = [r for r in rows if r["case"] not in t["seq_ok"]]
    body = []
    for r in inexact:
        for step in r["missing"]:
            cited = f" (cites `{step['evidence_id']}`)" if step["evidence_id"] else ""
            cause = CAUSES.get(step["operation"], "UNEXPLAINED: add a written cause")
            body.append([f"`{r['case']}`", f"{r['matched']} of {r['gold_steps']}", f"`{step['operation']}` on `{step['system_id']}/{step['resource_id']}`{cited}", cause])
    extra = sum(len(r["extra"]) for r in inexact)
    miscited = sum(len(r["evidence"]) for r in inexact)
    unordered = sum(not r["in_order"] for r in inexact)
    summary = (
        f"{len(inexact)} of {t['cases']} cases are not exactly right. Across them there are **{extra}** extra steps, "
        f"**{miscited}** steps citing the wrong evidence, and **{unordered}** cases whose found steps are out of order: "
        f"every miss is a step that is **missing**."
    )
    return summary + "\n\n" + table(["Case", "Steps found", "Missing step", "Why the solution cannot find it"], body)


# ---- the evaluation requests, which have no gold -----------------------------------------------------------------


def authorized_split(results: dict, requests: list[dict]) -> dict[str, tuple[int, int]]:
    """For each reported status: (INCOMPLETE answers, answers to authorized requests)."""
    out = {}
    for status in ("COMPLETE", "PARTIALLY_COMPLETE", "NOT_STARTED"):
        answers = [results[r["case_id"]][0] for r in requests if r["reported_status"] == status]
        authorized = [a for a in answers if a != "NOT_APPLICABLE"]
        out[status] = (sum(a == "INCOMPLETE" for a in authorized), len(authorized))
    return out


def contract_checks(results: dict, requests: list[dict], manifest: dict[str, str]) -> list[list]:
    """Rules of the output contract that the output validator does not cover. Each row: what was checked, violations, checked."""
    audit = {r["case_id"]: r["audit_at"] for r in requests}
    c = Counter()
    for case_id, (status, steps) in results.items():
        for s in steps:
            evidence = s["evidence_id"]
            if evidence:
                c["cited"] += 1
                c["unknown"] += evidence not in manifest
                c["late"] += evidence in manifest and manifest[evidence] > audit[case_id]
            if s["phase"] == "FINDING":
                c["findings"] += 1
                c["findings_uncited"] += not evidence
            elif status == "INCOMPLETE":
                c["future"] += 1
                c["future_cited"] += bool(evidence)
            if status == "COMPLETE":
                c["complete_steps"] += 1
                c["complete_uncited"] += not evidence
    return [
        ["Cited evidence ids that are not in `evidence_files.csv`", c["unknown"], f"{c['cited']:,} cited steps"],
        ["Cited evidence captured after the case's `audit_at`", c["late"], f"{c['cited']:,} cited steps"],
        ["Findings that cite no evidence", c["findings_uncited"], f"{c['findings']:,} findings"],
        ["Remediation or verification steps of an `INCOMPLETE` case that cite evidence", c["future_cited"], f"{c['future']:,} steps"],
        ["Steps of a `COMPLETE` case that cite no evidence", c["complete_uncited"], f"{c['complete_steps']:,} steps"],
    ]


def grounding_checks(rows: list) -> list[list]:
    """The loader test of section 5, applied to the solution's own answers: is every citation grounded in the file it cites?"""
    cited = [r for r in rows if r.evidence_id]
    surfaced = [r for r in cited if r.surfaced in ("listed", "omitted-in-scope")]
    total = f"{len(cited):,} cited steps"
    return [
        ["Cited steps whose file does not contain the resource, either as a record or as an omission from a complete listing", len(cited) - len(surfaced), total],
        ["Cited steps whose file shows a different state from the one the step claims", sum(not r.state_ok for r in surfaced), total],
    ]


def render_eval_split(sample_gold: dict, sample_pred: dict, eval_pred: dict, sample_requests: list[dict], eval_requests: list[dict],
                      manifest: dict[str, str], validator_errors: int, grounding: list[list]) -> str:
    def row(label: str, results: dict) -> list:
        counts = Counter(status for status, _ in results.values())
        n = len(results)
        steps = sum(len(steps) for _, steps in results.values())
        return [label, n] + [f"{counts[s]} ({pct(counts[s], n)})" for s in STATUS_ORDER] + [pct(counts["INCOMPLETE"], n - counts["NOT_APPLICABLE"]), f"{steps:,}"]

    distribution = table(["Split", "Requests", "`COMPLETE`", "`INCOMPLETE`", "`NOT_APPLICABLE`", "`INCOMPLETE` among authorized", "Steps"], [
        row("32 public samples, gold answers", sample_gold),
        row("32 public samples, our predictions", sample_pred),
        row("**518 evaluation requests, our predictions**", eval_pred),
    ])
    gold_split, pred_split = authorized_split(sample_gold, sample_requests), authorized_split(eval_pred, eval_requests)
    by_reported = table(
        ["Workflow's reported status", "Samples (gold): answered `INCOMPLETE`", "Evaluation (predicted): answered `INCOMPLETE`"],
        [[f"`{k}`", f"{gold_split[k][0]} of {gold_split[k][1]} ({pct(*gold_split[k])})", f"{pred_split[k][0]} of {pred_split[k][1]} ({pct(*pred_split[k])})"] for k in gold_split],
    )
    checks = table(["Check on the 518 predicted rows", "Violations", "Out of"], [
        ["`contract.validate_output`: one row per request id in order, status vocabulary, step fields and numbering, legal operation/phase/state, phase order, no evidence on remediation, empty steps for `NOT_APPLICABLE`",
         validator_errors, f"{len(eval_pred)} rows"],
        *contract_checks(eval_pred, eval_requests, manifest),
        *grounding,
    ])
    return f"{distribution}\n\n{by_reported}\n\n{checks}"


def render_coverage() -> str:
    summary, rows = coverage.cached("sample", "record")
    gaps = Counter(r.link_gap for r in {(r.case_id, r.resource_id): r for r in rows}.values() if not r.linked)
    why = ", ".join(f"{count} {name}" for name, count in sorted(gaps.items(), key=lambda kv: -kv[1]))
    return table(["Loader check, against the sample gold", "Result"], [
        ["Steps that cite a file whose content the loader surfaces for that resource", f"{summary['surfaced_steps']} of {summary['cited_steps'] - summary['unsupported_steps']} ({summary['surfaced_ratio']:.1%})"],
        ["...and the cited file shows the state the step claims", f"{summary['state_agreeing_steps']} of {summary['surfaced_steps']} ({summary['state_ratio']:.1%})"],
        ["Gold resources linked to the person by identifiers alone", f"{summary['linked_resources']} of {summary['resources']} ({summary['linked_ratio']:.1%})"],
        ["Why the rest cannot be linked by identifiers", why],
        ["Cases whose every resource is reachable by identifiers alone", f"{summary['cases_reachable']} of {summary['cases']}"],
    ])


# ---- the additional evaluation cases ------------------------------------------------------------------------------


def step_table(steps: list[dict]) -> str:
    if not steps:
        return "_No steps: nothing is authorized._"
    return table(["#", "Phase", "Operation", "System", "Resource", "Evidence"],
                 [[s["step_no"], s["phase"], f"`{s['operation']}`", f"`{s['system_id']}`", f"`{s['resource_id']}`", f"`{s['evidence_id']}`" if s["evidence_id"] else "(empty)"] for s in steps])


def render_custom(results: list) -> str:
    overview = table(["#", "Case", "Expected status", "Steps", "Result"], [
        [n, r.case.title, f"`{r.case.expected_status}`", len(r.steps), "pass" if r.passed else "**FAIL**"] for n, r in enumerate(results, 1)
    ])
    parts = [overview]
    for n, r in enumerate(results, 1):
        case = r.case
        request = case.request
        files = "; ".join(f"`{file_id}` = `{Path(path).name}` (captured {captured})" for file_id, path, _, captured, _ in case.files)
        parts.append(
            f"#### Case {n}: {case.title}\n\n"
            f"**Why this case exists.** {case.purpose}\n\n"
            f"- **Request** `{request['case_id']}`, reported `{request['reported_status']}`, audited at {request['audit_at']}: \"{request['request_text']}\"\n"
            f"- **Evidence:** {files}\n"
            f"- **Expected answer, written by hand from the contract:** `{case.expected_status}`, {len(case.expected)} steps. "
            f"**The solution's answer {'is identical' if r.passed else 'DIFFERS:'}**"
            + ("" if r.passed else f" `{r.status}`, {len(r.steps)} steps.") + "\n\n"
            + step_table(case.expected_steps())
            + ("" if r.passed else "\n\nActual steps:\n\n" + step_table(r.steps))
        )
    return "\n\n".join(parts)


def render_faults(results: list) -> str:
    rows = [[fault.label, f"`{fault.path}`", "**not noticed**" if failing is None else (", ".join(f"`{c}`" for c in failing) or "(outside any single case)")] for fault, failing in results]
    noticed = sum(failing is not None for _, failing in results)
    return f"**{noticed} of {len(results)}** injected faults are noticed by at least one custom case.\n\n" + table(["Fault injected into one line of the code", "File", "Custom cases that fail"], rows)


# ---- assembling and checking the report ---------------------------------------------------------------------------


@functools.lru_cache(maxsize=None)  # shared by the report and the tests, so the solution runs once per process
def fresh_run() -> dict:
    """A fresh run of the solution on both splits, written and validated exactly as main.py does, and scored on the samples."""
    gold_path = DATASET / "sample_output.csv"
    with tempfile.TemporaryDirectory(prefix="evaluation_report_") as tmp:
        sample_path, eval_path = run("sample", Path(tmp) / "sample.csv"), run("eval", Path(tmp) / "eval.csv")  # run() validates what it writes
        eval_requests = read_rows(DATASET / "deletion_requests.csv")
        eval_pred = _load(eval_path)
        answers = {case_id: (status, json.dumps(steps)) for case_id, (status, steps) in eval_pred.items()}
        return {
            "tally": tally(sample_path, gold_path),
            "compared": diff.compare(sample_path, gold_path),
            "sample_gold": _load(gold_path),
            "sample_pred": _load(sample_path),
            "eval_pred": eval_pred,
            "validator_errors": len(validate_output(eval_path, [r["case_id"] for r in eval_requests])),
            "grounding": grounding_checks(coverage.analyze(EvidenceStore(DATASET), IdentityIndex(DATASET), eval_requests, answers, "record")),
        }


def render_all() -> dict[str, str]:
    sample_requests, eval_requests = read_rows(DATASET / "sample_deletion_requests.csv"), read_rows(DATASET / "deletion_requests.csv")
    manifest = {r["file_id"]: r["captured_at"] for r in read_rows(DATASET / "evidence_files.csv")}
    result = fresh_run()
    t = result["tally"]
    return {
        "headline": render_headline(t),
        "sample-status": render_status(t),
        "sample-phases": render_phases(t),
        "inexact": render_inexact(result["compared"], t),
        "eval-split": render_eval_split(result["sample_gold"], result["sample_pred"], result["eval_pred"], sample_requests, eval_requests, manifest, result["validator_errors"], result["grounding"]),
        "coverage": render_coverage(),
        "custom-cases": render_custom(custom_cases.run_all()),
        "fault-injection": render_faults(mutation_check.check()),
    }


MARKER = re.compile(r"(<!-- generated:(?P<name>[\w-]+) -->\n)(?P<body>.*?)(\n<!-- /generated:(?P=name) -->)", re.DOTALL)


def splice(text: str, blocks: dict[str, str]) -> str:
    """The report text with every generated block replaced by its fresh rendering."""
    names = [m.group("name") for m in MARKER.finditer(text)]
    if sorted(names) != sorted(blocks):
        raise SystemExit(f"report markers {sorted(names)} do not match generated blocks {sorted(blocks)}")
    return MARKER.sub(lambda m: m.group(1) + blocks[m.group("name")] + m.group(4), text)


def current_report() -> str:
    return splice(REPORT.read_text(encoding="utf-8").replace("\r\n", "\n"), render_all())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="exit 1 when the committed report is out of date")
    args = parser.parse_args()
    committed = REPORT.read_text(encoding="utf-8").replace("\r\n", "\n")
    fresh = splice(committed, render_all())
    if args.check:
        print("evaluation_report.md is current" if fresh == committed else "evaluation_report.md is out of date: run python code/evaluation/evaluation_report.py")
        return 0 if fresh == committed else 1
    REPORT.write_text(fresh, encoding="utf-8", newline="\n")
    print(f"updated {REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
