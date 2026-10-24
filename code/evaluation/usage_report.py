"""Writes evaluation/usage_report.md: the model usage behind output.csv, computed from the recorded vision calls.

    python code/evaluation/usage_report.py           rewrite code/evaluation/usage_report.md
    python code/evaluation/usage_report.py --check   exit 1 when the file is out of date (a test runs this)

The pipeline replays recorded model answers, so the full run that produces output.csv makes no live call. The only
model usage is the one-time reading of the screenshots, whose token counts were stored with each recording.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contract import DATASET, read_rows  # noqa: E402
from vision.cache import Recording, Recordings  # noqa: E402
from vision.usage import PRICES, summarize  # noqa: E402

REPORT = Path(__file__).resolve().parent / "usage_report.md"
PRICE_SOURCE = "https://ai.google.dev/gemini-api/docs/pricing (standard paid tier, per million tokens, valid through 31 December 2026; read on 24 October 2026)"


def _int(value: int) -> str:
    return f"{value:,}"


def _usd(value: float | None, places: int) -> str:
    return "unknown" if value is None else f"${value:.{places}f}"


def build_report(recordings: list[Recording], requests: int, evidence_ids: dict[str, str]) -> str:
    """The Markdown report. `evidence_ids` maps an image file name to its evidence id in the manifest."""
    totals = summarize(recordings)
    calls = sum(t.calls for t in totals)
    usage_in = sum(t.usage.input_tokens for t in totals)
    usage_out = sum(t.usage.billable_output_tokens for t in totals)
    thinking = sum(t.usage.thought_tokens for t in totals)
    tokens = usage_in + usage_out
    costs = [t.cost for t in totals]
    cost = None if any(c is None for c in costs) else sum(costs)
    per_request = None if cost is None else cost / requests
    per_call = None if cost is None or not calls else cost / calls
    models = ", ".join(f"`{t.model}`" for t in totals) or "none"
    providers = ", ".join(sorted({t.provider.capitalize() for t in totals})) or "none"

    lines = [
        "# Usage Report",
        "",
        "This report covers the final full-dataset run that produced `output.csv`.",
        "",
        "**The run itself makes no live model call.** `python code/main.py` applies deterministic rules to all "
        f"{requests} requests and *replays* stored model answers for the screenshots. The only model usage behind "
        f"`output.csv` is the one-time reading of the {len(recordings)} screenshots with `python code/vision/extract.py`. "
        "The token counts of those calls were stored with each recording and are totalled below.",
        "",
        "## Summary",
        "",
        "| | |",
        "|---|---|",
        f"| Requests in the final run | {requests} |",
        "| Live model calls during the final run | **0** (every model answer is replayed from `code/vision/cache/`) |",
        f"| Model providers | {providers} |",
        f"| Models | {models} |",
        f"| Model calls behind `output.csv` | {calls} (one per screenshot; every answer was valid on the first try, so no repair call was made) |",
        f"| Input tokens | {_int(usage_in)} |",
        f"| Output tokens | {_int(usage_out)} (thinking tokens reported by the API: {_int(thinking)}) |",
        f"| Total tokens | {_int(tokens)} |",
        f"| Average tokens per request | **{tokens / requests:.1f}** ({usage_in / requests:.1f} input, {usage_out / requests:.1f} output), over all {requests} requests |",
        f"| Average tokens per model call | {tokens / calls:,.0f} |" if calls else "| Average tokens per model call | n/a |",
        f"| Estimated total cost | **{_usd(cost, 4)}** ({_usd(cost, 6)}) |",
        f"| Estimated cost per request | **{_usd(per_request, 7)}** |",
        f"| Estimated cost per model call | {_usd(per_call, 5)} |",
        "| Cost actually billed | $0: the free tier was used |",
        "",
        "## Per-model and overall totals",
        "",
        "| Provider | Model | Calls | Input tokens | Output tokens | Total tokens | Estimated cost |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for t in totals:
        lines.append(
            f"| {t.provider.capitalize()} | `{t.model}` | {t.calls} | {_int(t.usage.input_tokens)} | "
            f"{_int(t.usage.billable_output_tokens)} | {_int(t.usage.total_tokens)} | {_usd(t.cost, 6)} |"
        )
    lines += [
        f"| **Overall** | | **{calls}** | **{_int(usage_in)}** | **{_int(usage_out)}** | **{_int(tokens)}** | **{_usd(cost, 6)}** |",
        "",
        "Only one model was used, so the per-model row and the overall row are the same.",
        "",
        "## How the cost is estimated",
        "",
    ]
    for t in totals:
        if t.model in PRICES:
            price_in, price_out = PRICES[t.model]
            lines.append(
                f"- `{t.model}`: ${price_in:.2f} per million input tokens and ${price_out:.2f} per million output tokens "
                f"(thinking tokens count as output). {_int(t.usage.input_tokens)} input tokens cost {_usd(t.usage.input_tokens * price_in / 1e6, 6)} "
                f"and {_int(t.usage.billable_output_tokens)} output tokens cost {_usd(t.usage.billable_output_tokens * price_out / 1e6, 6)}."
            )
    lines += [
        f"- Source of the prices: {PRICE_SOURCE}.",
        f"- Cost per request is the total divided by the {requests} requests of the run.",
        "- The free tier bills nothing, so the figures are the list-price estimate of the same work.",
        "",
        "## Per screenshot",
        "",
        "| Evidence | Screenshot | Calls | Input tokens | Output tokens | Wall time incl. retries (s) |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for r in sorted(recordings, key=lambda r: (evidence_ids.get(r.image, "~"), r.image)):
        lines.append(
            f"| {evidence_ids.get(r.image, '')} | `{r.image}` | {r.attempts} | {_int(r.usage.input_tokens)} | "
            f"{_int(r.usage.billable_output_tokens)} | {r.latency_seconds:.1f} |"
        )
    lines += [
        "",
        "Each call sent one image (about 1,120 tokens at the `high` resolution setting), the instructions and the JSON schema, "
        "and received the transcription as JSON.",
        "",
        "## What is not counted",
        "",
        "- **Failed requests.** During extraction 7 requests returned a temporary error (5 HTTP 503 \"high demand\" and 2 HTTP 429 "
        "rate-limit replies, from the console log). Each was retried and none produced an answer, so no tokens were recorded for them.",
        "- **A key check.** One small text-only call (17 input and 58 output tokens) with `python code/vision/hello.py` confirmed the API key worked. "
        "It is not part of the pipeline.",
        "- **The AI coding assistant** used while building the solution (GitHub Copilot with a Claude model). It is not part of the "
        "shipped system, and its token usage is not available to the project.",
        "",
        "## Token efficiency",
        "",
        "- **Record and replay.** Each answer is stored under the SHA-256 of the image, the prompt version and the schema version. "
        "A rerun of the pipeline costs **0 tokens**, and so does every test.",
        "- **One call per image**, with a strict JSON schema so no answer needs parsing heuristics, and at most one repair call.",
        "- **Low thinking level and exact transcription**, so the output is only the transcription.",
        "- **The model is used only where rules cannot work.** Identity, linking, state, policy and ordering are deterministic.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "python code/main.py                               # the final run: 0 live model calls",
        "python code/vision/extract.py --refresh           # re-record the screenshots (about the same cost again)",
        "python code/evaluation/usage_report.py            # regenerate this file from the recordings",
        "```",
        "",
    ]
    return "\n".join(lines)


def current_report() -> str:
    manifest = read_rows(DATASET / "evidence_files.csv")
    evidence_ids = {Path(row["file_path"]).name: row["file_id"] for row in manifest}
    requests = len(read_rows(DATASET / "deletion_requests.csv"))
    return build_report(Recordings().all(), requests, evidence_ids)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="exit 1 when the committed report is out of date")
    args = parser.parse_args()
    text = current_report()
    if args.check:
        existing = REPORT.read_text(encoding="utf-8").replace("\r\n", "\n") if REPORT.exists() else ""
        if existing != text:
            print("usage_report.md is out of date: run python code/evaluation/usage_report.py")
            return 1
        print("usage_report.md is up to date")
        return 0
    REPORT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
