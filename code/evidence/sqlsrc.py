"""SQL snapshot loader. Files are SQLite-compatible dumps, executed in memory."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from .model import (
    Loaded,
    Observation,
    Scope,
    category_for,
    clean,
    derive_state,
    flatten,
    system_for,
    tokens_from,
)

# Typed tables -> owning system. Each column becomes a field.
TYPED_TABLES = {
    "customer_profiles": "account_service",
    "customer_search_documents": "search_service",
    "search_documents": "search_service",
    "customer_analytics_profiles": "analytics_platform",
    "support_records": "support_platform",
    "customer_exports": "export_service",
    "connector_subscriptions": "integration_service",
    "backup_restore_entries": "backup_service",
    "security_audit_records": "security_service",
}
ROLE_SUFFIXES = ("primary", "failover_replica", "read_replica", "reporting_replica", "replica_ap_south", "replica_eu_west")
HEADER_RE = re.compile(r"^--\s*([A-Za-z ]+):\s*(.+)$")


def _role(table: str) -> tuple[str, str]:
    """Split a table name into (base name, replica role)."""
    for suffix in ROLE_SUFFIXES:
        if table.endswith("_" + suffix):
            return table[: -len(suffix) - 1], suffix
    return table, "snapshot"


def load_sql(file_id: str, path: Path, captured_at: str) -> Loaded:
    text = path.read_text(encoding="utf-8")
    header = {m.group(1).strip().lower(): m.group(2).strip() for m in map(HEADER_RE.match, text.splitlines()) if m}
    snapshot_time = header.get("captured at", captured_at)

    con = sqlite3.connect(":memory:")
    try:
        con.executescript(text)
        con.row_factory = sqlite3.Row
        tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' order by name")]
        scope_times = {}
        if "snapshot_scope" in tables:
            scope_times = {r["origin_system"]: r["captured_at"] for r in con.execute("select * from snapshot_scope")}
        observations: list[Observation] = []
        scopes: list[Scope] = []
        json_roles: list[str] = []
        json_pairs: set[tuple[str, str]] = set()
        for table in tables:
            if table == "snapshot_scope":
                continue
            columns = [r[1] for r in con.execute(f'pragma table_info("{table}")')]
            base, role = _role(table)
            rows = [dict(r) for r in con.execute(f'select * from "{table}"')]
            if "record_json" in columns:
                json_roles.append(role)
                observations += _json_rows(file_id, table, role, rows, snapshot_time, captured_at, json_pairs)
            else:
                observations += _typed_rows(file_id, table, base, role, rows, scope_times, snapshot_time, captured_at, scopes)
        # Every table of a replica file is a full copy of every collection the file mentions, even where it holds no rows.
        for role in json_roles:
            for system, collection in sorted(json_pairs):
                scopes.append(Scope(file_id, system, collection, snapshot_time, role, complete=True))
        return Loaded(observations, scopes)
    finally:
        con.close()


def _json_rows(file_id, table, role, rows, snapshot_time, captured_at, pairs):
    out = []
    for row in rows:
        payload = json.loads(row["record_json"])
        fields = flatten(payload)
        fields["updated_at"] = row.get("updated_at")
        system = row["origin_system"]
        resource = row["resource_id"]
        category = category_for(resource, row["collection_name"])
        pairs.add((system, row["collection_name"]))
        out.append(
            Observation(
                file_id=file_id,
                system_id=system,
                resource_id=resource,
                category=category,
                state=derive_state(category, fields),
                observed_at=snapshot_time,
                captured_at=captured_at,
                where=f"{table}[{resource}]",
                role=role,
                collection=row["collection_name"],
                fields=fields,
                tokens=tokens_from(fields),
            )
        )
    return out


def _typed_rows(file_id, table, base, role, rows, scope_times, snapshot_time, captured_at, scopes):
    system = TYPED_TABLES.get(base)
    if system is None and rows:
        system = system_for(rows[0]["resource_id"])
    if system is None:
        return []
    observed_at = scope_times.get(system, snapshot_time)
    scopes.append(Scope(file_id, system, base, observed_at, role, complete=True))
    out = []
    for row in rows:
        fields = {k: clean(v) for k, v in row.items()}
        resource = row["resource_id"]
        category = category_for(resource)
        out.append(
            Observation(
                file_id=file_id,
                system_id=system,
                resource_id=resource,
                category=category,
                state=derive_state(category, fields),
                observed_at=observed_at,
                captured_at=captured_at,
                where=f"{table}[{resource}]",
                role=role,
                collection=base,
                fields=fields,
                tokens=tokens_from(fields),
            )
        )
    return out
