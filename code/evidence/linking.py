"""Content links: which resources belong to a subject, by exact identifier match and shared resource ids."""
from __future__ import annotations

from dataclasses import dataclass, field

from .loader import EvidenceStore
from .model import Observation


@dataclass
class Link:
    resource_id: str
    via: str  # the identifier kind that linked it first: email, hash, phone, user, resource, or catalog
    file_id: str  # the observation that established the link


@dataclass
class SubjectLinks:
    resources: dict[str, Link] = field(default_factory=dict)

    def linked(self, resource_id: str) -> bool:
        return resource_id in self.resources


def seed_tokens(subject) -> set[tuple[str, str]]:
    """Identifiers the subject held at audit time. Only these are matched; linked records never add to them."""
    return (
        {("email", e) for e in subject.emails}
        | {("hash", h) for h in subject.hashes}
        | {("phone", p) for p in subject.phones}
        | {("user", subject.user_id)}
    )


def link_subject(store: EvidenceStore, subject, audit_at: str, basis: str = "file") -> SubjectLinks:
    seeds = seed_tokens(subject)
    observations = list(store.visible(audit_at, basis))
    links = SubjectLinks()

    def add(observation: Observation, via: str) -> bool:
        changed = observation.resource_id not in links.resources
        if changed:
            links.resources[observation.resource_id] = Link(observation.resource_id, via, observation.file_id)
        for kind, value in observation.tokens:
            if kind == "resource" and value not in links.resources:
                links.resources[value] = Link(value, "resource", observation.file_id)
                changed = True
        return changed

    for observation in observations:
        matched = sorted(kind for kind, value in observation.tokens if (kind, value) in seeds)
        if matched:
            add(observation, "catalog" if observation.file_id.startswith("activity_") else matched[0])

    changed = True
    while changed:  # follow shared resource ids until nothing new is reached
        changed = False
        for observation in observations:
            reached = observation.resource_id in links.resources or any(
                kind == "resource" and value in links.resources for kind, value in observation.tokens
            )
            if reached:
                changed |= add(observation, "resource")
    return links
