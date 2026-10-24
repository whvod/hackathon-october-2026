"""Per-case difference between predicted and gold answers.

python code/evaluation/diff.py [--case case_05] [--all] [--pred PATH]
Without --pred it runs main.py on the sample split. Steps are matched on (operation, system, resource).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contract import DATASET, ROOT, case_key, read_rows  # noqa: E402

SHORT = {
    "REPORT_REMAINING_RECORD": "REPORT_REMAIN", "REPORT_EXPOSED_PII": "REPORT_PII", "REPORT_ACTIVE_DATA_FLOW": "REPORT_FLOW",
    "REPORT_RESTORE_RISK": "REPORT_RESTORE", "DISABLE_DATA_FLOW": "DISABLE_FLOW", "VERIFY_RECORD_ABSENT": "V_ABSENT",
    "VERIFY_RECORD_PRESENT": "V_PRESENT", "VERIFY_RECORD_REDACTED": "V_REDACTED", "VERIFY_RECORD_ANONYMIZED": "V_ANON",
    "VERIFY_DATA_FLOW_DISABLED": "V_FLOW_OFF", "VERIFY_RESTORE_BLOCKED": "V_RESTORE_OFF",
}


def _load(path: Path) -> dict:
    return {r["case_id"]: (r["deletion_status"], json.loads(r["steps_json"])) for r in read_rows(path)}


def _key(step: dict) -> tuple:
    return step["operation"], step["system_id"], step["resource_id"]


def _show(step: dict) -> str:
    ev = f" @{step['evidence_id']}" if step["evidence_id"] else ""
    return f"{SHORT.get(step['operation'], step['operation'])} {step['system_id']}/{step['resource_id']}{ev}"


def compare(pred_path: Path, gold_path: Path) -> list[dict]:
    pred, gold = _load(pred_path), _load(gold_path)
    out = []
    for case_id in sorted(gold, key=case_key):
        g_status, g_steps = gold[case_id]
        p_status, p_steps = pred.get(case_id, (None, []))
        g, p = {_key(s): s for s in g_steps}, {_key(s): s for s in p_steps}
        out.append(
            {
                "case": case_id,
                "status": (p_status, g_status),
                "missing": [g[k] for k in g if k not in p],
                "extra": [p[k] for k in p if k not in g],
                "evidence": [(p[k], g[k]) for k in g if k in p and p[k]["evidence_id"] != g[k]["evidence_id"]],
                "in_order": [_key(s) for s in p_steps if _key(s) in g] == [_key(s) for s in g_steps if _key(s) in p],
                "matched": sum(k in p for k in g),
                "gold_steps": len(g),
            }
        )
    return out


def render(rows: list[dict], only_case: str | None = None, show_all: bool = False) -> str:
    lines = []
    for r in rows:
        if only_case and r["case"] != only_case:
            continue
        clean = r["status"][0] == r["status"][1] and not (r["missing"] or r["extra"] or r["evidence"]) and r["in_order"]
        if clean and not show_all and not only_case:
            continue
        head = "status ok" if r["status"][0] == r["status"][1] else f"STATUS WRONG pred={r['status'][0]} gold={r['status'][1]}"
        lines.append(f"{r['case']:8s} {head}; steps {r['matched']}/{r['gold_steps']} matched" + ("" if r["in_order"] else "; ORDER differs"))
        lines += [f"   missing  {_show(s)}" for s in r["missing"]]
        lines += [f"   extra    {_show(s)}" for s in r["extra"]]
        lines += [f"   evidence {_show(p)}  (gold: {g['evidence_id'] or '-'})" for p, g in r["evidence"]]
    clean_cases = sum(1 for r in rows if r["status"][0] == r["status"][1] and not (r["missing"] or r["extra"] or r["evidence"]) and r["in_order"])
    lines.append(f"\n{clean_cases}/{len(rows)} cases match the gold exactly (status, steps, evidence and order)")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pred", type=Path)
    parser.add_argument("--gold", type=Path, default=DATASET / "sample_output.csv")
    parser.add_argument("--case")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    pred = args.pred
    if pred is None:
        from main import run  # noqa: PLC0415

        pred = run("sample", ROOT / "output.sample.csv")
    print(render(compare(pred, args.gold), args.case, args.all))


if __name__ == "__main__":
    main()
