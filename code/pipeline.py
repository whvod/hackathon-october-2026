"""Per-case solver: classify the request, resolve the person, link and judge their records, plan the steps."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from audit.accounts import assign_accounts, load_account_rows, load_analytics_rows
from audit.classify import classify
from audit.plan import build_plan, evaluate
from audit.rules import Rules
from audit.state import ResourceView, build_view, newest_explicit
from contract import read_rows
from evidence import EvidenceStore
from evidence.linking import link_subject
from identity import IdentityIndex, Subject

REQUEST_FILES = ("sample_deletion_requests.csv", "deletion_requests.csv")
ACCOUNT_HINT = ("account_service", "USER_PROFILE")
ANALYTICS_CATEGORY = "ANALYTICS_PROFILE"


@dataclass
class CaseContext:
    subject: Subject | None
    co_files: set[str]  # files that list the person's records: a snapshot taken there is about them
    views: list[ResourceView]  # the person's records for this request, newest evidence only
    has_account: bool


class Pipeline:
    def __init__(self, dataset_dir):
        self.dataset_dir = Path(dataset_dir)
        self.identities = IdentityIndex(self.dataset_dir)
        self.store = EvidenceStore(self.dataset_dir)
        self.rules = Rules(self.dataset_dir / "deletion_rules.csv")
        self._contexts: dict[tuple, CaseContext] = {}
        cases, contexts, completes = self._survey()
        self.guessed_accounts = self._assign_unknown_accounts(cases, contexts, completes)
        self.guessed_analytics = self._assign_unknown_analytics(cases, contexts, completes)

    def context(self, case: dict) -> CaseContext:
        key = (case["case_id"], case["email"], case["requested_at"], case["audit_at"])
        if key not in self._contexts:
            self._contexts[key] = self._build_context(case)
        return self._contexts[key]

    def _build_context(self, case: dict) -> CaseContext:
        audit_at = case["audit_at"]
        subject = self.identities.resolve(case["email"], audit_at)
        if subject is None:
            return CaseContext(None, set(), [], False)
        links = link_subject(self.store, subject, audit_at, "record")
        co_files = {
            o.file_id
            for rid in links.resources
            for o in self.store.by_resource.get(rid, [])
            if o.file_id in self.store.files and o.observed_at <= audit_at and o.captured_at <= audit_at
        }
        views = [v for rid in sorted(links.resources) if (v := build_view(self.store, rid, audit_at, co_files))]
        # A record last seen before the request belongs to an earlier story, not to this request.
        views = [v for v in views if v.last_seen >= case["requested_at"]]
        return CaseContext(subject, co_files, views, any(v.category == "USER_PROFILE" for v in views))

    def _survey(self) -> tuple[list[dict], dict[str, CaseContext], dict[str, bool]]:
        """Every authorized request in both request files, its context from content alone, and whether that is already a COMPLETE audit.

        Every request takes part in the inferences below, so a record claimed by one request is not offered to another.
        """
        cases = [c for name in REQUEST_FILES if (self.dataset_dir / name).exists() for c in read_rows(self.dataset_dir / name)]
        cases = [c for c in cases if classify(c["request_text"]).authorizes_deletion]
        contexts = {c["case_id"]: self.context(c) for c in cases}
        completes = {
            c["case_id"]: build_plan(self.store, self.rules, contexts[c["case_id"]].views, c["audit_at"], contexts[c["case_id"]].co_files).status == "COMPLETE"
            for c in cases
        }
        return cases, contexts, completes

    def _assign_unknown_accounts(self, cases: list[dict], contexts: dict[str, CaseContext], completes: dict[str, bool]) -> dict[str, str]:
        """Accounts for requests whose account is not tied to them by content (see audit.accounts)."""
        taken = {v.resource_id for ctx in contexts.values() for v in ctx.views if v.category == "USER_PROFILE"}
        accounts_in_file = {
            file_id: {o.resource_id for o in observations if o.resource_id.startswith("account_")}
            for file_id, observations in self.store.by_file.items()
        }

        # A completed audit cites the file that shows the account is gone, so such a file is expected to list it.
        def near_person(case_id: str, account: str) -> bool:
            return completes[case_id] and any(account in accounts_in_file.get(f, ()) for f in contexts[case_id].co_files)

        unknown = [c for c in cases if not contexts[c["case_id"]].has_account]
        return assign_accounts(unknown, load_account_rows(self.dataset_dir), taken, near_person)

    def _assign_unknown_analytics(self, cases: list[dict], contexts: dict[str, CaseContext], completes: dict[str, bool]) -> dict[str, str]:
        """Anonymized analytics records that no identifier ties to a completed audit (see audit.accounts).

        An anonymized record has no identifier left, so only the activity stream names it. Only a completed audit has such a
        record to verify. Applied to every request, the inference invented records for requests that have none, so the
        others are left alone.
        """
        has_one = {c["case_id"] for c in cases if any(v.category == ANALYTICS_CATEGORY for v in contexts[c["case_id"]].views)}
        taken = {v.resource_id for ctx in contexts.values() for v in ctx.views if v.category == ANALYTICS_CATEGORY}
        unknown = [c for c in cases if c["case_id"] not in has_one]
        assigned = assign_accounts(unknown, load_analytics_rows(self.dataset_dir), taken, lambda case_id, record: False)
        return {case_id: record for case_id, record in assigned.items() if completes[case_id]}

    def _guessed_analytics_view(self, case: dict, ctx: CaseContext) -> ResourceView | None:
        """The guessed analytics record, only when the evidence shows it already anonymized.

        A guess must never change a status or produce a step that cannot cite a file, so a record that is not seen in the
        evidence, is seen identifiable, or is shown anonymized only by a file captured after the audit is dropped.
        """
        record = self.guessed_analytics.get(case["case_id"])
        if not record:
            return None
        view = build_view(self.store, record, case["audit_at"], ctx.co_files)
        treatment = self.rules.treatment(view.category) if view else None
        if not (view and view.category == ANALYTICS_CATEGORY and treatment and evaluate(view, treatment).kind == "compliant"):
            return None
        return view if newest_explicit(view, treatment.compliant, case["audit_at"]) else None

    def solve(self, case: dict) -> tuple[str, list[dict]]:
        if not classify(case["request_text"]).authorizes_deletion:
            return "NOT_APPLICABLE", []
        ctx = self.context(case)
        if ctx.subject is None:
            return "INCOMPLETE", []
        views = list(ctx.views)
        guessed = self.guessed_accounts.get(case["case_id"])
        if guessed and not ctx.has_account:
            view = build_view(self.store, guessed, case["audit_at"], ctx.co_files, hint=ACCOUNT_HINT)
            if view is not None:
                views.append(view)
        if not any(v.category == ANALYTICS_CATEGORY for v in views) and (view := self._guessed_analytics_view(case, ctx)):
            views.append(view)
        plan = build_plan(self.store, self.rules, views, case["audit_at"], ctx.co_files)
        return plan.status, plan.steps
