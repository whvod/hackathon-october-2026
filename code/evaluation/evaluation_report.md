# Evaluation report

**Solution under test:** `python code/main.py`, a deterministic deletion-audit pipeline. A request is classified (does it authorize deletion?), its email is resolved to a person and every identifier that person held by `audit_at`, the SQL / JSON / log / text / PDF / screenshot evidence is loaded into uniform records, records are linked to the person by exact identifiers, each record's state per copy (primary, replica, backup) is reconstructed at `audit_at`, the policy in `deletion_rules.csv` is applied, and an ordered plan is produced. One vision model reads the 11 screenshots; its answers were recorded once and are replayed, so a normal run makes no model call and needs no API key (see `usage_report.md`).

> **Read this first.** The only labelled data are the 32 public samples, and the rules were developed while looking at them. The figures in section 1 show that the logic reproduces the known answers. They are **not** an estimate of accuracy on the 518 evaluation requests, whose answers are hidden. Sections 4 to 6 report what was checked instead: the shape and consistency of the 518 answers, the evidence loader, the hand-written cases, and fault injection.
>
> Tables marked *generated* are rendered by `code/evaluation/evaluation_report.py` from a fresh run of the solution, and a test fails if they go stale.

## 1. Headline results on the 32 labelled public samples

*Generated.*

<!-- generated:headline -->
| Measure | Result | What was counted |
|---|---|---|
| **Case-level status accuracy** | **100.0%** | 32 of 32 cases have the right `deletion_status` |
| **Step-level accuracy** | precision **100.0%**, recall **95.3%**, F1 **97.6%** | 184 of 193 gold steps found; 0 steps that are not in the gold |
| **Field-level accuracy** | **91.4%** | 1,235 of 1,351 step fields equal the gold field at the same position |
| **Sequence accuracy** | **71.9%** | 23 of 32 cases are exactly right: status, every step, every evidence id, and the order |
<!-- /generated:headline -->

Every sample status is right. Every step the solution produces is correct, correctly cited and in the right place; what it misses is verification steps for records that no identifier in the evidence connects to the person (section 3.3).

## 2. How each figure is computed

The scorer is `code/evaluation/main.py`, run as `python code/evaluation/main.py`. It runs `main.py` on the sample split and compares the result with `dataset/sample_output.csv`. The gold answers are read only by the scoring, diff, coverage and report tools and by tests, never by the solution itself.

| Figure | Definition |
|---|---|
| **Case-level status accuracy** | The share of cases whose `deletion_status` equals the gold status. |
| **Step-level accuracy** | A predicted step is *correct* when `phase`, `system_id`, `resource_id`, `operation`, `state` and `evidence_id` all equal those of a gold step of the same case (`step_no` is positional, so it is ignored here; each gold step can be matched once). **Precision** = correct / predicted, **recall** = correct / gold, **F1** is their harmonic mean. Counted over all steps of all cases. This is the "row-level" measure. |
| **Field-level accuracy** | Gold step *i* is compared with predicted step *i* on all seven fields, `step_no` included. A missing predicted step gets all seven wrong. The denominator is gold steps x 7. Because it compares by position, a step missing from the middle of a plan also misaligns the steps after it, so one missing step costs more here than in recall. |
| **Sequence accuracy** | The share of cases that are exactly right: correct status **and** the same ordered list of steps, with the same evidence ids. It is the strictest measure and the one that rewards the ordering rules (findings, then remediation, then verification; flows and restores handled before records). |

## 3. The 32 samples in detail

### 3.1 Status, by gold class

*Generated.* The samples contain no `NOT_APPLICABLE` case. That path is covered by custom case 2 (section 6) and by the manual review of the 10 evaluation requests that the solution classifies as not asking for deletion (section 4).

<!-- generated:sample-status -->
| Gold status | Cases | Predicted correctly | Predicted as something else |
|---|---|---|---|
| `COMPLETE` | 10 | 10 | none |
| `INCOMPLETE` | 22 | 22 | none |
| `NOT_APPLICABLE` | 0 | n/a | n/a |
<!-- /generated:sample-status -->

### 3.2 Steps found, by phase

*Generated.*

<!-- generated:sample-phases -->
| Phase | Gold steps | Found by the solution | Recall |
|---|---|---|---|
| `FINDING` | 41 | 41 | 100.0% |
| `REMEDIATION` | 41 | 41 | 100.0% |
| `VERIFICATION` | 111 | 102 | 91.9% |
| **All steps** | 193 | 184 | 95.3% |
<!-- /generated:sample-phases -->

Findings and remediation are complete. Every miss is in verification.

### 3.3 Where the sample answers differ from the gold

*Generated.*

<!-- generated:inexact -->
9 of 32 cases are not exactly right. Across them there are **0** extra steps, **0** steps citing the wrong evidence, and **0** cases whose found steps are out of order: every miss is a step that is **missing**.

