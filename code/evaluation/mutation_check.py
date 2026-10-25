"""Fault injection: break the pipeline in one known way at a time and check that the hand-written cases notice.

    python code/evaluation/mutation_check.py

Each fault rewrites one expression in a throwaway copy of code/ (the real files are never touched) and runs
tests/test_custom_cases.py there. A fault that no case notices is something the cases cannot see. The exit code is 1
if any fault survives, or if the unmodified copy does not pass.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Fault:
    label: str
    path: str  # relative to code/
    old: str  # must occur exactly once in the file
    new: str


FUZZY_LINKING = (
    'matched = sorted(kind for kind, value in observation.tokens if (kind, value) in seeds or '
    '(kind == "email" and value.split("@")[-1] in {v.split("@")[-1] for k, v in seeds if k == "email"}))'
)

FAULTS = (
    Fault("an observation after audit_at counts as state", "audit/state.py", "if o.observed_at <= audit_at]\n    if seen:", "if True]\n    if seen:"),
    Fault("an omission after audit_at counts as proof", "audit/state.py", "s.complete and s.system_id == view.system_id and s.observed_at <= audit_at", "s.complete and s.system_id == view.system_id"),
    Fault("every omission is trusted as a deletion", "audit/state.py", "if s.file_id in co_files or listed_earlier:", "if True:"),
    Fault("no omission is ever trusted", "audit/state.py", "if s.file_id in co_files or listed_earlier:", "if False:"),
    Fault("a record from before the request is kept", "pipeline.py", 'views = [v for v in views if v.last_seen >= case["requested_at"]]', "views = list(views)"),
    Fault("only the authoritative copy is judged", "audit/plan.py", "    latest = list(view.latest.values())", '    latest = [e for e in view.latest.values() if e.copy == "authoritative"]'),
    Fault("the operation order is ignored", "audit/plan.py", 'key=lambda s: (PHASE_ORDER[s["phase"]], OPERATION_ORDER[s["operation"]], s["system_id"], s["resource_id"]),', 'key=lambda s: (PHASE_ORDER[s["phase"]], s["system_id"], s["resource_id"]),'),
    Fault("an INCOMPLETE plan cites evidence for its checks", "audit/plan.py", 'prove = plan.status == "COMPLETE"', "prove = True"),
    Fault("a COMPLETE plan cites no evidence", "audit/plan.py", 'prove = plan.status == "COMPLETE"', "prove = False"),
    Fault("retained and redacted records are not verified", "audit/plan.py", 'if view.category == ACCOUNT_CATEGORY or (item.kind == "compliant" and t.name != "DELETE"):', "if view.category == ACCOUNT_CATEGORY:"),
    Fault("a not-found lookup counts as a sighting of the record", "audit/state.py", "e.at >= view.last_present]", "e.at >= view.last_seen]"),
    Fault("the syslog header is not read", "evidence/logsrc.py", '    elif rest.startswith("<"):', "    elif False:"),
    Fault("analytics records are recovered for incomplete audits too", "pipeline.py", "return {case_id: record for case_id, record in assigned.items() if completes[case_id]}", "return assigned"),
    Fault("analytics records are never recovered", "pipeline.py", "return {case_id: record for case_id, record in assigned.items() if completes[case_id]}", "return {}"),
    Fault("the reporting window is months wide", "audit/accounts.py", "BEFORE_REPORT = timedelta(minutes=90)", "BEFORE_REPORT = timedelta(days=200)"),
    Fault("every request authorizes deletion", "audit/classify.py", "if POSITIVE.search(remaining):", "if True:"),
    Fault("records are matched by email domain, not address", "evidence/linking.py", "matched = sorted(kind for kind, value in observation.tokens if (kind, value) in seeds)", FUZZY_LINKING),
    Fault("historical emails no longer resolve", "identity.py", 'for v in (r["old_value"], r["new_value"]):', 'for v in (r["new_value"],):'),
)


def run_cases(code_dir: Path) -> tuple[bool, list[str]]:
    """Run the custom-case tests inside a copy of code/. Returns whether they all passed, and the cases that failed."""
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", str(code_dir / "tests"), "-p", "test_custom_cases.py"],
        capture_output=True, text=True, cwd=code_dir.parent, timeout=300, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    output = result.stdout + result.stderr
    return result.returncode == 0, list(dict.fromkeys(re.findall(r"case='([^']+)'", output)))


def check() -> list[tuple[Fault, list[str] | None]]:
    """Inject each fault in turn. For each, the cases that failed, or None when no case noticed it (or its line has moved)."""
    work = Path(tempfile.mkdtemp(prefix="mutation_check_"))
    try:
        copy = work / "code"
        shutil.copytree(CODE, copy, ignore=shutil.ignore_patterns("__pycache__", "history.jsonl", ".last_eval_digests.json"))
        (work / "dataset").mkdir()  # the cases run against the real policy, and need nothing else from the dataset
        shutil.copy(CODE.parent / "dataset" / "deletion_rules.csv", work / "dataset" / "deletion_rules.csv")
        if not run_cases(copy)[0]:
            raise RuntimeError("the unmodified copy does not pass the custom cases; fix that first")
        results = []
        for fault in FAULTS:
            path = copy / fault.path
            original = path.read_text(encoding="utf-8")
            if original.count(fault.old) != 1:
                results.append((fault, None))
                continue
            path.write_text(original.replace(fault.old, fault.new), encoding="utf-8")
            try:
                passed, failing = run_cases(copy)
            finally:
                path.write_text(original, encoding="utf-8")
            results.append((fault, None if passed else failing))
        return results
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    try:
        results = check()
    except RuntimeError as error:
        print(error)
        return 1
    print(f"{'injected fault':54s} cases that notice it")
    for fault, failing in results:
        print(f"{fault.label:54s} {'NOT NOTICED' if failing is None else ', '.join(failing) or '(a failure outside any single case)'}")
    survivors = sum(failing is None for _, failing in results)
    print(f"\n{len(results) - survivors} of {len(results)} injected faults noticed by the custom cases")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
