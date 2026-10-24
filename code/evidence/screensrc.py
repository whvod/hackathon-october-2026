"""Screenshot loader: a model's transcription of a console becomes the same observations as every other source.

The vision model only transcribes (vision/schema.py); this module decides what the transcription means.

A screen is full of records that are not the subject's: other customers' rows, a person's neighbouring events. Two
rules keep them out. Only records the data catalog anchors, by resource id or by its label, are observed. And a record
takes identifiers only from the regions of the screen that name it (the page header, its table row, the detail
panel), so one person's row never lends its email to another's. Who owns an anchored record comes from the catalog
link; the screen supplies the state the record is in.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from vision.cache import CACHE_DIR, Recording, Recordings, image_digest
from vision.schema import Reading, parse_reading

from .model import Loaded, Observation, text_tokens

FLOW_OFF = re.compile(r"\b(paused|disabled|stopped|suspended|inactive|off)\b", re.IGNORECASE)
FLOW_ON = re.compile(r"\b(continuous|streaming|syncing|enabled|running|active)\b", re.IGNORECASE)
RESTORE_BLOCKED = re.compile(r"\b(restore (blocked|disabled|denied)|blocked|quarantined)\b", re.IGNORECASE)
DIRECT_IDENTIFIERS = {"email", "phone", "hash"}


@dataclass(frozen=True)
class Catalog:
    """What the activity stream's LINK rows let a screen be tied to."""

    by_resource: dict[str, Observation]
    labels: dict[str, Observation]  # distinctive labels: a file name, a statement number
    references: dict[str, Observation]  # labels that are only a user reference; they bind as a heading, never in passing


@dataclass(frozen=True)
class Region:
    where: str
    names: str  # the text that can name a record
    heading: str  # a heading that names a record when it equals a catalog reference exactly
    text: str  # everything the region shows
    fields: dict[str, str]


def find_recording(path: Path, recordings: Recordings | None = None) -> Recording | None:
    """The recorded model reading of this exact image, if python code/vision/extract.py has made one."""
    return (recordings or Recordings(CACHE_DIR)).find(image_digest(path.read_bytes()))


def reading_text(reading: Reading) -> str:
    lines = [reading.title, reading.subtitle, *reading.badges, *(f"{k}: {v}" for k, v in reading.cards)]
    lines.append(" | ".join(reading.columns))
    lines.extend(" | ".join(row) for row in reading.rows)
    lines.append(reading.panel_title)
    lines.extend(f"{k}: {v}" for k, v in reading.panel_fields)
    return "\n".join(line for line in lines if line)


def regions(reading: Reading) -> list[Region]:
    header = [reading.title, reading.subtitle, *reading.badges, *(f"{k} {v}" for k, v in reading.cards)]
    out = [Region("header", f"{reading.title} {reading.subtitle}", reading.title, " ".join(header), dict(reading.cards))]
    for number, row in enumerate(reading.rows, 1):
        cells = " ".join(row)
        out.append(Region(f"table row {number}", cells, "", cells, dict(zip(reading.columns, row))))
    panel = " ".join([reading.panel_title, *(f"{k} {v}" for k, v in reading.panel_fields)])
    out.append(Region("detail panel", reading.panel_title, reading.panel_title, panel, dict(reading.panel_fields)))
    return out


def gather(reading: Reading, catalog: Catalog) -> dict[str, list[Region]]:
    """Anchored resource id -> the regions of the screen that name it."""
    gathered: dict[str, list[Region]] = {}
    if not catalog.by_resource:
        return gathered
    ids = re.compile(r"(?<![\w-])(" + "|".join(re.escape(r) for r in sorted(catalog.by_resource, key=len, reverse=True)) + r")(?![\w-])")
    for region in regions(reading):
        named = set(ids.findall(region.names))
        named.update(
            link.resource_id
            for label, link in catalog.labels.items()
            if re.search(rf"(?<![\w-]){re.escape(label)}(?![\w-])", region.names)
        )
        if region.heading in catalog.references:
            named.add(catalog.references[region.heading].resource_id)
        for resource_id in sorted(named):
            gathered.setdefault(resource_id, []).append(region)
    return gathered


def screen_state(category: str, text: str, tokens: frozenset) -> str:
    """State a record is shown in. Rules follow derive_state() for the other sources; a screen gives text, not columns."""
    kinds = {kind for kind, _ in tokens}
    if category == "DATA_FLOW":
        if FLOW_OFF.search(text):
            return "DISABLED"
        return "ACTIVE" if FLOW_ON.search(text) else "UNKNOWN"
    if category == "BACKUP_ARCHIVE":
        # An archive that lists the person's data without a block marker can be restored: that is the risk to report.
        return "BLOCKED" if RESTORE_BLOCKED.search(text) else "ACTIVE"
    if category == "ANALYTICS_PROFILE":
        return "IDENTIFIABLE" if kinds & (DIRECT_IDENTIFIERS | {"user"}) else "ANONYMIZED"
    if category == "SUPPORT_MESSAGE":
        return "IDENTIFIABLE" if kinds & {"email", "phone"} else "REDACTED"
    if category == "ACCOUNT_TOMBSTONE":
        return "IDENTIFIABLE" if kinds & DIRECT_IDENTIFIERS else "REDACTED"
    return "PRESENT"


def load_screenshot(file_id: str, recording: Recording, captured_at: str, catalog: Catalog) -> Loaded:
    reading = parse_reading(recording.reading)
    loaded = Loaded()
    for resource_id, named_in in gather(reading, catalog).items():
        link = catalog.by_resource[resource_id]
        text = " ".join(region.text for region in named_in)
        tokens = text_tokens(text)
        fields = {"title": reading.title, "regions": ", ".join(region.where for region in named_in)}
        for region in named_in:
            fields.update(region.fields)
        loaded.observations.append(
            Observation(
                file_id=file_id,
                system_id=link.system_id,
                resource_id=resource_id,
                category=link.category,
                state=screen_state(link.category, text, tokens),
                observed_at=captured_at,
                captured_at=captured_at,
                where=fields["regions"],
                collection="screenshot",
                fields=fields,
                tokens=tokens,
            )
        )
    return loaded


def review(reading: Reading, catalog: Catalog) -> list[str]:
    """What a person should check in a transcription: nothing anchored, or identifiers that contradict the catalog."""
    gathered = gather(reading, catalog)
    notes = []
    if not gathered:
        notes.append("no catalog-anchored record found, so this screenshot yields no observations")
    for resource_id, named_in in gathered.items():
        shown = {value for kind, value in text_tokens(" ".join(r.text for r in named_in)) if kind == "email"}
        owner = catalog.by_resource[resource_id].fields["email"].lower()
        if shown and owner not in shown:
            notes.append(f"{resource_id} is linked to {owner} but the screen shows {', '.join(sorted(shown))}")
    return notes