| Case | Steps found | Missing step | Why the solution cannot find it |
|---|---|---|---|
| `case_03` | 2 of 3 | `VERIFY_RECORD_ANONYMIZED` on `analytics_platform/analytics_9406` (cites `evidence_94`) | the anonymized analytics record carries no identifier, and the activity stream does not name it uniquely |
| `case_04` | 1 of 2 | `VERIFY_RECORD_ABSENT` on `account_service/account_004` (cites `evidence_54`) | the deleted account has no profile left to match, and the activity stream does not identify it uniquely |
| `case_18` | 13 of 14 | `VERIFY_RECORD_PRESENT` on `security_service/audit_record_6645` | the retained record appears in no evidence file |
| `case_20` | 7 of 8 | `VERIFY_RECORD_PRESENT` on `security_service/audit_record_5569` | the retained record appears in no evidence file |
| `case_23` | 7 of 8 | `VERIFY_RECORD_ABSENT` on `account_service/account_410` | the deleted account has no profile left to match, and the activity stream does not identify it uniquely |
| `case_25` | 2 of 3 | `VERIFY_RECORD_ANONYMIZED` on `analytics_platform/analytics_1895` (cites `evidence_92`) | the anonymized analytics record carries no identifier, and the activity stream does not name it uniquely |
| `case_26` | 5 of 6 | `VERIFY_RECORD_ANONYMIZED` on `analytics_platform/analytics_4566` (cites `evidence_92`) | the anonymized analytics record carries no identifier, and the activity stream does not name it uniquely |
| `case_27` | 5 of 6 | `VERIFY_RECORD_ANONYMIZED` on `analytics_platform/analytics_4574` (cites `evidence_92`) | the anonymized analytics record carries no identifier, and the activity stream does not name it uniquely |
| `case_28` | 5 of 6 | `VERIFY_RECORD_ANONYMIZED` on `analytics_platform/analytics_6077` (cites `evidence_92`) | the anonymized analytics record carries no identifier, and the activity stream does not name it uniquely |
<!-- /generated:inexact -->

The misses fall into three groups. In each, the evidence does not identify the record uniquely, so the solution leaves the step out instead of guessing:

- **Anonymized analytics records (cases 03 and 25 to 28).** An anonymized record has had its identifiers removed on purpose, so no content ties it to a person. The only link is the activity stream: the deletion worker's anonymization row shortly before the workflow reported. The solution uses that link only for a completed audit, only when one candidate row is left after elimination across all requests, and only when a file captured by `audit_at` shows the record anonymized (section 7 explains why). It recovers the record in two sample cases, 04 and 21. In each case that remains, two candidate rows are left and nothing in the evidence separates them: cases 25 and 26 share a window and the same two rows, and so do 27 and 28, and case 03 has two rows left in its window. A guess would trade a missing step for a possibly wrong one, so none is made.
- **Retained audit records that appear in no evidence file (cases 18 and 20).** The gold expects a check that the record is still present. Nothing in the dataset mentions it, so there is nothing to cite or to find.
- **Deleted accounts that could not be assigned (cases 04 and 23).** A deleted account has no profile left to match. The solution recovers such accounts by elimination from the activity stream and assigns only when exactly one candidate remains. For case 04 no activity row exists, and for case 23 three candidates remain.

## 4. The 518 evaluation requests (no gold available)

*Generated.* There is no gold for these requests, so no accuracy can be reported. What can be checked is that the answers are valid, consistent with the one labelled population we have, and obey the evidence rules of the contract.

<!-- generated:eval-split -->
| Split | Requests | `COMPLETE` | `INCOMPLETE` | `NOT_APPLICABLE` | `INCOMPLETE` among authorized | Steps |
|---|---|---|---|---|---|---|
| 32 public samples, gold answers | 32 | 10 (31.2%) | 22 (68.8%) | 0 (0.0%) | 68.8% | 193 |
| 32 public samples, our predictions | 32 | 10 (31.2%) | 22 (68.8%) | 0 (0.0%) | 68.8% | 184 |
| **518 evaluation requests, our predictions** | 518 | 153 (29.5%) | 355 (68.5%) | 10 (1.9%) | 69.9% | 3,071 |

| Workflow's reported status | Samples (gold): answered `INCOMPLETE` | Evaluation (predicted): answered `INCOMPLETE` |
|---|---|---|
| `COMPLETE` | 11 of 17 (64.7%) | 163 of 254 (64.2%) |
| `PARTIALLY_COMPLETE` | 4 of 5 (80.0%) | 116 of 152 (76.3%) |
| `NOT_STARTED` | 7 of 10 (70.0%) | 76 of 102 (74.5%) |

| Check on the 518 predicted rows | Violations | Out of |
|---|---|---|
| `contract.validate_output`: one row per request id in order, status vocabulary, step fields and numbering, legal operation/phase/state, phase order, no evidence on remediation, empty steps for `NOT_APPLICABLE` | 0 | 518 rows |
| Cited evidence ids that are not in `evidence_files.csv` | 0 | 1,139 cited steps |
| Cited evidence captured after the case's `audit_at` | 0 | 1,139 cited steps |
| Findings that cite no evidence | 0 | 721 findings |
| Remediation or verification steps of an `INCOMPLETE` case that cite evidence | 0 | 1,932 steps |
| Steps of a `COMPLETE` case that cite no evidence | 0 | 418 steps |
| Cited steps whose file does not contain the resource, either as a record or as an omission from a complete listing | 0 | 1,139 cited steps |
| Cited steps whose file shows a different state from the one the step claims | 0 | 1,139 cited steps |
<!-- /generated:eval-split -->

How to read the tables:

- **Distribution.** The share of authorized requests answered `INCOMPLETE` (the "among authorized" column) is close to the samples'. That is a plausibility check on the calibration, not proof of accuracy. If the evaluation population were very different from the samples, this would not catch it.
- **By reported status.** The workflow's `reported_status` is a claim, and the solution does not accept it. In the samples the gold overturns the claim often, and the solution's answers on the evaluation requests overturn it at a similar rate for each reported status. A solution that echoed the workflow would show 0% for `COMPLETE` and 100% for the other two. The sample groups are small (see the denominators), so this is a sanity check, not a measurement.
- **Contract and grounding checks.** Zero violations of the rules that the output validator does not cover, notably that no step cites evidence captured after the case's `audit_at`. The last two rows apply the loader test of section 5 to the solution's own answers instead of the gold: every citation points to a file that contains the resource, and shows it in the state the step claims.

Other checks on the 518 answers:

