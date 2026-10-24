# Usage Report

This report covers the final full-dataset run that produced `output.csv`.

**The run itself makes no live model call.** `python code/main.py` applies deterministic rules to all 518 requests and *replays* stored model answers for the screenshots. The only model usage behind `output.csv` is the one-time reading of the 11 screenshots with `python code/vision/extract.py`. The token counts of those calls were stored with each recording and are totalled below.

## Summary

| | |
|---|---|
| Requests in the final run | 518 |
| Live model calls during the final run | **0** (every model answer is replayed from `code/vision/cache/`) |
| Model providers | Google |
| Models | `gemini-3.8-flash` |
| Model calls behind `output.csv` | 11 (one per screenshot; every answer was valid on the first try, so no repair call was made) |
| Input tokens | 15,140 |
| Output tokens | 7,216 (thinking tokens reported by the API: 0) |
| Total tokens | 22,356 |
| Average tokens per request | **43.2** (29.2 input, 13.9 output), over all 518 requests |
| Average tokens per model call | 2,032 |
| Estimated total cost | **$0.0384** ($0.038415) |
| Estimated cost per request | **$0.0000742** |
| Estimated cost per model call | $0.00349 |
| Cost actually billed | $0: the free tier was used |

## Per-model and overall totals

| Provider | Model | Calls | Input tokens | Output tokens | Total tokens | Estimated cost |
|---|---|---:|---:|---:|---:|---:|
| Google | `gemini-3.8-flash` | 11 | 15,140 | 7,216 | 22,356 | $0.038415 |
| **Overall** | | **11** | **15,140** | **7,216** | **22,356** | **$0.038415** |

Only one model was used, so the per-model row and the overall row are the same.

## How the cost is estimated

- `gemini-3.8-flash`: $0.75 per million input tokens and $3.75 per million output tokens (thinking tokens count as output). 15,140 input tokens cost $0.011355 and 7,216 output tokens cost $0.027060.
- Source of the prices: https://ai.google.dev/gemini-api/docs/pricing (standard paid tier, per million tokens, valid through 31 December 2026; read on 24 October 2026).
- Cost per request is the total divided by the 518 requests of the run.
- The free tier bills nothing, so the figures are the list-price estimate of the same work.

## Per screenshot

| Evidence | Screenshot | Calls | Input tokens | Output tokens | Wall time incl. retries (s) |
|---|---|---:|---:|---:|---:|
| evidence_04 | `account_admin_console_20260926.png` | 1 | 1,376 | 570 | 67.6 |
| evidence_09 | `search_index_inspector_20260901.png` | 1 | 1,388 | 577 | 189.9 |
| evidence_14 | `connector_management_console_20260807.png` | 1 | 1,362 | 657 | 19.3 |
| evidence_19 | `analytics_profile_view_20260713.png` | 1 | 1,362 | 574 | 95.0 |
| evidence_23 | `customer_export_console_20260618.png` | 1 | 1,388 | 667 | 42.2 |
| evidence_28 | `support_ticket_console_20260524.png` | 1 | 1,376 | 553 | 48.0 |
| evidence_32 | `backup_restore_console_20260429.png` | 1 | 1,362 | 780 | 21.7 |
| evidence_37 | `security_audit_explorer_20260905.png` | 1 | 1,388 | 820 | 47.9 |
| evidence_42 | `deleted_account_reference_20260310.png` | 1 | 1,388 | 605 | 93.4 |
| evidence_46 | `object_storage_browser_20260213.png` | 1 | 1,362 | 861 | 39.7 |
| evidence_60 | `marketing_profile_console.png` | 1 | 1,388 | 552 | 110.6 |

Each call sent one image (about 1,120 tokens at the `high` resolution setting), the instructions and the JSON schema, and received the transcription as JSON.

## What is not counted

- **Failed requests.** During extraction 7 requests returned a temporary error (5 HTTP 503 "high demand" and 2 HTTP 429 rate-limit replies, from the console log). Each was retried and none produced an answer, so no tokens were recorded for them.
- **A key check.** One small text-only call (17 input and 58 output tokens) with `python code/vision/hello.py` confirmed the API key worked. It is not part of the pipeline.
- **The AI coding assistant** used while building the solution (GitHub Copilot with a Claude model). It is not part of the shipped system, and its token usage is not available to the project.

## Token efficiency

- **Record and replay.** Each answer is stored under the SHA-256 of the image, the prompt version and the schema version. A rerun of the pipeline costs **0 tokens**, and so does every test.
- **One call per image**, with a strict JSON schema so no answer needs parsing heuristics, and at most one repair call.
- **Low thinking level and exact transcription**, so the output is only the transcription.
- **The model is used only where rules cannot work.** Identity, linking, state, policy and ordering are deterministic.

## Reproduce

```bash
python code/main.py                               # the final run: 0 live model calls
python code/vision/extract.py --refresh           # re-record the screenshots (about the same cost again)
python code/evaluation/usage_report.py            # regenerate this file from the recordings
```
