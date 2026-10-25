# HackerRank Orchestrate - October 2026

## Ghost Data Still Exists

Build an AI agent that audits whether a user's personal data was actually deleted.

A deletion workflow may report **Complete** while data still exists in databases, logs, support attachments, exports, search indexes, archives, or backups. Sync and restore processes may also bring deleted data back.

For each request, the agent must first determine whether deletion was actually requested. It then returns `COMPLETE`, `INCOMPLETE`, or `NOT_APPLICABLE`, reports any remaining data or recreation risk, and produces the ordered remediation and verification steps required to finish an authorized deletion safely.

Read [`problem_statement.md`](./problem_statement.md) for the complete challenge contract.

Documentation for this solution (architecture, how it works, how to use it, testing, limitations) is in the [project wiki](https://github.com/whvod/hackathon-october-2026/wiki).

---

## Quick Start

**Requirements:** Python 3.10 or newer (tested on 3.10, 3.11, 3.12, 3.13 and 3.14) and one package, `pypdf`, which reads the four PDF evidence files. Without it the program still runs, but the PDFs are left unread and a few answers change.

```bash
pip install -r requirements.txt
python code/main.py        # on macOS/Linux: python3 code/main.py
```

`code/main.py` reads the challenge's `dataset/` folder and writes `output.csv` in the repository root: 518 rows, in a few seconds, with no network access and no API key. It is deterministic: two runs, or runs on different Python versions, write the same bytes. `dataset/` is not part of `code.zip`, so put the challenge's `dataset/` folder next to `code/` before running.

`python code/main.py --split sample` answers the 32 public samples instead (it writes `output.sample.csv`), and `python code/evaluation/main.py` scores that against their known answers.

The blank template at `dataset/output.csv` is provided as a reference. The file for submission is the root-level `output.csv`.

### Regression tests and run-over-run telemetry

```bash
python -m unittest discover -s code/tests -v   # tests, score floors, and telemetry dashboard
python code/evaluation/main.py                 # score the sample split against dataset/sample_output.csv
python code/evaluation/coverage.py             # which gold steps and cases the evidence loader can reach by content
python code/evaluation/diff.py                 # per-case missing, extra and mis-cited steps against the sample gold
python code/evaluation/telemetry.py -n 5       # re-print the last 5 recorded runs without re-running anything
python code/evaluation/custom_cases.py --detail  # the hand-written evaluation cases, expected and actual steps
python code/evaluation/mutation_check.py       # inject faults into the code and show which custom cases notice
python code/evaluation/evaluation_report.py    # refresh the generated tables in evaluation_report.md (--check to verify)
python code/evaluation/usage_report.py         # refresh usage_report.md from the recordings (--check to verify)
```

Every test run runs `main.py` on both splits and appends one record to `code/evaluation/history.jsonl` (git-ignored). The tests need the dataset next to `code/`. The ones that exercise the Google SDK against a mock server are skipped unless `requirements-live.txt` is installed, so the suite is green with only the Quick Start's `pypdf`. The dashboard printed at the end shows the last runs side by side: sample-split metrics, evidence-loader coverage, unlabeled eval-split drift (status counts, total steps, rows changed since the previous run), and which sample cases newly broke or got fixed. Label a run with `REGRESSION_NOTE="what changed"`. Raise the minimum scores in `code/evaluation/baseline.json` (answer quality) and `code/evaluation/coverage_baseline.json` (loader coverage) as the solution improves; dropping below them fails the tests.

### Evaluation reports

`code/evaluation/evaluation_report.md` and `code/evaluation/usage_report.md` are the required reports. Code keeps both current, so their numbers cannot drift from what the solution does:

- `evaluation_report.md` is hand-written prose around tables that `evaluation_report.py` renders from a fresh run: sample scores with their counts, the sample cases that are not exact, the distribution and contract checks on the 518 answers, loader coverage, the custom cases, and fault injection. A test fails when the committed file is stale.
- `custom_cases.py` holds the additional evaluation cases: tiny datasets in the real evidence formats (SQL snapshots, replica dumps, JSON bundles, service logs) whose expected steps were derived by hand from the contract, not from the solution's output.
- `mutation_check.py` breaks one expression of the pipeline at a time, in a throwaway copy, and shows which custom cases notice, so a passing case is known to have teeth.
- `usage_report.md` is rebuilt from the vision recordings by `usage_report.py`: the final run makes no live model call, and the report states the recorded tokens and cost of the 11 screenshot readings behind `output.csv`.

### Evidence loader

`code/evidence/` turns the SQL, JSON, log, text, PDF and screenshot evidence into one record type (`Observation`: file, system, resource, data category, normalized state, observation time, identifier tokens). PDFs are read through their text layer (`pypdf`, an optional dependency): a document names the records it concerns by resource id or by a catalog label such as a statement number, and the identifiers printed in it attach to those records. Screenshots are loaded from a vision model's recorded transcription (see "Reading the screenshots" below). `linking.py` attributes resources to a subject by exact identifier match and shared resource ids. `coverage.py` checks, for every sample gold step that cites evidence, that the cited resource is surfaced from the cited file in the state the step claims, and reports which resources and cases are reachable by content (`--detail` for every step, `--basis file` for the strict file-capture-time rule).

### Audit pipeline

`code/pipeline.py` runs every request through `code/audit/`. No step of the pipeline calls a language model when it runs; the only model use is the one-time, recorded reading of the screenshots described below.

1. `classify.py`: rules decide whether the text asks for deletion, or asks for one to be verified or finished. Explicit refusals ("do not close the account", "ne supprimez pas", "삭제하지 마세요") are removed first, in every language it reads. Nothing is authorized by default, so a request in a language it does not read (Hindi, say) is not a deletion request; none in the dataset is.
2. Identity and linking find the person's records. A record last seen before `requested_at` belongs to an earlier story and is ignored.
3. `state.py`: the newest event of each copy of a record (primary, read, failover, reporting and regional replicas); a record survives while any copy does. A snapshot that merely lacks a record counts as a deletion only when the file also lists the person's other records, or the same series of dumps listed it earlier.
4. `rules.py` and `plan.py` apply `deletion_rules.csv`: findings, remediation and verification, ordered by phase, then the operation table order, then system and resource. The audit is COMPLETE when no violation is found. A completed audit cites the evidence that proves each state; for absence it prefers an explicit not-found, then a file about the person, then a dump covering several copies, then the newest.
5. `accounts.py`: an account that never appears next to an identifier is attributed by matching the workflow's report to the deletion worker's activity row (just before `reported_at`, agreeing result, elimination across every request in both files). It assigns only when exactly one account is left. This is an inference, not a content link. The same method names the anonymized analytics record of a **completed** audit (an anonymized record has no identifier left to match), and only when a file captured by `audit_at` shows it anonymized, so a guess never changes a status or adds a step that cannot cite a file. Applied to incomplete audits it invented records, so it is not (`evaluation/analytics_recovery_experiment.py` shows this).

Known gaps: the legal register PDF names no record, so nothing is bound from it; an anonymized analytics record is tied to a person only by the timing inference above, and ambiguous ones are left out rather than guessed; some accounts stay ambiguous and are left out too; the marketing screenshot shows a different person than the data catalog links it to (see "Assumptions to review" below).

### Reading the screenshots (vision model)

The eleven screenshots are application consoles (a customer record, a backup list, a connector, an audit log, ...). A vision model reads each one **once** and the pipeline **replays** what it said, so `python code/main.py` needs no API key, costs nothing and gives the same answer every time. The recordings are committed in `code/vision/cache/` (about 45 KB, transcriptions only) and ship in `code.zip`, so a clean run needs neither a key nor the SDK. The model only transcribes what is visible into a fixed JSON schema; every decision about ownership, state and policy stays in deterministic code.

Only needed to record new readings:

1. Create a free API key at <https://aistudio.google.com/apikey> (Google AI Studio).
2. Put it in an uncommitted `.env` file in the repository root: `GEMINI_API_KEY=your-key`. Never put it in code, chat or the log; `.env` is git-ignored.
3. `pip install -r requirements-live.txt`

```bash
python code/vision/hello.py              # the smallest possible model call, to see request, answer and token counts
python code/vision/extract.py --dry-run  # what would be sent; sends nothing
python code/vision/extract.py            # read every screenshot that has no recording and record the answer
python code/vision/review.py             # transcription, resulting observations and review notes, to check against the image
```

If no key is found, the message names the `.env` path it looked at and any variable that is a near miss of `GEMINI_API_KEY` (for example `GEMENI_API_KEY`); it never prints a value. The loader also accepts a file saved with a byte-order mark or as UTF-16 (what Notepad and PowerShell's `>` produce) and `export GEMINI_API_KEY=...` lines. A `503 ... high demand` reply is Google being temporarily overloaded, not a problem with your setup: run the command again (`extract.py` retries such replies by itself).

| File | Role |
|---|---|
| `vision/schema.py` | the JSON Schema the model must follow, and the validator that rejects anything else |
| `vision/prompt.py` | the instructions; bump `PROMPT_VERSION` when they change |
| `vision/client.py` | the only provider-specific code: temperature 0, seed 0, low thinking (the lowest `gemini-3.8-flash` supports), high image resolution, `store=False`, errors sorted into temporary and permanent, key scrubbed from messages |
| `vision/cache.py` | the recordings in `vision/cache/`, keyed by the image's SHA-256, the prompt version and the schema version; each keeps the raw answer and its token usage |
| `vision/extract.py` | one repair retry when an answer fails validation; temporary failures retried with backoff that honours `Retry-After` |
| `evidence/screensrc.py` | transcription to observations: only records the activity stream's LINK rows anchor are observed (decoy rows are ignored), a record takes identifiers only from the parts of the screen that name it, and state follows what the screen shows |

Assumptions to review: an archive that lists the person's data with no restore-block marker is treated as restorable. A screenshot that shows different contact details than its LINK row claims is flagged by `review.py` rather than discarded: the catalog link decides who owns the record and the screen decides what state it is in. This happens once (`marketing_001`, `case_63`: the console shows another person, the catalog says Kwame Mensah, and the workflow itself reports `NOT_STARTED`, so the case is INCOMPLETE either way). When two files show the same retained audit record (`audit_record_003`, `case_45`: a PDF at 06:30 and a screenshot at 07:00), the newest is cited.

The recorded run (11 screenshots, `gemini-3.8-flash`, every answer valid on the first try): 15,140 input and 7,216 output tokens, about $0.04 at list price. On the free tier, several requests got 503 "high demand" replies, and two got a 429 that claimed a 20-requests-per-day limit and a wait of over nine hours; the 60-second backoff retry succeeded every time, so treat Google's retry hint with caution and rely on the backoff.

Privacy and cost: only the screenshots are sent (all data is fictional) and `store=False` asks the provider to keep nothing. Google's free tier may use content to improve its products; the paid tier does not. Google documents 1,120 input tokens for an image at the `high` setting; with the instructions, the schema and the transcription that comes back, expect a few thousand tokens per screenshot, so all eleven cost a few cents at list price. `evaluation/usage_report.md` reports the recorded usage.


## Dataset

All participant-facing files are in `dataset/`:

| File | Contents |
| --- | --- |
| `deletion_requests.csv` | 518 requests |
| `sample_deletion_requests.csv` | 32 sample requests |
| `sample_output.csv` | Correct sample answers |
| `user_identities.csv` | Current user identities |
| `user_audit_log.csv` | Historical identity changes |
| `system_activity.csv` | Activity across services and data processes |
| `deletion_rules.csv` | Required treatment for each data category |
| `evidence_files.csv` | Manifest of supplied evidence files |
| `output.csv` | Blank output template |

Evidence is stored under `dataset/evidence/` and may include PDFs, images, logs, JSON, plain text, or SQL snapshot exports. SQL captures may contain a primary database, regional replicas, a reporting replica, or a failover replica so replication drift can be investigated directly. The `.sql` files are readable as text and executable with SQLite.

Only `deletion_requests.csv` requires answers. The other files provide evidence and context.

---

## Output

Create `output.csv` with these columns in this exact order:

```text
case_id,deletion_status,steps_json
```

Produce exactly one row per request. `deletion_status` is `COMPLETE`, `INCOMPLETE`, or `NOT_APPLICABLE`. `steps_json` is an ordered JSON array containing findings, remediation actions, and verification checks. Use an empty array (`[]`) for `NOT_APPLICABLE`. Evidence references may be a `file_id`, `activity_id`, or `audit_id`. Determine the resource state at `audit_at` from the available evidence; reported workflow statuses and operation results are claims. Use `dataset/sample_output.csv` as the format reference.

The final file must contain 518 data rows sorted by `case_id` (plus the header row). The grader parses `steps_json` as JSON, so object-key order and whitespace do not matter; array order does. Order findings, remediation, and verification in that phase order. Within a phase, follow the operation order in the problem statement, then sort by `system_id` and `resource_id`.

---

## Evaluation

`output.csv` will be compared with hidden canonical answers. Scoring considers:

- deletion assessment accuracy;
- current and historical identity resolution;
- discovery of remaining data and recreation risks;
- correct policy application and evidence references; and
- completeness and ordering of remediation and verification steps.

Your `code.zip` must include:

```text
code/evaluation/evaluation_report.md
code/evaluation/usage_report.md
```

- `evaluation_report.md` must cover case, row, field, and sequence accuracy, at least three additional evaluation cases created by you, failures found, and improvements made. **This solution's report is [`code/evaluation/evaluation_report.md`](./code/evaluation/evaluation_report.md).**
- `usage_report.md` must cover the final full-dataset run, including model providers and names, model calls, input and output tokens, total and average tokens per request, and estimated total and per-request cost. Include per-model and overall totals when using multiple models. **This solution's report is [`code/evaluation/usage_report.md`](./code/evaluation/usage_report.md).**

**Important:** Place `evaluation_report.md` and `usage_report.md` inside `code/evaluation/` (matching `code/evaluation/main.py` in this starter layout), write your complete evaluation metrics, custom evaluation test cases, and token/cost breakdowns directly inside those Markdown files, and keep prompts in source code or Markdown files. Automated code evaluation ignores raw data files (`.csv`, `.tsv`, `.json`, `.jsonl`, `.sql`, `.log`), so content stored only in those formats will not be visible to the code judge or AI interviewer.

---

## Chat Transcript

This repository includes [`AGENTS.md`](./AGENTS.md), which instructs compatible AI coding tools to append conversation summaries to `log.txt` in the repository root:

| Platform | Path |
| --- | --- |
| macOS / Linux | `<repo root>/log.txt` |
| Windows | `<repo root>\log.txt` |

- Always launch your AI coding agent from the repository root (or explicitly ask it to read `./AGENTS.md` first) so every turn is logged to `log.txt` with the required `User Prompt`, `Agent Response Summary`, `Actions`, and `Context` sections.
- Upload `log.txt` directly as your `chat_transcript` submission on HackerRank.
- Do not include API keys, tokens, credentials, or secrets in prompts, code, configuration, or `log.txt`.

---

## Packaging `code.zip` and Submission

| Item | Description |
| --- | --- |
| `code.zip` | Runnable solution, prompts, configuration, `README.md`, and `evaluation/` reports |
| `output.csv` | One answer row for each of the 518 requests in `dataset/deletion_requests.csv` |
| `chat_transcript` | The root `log.txt` file generated by your coding agent |
| AI interview | Live explanation of your architecture, approach, and evaluation |

You may use any programming language, model, framework, or retrieval approach. Include clear setup and execution instructions in `README.md` inside `code.zip`.

**For this solution, build `code.zip` with `python code/package.py --verify`.** It packs `README.md`, `requirements.txt`, `requirements-live.txt` and everything under `code/` (including the screenshot recordings in `code/vision/cache/`, which the run replays) and leaves out the dataset, caches, run history, any `.env`, and archives. Entries use forward slashes so the file extracts the same everywhere (Windows PowerShell 5.1's `Compress-Archive` writes backslashes). `--verify` then extracts the archive next to a copy of the dataset, runs `python code/main.py` with no API key, and checks that the result equals `output.csv` byte for byte; `--tests` also runs the extracted copy's own unit tests, as a reviewer who unzips it would. The generic commands below drop `requirements.txt`, which the Quick Start installs from.

**Agent trace (GitHub Copilot).** After quitting the app, run `python code/stage_trace.py --zip`. It copies this repository's Copilot session files into `agent-trace/copilot/`, replaces every API key found in the copies (the values in `.env` and the environment, and anything key-shaped) with a same-length marker, never copies config or credential files, refuses to finish if anything credential-like is left, and writes `agent-trace.zip`. The originals are never changed. `agent-trace/` and `agent-trace.zip` are git-ignored.

To package `code.zip` from the repository root without bundling the dataset:

**macOS / Linux:**

```bash
zip -r code.zip README.md code -x "*/__pycache__/*" "*/.venv/*" "*/venv/*" "*/node_modules/*" "*/.git/*" "*/.DS_Store"
```

**Windows (PowerShell):**

```powershell
Compress-Archive -Path README.md, code -DestinationPath code.zip -Force
```

When packaging `code.zip`:

- Keep your evaluation reports in `code/evaluation/` so they are bundled automatically with `code` (or add `evaluation` to the archive command above if you placed them in a top-level `evaluation/` directory).
- Do **not** include `dataset/`, virtual environments (`.venv`, `venv`, `node_modules`), or build caches (`__pycache__`). On Windows, keep `.venv` at the repository root (outside `code/`) and remove any `code/__pycache__` folders before running `Compress-Archive`.
- Do **not** include nested archives (`.zip`, `.tar`, `.gz`, `.tgz`, `.7z`, `.rar`) inside `code.zip` — submissions containing nested archive files will be rejected.

Before submitting, confirm that:

- `output.csv` has the exact header `case_id,deletion_status,steps_json` and contains all 518 data rows sorted by `case_id`;
- every `steps_json` value is a valid JSON array with consecutive step numbers starting at `1`;
- findings cite valid evidence IDs, and `COMPLETE` verification steps cite evidence proving the current state;
- proposed remediation and future verification steps use an empty `evidence_id` (`""`);
- `code.zip` includes your runnable code, `README.md`, `code/evaluation/evaluation_report.md`, and `code/evaluation/usage_report.md`;
- `log.txt` follows the `AGENTS.md` turn format and is uploaded to the `chat_transcript` slot; and
- no API keys, credentials, real personal data, or sensitive configuration values are included.
