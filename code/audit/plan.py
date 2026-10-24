"""Turns resource states into the ordered findings, remediation and verification steps."""
from __future__ import annotations

from dataclasses import dataclass, field

from contract import OPERATIONS, PHASE_ORDER

from .rules import Rules, Treatment
from .state import Event, ResourceView, absence_proof, newest_explicit

OPERATION_ORDER = {op: i for i, op in enumerate(OPERATIONS)}  # the order of the table in the problem statement
ACCOUNT_CATEGORY = "USER_PROFILE"


@dataclass
class Item:
    """One resource judged against its treatment."""

    view: ResourceView
    treatment: Treatment
    kind: str  # violating | compliant | missing
    violating: Event | None = None
    compliant: Event | None = None


@dataclass
class Plan:
    status: str
    steps: list[dict] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)


def evaluate(view: ResourceView, treatment: Treatment) -> Item:
    latest = list(view.latest.values())
    violating = [e for e in latest if e.state in treatment.violating]
    if violating:
        return Item(view, treatment, "violating", violating=max(violating, key=lambda e: (e.at, e.captured_at)))
    compliant = [e for e in latest if e.state in treatment.compliant]
    if compliant:
        return Item(view, treatment, "compliant", compliant=max(compliant, key=lambda e: (e.at, e.captured_at)))
    if not latest and treatment.name == "DELETE":
        return Item(view, treatment, "compliant")  # nothing shows the record exists anywhere, so it is gone
    return Item(view, treatment, "missing")


def _step(phase_op: str, view: ResourceView, evidence_id: str) -> dict:
    phase, state = OPERATIONS[phase_op]
    return {
        "phase": phase,
        "system_id": view.system_id,
        "resource_id": view.resource_id,
        "operation": phase_op,
        "state": state,
        "evidence_id": evidence_id,
    }


def build_plan(store, rules: Rules, views: list[ResourceView], audit_at: str, co_files: set[str]) -> Plan:
    items = [evaluate(v, t) for v in views if (t := rules.treatment(v.category)) is not None]
    violating = [i for i in items if i.kind == "violating"]
    # Complete means no violation was found. With nothing found there is nothing to repair or to cite.
    plan = Plan("INCOMPLETE" if violating else "COMPLETE", items=items)
    prove = plan.status == "COMPLETE"  # only a completed audit cites evidence for its verification steps

    steps: dict[tuple, dict] = {}

    def add(step: dict) -> None:
        steps.setdefault((step["operation"], step["system_id"], step["resource_id"]), step)

    for item in violating:
        t, view = item.treatment, item.view
        proof = newest_explicit(view, t.violating, audit_at, {item.violating.copy}) or newest_explicit(view, t.violating, audit_at)
        add(_step(t.finding_op, view, proof.file_id if proof else ""))
        add(_step(t.remediation_op, view, ""))
        add(_step(t.verification_op, view, ""))

    for item in items:
        t, view = item.treatment, item.view
        if item.kind == "violating":
            continue
        if view.category == ACCOUNT_CATEGORY or (item.kind == "compliant" and t.name != "DELETE"):
            if item.kind != "compliant":
                continue
            evidence = ""
            if prove:
                if t.name == "DELETE":
                    evidence = absence_proof(store, view, audit_at, co_files)
                else:
                    event = newest_explicit(view, t.compliant, audit_at)
                    evidence = event.file_id if event else ""
            add(_step(t.verification_op, view, evidence))

    ordered = sorted(
        steps.values(),
        key=lambda s: (PHASE_ORDER[s["phase"]], OPERATION_ORDER[s["operation"]], s["system_id"], s["resource_id"]),
    )
    plan.steps = [{"step_no": n, **s} for n, s in enumerate(ordered, 1)]
    return plan
