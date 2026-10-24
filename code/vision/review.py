"""Shows what the vision model read from each screenshot and what the pipeline makes of it, for a person to check.

    python code/vision/review.py              every screenshot
    python code/vision/review.py --only NAME  one screenshot (part of its file name)

Open the image next to this output: the transcription should match it exactly, and the observations should be the
records the data catalog anchors to this screen.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contract import DATASET  # noqa: E402
from evidence import EvidenceStore  # noqa: E402
from evidence.screensrc import review  # noqa: E402
from vision.schema import parse_reading  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", metavar="NAME", help="only images whose file name contains NAME")
    args = parser.parse_args(argv)

    store = EvidenceStore(DATASET)
    shown = [f for f in store.files.values() if f.is_screenshot and (not args.only or args.only in f.path.name)]
    if not shown:
        print("no matching screenshots")
        return 1

    unread = 0
    for file in shown:
        print("=" * 100)
        print(f"{file.file_id}  {file.path.name}  (captured {file.captured_at})")
        recording = file.recording
        if recording is None:
            unread += 1
            print("  no recording yet: run python code/vision/extract.py")
            continue
        u = recording.usage
        print(
            f"  recorded {recording.recorded_at} by {recording.provider}/{recording.model}, prompt {recording.prompt_version}, "
            f"{recording.attempts} call(s), {u.input_tokens:,} in / {u.billable_output_tokens:,} out tokens"
        )
        reading = parse_reading(recording.reading)
        print(f"  title: {reading.title!r}   subtitle: {reading.subtitle!r}   badges: {list(reading.badges)}")
        for label, value in reading.cards:
            print(f"    card   {label}: {value}")
        print(f"  table: {' | '.join(reading.columns)}")
        for number, row in enumerate(reading.rows, 1):
            print(f"    {number:>2}  {' | '.join(row)}")
        print(f"  panel: {reading.panel_title!r}")
        for label, value in reading.panel_fields:
            print(f"    field  {label}: {value}")

        print("  -> observations")
        for o in store.loaded[file.file_id].observations:
            identifiers = ", ".join(f"{k}={v}" for k, v in sorted(o.tokens)) or "none"
            print(f"    {o.resource_id:20s} {o.system_id:20s} {o.category:20s} {o.state:13s} from {o.where}; identifiers: {identifiers}")
        if not store.loaded[file.file_id].observations:
            print("    (none)")
        for note in review(reading, store.catalog):
            print(f"  ! REVIEW: {note}")
    if unread:
        print(f"\n{unread} screenshot(s) have no recording yet.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
