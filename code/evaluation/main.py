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


def score_detailed(pred_path: Path, gold_path: Path) -> tuple[dict, set[str], set[str]]:
    """Return (metrics, case_ids with correct status, case_ids with exactly correct status and steps)."""
    pred, gold = _load(pred_path), _load(gold_path)
    status_ok: set[str] = set()
    seq_ok: set[str] = set()
    tp = n_pred = n_gold = 0
    field_ok = field_total = 0
    for cid, (g_status, g_steps) in gold.items():
        p_status, p_steps = pred.get(cid, (None, []))
        if p_status == g_status:
            status_ok.add(cid)
            if [_key(s) for s in p_steps] == [_key(s) for s in g_steps]:
                seq_ok.add(cid)
        g_keys, p_keys = Counter(map(_key, g_steps)), Counter(map(_key, p_steps))
        tp += sum((g_keys & p_keys).values())
        n_gold += len(g_steps)
        n_pred += len(p_steps)
        for i, g in enumerate(g_steps):
            p = p_steps[i] if i < len(p_steps) else {}
            for f in STEP_FIELDS:
                field_total += 1
                field_ok += p.get(f) == g.get(f)
    n = len(gold)
    precision = tp / n_pred if n_pred else 0.0
    recall = tp / n_gold if n_gold else 1.0
    metrics = {
        "cases": n,
        "status_accuracy": len(status_ok) / n,
        "step_precision": precision,
        "step_recall": recall,
        "step_f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "field_accuracy": field_ok / field_total if field_total else 1.0,
        "sequence_accuracy": len(seq_ok) / n,
    }
    return metrics, status_ok, seq_ok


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