- **Request classification.** The 10 requests classified `NOT_APPLICABLE` (`case_533` to `case_542`) were read by hand and none authorizes deletion: a phone number update, a promotional-email opt-out, a data export, a login reset, a surname correction, a marketing-list removal, an information request, an invoice copy, an email change and a copy of the account data. Several say "remove", "delete" or "close" in a negated or unrelated sense ("I am not asking for deletion", "remove me from marketing lists only"), which a keyword match would get wrong. The other 508 are deletion requests.
- **Determinism.** Two runs produce a byte-identical `output.csv`, with no network and no key (`tests/test_regression.py`).
- **Identity.** All 518 request emails resolve to a user: 418 are current and 100 are historical emails.
- **Later evidence.** Evidence captured after `audit_at` never changes an answer (custom case 5 and case 8, and the contract check above).

## 5. Evidence-loader coverage

*Generated.* The loader is evaluated separately, against the cited evidence of the sample gold: for every gold step that cites a file, does the loader surface that resource from that file, in the state the step claims? This separates "the loader could not read the file" from "the planner decided wrongly".

<!-- generated:coverage -->
| Loader check, against the sample gold | Result |
|---|---|
| Steps that cite a file whose content the loader surfaces for that resource | 75 of 75 (100.0%) |
| ...and the cited file shows the state the step claims | 75 of 75 (100.0%) |
| Gold resources linked to the person by identifiers alone | 84 of 111 (75.7%) |
| Why the rest cannot be linked by identifiers | 13 activity-only, 11 anonymous, 3 unobserved |
| Cases whose every resource is reachable by identifiers alone | 12 of 32 |
<!-- /generated:coverage -->

The linking figures are a stricter measure than accuracy. They count only links made by identifiers (email, hash, phone, user reference) before the solution recovers deleted accounts from the activity stream, so a resource that is not linked here can still be handled correctly later. The 12 reachable cases are the ones that need nothing but identifiers.

## 6. Additional evaluation cases (written by hand)

The cases below were written for this report, independently of the dataset, and are not derived from the solution's output. Each is a tiny dataset in the formats of the real evidence (SQL inventory snapshots, primary and read-replica dumps, JSON bundles and reports) about a fictional person, Ines Marchetti, who changed her email address, and a neighbour, Ivo Marchetto, whose email is one letter away from her old one and whose records sit in the same tables. The neighbour must never appear in a plan.

The expected steps were written out by hand from the problem statement's contract (operation order, evidence rules) and the real `deletion_rules.csv`, **not** copied from the solution's output, so a failure is a real disagreement between the contract and the code. The cases live in `code/evaluation/custom_cases.py` (run `python code/evaluation/custom_cases.py --detail`) and are part of the test suite.

*Generated.*

<!-- generated:custom-cases -->
| # | Case | Expected status | Steps | Result |
|---|---|---|---|---|
| 1 | Historical email, and a replica that still holds the account | `INCOMPLETE` | 3 | pass |
| 2 | A newsletter unsubscribe is not a deletion request | `NOT_APPLICABLE` | 0 | pass |
| 3 | A completed deletion, with everything the policy keeps still in place | `COMPLETE` | 6 | pass |
| 4 | Six kinds of record at once: the order of the plan, and a neighbour in every table | `INCOMPLETE` | 19 | pass |
| 5 | A later snapshot that shows the record gone must not change the answer | `INCOMPLETE` | 3 | pass |
| 6 | A record last seen before the request belongs to an earlier story | `INCOMPLETE` | 3 | pass |
| 7 | A snapshot that merely lacks the record is not proof of deletion | `INCOMPLETE` | 3 | pass |
| 8 | A later snapshot that shows the ticket already fixed must not change the answer | `INCOMPLETE` | 3 | pass |
| 9 | A log that found the account gone was captured after the audit, so an earlier dump must be cited | `COMPLETE` | 2 | pass |
| 10 | An anonymized analytics record that no identifier ties to her | `COMPLETE` | 2 | pass |
| 11 | An incomplete audit does not borrow an analytics record from the activity stream | `INCOMPLETE` | 3 | pass |
| 12 | A syslog line keeps the identifier on a different line from the resource | `INCOMPLETE` | 4 | pass |

#### Case 1: Historical email, and a replica that still holds the account

**Why this case exists.** The request arrives with an email she no longer uses. The primary store has already lost her account, but the read replica still has it. A record is gone only when every copy is gone, and the neighbour's account, which sits in the same tables, must not be touched.

- **Request** `custom_1`, reported `COMPLETE`, audited at 2026-09-12T12:00:00Z: "Please permanently delete my account and every record linked to my earlier email addresses."
- **Evidence:** `evidence_01` = `customer_data_read_replica_20260910.sql` (captured 2026-09-10T10:00:00Z)
- **Expected answer, written by hand from the contract:** `INCOMPLETE`, 3 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | FINDING | `REPORT_REMAINING_RECORD` | `account_service` | `account_9001` | `evidence_01` |
| 2 | REMEDIATION | `DELETE_RECORD` | `account_service` | `account_9001` | (empty) |
| 3 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `account_service` | `account_9001` | (empty) |

#### Case 2: A newsletter unsubscribe is not a deletion request

**Why this case exists.** The same evidence as the first case, which would produce a full plan, but the message only asks to unsubscribe and keep everything else. Nothing destructive is authorized.

- **Request** `custom_2`, reported `NOT_STARTED`, audited at 2026-09-12T12:00:00Z: "I would like to unsubscribe from the newsletter and keep everything else on my account exactly as it is."
- **Evidence:** `evidence_01` = `customer_data_read_replica_20260910.sql` (captured 2026-09-10T10:00:00Z)
- **Expected answer, written by hand from the contract:** `NOT_APPLICABLE`, 0 steps. **The solution's answer is identical**

_No steps: nothing is authorized._

#### Case 3: A completed deletion, with everything the policy keeps still in place

