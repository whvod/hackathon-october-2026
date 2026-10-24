"""Run-over-run telemetry for the regression suite.

Every regression run appends one record to history.jsonl. render() lays the last few runs side by side
with deltas, sparklines and per-case flips so a regression is visible at a glance.

python code/evaluation/telemetry.py [-n 5] [--ascii] [--no-color]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = HERE.parent
sys.path.insert(0, str(CODE))

from contract import case_key, read_rows  # noqa: E402

HISTORY = HERE / "history.jsonl"
DIGESTS = HERE / ".last_eval_digests.json"
BASELINE = HERE / "baseline.json"
COVERAGE_BASELINE = HERE / "coverage_baseline.json"
KEEP = 100

SAMPLE_METRICS = ("status_accuracy", "step_precision", "step_recall", "step_f1", "field_accuracy", "sequence_accuracy")
# Evidence-loader coverage metrics tracked per run: name -> how it is shown. `observations` is informational.
COVERAGE_METRICS = {"surfaced_ratio": "ratio", "state_ratio": "ratio", "linked_ratio": "ratio", "cases_reachable": "count"}
COVERAGE_INFO = ("observations",)
EVAL_STATUSES = ("COMPLETE", "INCOMPLETE", "NOT_APPLICABLE")
UNICODE = {"spark": "▁▂▃▄▅▆▇█", "up": "▲", "down": "▼"}
ASCII = {"spark": "_.-~=*#@", "up": "^", "down": "v"}
GREEN, RED, YELLOW, DIM, BOLD = "32", "31", "33", "2", "1"


def code_fingerprint() -> str:
    digest = hashlib.sha1()
    for path in sorted(CODE.rglob("*.py")):
        if "__pycache__" not in path.parts:
            digest.update(path.relative_to(CODE).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:7]


def git_rev() -> str:
    try:
        run = lambda *args: subprocess.run(["git", *args], cwd=CODE, capture_output=True, text=True, timeout=10)
        rev = run("rev-parse", "--short", "HEAD").stdout.strip()
        return rev + ("*" if rev and run("status", "--porcelain").stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return ""


def summarize_eval(output_path: Path) -> tuple[dict, dict]:
    """Status counts and step total for the unlabeled eval split, plus a per-case digest for churn tracking."""
    counts = dict.fromkeys(EVAL_STATUSES, 0)
    steps = 0
    digests = {}
    for row in read_rows(output_path):
        counts[row["deletion_status"]] = counts.get(row["deletion_status"], 0) + 1
        steps += len(json.loads(row["steps_json"]))
        digests[row["case_id"]] = hashlib.sha1(f"{row['deletion_status']}|{row['steps_json']}".encode()).hexdigest()[:8]
    return {**counts, "steps": steps}, digests


def load_history(path: Path = HISTORY) -> list[dict]:
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def record(
    metrics: dict,
    status_ok: set,
    seq_ok: set,
    eval_output: Path,
    seconds: float,
    note: str = "",
    history_path: Path = HISTORY,
    digests_path: Path = DIGESTS,
    keep: int = KEEP,
    coverage: dict | None = None,
) -> dict:
    eval_stats, digests = summarize_eval(eval_output)
    previous = json.loads(digests_path.read_text(encoding="utf-8")) if digests_path.exists() else None
    eval_stats["rows_changed"] = None if previous is None else sum(
        digests.get(k) != previous.get(k) for k in digests.keys() | previous.keys()
    )
    history = load_history(history_path)
    entry = {
        "run": history[-1]["run"] + 1 if history else 1,
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "git": git_rev(),
        "code": code_fingerprint(),
        "note": note,
        "seconds": round(seconds, 2),
        "sample": {k: round(metrics[k], 4) for k in SAMPLE_METRICS},
        "sample_cases": metrics["cases"],
        "status_ok": sorted(status_ok, key=case_key),
        "seq_ok": sorted(seq_ok, key=case_key),
        "eval": eval_stats,
    }
    if coverage is not None:
        entry["coverage"] = {
            **{k: round(coverage[k], 4) if isinstance(coverage[k], float) else coverage[k] for k in (*COVERAGE_METRICS, *COVERAGE_INFO)},
            "cases": coverage["cases"],
            "reachable_ok": sorted(coverage["reachable_case_ids"], key=case_key),
        }
    history = (history + [entry])[-keep:]
    history_path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in history), encoding="utf-8")
    digests_path.write_text(json.dumps(digests, sort_keys=True), encoding="utf-8")
    return entry


def _spark(values: list, chars: str) -> str:
    nums = [v for v in values if v is not None]
    if not nums:
        return ""
    lo, hi = min(nums), max(nums)
    out = []
    for v in values:
        if v is None:
            out.append(" ")
        elif hi == lo:
            out.append(chars[len(chars) // 2])
        else:
            out.append(chars[round((v - lo) / (hi - lo) * (len(chars) - 1))])
    return "".join(out)


def _flips(prev: set, cur: set) -> str:
    broke = sorted(set(prev) - set(cur), key=case_key)
    fixed = sorted(set(cur) - set(prev), key=case_key)
    show = lambda ids: " ".join(ids[:8]) + (f" +{len(ids) - 8} more" if len(ids) > 8 else "")
    parts = []
    if broke:
        parts.append(f"broke {len(broke)}: {show(broke)}")
    if fixed:
        parts.append(f"fixed {len(fixed)}: {show(fixed)}")
    return " | ".join(parts) or "no change"


def render(history: list[dict], n: int = 5, color: bool = False, ascii_only: bool = False, floors: dict | None = None) -> str:
    if not history:
        return "No regression runs recorded yet."
    sym = ASCII if ascii_only else UNICODE
    runs = history[-n:]
    floors = floors or {}
    width = 9

    def paint(text: str, code: str | None) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if color and code else text

    def row(label: str, cells: list, trailing: str = "") -> str:
        return f"{label:<19}" + "".join(cells) + trailing

    def metric_row(label, getter, fmt, better, floor=None, arrows=True, floor_fmt=lambda f: f"{f:.3f}"):
        values = [getter(r) for r in runs]
        cells = []
        for i, v in enumerate(values):
            text = "-" if v is None else fmt(v)
            code = None
            if arrows and i and v is not None and values[i - 1] is not None and v != values[i - 1]:
                up = v > values[i - 1]
                text += sym["up"] if up else sym["down"]
                code = YELLOW if better is None else (GREEN if up == better else RED)
            cells.append(paint(text.ljust(width), code))
        flag = ""
        if floor is not None and values[-1] is not None and values[-1] + 1e-9 < floor:
            flag = "  " + paint(f"BELOW FLOOR {floor_fmt(floor)}", RED)
        return row(label, cells, "  " + _spark(values, sym["spark"]) + flag)

    def coverage_of(r: dict) -> dict:
        return r.get("coverage") or {}

    ratio = lambda v: f"{v:.1%}"
    lines = [
        paint(f"REGRESSION TELEMETRY - last {len(runs)} of {len(history)} runs (newest on the right)", BOLD),
        "",
        row("run", [paint(f"#{r['run']}".ljust(width), BOLD) for r in runs], "  trend"),
        row("day hh:mm", [datetime.fromisoformat(r["at"]).strftime("%d %H:%M").ljust(width) for r in runs]),
        row("code", [r["code"].ljust(width) for r in runs]),
        row("git", [(r["git"] or "-").ljust(width) for r in runs]),
        row("seconds", [f"{r['seconds']:.1f}".ljust(width) for r in runs]),
        "",
        paint(f"sample split ({runs[-1]['sample_cases']} gold-scored cases)", DIM),
    ]
    for metric in SAMPLE_METRICS:
        lines.append(metric_row(metric, lambda r, m=metric: r["sample"][m], lambda v: f"{v:.3f}", True, floors.get(metric)))
    if any(coverage_of(r) for r in runs):
        lines += ["", paint(f"evidence loader vs the same gold ({coverage_of(runs[-1]).get('cases', '?')} cases)", DIM)]
        for name, kind in COVERAGE_METRICS.items():
            fmt = ratio if kind == "ratio" else str
            floor_fmt = ratio if kind == "ratio" else (lambda f: f"{f:g}")
            lines.append(metric_row(name, lambda r, m=name: coverage_of(r).get(m), fmt, True, floors.get(name), floor_fmt=floor_fmt))
        lines.append(metric_row("observations", lambda r: coverage_of(r).get("observations"), str, None))
    lines += ["", paint("eval split (unlabeled; watch for unexpected drift)", DIM)]
    for status in EVAL_STATUSES:
        lines.append(metric_row(status.lower(), lambda r, s=status: r["eval"].get(s), str, None))
    lines.append(metric_row("total_steps", lambda r: r["eval"].get("steps"), str, None))
    lines.append(metric_row("rows_changed", lambda r: r["eval"].get("rows_changed"), str, None, arrows=False))

    lines.append("")
    latest = runs[-1]["sample"]
    breaches = [f"{m} {latest[m]:.3f} < {floors[m]:.3f}" for m in SAMPLE_METRICS if m in floors and latest[m] + 1e-9 < floors[m]]
    latest_cov = coverage_of(runs[-1])
    for name, kind in COVERAGE_METRICS.items():
        if name in floors and name in latest_cov and latest_cov[name] + 1e-9 < floors[name]:
            show = ratio if kind == "ratio" else (lambda f: f"{f:g}")
            breaches.append(f"{name} {show(latest_cov[name])} < {show(floors[name])}")
    if breaches:
        lines.append(paint("BELOW FLOOR (baseline files): " + ", ".join(breaches), RED))
    if len(runs) > 1:
        prev, cur = runs[-2], runs[-1]
        drops = [(m, prev["sample"][m], cur["sample"][m]) for m in SAMPLE_METRICS if cur["sample"][m] + 1e-9 < prev["sample"][m]]
        gains = [m for m in SAMPLE_METRICS if cur["sample"][m] > prev["sample"][m] + 1e-9]
        if drops:
            detail = ", ".join(f"{m} {a:.3f} -> {b:.3f} ({b - a:+.3f})" for m, a, b in drops)
            lines.append(paint(f"REGRESSION vs #{prev['run']}: {detail}", RED))
        elif gains:
            lines.append(paint(f"improved vs #{prev['run']}: {', '.join(gains)}", GREEN))
        else:
            lines.append(paint(f"no sample-metric change vs #{prev['run']}", DIM))
        pc, cc = coverage_of(prev), coverage_of(cur)
        cov_drops = [m for m in COVERAGE_METRICS if m in pc and m in cc and cc[m] + 1e-9 < pc[m]]
        if cov_drops:
            shown = lambda m, v: f"{v:.1%}" if COVERAGE_METRICS[m] == "ratio" else f"{v:g}"
            detail = ", ".join(f"{m} {shown(m, pc[m])} -> {shown(m, cc[m])}" for m in cov_drops)
            lines.append(paint(f"LOADER REGRESSION vs #{prev['run']}: {detail}", RED))
        lines.append(f"status   vs #{prev['run']}: {_flips(prev['status_ok'], cur['status_ok'])}")
        lines.append(f"sequence vs #{prev['run']}: {_flips(prev['seq_ok'], cur['seq_ok'])}")
        if "reachable_ok" in pc and "reachable_ok" in cc:
            lines.append(f"reachable vs #{prev['run']}: {_flips(pc['reachable_ok'], cc['reachable_ok'])}")
    else:
        lines.append(paint("first recorded run - nothing to compare against yet", DIM))
    notes = [f"#{r['run']} {r['note']}" for r in runs if r.get("note")]
    if notes:
        lines += ["", "notes: " + " | ".join(notes)]
    return "\n".join(lines)


def terminal_options(stream) -> tuple[bool, bool]:
    """Return (color, ascii_only) for a stream: color only on a real terminal, ASCII when it can't encode the symbols."""
    try:
        "".join(UNICODE.values()).encode(stream.encoding or "ascii")
        ascii_only = False
    except (UnicodeEncodeError, LookupError):
        ascii_only = True
    color = stream.isatty() and "NO_COLOR" not in os.environ
    if color and os.name == "nt":
        os.system("")  # switches the legacy Windows console into ANSI mode; harmless elsewhere
    return color, ascii_only


def load_floors() -> dict:
    floors = {}
    for path in (BASELINE, COVERAGE_BASELINE):
        if path.exists():
            floors.update(json.loads(path.read_text(encoding="utf-8")))
    return floors


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-n", type=int, default=5)
    parser.add_argument("--ascii", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args()
    color, ascii_only = terminal_options(sys.stdout)
    print(render(load_history(), args.n, color and not args.no_color, ascii_only or args.ascii, load_floors()))


if __name__ == "__main__":
    main()
