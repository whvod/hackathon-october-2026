"""Entry point: python code/main.py [--split eval|sample] [--output PATH]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from contract import DATASET, ROOT, read_rows, validate_output, write_output  # noqa: E402
from pipeline import Pipeline  # noqa: E402

SPLITS = {"eval": "deletion_requests.csv", "sample": "sample_deletion_requests.csv"}


def run(split: str, output: Path) -> Path:
    cases = read_rows(DATASET / SPLITS[split])
    pipeline = Pipeline(DATASET)
    results = {c["case_id"]: pipeline.solve(c) for c in cases}
    write_output(output, results)
    errors = validate_output(output, [c["case_id"] for c in cases])
    if errors:
        raise SystemExit("Invalid output:\n" + "\n".join(errors[:20]))
    return output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=SPLITS, default="eval")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    output = args.output or (ROOT / "output.csv" if args.split == "eval" else ROOT / "output.sample.csv")
    print(f"wrote {run(args.split, output)}")


if __name__ == "__main__":
    main()