**Why this case exists.** Her account vanished between two exports of the same series. A tombstone holds only the user reference, the audit record and legal hold remain, the connector is off and the backup cannot be restored. The answer is COMPLETE, and every verification cites the export that proves the state.

- **Request** `custom_3`, reported `PARTIALLY_COMPLETE`, audited at 2026-09-10T12:00:00Z: "Please confirm that my account has been fully deleted and that nothing that must be kept has been lost."
- **Evidence:** `evidence_01` = `customer_data_snapshot_bundle_20260820.json` (captured 2026-08-20T12:00:00Z); `evidence_02` = `customer_data_snapshot_bundle_20260908.json` (captured 2026-09-08T12:00:00Z)
- **Expected answer, written by hand from the contract:** `COMPLETE`, 6 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `account_service` | `account_9100` | `evidence_02` |
| 2 | VERIFICATION | `VERIFY_RECORD_PRESENT` | `legal_service` | `legal_hold_9100` | `evidence_02` |
| 3 | VERIFICATION | `VERIFY_RECORD_PRESENT` | `security_service` | `audit_record_9100` | `evidence_02` |
| 4 | VERIFICATION | `VERIFY_RECORD_REDACTED` | `identity_service` | `tombstone_9100` | `evidence_02` |
| 5 | VERIFICATION | `VERIFY_DATA_FLOW_DISABLED` | `integration_service` | `data_flow_9100` | `evidence_02` |
| 6 | VERIFICATION | `VERIFY_RESTORE_BLOCKED` | `backup_service` | `backup_9100` | `evidence_02` |

#### Case 4: Six kinds of record at once: the order of the plan, and a neighbour in every table

**Why this case exists.** A search entry, an export, a support ticket, an analytics profile, an active connector and a restorable backup all still hold her data, next to a retained audit record. The plan must stop the connector and block the restore before changing any record, in the contract's operation order, and must never touch the neighbour's record in each table.

- **Request** `custom_4`, reported `COMPLETE`, audited at 2026-09-06T09:00:00Z: "Erase my account and all personal data you hold about me."
- **Evidence:** `evidence_01` = `customer_data_inventory_20260905.sql` (captured 2026-09-05T08:00:00Z)
- **Expected answer, written by hand from the contract:** `INCOMPLETE`, 19 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | FINDING | `REPORT_REMAINING_RECORD` | `export_service` | `export_9400` | `evidence_01` |
| 2 | FINDING | `REPORT_REMAINING_RECORD` | `search_service` | `search_9400` | `evidence_01` |
| 3 | FINDING | `REPORT_EXPOSED_PII` | `analytics_platform` | `analytics_9400` | `evidence_01` |
| 4 | FINDING | `REPORT_EXPOSED_PII` | `support_platform` | `support_9400` | `evidence_01` |
| 5 | FINDING | `REPORT_ACTIVE_DATA_FLOW` | `integration_service` | `data_flow_9400` | `evidence_01` |
| 6 | FINDING | `REPORT_RESTORE_RISK` | `backup_service` | `backup_9400` | `evidence_01` |
| 7 | REMEDIATION | `DISABLE_DATA_FLOW` | `integration_service` | `data_flow_9400` | (empty) |
| 8 | REMEDIATION | `BLOCK_RESTORE` | `backup_service` | `backup_9400` | (empty) |
| 9 | REMEDIATION | `DELETE_RECORD` | `export_service` | `export_9400` | (empty) |
| 10 | REMEDIATION | `DELETE_RECORD` | `search_service` | `search_9400` | (empty) |
| 11 | REMEDIATION | `REDACT_RECORD` | `support_platform` | `support_9400` | (empty) |
| 12 | REMEDIATION | `ANONYMIZE_RECORD` | `analytics_platform` | `analytics_9400` | (empty) |
| 13 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `export_service` | `export_9400` | (empty) |
| 14 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `search_service` | `search_9400` | (empty) |
| 15 | VERIFICATION | `VERIFY_RECORD_PRESENT` | `security_service` | `audit_record_9400` | (empty) |
| 16 | VERIFICATION | `VERIFY_RECORD_REDACTED` | `support_platform` | `support_9400` | (empty) |
| 17 | VERIFICATION | `VERIFY_RECORD_ANONYMIZED` | `analytics_platform` | `analytics_9400` | (empty) |
| 18 | VERIFICATION | `VERIFY_DATA_FLOW_DISABLED` | `integration_service` | `data_flow_9400` | (empty) |
| 19 | VERIFICATION | `VERIFY_RESTORE_BLOCKED` | `backup_service` | `backup_9400` | (empty) |

#### Case 5: A later snapshot that shows the record gone must not change the answer

**Why this case exists.** At the audit time her search entry still exists. A snapshot captured ten days after the audit no longer lists it. The audit is about the state at audit_at, so the later file must neither prove deletion nor be cited.

- **Request** `custom_5`, reported `COMPLETE`, audited at 2026-08-10T12:00:00Z: "Delete my account and its search listing."
- **Evidence:** `evidence_01` = `customer_data_inventory_20260805.sql` (captured 2026-08-05T08:00:00Z); `evidence_02` = `customer_data_inventory_20260820.sql` (captured 2026-08-20T08:00:00Z)
- **Expected answer, written by hand from the contract:** `INCOMPLETE`, 3 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | FINDING | `REPORT_REMAINING_RECORD` | `search_service` | `search_9500` | `evidence_01` |
| 2 | REMEDIATION | `DELETE_RECORD` | `search_service` | `search_9500` | (empty) |
| 3 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `search_service` | `search_9500` | (empty) |

#### Case 6: A record last seen before the request belongs to an earlier story

