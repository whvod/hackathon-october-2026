"""Identity resolution: map a request email to a user and every identifier that user held by audit_at."""
from __future__ import annotations

import csv
import hashlib
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

FIELDS = ("email", "phone", "email_hash")


def norm_email(value: str) -> str:
    return value.strip().lower()


def norm_phone(value: str) -> str:
    return re.sub(r"\D", "", value)


def email_hash(email: str) -> str:
    return hashlib.sha256(norm_email(email).encode("utf-8")).hexdigest()


def _norm(field_name: str, value: str) -> str:
    if field_name == "phone":
        return norm_phone(value)
    return norm_email(value)


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


@dataclass
class Subject:
    user_id: str
    name: str
    current: dict  # identifiers valid at audit_at, normalized
    emails: set = field(default_factory=set)  # every email held at or before audit_at
    phones: set = field(default_factory=set)  # normalized digits
    hashes: set = field(default_factory=set)
    audit_ids: list = field(default_factory=list)  # audit rows (<= audit_at) that explain the history
    matched_via: str = "current"  # how the request email matched: current | historical

    def matches_email(self, value: str) -> bool:
        return norm_email(value) in self.emails

    def matches_phone(self, value: str) -> bool:
        return norm_phone(value) in self.phones if value else False

    def matches_hash(self, value: str) -> bool:
        return value.strip().lower() in self.hashes if value else False


class IdentityIndex:
    def __init__(self, dataset_dir: Path):
        self.users = {r["user_id"]: r for r in read_csv(dataset_dir / "user_identities.csv")}
        self.events = defaultdict(list)
        for r in read_csv(dataset_dir / "user_audit_log.csv"):
            self.events[r["user_id"]].append(r)
        for rows in self.events.values():
            rows.sort(key=lambda r: (r["event_time"], r["audit_id"]))

        # Any value a user ever held (current or old/new in the audit log) maps back to that user.
        self._owner = {}
        for uid, user in self.users.items():
            for f in FIELDS:
                self._owner[(f, _norm(f, user[f]))] = uid
        for uid, rows in self.events.items():
            for r in rows:
                for v in (r["old_value"], r["new_value"]):
                    self._owner[(r["field_name"], _norm(r["field_name"], v))] = uid

    def lookup_user_id(self, email: str) -> str | None:
        return self._owner.get(("email", norm_email(email)))

    def subject_at(self, user_id: str, audit_at: str, matched_email: str | None = None) -> Subject:
        user = self.users[user_id]
        events = [e for e in self.events.get(user_id, []) if e["event_time"] <= audit_at]

        values = {f: set() for f in FIELDS}
        current = {}
        for f in FIELDS:
            f_events = [e for e in self.events.get(user_id, []) if e["field_name"] == f]
            initial = f_events[0]["old_value"] if f_events else user[f]
            current[f] = _norm(f, initial)
            values[f].add(current[f])
            for e in f_events:
                if e["event_time"] <= audit_at:
                    current[f] = _norm(f, e["new_value"])
                    values[f].add(current[f])
        # Every email the user held implies a hash even if the audit log lacks the hash row.
        values["email_hash"] |= {email_hash(e) for e in values["email"]}

        subject = Subject(
            user_id=user_id,
            name=user["name"],
            current=current,
            emails=values["email"],
            phones=values["phone"],
            hashes=values["email_hash"],
            audit_ids=[e["audit_id"] for e in events],
        )
        if matched_email is not None:
            subject.matched_via = "current" if norm_email(matched_email) == current["email"] else "historical"
        return subject

    def resolve(self, email: str, audit_at: str) -> Subject | None:
        uid = self.lookup_user_id(email)
        return self.subject_at(uid, audit_at, email) if uid else None


def _main() -> None:
    root = Path(__file__).resolve().parent.parent
    index = IdentityIndex(root / "dataset")
    rows = read_csv(root / "dataset" / "deletion_requests.csv")
    via = defaultdict(int)
    unresolved = []
    for r in rows:
        s = index.resolve(r["email"], r["audit_at"])
        if s is None:
            unresolved.append(r["case_id"])
        else:
            via[s.matched_via] += 1
    print(f"cases={len(rows)} resolved={len(rows) - len(unresolved)} unresolved={unresolved}")
    print(dict(via))
    case = rows[0]
    s = index.resolve(case["email"], case["audit_at"])
    print(case["case_id"], s)


if __name__ == "__main__":
    sys.exit(_main())
