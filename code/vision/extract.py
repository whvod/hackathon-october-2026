"""Asks the vision model for every screenshot that has no valid recording, and records the answers.

    python code/vision/extract.py              read every screenshot that has no recording
    python code/vision/extract.py --dry-run    show what would be sent and call nothing
    python code/vision/extract.py --only NAME  read one image (part of its file name)
    python code/vision/extract.py --refresh    ask again even when a recording exists

The pipeline itself (python code/main.py) never calls a model: it replays these recordings.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contract import DATASET, ROOT, read_rows  # noqa: E402
from vision.cache import Recording, Recordings, image_digest  # noqa: E402
from vision.client import (  # noqa: E402
    DEFAULT_MODEL,
    GeminiClient,
    ModelError,
    Reply,
    TransientError,
    VisionClient,
    api_key_problem,
    load_env_file,
)
from vision.prompt import PROMPT_VERSION, SYSTEM_INSTRUCTION, USER_INSTRUCTION, repair_instruction  # noqa: E402
from vision.schema import READING_SCHEMA, SCHEMA_VERSION, ReadingError, parse_reading  # noqa: E402
from vision.usage import Usage, summarize  # noqa: E402

MIME_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
ENV_FILE = ROOT / ".env"  # an uncommitted file holding GEMINI_API_KEY
MAX_ANSWERS = 2  # the first answer, plus one retry that shows the model why its answer was rejected
MAX_TRANSIENT_TRIES = 5
FIRST_BACKOFF_SECONDS = 4.0  # doubles on every further try
MAX_WAIT_SECONDS = 60.0


class ExtractionError(RuntimeError):
    """An image could not be read: the provider kept failing or the answers never passed validation."""


def read_image(
    path: Path,
    client: VisionClient,
    recordings: Recordings,
    *,
    refresh: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = lambda message: None,
) -> tuple[Recording, bool]:
    """The recording for an image, and whether the model was called to make it."""
    data = path.read_bytes()
    digest = image_digest(data)
    if not refresh and (found := recordings.find(digest)) is not None:
        return found, False

    mime_type = MIME_TYPES[path.suffix.lower()]
    instruction, usage, started, rejection = USER_INSTRUCTION, Usage(), time.monotonic(), ""
    for answer in range(1, MAX_ANSWERS + 1):
        reply = _ask(client, data, mime_type, instruction, sleep, log)
        usage = usage + reply.usage
        try:
            reading = parse_reading(reply.text)
        except ReadingError as error:
            rejection = str(error)
            log(f"    answer {answer} rejected: {rejection}")
            instruction = repair_instruction(rejection)
            continue
        recording = Recording(
            image=path.name,
            image_sha256=digest,
            provider=client.provider,
            model=client.model,
            prompt_version=PROMPT_VERSION,
            schema_version=SCHEMA_VERSION,
            recorded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            attempts=answer,
            latency_seconds=round(time.monotonic() - started, 2),
            usage=usage,
            response_text=reply.text,
            reading=reading.to_dict(),
        )
        recordings.save(recording)
        return recording, True
    raise ExtractionError(f"{path.name}: no valid answer after {MAX_ANSWERS} tries (last problem: {rejection})")


def _ask(
    client: VisionClient,
    data: bytes,
    mime_type: str,
    instruction: str,
    sleep: Callable[[float], None],
    log: Callable[[str], None],
) -> Reply:
    delay = FIRST_BACKOFF_SECONDS
    for attempt in range(1, MAX_TRANSIENT_TRIES + 1):
        try:
            return client.read(data, mime_type, SYSTEM_INSTRUCTION, instruction, READING_SCHEMA)
        except TransientError as error:
            if attempt == MAX_TRANSIENT_TRIES:
                raise
            wait = min(error.retry_after or delay, MAX_WAIT_SECONDS)
            log(f"    temporary failure ({attempt}/{MAX_TRANSIENT_TRIES}), retrying in {wait:.0f}s: {error}")
            sleep(wait)
            delay *= 2
    raise AssertionError("unreachable")


def manifest_images(dataset: Path = DATASET) -> list[tuple[str, Path]]:
    """(file_id, path) of every image listed in the evidence manifest."""
    return [
        (row["file_id"], dataset / row["file_path"])
        for row in read_rows(dataset / "evidence_files.csv")
        if Path(row["file_path"]).suffix.lower() in MIME_TYPES
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="list what would be sent; call nothing")
    parser.add_argument("--only", metavar="NAME", help="only images whose file name contains NAME")
    parser.add_argument("--refresh", action="store_true", help="ask again even when a recording exists")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"model to ask (default {DEFAULT_MODEL})")
    args = parser.parse_args(argv)

    recordings = Recordings()
    images = [(i, p) for i, p in manifest_images() if not args.only or args.only in p.name]
    if not images:
        print("no matching images in the evidence manifest")
        return 1
    pending = [(i, p) for i, p in images if args.refresh or recordings.find(image_digest(p.read_bytes())) is None]

    print(f"model {args.model} | prompt {PROMPT_VERSION} | schema {SCHEMA_VERSION} | {len(images)} images, {len(pending)} to read")
    for file_id, path in images:
        state = "to read" if (file_id, path) in pending else "recorded"
        print(f"  {file_id}  {path.name:44s} {path.stat().st_size:>9,} bytes  {state}")
    if args.dry_run or not pending:
        print("dry run: nothing was sent" if args.dry_run else "nothing to do: every image already has a recording")
        return 0

    load_env_file(ENV_FILE)
    if problem := api_key_problem(ENV_FILE):
        print(f"cannot start: {problem}", file=sys.stderr)
        return 2
    try:
        client = GeminiClient(model=args.model)
    except ModelError as error:
        print(f"cannot start: {error}", file=sys.stderr)
        return 2

    failures, done = 0, []
    for file_id, path in pending:
        print(f"reading {file_id} {path.name} ...", flush=True)
        try:
            recording, _ = read_image(
                path, client, recordings, refresh=args.refresh, log=lambda message: print(message, file=sys.stderr)
            )
        except (ExtractionError, ModelError) as error:
            failures += 1
            print(f"  FAILED: {error}", file=sys.stderr)
            continue
        done.append(recording)
        u = recording.usage
        print(
            f"  ok: {recording.attempts} call(s), {u.input_tokens:,} in / {u.output_tokens + u.thought_tokens:,} out tokens, "
            f"{recording.latency_seconds}s"
        )

    for total in summarize(done):
        cost = f"${total.cost:.4f}" if total.cost is not None else "unknown"
        print(
            f"{total.provider}/{total.model}: {total.images} images, {total.calls} calls, "
            f"{total.usage.input_tokens:,} in / {total.usage.billable_output_tokens:,} out tokens, list-price cost {cost}"
        )
    print(f"done: {len(done)} recorded, {failures} failed. Review them with: python code/vision/review.py")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