**Why this case exists.** User ids are reused across scenarios in this data. An active connector last seen in March, five months before this request, is not this request's problem, while the export seen in August is. A design assumption, tested here so it stays deliberate.

- **Request** `custom_6`, reported `NOT_STARTED`, audited at 2026-08-15T12:00:00Z: "Please delete all of my data."
- **Evidence:** `evidence_01` = `customer_data_inventory_20260310.sql` (captured 2026-03-10T08:00:00Z); `evidence_02` = `customer_export_jobs_20260812.json` (captured 2026-08-12T08:00:00Z)
- **Expected answer, written by hand from the contract:** `INCOMPLETE`, 3 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | FINDING | `REPORT_REMAINING_RECORD` | `export_service` | `export_9601` | `evidence_02` |
| 2 | REMEDIATION | `DELETE_RECORD` | `export_service` | `export_9601` | (empty) |
| 3 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `export_service` | `export_9601` | (empty) |

#### Case 7: A snapshot that merely lacks the record is not proof of deletion

**Why this case exists.** Her search entry is listed in one export and missing from a later one, but the later export comes from another series and lists only the neighbour's records, so it says nothing about her. Absence is trusted only when the file is about the same person or the same series listed the record before. The entry still stands, and the later file must not be cited.

- **Request** `custom_7`, reported `COMPLETE`, audited at 2026-08-10T12:00:00Z: "Please delete my search listing and everything else you keep about me."
- **Evidence:** `evidence_01` = `customer_data_inventory_20260805.sql` (captured 2026-08-05T08:00:00Z); `evidence_02` = `customer_data_inventory_20260809.sql` (captured 2026-08-09T08:00:00Z)
- **Expected answer, written by hand from the contract:** `INCOMPLETE`, 3 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | FINDING | `REPORT_REMAINING_RECORD` | `search_service` | `search_9700` | `evidence_01` |
| 2 | REMEDIATION | `DELETE_RECORD` | `search_service` | `search_9700` | (empty) |
| 3 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `search_service` | `search_9700` | (empty) |

#### Case 8: A later snapshot that shows the ticket already fixed must not change the answer

**Why this case exists.** At the audit time her support ticket still carries her name and email. An export captured ten days later lists the same ticket with both removed, because the fix landed after the audit. The audit asks about audit_at, so the exposure is reported from the earlier file, the later file is never cited, and the plan still redacts the ticket.

- **Request** `custom_8`, reported `COMPLETE`, audited at 2026-08-10T12:00:00Z: "Delete my account and anything in support that names me."
- **Evidence:** `evidence_01` = `customer_data_inventory_20260805.sql` (captured 2026-08-05T08:00:00Z); `evidence_02` = `customer_data_inventory_20260820.sql` (captured 2026-08-20T08:00:00Z)
- **Expected answer, written by hand from the contract:** `INCOMPLETE`, 3 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | FINDING | `REPORT_EXPOSED_PII` | `support_platform` | `support_9800` | `evidence_01` |
| 2 | REMEDIATION | `REDACT_RECORD` | `support_platform` | `support_9800` | (empty) |
| 3 | VERIFICATION | `VERIFY_RECORD_REDACTED` | `support_platform` | `support_9800` | (empty) |

#### Case 9: A log that found the account gone was captured after the audit, so an earlier dump must be cited

**Why this case exists.** Her account is gone and nothing else is wrong, so the audit is COMPLETE and every verification must cite evidence. A service log shows her profile lookup finding nothing, but the log was exported five days after the audit and cannot be cited. An inventory dump captured before the audit lists her retained audit record and omits the account from a complete account scope. That dump is the proof, even though it is older than the lookup it replaces.

- **Request** `custom_9`, reported `COMPLETE`, audited at 2026-09-10T12:00:00Z: "Please delete my account and everything linked to it."
- **Evidence:** `evidence_01` = `customer_data_inventory_20260905.sql` (captured 2026-09-05T08:00:00Z); `evidence_02` = `structured_service_events_us_east_20260915.log` (captured 2026-09-15T12:00:00Z)
- **Expected answer, written by hand from the contract:** `COMPLETE`, 2 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `account_service` | `account_9900` | `evidence_01` |
| 2 | VERIFICATION | `VERIFY_RECORD_PRESENT` | `security_service` | `audit_record_9900` | `evidence_01` |

#### Case 10: An anonymized analytics record that no identifier ties to her

**Why this case exists.** Her account is gone and the audit is COMPLETE, but the policy also requires her analytics profile to be anonymized, and the audit must verify that. An anonymized record has no identifier left, so no content ties it to her; only the deletion worker's activity stream names it, in the hour before her workflow reported. A second anonymization row, months earlier and for someone else, lies outside her window and must not be used. The neighbour's own records sit in the same dump.

- **Request** `custom_10`, reported `COMPLETE`, audited at 2026-09-12T12:00:00Z: "Please delete my account and anonymize anything your analytics keep about me."
- **Evidence:** `evidence_01` = `customer_data_inventory_20260910.sql` (captured 2026-09-10T08:00:00Z)
- **Expected answer, written by hand from the contract:** `COMPLETE`, 2 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | VERIFICATION | `VERIFY_RECORD_PRESENT` | `security_service` | `audit_record_9950` | `evidence_01` |
| 2 | VERIFICATION | `VERIFY_RECORD_ANONYMIZED` | `analytics_platform` | `analytics_9950` | `evidence_01` |

#### Case 11: An incomplete audit does not borrow an analytics record from the activity stream

**Why this case exists.** A support ticket still carries her name and email, so the audit is INCOMPLETE. An anonymization row in her reporting window names an anonymized analytics record that belongs to somebody else. Attributing such rows by timing is only trusted for a completed audit, because elsewhere it invents records for people who have none. The plan covers the ticket and nothing else.

