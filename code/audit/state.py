"""State of a resource at audit time, tracked per copy of the record.

A record can live in the authoritative store and in replicas. It is gone only when every copy is gone, so the
latest event is taken per copy. An event is either an explicit observation (a row, a 404, a NOT_FOUND line)
or an omission: the resource is missing from a file that dumps the whole collection.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from evidence import EvidenceStore
from evidence.model import Observation, Scope

AUTHORITATIVE_ROLES = ("", "primary", "snapshot")
# A resource id can show up under several categories; these are the specific ones that win over the generic prefix.
SPECIFIC_CATEGORIES = ("SUPPORT_ATTACHMENT", "ACCOUNT_TOMBSTONE", "LEGAL_HOLD_RECORD", "SECONDARY_IDENTIFIER", "MARKETING_PROFILE")


def copy_key(role: str) -> str:
    return "authoritative" if role in AUTHORITATIVE_ROLES else f"replica:{role}"


@dataclass(frozen=True)
class Event:
    at: str  # when the state was observed (record time)
    state: str
    file_id: str
    captured_at: str  # when the file was captured; only files captured by audit time can be cited
    copy: str
    explicit: bool  # False for an omission from a full dump
    observation: Observation | None = None
    scope: Scope | None = None


@dataclass
class ResourceView:
    resource_id: str
    system_id: str
    category: str
    events: list[Event] = field(default_factory=list)  # explicit observations and trustworthy omissions
    omissions: list[Event] = field(default_factory=list)  # every omission from a full dump, trusted or not (for citing)
    latest: dict[str, Event] = field(default_factory=dict)  # newest event of each copy

    @property
    def last_seen(self) -> str:
        """Time of the newest explicit observation, or '' when the resource was never observed."""
        return max((e.at for e in self.events if e.explicit), default="")

    @property
    def last_present(self) -> str:
        """Time of the newest explicit observation of the resource existing, or '' when it was never seen existing.

        A lookup that found nothing is an observation, but it is not a sighting of the record.
        """
        return max((e.at for e in self.events if e.explicit and e.state != "ABSENT"), default="")


def _rank(e: Event) -> tuple:
    # On a tie a copy that still exists wins over one that is gone, so a violation is never hidden.
    return (e.at, e.state != "ABSENT", e.explicit)


def build_view(
    store: EvidenceStore, resource_id: str, audit_at: str, co_files: frozenset | set = frozenset(), hint: tuple[str, str] | None = None
) -> ResourceView | None:
    """The resource's timeline up to audit time.

    A snapshot that merely lacks the resource is not proof it is gone: snapshots often list only some records.
    An omission counts as a deletion when the file is about this person (it lists their other records, `co_files`)
    or when the same series of dumps listed the resource earlier. `hint` is (system, category) for a resource
    inferred from outside the evidence, which has no observations of its own.
    """
    seen = [o for o in store.by_resource.get(resource_id, []) if o.observed_at <= audit_at]
    if seen:
        categories = Counter(o.category for o in seen if o.category)
        category = next((c for c in SPECIFIC_CATEGORIES if c in categories), None) or (categories.most_common(1)[0][0] if categories else "")
        view = ResourceView(resource_id, max(seen, key=lambda o: o.observed_at).system_id, category)
    elif hint:
        view = ResourceView(resource_id, *hint)
    else:
        return None
    evidence = [o for o in seen if o.file_id in store.files]  # activity link rows say who owns a record, not its state
    for o in evidence:
        if o.state != "UNKNOWN":
            view.events.append(Event(o.observed_at, o.state, o.file_id, o.captured_at, copy_key(o.role), True, observation=o))
    for s in store.scopes:
        if not (s.complete and s.system_id == view.system_id and s.observed_at <= audit_at):
            continue
        listed = store.listings.get((s.file_id, s.system_id, s.collection, s.role, s.observed_at), ())
        if resource_id in listed:
            continue
        event = Event(s.observed_at, "ABSENT", s.file_id, store.files[s.file_id].captured_at, copy_key(s.role), False, scope=s)
        view.omissions.append(event)
        origin = store.files[s.file_id].origin
        listed_earlier = any(
            store.files[o.file_id].origin == origin and copy_key(o.role) == event.copy and o.observed_at < s.observed_at
            for o in evidence
        )
        if s.file_id in co_files or listed_earlier:
            view.events.append(event)

    for e in view.events:
        current = view.latest.get(e.copy)
        if current is None or _rank(e) > _rank(current):
            view.latest[e.copy] = e
    return view


def newest_explicit(view: ResourceView, states, audit_at: str, copies=None) -> Event | None:
    """The most recent citable observation of the resource in one of `states`."""
    candidates = [
        e for e in view.events
        if e.explicit and e.state in states and e.captured_at <= audit_at and (copies is None or e.copy in copies)
    ]
    return max(candidates, key=lambda e: (e.at, e.captured_at, e.file_id)) if candidates else None


def absence_proof(store: EvidenceStore, view: ResourceView, audit_at: str, co_files: set[str]) -> str:
    """The file to cite for 'this resource is gone'.

    An explicit not-found beats an omission. Among omissions, prefer a file that also lists other records of the
    same person, then one that dumps several copies of the system (an absence proven across primary and replicas),
    then the most recent.
    """
    explicit = newest_explicit(view, {"ABSENT"}, audit_at)
    if explicit:
        return explicit.file_id
    omissions = [e for e in view.omissions if e.captured_at <= audit_at and e.at >= view.last_present]
    if not omissions:
        return ""

    def rank(e: Event) -> tuple:
        copies = store.copies_by_file_system.get((e.file_id, view.system_id), set())
        return (e.file_id in co_files, len(copies) >= 2, e.captured_at, e.file_id)

    return max(omissions, key=rank).file_id
