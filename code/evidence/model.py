"""Uniform evidence record shared by every loader, plus the helpers that normalize identifiers and states."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

# State vocabulary shared by every source. PRESENT means "a record exists" and is the default when a
# source only lists rows; the others are what ledgers, handover notes and record contents say explicitly.
STATES = ("PRESENT", "ABSENT", "IDENTIFIABLE", "ANONYMIZED", "REDACTED", "ACTIVE", "DISABLED", "BLOCKED", "UNKNOWN")
STATE_ALIASES = {"FOUND": "PRESENT", "NOT_FOUND": "ABSENT"}

# Resource-id prefix -> (owning system, deletion-rule data category).
PREFIX_INFO = {
    "account": ("account_service", "USER_PROFILE"),
    "search": ("search_service", "SEARCH_INDEX_ENTRY"),
    "support": ("support_platform", "SUPPORT_MESSAGE"),
    "analytics": ("analytics_platform", "ANALYTICS_PROFILE"),
    "export": ("export_service", "USER_EXPORT"),
    "data_flow": ("integration_service", "DATA_FLOW"),
    "backup": ("backup_service", "BACKUP_ARCHIVE"),
    "audit_record": ("security_service", "SECURITY_AUDIT_LOG"),
    "tombstone": ("identity_service", "ACCOUNT_TOMBSTONE"),
    "legal_hold": ("legal_service", "LEGAL_HOLD_RECORD"),
    "marketing": ("marketing_platform", "MARKETING_PROFILE"),
    "email_delivery": ("email_delivery_service", "EMAIL_DELIVERY_LOG"),
    "cache": ("cache_service", "CACHE_ENTRY"),
    "object": ("object_storage", "SUPPORT_ATTACHMENT"),
}

# Collections whose category differs from what the resource-id prefix suggests.
COLLECTION_CATEGORY = {
    "ticket_attachments": "SUPPORT_ATTACHMENT",
    "support_conversations": "SUPPORT_MESSAGE",
    "deleted_customer_references": "ACCOUNT_TOMBSTONE",
    "retained_order_records": "LEGAL_HOLD_RECORD",
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
HASH_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")
USER_RE = re.compile(r"\buser_\d+\b")
RESOURCE_RE = re.compile(r"^([a-z]+(?:_[a-z]+)*?)_(\d+)$")
RESOURCE_MENTION_RE = re.compile(r"\b(?:" + "|".join(sorted(PREFIX_INFO, key=len, reverse=True)) + r")_\d+\b")

# Field names whose value is a phone number (digits are compared) or a pointer to another resource.
PHONE_FIELDS = ("phone",)
RESOURCE_LINK_FIELDS = ("source_resource_id",)


@dataclass(slots=True)
class Observation:
    file_id: str  # evidence_NN, or activity_NN for rows taken from the activity stream
    system_id: str
    resource_id: str
    category: str  # deletion-rule data category, "" when unknown
    state: str  # one of STATES
    observed_at: str  # record or snapshot time when the source has one, else the file's capture time
    captured_at: str  # when the evidence file itself was captured (manifest)
    where: str  # table / json path / line number, for debugging
    role: str = ""  # primary, read_replica, failover_replica, ... for database copies
    collection: str = ""
    raw_state: str = ""
    fields: dict[str, Any] = field(default_factory=dict)
    tokens: frozenset = frozenset()  # (kind, value) identifier tokens found in the record

    @property
    def key(self) -> tuple[str, str]:
        return self.system_id, self.resource_id


@dataclass(slots=True)
class Scope:
    """A collection a file lists in full. When `complete`, a resource missing from it is absent from that copy.

    Dumps (SQL tables, bundle snapshots) are complete; lookups, queries and reports are samples and are not.
    """

    file_id: str
    system_id: str
    collection: str
    observed_at: str
    role: str = ""
    complete: bool = False


@dataclass(slots=True)
class Loaded:
    """What one evidence file yielded. `problems` lists anything that could not be interpreted."""

    observations: list[Observation] = field(default_factory=list)
    scopes: list[Scope] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def resource_prefix(resource_id: str) -> str:
    match = RESOURCE_RE.match(resource_id or "")
    return match.group(1) if match else ""


def system_for(resource_id: str, fallback: str = "") -> str:
    return PREFIX_INFO.get(resource_prefix(resource_id), (fallback, ""))[0] or fallback


def category_for(resource_id: str, collection: str = "") -> str:
    """Data category for a resource: the collection wins (attachments, tombstones) over the id prefix."""
    return COLLECTION_CATEGORY.get(collection) or PREFIX_INFO.get(resource_prefix(resource_id), ("", ""))[1]


def normalize_state(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    text = STATE_ALIASES.get(text, text)
    return text if text in STATES else "UNKNOWN"


def as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value in (1, 0):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    return None


def clean(value: Any) -> Any:
    """Treat the null spellings used across dialects as None."""
    if isinstance(value, str) and value.strip().lower() in ("", "null", "none"):
        return None
    return value


def flatten(record: dict, prefix: str = "") -> dict[str, Any]:
    """Flatten nested dicts to dotted keys; lists are kept whole."""
    out: dict[str, Any] = {}
    for key, value in record.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(flatten(value, name + "."))
        else:
            out[name] = clean(value)
    return out


def tokens_from(fields: dict[str, Any], extra: Iterable[Any] = ()) -> frozenset:
    """Identifier tokens found in a record: emails, 64-hex hashes, user refs, phone digits, linked resources."""
    found: set[tuple[str, str]] = set()

    def scan(text: str) -> None:
        found.update(("email", m.group(0).lower()) for m in EMAIL_RE.finditer(text))
        found.update(("hash", m.group(0).lower()) for m in HASH_RE.finditer(text))
        found.update(("user", m.group(0)) for m in USER_RE.finditer(text))

    for name, value in fields.items():
        if value is None or isinstance(value, (bool, int, float)):
            continue
        text = value if isinstance(value, str) else str(value)
        base = name.rsplit(".", 1)[-1].lower()
        if any(base.endswith(p) for p in PHONE_FIELDS):
            digits = re.sub(r"\D", "", text)
            if len(digits) >= 7:
                found.add(("phone", digits))
        elif base in RESOURCE_LINK_FIELDS:
            found.add(("resource", text))
        scan(text)
    for value in extra:
        if isinstance(value, str):
            scan(value)
    return frozenset(found)


PHONE_RE = re.compile(r"\+\d[\d\s().\-]{6,}\d")


def text_tokens(text: str) -> frozenset:
    """Identifier tokens found in free text: emails, hashes, user refs and phone numbers."""
    phones = {("phone", re.sub(r"\D", "", m.group(0))) for m in PHONE_RE.finditer(text)}
    return tokens_from({"text": text}) | frozenset(phones)


def derive_state(category: str, fields: dict[str, Any]) -> str:
    """State implied by a record's own contents, for sources that list rows without stating a result."""
    def present(*names: str) -> bool:
        return any(clean(fields.get(n)) not in (None, "") for n in names)

    if category == "DATA_FLOW":
        enabled = as_bool(fields.get("enabled"))
        return "UNKNOWN" if enabled is None else ("ACTIVE" if enabled else "DISABLED")
    if category == "BACKUP_ARCHIVE":
        allowed = as_bool(fields.get("restore_allowed"))
        return "UNKNOWN" if allowed is None else ("ACTIVE" if allowed else "BLOCKED")
    if category == "ANALYTICS_PROFILE":
        direct = present("email", "phone", "email_hash", "user_id", "customer_reference")
        return "IDENTIFIABLE" if direct else "ANONYMIZED"
    if category == "SUPPORT_MESSAGE":
        direct = present("requester_email", "requester_name", "requester_phone")
        text = str(fields.get("message_text") or "")
        if direct or EMAIL_RE.search(text):
            return "IDENTIFIABLE"
        return "REDACTED"
    if category == "ACCOUNT_TOMBSTONE":
        return "IDENTIFIABLE" if present("name", "full_name", "email", "phone", "email_hash") else "REDACTED"
    return "PRESENT"