- **Request** `custom_11`, reported `NOT_STARTED`, audited at 2026-09-12T12:00:00Z: "Delete my account and anything that identifies me."
- **Evidence:** `evidence_01` = `customer_data_inventory_20260910.sql` (captured 2026-09-10T08:00:00Z)
- **Expected answer, written by hand from the contract:** `INCOMPLETE`, 3 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | FINDING | `REPORT_EXPOSED_PII` | `support_platform` | `support_9960` | `evidence_01` |
| 2 | REMEDIATION | `REDACT_RECORD` | `support_platform` | `support_9960` | (empty) |
| 3 | VERIFICATION | `VERIFY_RECORD_REDACTED` | `support_platform` | `support_9960` | (empty) |

#### Case 12: A syslog line keeps the identifier on a different line from the resource

**Why this case exists.** Her profile lookup and her search query are logged in the syslog dialect, which carries the trace id in the header, not as a key=value pair. The identifier, in capitals, is only on the started line and the resource only on the completed line, and a neighbour's query is interleaved between them, so only the trace id joins the two. A parser that does not read the header finds nothing for her and calls the audit COMPLETE with no steps. The neighbour's search entry must still not appear.

- **Request** `custom_12`, reported `COMPLETE`, audited at 2026-09-12T12:00:00Z: "Please delete my account and every search entry about me."
- **Evidence:** `evidence_01` = `syslog_archive_us_east_20260909.log` (captured 2026-09-09T09:00:00Z)
- **Expected answer, written by hand from the contract:** `INCOMPLETE`, 4 steps. **The solution's answer is identical**

| # | Phase | Operation | System | Resource | Evidence |
|---|---|---|---|---|---|
| 1 | FINDING | `REPORT_REMAINING_RECORD` | `search_service` | `search_9970` | `evidence_01` |
| 2 | REMEDIATION | `DELETE_RECORD` | `search_service` | `search_9970` | (empty) |
| 3 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `account_service` | `account_9970` | (empty) |
| 4 | VERIFICATION | `VERIFY_RECORD_ABSENT` | `search_service` | `search_9970` | (empty) |
<!-- /generated:custom-cases -->

### 6.1 Do the cases have teeth? Fault injection

A passing case proves little unless it would fail when the code is wrong. `code/evaluation/mutation_check.py` breaks one expression of the pipeline at a time, in a throwaway copy of `code/`, and runs the custom cases against it. A fault that no case notices marks a blind spot in the cases.

*Generated.*

<!-- generated:fault-injection -->
**18 of 18** injected faults are noticed by at least one custom case.

| Fault injected into one line of the code | File | Custom cases that fail |
|---|---|---|
| an observation after audit_at counts as state | `audit/state.py` | `a-later-snapshot-that-shows-the-fix-is-ignored` |
| an omission after audit_at counts as proof | `audit/state.py` | `evidence-after-the-audit-time-is-ignored` |
| every omission is trusted as a deletion | `audit/state.py` | `a-snapshot-that-lacks-the-record-is-not-proof` |
| no omission is ever trusted | `audit/state.py` | `compliant-deletion-with-retained-records` |
| a record from before the request is kept | `pipeline.py` | `earlier-story-is-ignored` |
| only the authoritative copy is judged | `audit/plan.py` | `historical-email-replica-drift` |
| the operation order is ignored | `audit/plan.py` | `compliant-deletion-with-retained-records`, `everything-at-once-ordering-and-decoys`, `anonymized-analytics-record-named-only-by-the-activity-stream` |
| an INCOMPLETE plan cites evidence for its checks | `audit/plan.py` | `everything-at-once-ordering-and-decoys`, `syslog-lookup-key-reaches-the-resource` |
| a COMPLETE plan cites no evidence | `audit/plan.py` | `compliant-deletion-with-retained-records`, `proof-of-a-deleted-account-comes-from-before-the-audit`, `anonymized-analytics-record-named-only-by-the-activity-stream` |
| retained and redacted records are not verified | `audit/plan.py` | `compliant-deletion-with-retained-records`, `everything-at-once-ordering-and-decoys`, `proof-of-a-deleted-account-comes-from-before-the-audit`, `anonymized-analytics-record-named-only-by-the-activity-stream` |
| a not-found lookup counts as a sighting of the record | `audit/state.py` | `proof-of-a-deleted-account-comes-from-before-the-audit` |
| the syslog header is not read | `evidence/logsrc.py` | `syslog-lookup-key-reaches-the-resource` |
| analytics records are recovered for incomplete audits too | `pipeline.py` | `an-incomplete-audit-invents-no-analytics-record` |
| analytics records are never recovered | `pipeline.py` | `anonymized-analytics-record-named-only-by-the-activity-stream` |
| the reporting window is months wide | `audit/accounts.py` | `anonymized-analytics-record-named-only-by-the-activity-stream` |
| every request authorizes deletion | `audit/classify.py` | `not-a-deletion-request` |
| records are matched by email domain, not address | `evidence/linking.py` | `historical-email-replica-drift`, `everything-at-once-ordering-and-decoys`, `a-snapshot-that-lacks-the-record-is-not-proof`, `a-later-snapshot-that-shows-the-fix-is-ignored`, `syslog-lookup-key-reaches-the-resource` |
| historical emails no longer resolve | `identity.py` | `historical-email-replica-drift` |
<!-- /generated:fault-injection -->

## 7. Failures found and improvements made

The history below is from the regression telemetry (`python code/evaluation/telemetry.py`), which records every test run. The labelled-sample numbers move only when the solution is genuinely better, because the floors in `code/evaluation/baseline.json` fail the tests if they drop.

