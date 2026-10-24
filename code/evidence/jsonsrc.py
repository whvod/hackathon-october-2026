"""JSON evidence loader. Four shapes: snapshot bundles, record ledgers, collection reports, service exports."""
from __future__ import annotations

import json
from pathlib import Path

from .model import (
    Loaded,
    Observation,
    Scope,
    category_for,
    clean,
    derive_state,
    flatten,
    normalize_state,
    system_for,
    tokens_from,
)

REPORT_SYSTEMS = {"customer_analytics_reports": "analytics_platform", "customer_export_jobs": "export_service"}


def load_json(file_id: str, path: Path, captured_at: str) -> Loaded:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "snapshots" in data:
        return Loaded(*_bundle(file_id, data, captured_at))
    if "service_exports" in data:
        return Loaded(*_service_export(file_id, data, captured_at))
    if "origin" in data and "records" in data:
        return Loaded(*_ledger(file_id, data, captured_at))
    if "collection" in data and "records" in data:
        return Loaded(*_report(file_id, data, captured_at))
    raise ValueError(f"unrecognized JSON shape in {path.name}: keys={sorted(data)}")


def _observation(file_id, system, resource, collection, fields, observed_at, captured_at, where, state=None, category=None, raw_state=""):
    category = category if category is not None else category_for(resource, collection)
    return Observation(
        file_id=file_id,
        system_id=system or system_for(resource),
        resource_id=resource,
        category=category,
        state=state or derive_state(category, fields),
        observed_at=observed_at,
        captured_at=captured_at,
        where=where,
        collection=collection,
        raw_state=raw_state,
        fields=fields,
        tokens=tokens_from(fields),
    )


def _history_record(file_id, record, captured_at, where):
    """A ledger-style record: it names the system, the data category and an explicit result."""
    fields = flatten(record)
    state = normalize_state(record.get("result"))
    return _observation(
        file_id,
        record.get("system"),
        record["resource_id"],
        "",
        fields,
        record.get("recorded_at") or captured_at,
        captured_at,
        where,
        state=state,
        category=record.get("record_type") or category_for(record["resource_id"]),
        raw_state=str(record.get("result") or ""),
    )


def _bundle(file_id, data, captured_at):
    observations, scopes = [], []
    for i, snapshot in enumerate(data["snapshots"]):
        store, collection, taken = snapshot["data_store"], snapshot["collection"], snapshot["captured_at"]
        scopes.append(Scope(file_id, store, collection, taken, complete=True))
        for j, record in enumerate(snapshot["records"]):
            where = f"snapshots[{i}].records[{j}]"
            if "record_type" in record and "result" in record:
                observations.append(_history_record(file_id, record, captured_at, where))
                continue
            fields = flatten(record)
            observations.append(_observation(file_id, store, record["resource_id"], collection, fields, taken, captured_at, where))
    return observations, scopes


def _ledger(file_id, data, captured_at):
    observations = [
        _history_record(file_id, record, captured_at, f"records[{i}]") for i, record in enumerate(data["records"])
    ]
    return observations, []


def _report(file_id, data, captured_at):
    collection = data["collection"]
    taken = data["captured_at"]
    system = REPORT_SYSTEMS.get(collection, "")
    scopes = [Scope(file_id, system, collection, taken)] if system else []
    observations = []
    for i, record in enumerate(data["records"]):
        fields = flatten(record)
        observations.append(_observation(file_id, system, record["resource_id"], collection, fields, taken, captured_at, f"records[{i}]"))
    return observations, scopes


def _service_export(file_id, data, captured_at):
    observations, scopes = [], []
    for service, body in data["service_exports"].items():
        for collection, rows in body.items():
            scopes.append(Scope(file_id, service, collection, data["exported_at"]))
            for i, row in enumerate(rows):
                where = f"service_exports.{service}.{collection}[{i}]"
                observations.append(_service_row(file_id, service, collection, row, captured_at, where))
    return observations, scopes


def _service_row(file_id, service, collection, row, captured_at, where):
    observed_at = row.get("observed_at") or captured_at
    resource = row["resource_id"]
    if collection == "profile_lookups":
        fields = {"status_code": row.get("status_code"), **flatten(row.get("profile") or {})}
        state = "ABSENT" if row.get("status_code") == 404 or not row.get("profile") else "PRESENT"
        return _observation(file_id, service, resource, collection, fields, observed_at, captured_at, where, state=state, category="USER_PROFILE")
    if collection == "index_queries":
        hits = row.get("hits") or {}
        fields = {"query": row.get("query"), "hits.total": hits.get("total", 0)}
        for k, doc in enumerate(hits.get("documents") or []):
            fields.update({f"hit{k}.{name}": clean(v) for name, v in doc.items()})
        state = "PRESENT" if hits.get("total", 0) else "ABSENT"
        return _observation(file_id, service, resource, collection, fields, observed_at, captured_at, where, state=state, category="SEARCH_INDEX_ENTRY")
    fields = {k: clean(v) for k, v in flatten({k: v for k, v in row.items() if k != "observed_at"}).items()}
    return _observation(file_id, service, resource, collection, fields, observed_at, captured_at, where)
