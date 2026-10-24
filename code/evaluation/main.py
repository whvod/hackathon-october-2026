"""Score predictions against gold answers.

python code/evaluation/main.py [--pred PATH] [--gold PATH] [--json]
Defaults to running main.py on the sample split and scoring against dataset/sample_output.csv.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contract import DATASET, STEP_FIELDS, read_rows  # noqa: E402


def _load(path: Path) -> dict[str, tuple[str, list[dict]]]:
    return {r["case_id"]: (r["deletion_status"], json.loads(r["steps_json"])) for r in read_rows(path)}


def _key(step: dict) -> tuple:
    return tuple(step.get(f) for f in STEP_FIELDS if f != "step_no")


def tally(pred_path: Path, gold_path: Path) -> dict:
    """Every count behind the metrics, so a report can show numerators and denominators."""
    pred, gold = _load(pred_path), _load(gold_path)
    t = {
        "cases": len(gold), "status_ok": set(), "seq_ok": set(), "confusion": Counter(),
        "matched": 0, "predicted": 0, "gold": 0, "field_ok": 0, "field_total": 0,
        "gold_by_phase": Counter(), "matched_by_phase": Counter(),
    }
    for cid, (g_status, g_steps) in gold.items():
        p_status, p_steps = pred.get(cid, (None, []))
        t["confusion"][(g_status, p_status)] += 1
        if p_status == g_status:
            t["status_ok"].add(cid)
            if [_key(s) for s in p_steps] == [_key(s) for s in g_steps]:
                t["seq_ok"].add(cid)
        g_keys, p_keys = Counter(map(_key, g_steps)), Counter(map(_key, p_steps))
        found = g_keys & p_keys
        t["matched"] += sum(found.values())
        t["gold"] += len(g_steps)
        t["predicted"] += len(p_steps)
        t["gold_by_phase"].update(s["phase"] for s in g_steps)
        for key, count in found.items():
            t["matched_by_phase"][key[0]] += count  # the key is every field but step_no, so it starts with the phase
        for i, g in enumerate(g_steps):
            p = p_steps[i] if i < len(p_steps) else {}
            for f in STEP_FIELDS:
                t["field_total"] += 1
                t["field_ok"] += p.get(f) == g.get(f)
    return t


def score_detailed(pred_path: Path, gold_path: Path) -> tuple[dict, set[str], set[str]]:
    """Return (metrics, case_ids with correct status, case_ids with exactly correct status and steps)."""
    t = tally(pred_path, gold_path)
    precision = t["matched"] / t["predicted"] if t["predicted"] else 0.0
    recall = t["matched"] / t["gold"] if t["gold"] else 1.0
    metrics = {
        "cases": t["cases"],
        "status_accuracy": len(t["status_ok"]) / t["cases"],
        "step_precision": precision,
        "step_recall": recall,
        "step_f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "field_accuracy": t["field_ok"] / t["field_total"] if t["field_total"] else 1.0,
        "sequence_accuracy": len(t["seq_ok"]) / t["cases"],
    }
    return metrics, t["status_ok"], t["seq_ok"]


def score(pred_path: Path, gold_path: Path) -> dict:
    return score_detailed(pred_path, gold_path)[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pred", type=Path)
    parser.add_argument("--gold", type=Path, default=DATASET / "sample_output.csv")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    pred = args.pred
    if pred is None:
        from main import run  # noqa: PLC0415

        pred = run("sample", Path(__file__).resolve().parent.parent.parent / "output.sample.csv")
    result = score(pred, args.gold)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for k, v in result.items():
            print(f"{k:20s} {v:.4f}" if isinstance(v, float) else f"{k:20s} {v}")


if __name__ == "__main__":
    main()