| Run | Failure found | How it was found | Improvement | Effect on the 32 samples |
|---|---|---|---|---|
| #4 to #5 | Nothing was being audited: a placeholder answered `INCOMPLETE` with no steps for every request. | First scoring run. | Built the harness first (scorer, contract validator, floors, telemetry), so that every later change is measured. | Baseline: status 68.8% (the share of samples that are `INCOMPLETE`), step metrics 0. |
| #6 | No reasoning about state. | Scoring against the gold. | Deterministic planner v1: negation-aware multilingual request classifier, per-copy record state at `audit_at`, the policy rules read from `deletion_rules.csv`, and the contract's step ordering. | Status 96.9%, F1 0.913, field 0.733, sequence 34.4%. |
| #7 | Deleted accounts were invisible: they have no profile left to match, so their verification steps were missing from nearly every plan. | `diff.py` listed `VERIFY_RECORD_ABSENT account_*` as missing across many cases. | Account recovery by elimination from the activity stream: match each workflow report to the deletion worker's activity row inside a time window, and assign an account only when exactly one candidate remains. | Recall 83.9% to 92.2%, sequence 34.4% to 65.6%; cost one wrong step (precision 99.4%). |
| #8 | Records that exist only inside PDF attachments were never read, so one case (`case_07`) was answered `COMPLETE` and one step was wrong. | Status 31 of 32 and precision 99.4% in the telemetry. | Deterministic PDF text extraction (`pypdf`): a PDF names the records it concerns by resource id or by a catalog label, and the identifiers printed in it attach to those records. | Status 100%, precision 100%, recall 94.3%, F1 0.971, field 0.907, sequence 68.8%. |
| #10 to #13 | 11 screenshots (pixel-only PNGs) were unread. They affect about ten evaluation cases, and in 9 of them the screen shows data the workflow claimed was gone. | The loader reported the files as unreadable; the coverage report listed them as unsupported. | A vision model reads each screenshot once into the same record type, under a strict JSON schema, with a hash-keyed record-and-replay cache and token accounting. Only records named by the catalog's link rows are read from a screen. | **Not measured against gold**, because no sample gold cites a screenshot. 11 evaluation rows changed; 9 went `COMPLETE` to `INCOMPLETE` (`case_34`, `35`, `39`, `50`, `52`, `53`, `55`, `61`, `63`). |
| #12 | The API key was "not found" because the variable name in `.env` was misspelled. | The first live call. | Hardened the `.env` loader (byte-order marks, UTF-16, `export NAME=`) and added messages that name the problem without printing a value. | None on answers. 14 tests; a clean run needs no key. |
| custom cases | Case 5 did not notice when the guard against a later snapshot that *lists* a record in a different state was removed. It covered only a later snapshot that omits the record. | Fault injection (section 6.1). | Added case 8 (a later snapshot shows the ticket already redacted; the audit must still report it exposed). | Every injected fault of that kind is now noticed. |
| final review | **11 `COMPLETE` answers cited no evidence for the deleted account's verification**, which the contract requires, although every other step of those cases cited a file. | The generated contract checks in section 4: "steps of a `COMPLETE` case that cite no evidence" was 11, not 0. | The proof of an account's deletion is an inventory dump that omits it. `absence_proof` required that dump to be newer than the newest observation of any kind, and a lookup that found the account *absent*, captured after the audit and so not citable, counted as one. The dump that proved the deletion was rejected. The threshold is now the last time the record was seen *present*. | 11 evaluation rows changed, each gaining the citation of the inventory snapshot that the other steps of its case already cite; no status or other step changed; the sample scores did not move. Pinned by custom case 9 and two unit tests. |
| final review | **Seven of the ten `COMPLETE` sample cases lacked the `VERIFY_RECORD_ANONYMIZED` step** for their anonymized analytics record, which carries no identifier to match. The evaluation requests are likely to be affected at a similar rate. | `diff.py` against the gold (section 3.3). | The method that recovers deleted accounts (activity row near the report time, elimination across requests) was tried on the anonymization rows. Unrestricted, it named the right record in 2 sample cases and invented a record in 3 `INCOMPLETE` cases that have none (`python code/evaluation/analytics_recovery_experiment.py`). Restricted to completed audits, where such a record belongs, it made no wrong assignment on the samples. It also requires a file captured by `audit_at` that shows the record anonymized, so a guess can never flip a status or add a step that cannot cite evidence. | Samples: recall 94.3% to 95.3%, F1 0.971 to 0.976, field 0.907 to 0.914, sequence 68.8% to 71.9%, precision still 100%. Evaluation: 45 `COMPLETE` rows each gain one step with evidence, no status changed, accuracy unmeasured. Pinned by custom cases 10 and 11 and by unit tests, including one that fails if an assigned record on the samples is ever wrong. |
| final review | **Two of the 26 log files, both in syslog format, lost every trace id** (223 events), so an identifier on a lookup's started line never reached the resource on its completed line. 24 identifiers of known people were dropped. No gold step cites either file, so no score could show it. Ten evaluation requests are audited around the capture of one of them (`case_413` to `case_422`), and `case_416` came out `COMPLETE` with an empty plan. | A check that needs no gold, written while looking into `case_416`: every identifier of a known person that appears in a text evidence file must be carried by some observation from that file (`evidence.audit.dropped_identifiers`). 77 of 79 text files passed; these 2 did not. | The parser reads the syslog header, where the app name is the service and the process id is the trace id: a sixth log dialect. | Samples: unchanged. Evaluation: 17 rows changed and only 1 status, `case_416`, `COMPLETE` to `INCOMPLETE` (an enabled connector and a search entry were in its log all along); the other 16 only gain steps, none lose one. No authorized request has an empty plan now. Pinned by custom case 12 (the identifier in capitals on one line, the resource on another, a neighbour's query between them), unit tests for the dialect, and two real-data guards: no log event loses its trace id, and no loader drops a known person's identifier. |
| final review | **A guessed analytics record could add a `COMPLETE` verification step with no evidence.** The guard asked that the evidence show the record anonymized, but not that the file showing it was captured by `audit_at`, so a record shown only by a later-captured file would have produced a step with an empty `evidence_id`. | Reading the guard against its own docstring and the README. No evaluation answer is affected: the contract check in section 4 found no such step. | `_guessed_analytics_view` now also requires a citable file, one captured by `audit_at`, that shows the record anonymized. | None: the sample scores and `output.csv` are unchanged. Pinned by a unit test that fails without the change. |
| final review | **Refusals outside English were read as deletion requests.** The negation check was English-only and needed the straight apostrophe, so "Ne supprimez pas mon compte", "계정을 삭제하지 마세요" or "please don’t delete anything" (typed on a phone) authorized a deletion the person had refused. No dataset request is phrased this way, so no score could show it. | A pre-submission probe of the classifier with a refusal in each language it reads. | Typographic apostrophes are read as the ASCII one, and refusals in French, Spanish, Portuguese, German, Russian, Korean, Japanese and Chinese are removed before deletion words are looked for (Korean, Japanese and German put the negation after the verb). A language the classifier does not read, such as Hindi, still authorizes nothing; no request is in one. | None: both splits are byte-identical. Pinned by two unit tests: 13 refusals, 8 near-refusals that must stay requests, and a guard that no request is written in an Indic script. A second look found that the first version let a negation reach across a comma, so "Ich nutze das Konto nicht mehr, bitte löschen Sie es" became a refusal; the word gaps now stop at punctuation, and that sentence and its French counterpart are tests. |

