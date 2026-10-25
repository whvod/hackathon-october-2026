"""Log line parsing for the six dialects found in the evidence, normalized to one event dict.

Dialects: key=value, JSON, [bracketed], pipe-delimited, a requestId/message wrapper whose message holds
escaped key=value pairs, and syslog, whose header carries the service and the trace id. Every parser yields
{ts, level, service, trace_id, event, ...attrs}.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from .model import (
    Loaded,
    Observation,
    as_bool,
    category_for,
    clean,
    derive_state,
    normalize_state,
    system_for,
    tokens_from,
)
TS_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\s+(.*)$")
KV_RE = re.compile(r'([A-Za-z_][\w.]*)=("(?:[^"\\]|\\.)*"|[^\s"]\S*)')
BRACKET_RE = re.compile(r"^\[(\w+)\]\s+\[([^\]]+)\]\s+\[([^\]]+)\]\s+(\w+):\s*(.*)$")
# RFC 5424 after the timestamp: <priority>version host app procid msgid structured-data message. The app is the service
# and the procid is the trace id, so neither appears as a key=value pair.
SYSLOG_RE = re.compile(r"^<\d+>\d+\s+\S+\s+(\S+)\s+(\S+)\s+\S+\s+(?:-|\[[^\]]*\])\s+(.*)$")


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return value


def parse_kv(text: str) -> dict[str, str]:
    return {key: _unquote(value) for key, value in KV_RE.findall(text)}


def parse_line(line: str) -> dict | None:
    """Return the normalized event for a log line, or None when the line has no recognizable shape."""
    match = TS_RE.match(line.strip())
    if not match:
        return None
    ts, rest = match.groups()
    if rest.startswith("{"):
        data = json.loads(rest)
        event = {k: v for k, v in data.items() if k not in ("severity", "logger")}
        event["level"] = data.get("severity") or data.get("level")
        event["service"] = data.get("service") or data.get("logger")
    elif rest.startswith("|"):
        parts = [p.strip() for p in rest.split("|", 6)[1:]]
        if len(parts) < 5:
            return None
        level, service, correlator, name = parts[:4]
        event = {"level": level, "service": service, "event": name, **parse_kv(parts[4] if len(parts) > 4 else "")}
        if correlator.startswith("tr-"):
            event["trace_id"] = correlator
    elif rest.startswith("["):
        bracket = BRACKET_RE.match(rest)
        if not bracket:
            return None
        level, service, trace, name, tail = bracket.groups()
        event = {"level": level, "service": service, "trace_id": trace, "event": name, **parse_kv(tail)}
    elif rest.startswith("<"):
        syslog = SYSLOG_RE.match(rest)
        if not syslog:
            return None
        service, procid, message = syslog.groups()
        event = {"service": service, **parse_kv(message)}
        if procid.startswith("tr-"):
            event["trace_id"] = procid
    elif "requestId=" in rest and "message=" in rest:
        outer = parse_kv(rest)
        inner = parse_kv(outer.pop("message", ""))
        request_id = outer.pop("requestId", "")
        event = {"level": outer.pop("level", None), "service": outer.pop("function", None), **outer, **inner}
        if request_id.startswith("tr-"):
            event["trace_id"] = request_id
    else:
        event = parse_kv(rest)
    if not event.get("event"):
        return None
    event["ts"] = ts
    return event


# Attributes that describe the log plumbing rather than the resource.
PLUMBING = {
    "ts", "level", "service", "instance", "pod", "region", "trace_id", "event", "attempt",
    "took_ms", "wait_ms", "duration_ms", "latency_ms", "retry_in_ms", "shard", "function", "requestId",
}
# Attributes holding the identifier a lookup was run with.
KEY_ATTRS = ("lookup_key", "match_key", "subject_key", "subject_ref", "scan_key", "owner_key", "correlation_key")

# The store a contact lookup ran against decides what kind of record it found.
SOURCE_CATEGORY = {"legacy_contact_index": "SECONDARY_IDENTIFIER", "case_archive": "SUPPORT_MESSAGE"}


def _rows_state(event: dict) -> str:
    status, rows = str(event.get("http_status") or ""), str(event.get("rows") or "")
    if status == "404" or rows == "0":
        return "ABSENT"
    return "PRESENT" if status or rows else "UNKNOWN"


def _index_state(event: dict) -> str:
    result = str(event.get("result") or "").lower()
    if result in ("hit", "found"):
        return "PRESENT"
    if result in ("miss", "not_found") or str(event.get("total_hits")) == "0":
        return "ABSENT"
    return "PRESENT" if str(event.get("total_hits") or "0") != "0" else "UNKNOWN"


def _exposed(fields: dict) -> bool:
    count = str(fields.get("direct_identifiers") or "0")
    return bool(fields.get("matched_value")) or (count.isdigit() and int(count) > 0)


def _analytics_state(fields: dict) -> str:
    return "IDENTIFIABLE" if _exposed(fields) else derive_state("ANALYTICS_PROFILE", fields)


def _restore_eval_state(fields: dict) -> str:
    eligible, blocked = as_bool(fields.get("eligible")), as_bool(fields.get("deletion_block"))
    if eligible is None and blocked is None:
        return "UNKNOWN"
    return "BLOCKED" if blocked or eligible is False else "ACTIVE"


def _restore_policy_state(fields: dict) -> str:
    if as_bool(fields.get("archive_present")) is False:
        return "ABSENT"
    return derive_state("BACKUP_ARCHIVE", fields)


def _availability_state(fields: dict) -> str:
    available = as_bool(fields.get("available"))
    return "UNKNOWN" if available is None else ("PRESENT" if available else "ABSENT")


# event -> (category or None to infer from the resource id, state function over (event, fields))
HANDLERS = {
    "profile_lookup_completed": ("USER_PROFILE", lambda e, f: _rows_state(e)),
    "index_query_completed": ("SEARCH_INDEX_ENTRY", lambda e, f: _index_state(e)),
    "connector_config_read_completed": ("DATA_FLOW", lambda e, f: derive_state("DATA_FLOW", f)),
    "connector_heartbeat": ("DATA_FLOW", lambda e, f: derive_state("DATA_FLOW", f)),
    "connector_config_loaded": ("DATA_FLOW", lambda e, f: derive_state("DATA_FLOW", f)),
    "analytics_profile_read_completed": ("ANALYTICS_PROFILE", lambda e, f: _analytics_state(f)),
    "analytics_profile_read": ("ANALYTICS_PROFILE", lambda e, f: _analytics_state(f)),
    "analytics_identity_scan": ("ANALYTICS_PROFILE", lambda e, f: _analytics_state(f)),
    "contact_lookup_completed": ("MARKETING_PROFILE", lambda e, f: _rows_state(e)),
    "support_ticket_read_completed": ("SUPPORT_MESSAGE", lambda e, f: derive_state("SUPPORT_MESSAGE", f)),
    "message_pii_scan": ("SUPPORT_MESSAGE", lambda e, f: "IDENTIFIABLE" if f.get("matched_value") else "REDACTED"),
    "message_read": ("SUPPORT_MESSAGE", lambda e, f: derive_state("SUPPORT_MESSAGE", f)),
    "contact_query_completed": (None, lambda e, f: _rows_state(e)),
    "attachment_pii_scan": ("SUPPORT_ATTACHMENT", lambda e, f: "PRESENT"),
    "audit_record_read_completed": ("SECURITY_AUDIT_LOG", lambda e, f: _rows_state(e)),
    "restore_policy_read_completed": ("BACKUP_ARCHIVE", lambda e, f: _restore_policy_state(f)),
    "restore_candidate_evaluated": ("BACKUP_ARCHIVE", lambda e, f: _restore_eval_state(f)),
    "restore_authorization_completed": (
        "BACKUP_ARCHIVE",
        lambda e, f: "BLOCKED" if str(f.get("decision")).lower() in ("deny", "denied", "block") else "ACTIVE",
    ),
    "export_metadata_read_completed": ("USER_EXPORT", lambda e, f: _availability_state(f)),
    "export_download_check_completed": ("USER_EXPORT", lambda e, f: _availability_state(f)),
    "record_lookup": (None, lambda e, f: normalize_state(f.get("result"))),
    "deletion_marker_check": (None, lambda e, f: "UNKNOWN"),
}


def load_log(file_id: str, path: Path, captured_at: str) -> Loaded:
    loaded = Loaded()
    events = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = parse_line(line)
        except json.JSONDecodeError:
            event = None
        if event is None:
            loaded.problems.append(f"line {number}: unparsed: {line[:80]}")
            continue
        event["_line"] = number
        events.append(event)

    # Lookup keys are logged on the *_started event, which often has no resource id: share them across the trace.
    trace_keys: dict[str, list[tuple[str | None, frozenset]]] = defaultdict(list)
    trace_source: dict[str, str] = {}
    for event in events:
        keys = {k: event[k] for k in KEY_ATTRS if event.get(k)}
        if event.get("trace_id") and keys:
            trace_keys[event["trace_id"]].append((event.get("resource_id"), tokens_from(keys)))
        if event.get("trace_id") and event.get("source"):
            trace_source.setdefault(event["trace_id"], event["source"])
    for event in events:
        if event.get("trace_id") in trace_source:
            event.setdefault("source", trace_source[event["trace_id"]])

    decided: set[tuple[str | None, str]] = set()
    for event in events:
        resource = event.get("resource_id")
        handler = HANDLERS.get(event["event"])
        if resource and handler:
            decided.add((event.get("trace_id"), resource))
            loaded.observations.append(_observe(file_id, captured_at, event, handler, trace_keys))
    seen_fallback: set[tuple[str | None, str]] = set()
    for event in events:
        resource = event.get("resource_id")
        key = (event.get("trace_id"), resource)
        if resource and event["event"] not in HANDLERS and key not in decided and key not in seen_fallback:
            seen_fallback.add(key)
            loaded.observations.append(_observe(file_id, captured_at, event, (None, lambda e, f: "UNKNOWN"), trace_keys))
    return loaded


def _observe(file_id, captured_at, event, handler, trace_keys) -> Observation:
    category, state_of = handler
    resource = event["resource_id"]
    fields = {k: clean(v) for k, v in event.items() if k not in PLUMBING and not k.startswith("_")}
    if event["event"] == "record_lookup":
        category = event.get("record_type")
        system = event.get("system") or system_for(resource)
    else:
        system = system_for(resource, event.get("service") or "")
    category = category or SOURCE_CATEGORY.get(str(event.get("source"))) or category_for(resource)
    inherited: set = set()
    for owner, tokens in trace_keys.get(event.get("trace_id"), []):
        if owner in (None, resource):
            inherited |= tokens
    return Observation(
        file_id=file_id,
        system_id=system,
        resource_id=resource,
        category=category,
        state=state_of(event, fields),
        observed_at=event["ts"],
        captured_at=captured_at,
        where=f"line {event['_line']} ({event['event']})",
        raw_state=str(event.get("result") or event.get("http_status") or ""),
        fields=fields,
        tokens=tokens_from(fields) | frozenset(inherited),
    )