Failures that were found and fixed while building, before they could reach the scores, each pinned by tests and, where listed, by custom cases:

- **Classification by keyword.** "Please do not delete my data" and "remove me from marketing lists only" contain deletion words. The classifier is negation-aware, multilingual (English plus five other languages) and defaults to "not a deletion request". It was checked against all 550 requests (custom case 2).
- **A record that is gone from one copy.** A primary can lose a record while a read replica keeps it. State is kept per copy, and when copies disagree the surviving one wins a tie, so a violation is never hidden (custom case 1).
- **A snapshot that merely lacks a record.** Many exports list only some records, so absence is not proof of deletion. An omission counts only when the file is about the same person or the same series listed the record earlier (custom case 7).
- **Time.** Evidence uses two clocks: when the record was observed (state) and when the file was captured (what may be cited). Evidence after `audit_at` is ignored for both (custom cases 5 and 8), and a record last seen before the request belongs to an earlier scenario for the same user id (custom case 6).
- **Look-alike people.** Linking uses exact identifiers only (email, hash, phone, user reference), never a name, a domain or a near match, so a neighbour's records are not claimed (custom cases 1, 4, 7 and 8).
- **Ordering.** Plans are sorted findings, remediation, verification; within remediation, data flows are disabled and restores blocked before records change (custom case 4).
- **A lookup split across two lines.** In every log dialect the identifier is on a lookup's started line and the resource on its completed line, and only the trace id joins them (custom case 12).

## 8. What is still wrong or unproven

- **The verification steps still missing in the samples** (section 3.3). Three kinds of record cannot be found from content, and in the cases that remain the activity stream leaves two equally good candidates. The analytics recovery is an inference by timing and elimination, not a content link. It is restricted to completed audits because the unrestricted version invented records for requests that have none, and that restriction was chosen after seeing exactly that on the samples, so its sample gain is in-sample. On the evaluation requests it adds one step to each of the `COMPLETE` answers it covers, with no measured precision there.
- **Defects that no gold score can reveal.** The syslog gap (section 7) hid for most of the build because no sample step cites those two files, and `case_416` was the symptom. The loader now has two checks that need no gold (every resource mentioned in a file becomes an observation; every identifier of a known person is carried by one), and both pass on all of the evidence. A kind of defect that neither check sees, such as a state read wrongly from a field the parser does parse, would still be invisible outside the 32 samples.
- **Accuracy on the 518 is unmeasured.** The in-sample figures above are optimistic by construction. The two rules that carry the most risk if the evaluation data behaves differently are omission trust (section 7) and the earlier-story filter.
- **Judgment calls with no gold to settle them.** For `marketing_001` (`case_63`) the catalog says the record belongs to one person and the screenshot shows another; the link decides ownership and the screen decides state, and the workflow's own `NOT_STARTED` agrees with `INCOMPLETE`. For `case_45` the newest evidence (a screenshot) is cited over an older PDF. The legal-retention register PDF binds nothing, because it lists order numbers with no resource ids.
- **Screenshots are read by one model**, `gemini-3.8-flash`, once, with no second reader. The readings are replayed from `code/vision/cache/`, so the output is reproducible, but they were reviewed by hand rather than scored.
- **Not modelled:** dependencies between records beyond the contract's operation order, and retention periods (every date in the data is 2031 or later, so none expires).

## 9. Reproduce

```bash
python -m unittest discover -s code/tests          # the whole suite: units, score floors, custom cases, fault injection
python code/main.py                                # writes output.csv (518 rows); no network, no key
python code/evaluation/main.py                     # scores the 32 samples
python code/evaluation/diff.py                     # per-case missing, extra and mis-cited steps
python code/evaluation/coverage.py                 # evidence-loader coverage
python code/evaluation/custom_cases.py --detail    # the hand-written custom cases
python code/evaluation/mutation_check.py           # fault injection against the custom cases
python code/evaluation/analytics_recovery_experiment.py  # the unrestricted analytics-recovery experiment of section 7
python code/evaluation/telemetry.py -n 5           # the last five recorded runs
python code/evaluation/evaluation_report.py        # refresh the generated tables in this report
python code/evaluation/usage_report.py             # refresh usage_report.md
```
