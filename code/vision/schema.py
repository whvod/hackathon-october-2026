"""The contract between the vision model and the rest of the program.

The model is asked to transcribe a screenshot and nothing else: no judgement about deletion, state or ownership.
This module defines the JSON Schema it must follow and validates what comes back, so a malformed or invented
structure is rejected here, with a message that can be shown back to the model, instead of reaching the loader.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = 1  # bump when READING_SCHEMA changes: cached readings are keyed by it


class ReadingError(ValueError):
    """The model's answer does not satisfy the schema. The message is written to be read by the model."""


def _strings(description: str) -> dict:
    return {"type": "array", "items": {"type": "string"}, "description": description}


_PAIR = {
    "type": "object",
    "properties": {"label": {"type": "string"}, "value": {"type": "string"}},
    "required": ["label", "value"],
}

READING_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "The large page heading, exactly as shown."},
        "subtitle": {"type": "string", "description": "The small line directly under the heading, exactly as shown. Empty if none."},
        "badges": _strings("The small status pills beside the heading, exactly as shown."),
        "cards": {"type": "array", "items": _PAIR, "description": "The summary tiles under the tabs: label above, value below."},
        "columns": _strings("Column headers of the main table, left to right."),
        "rows": {
            "type": "array",
            "items": _strings("One string per column, in column order. A blank cell is an empty string."),
            "description": "Every row of the main table, top to bottom.",
        },
        "panel_title": {"type": "string", "description": "Heading of the detail panel on the right, exactly as shown."},
        "panel_fields": {"type": "array", "items": _PAIR, "description": "Label and value of each row of the detail panel."},
    },
    "required": ["title", "subtitle", "badges", "cards", "columns", "rows", "panel_title", "panel_fields"],
}


@dataclass(frozen=True, slots=True)
class Reading:
    title: str
    subtitle: str
    badges: tuple[str, ...]
    cards: tuple[tuple[str, str], ...]
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    panel_title: str
    panel_fields: tuple[tuple[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "subtitle": self.subtitle,
            "badges": list(self.badges),
            "cards": [{"label": k, "value": v} for k, v in self.cards],
            "columns": list(self.columns),
            "rows": [list(row) for row in self.rows],
            "panel_title": self.panel_title,
            "panel_fields": [{"label": k, "value": v} for k, v in self.panel_fields],
        }


def parse_reading(data: str | dict) -> Reading:
    """Validate a model answer (JSON text or an already parsed object) and return it as a Reading."""
    if isinstance(data, str):
        data = _load(data)
    if not isinstance(data, dict):
        raise ReadingError("the answer must be a single JSON object")
    missing = [key for key in READING_SCHEMA["required"] if key not in data]
    if missing:
        raise ReadingError(f"missing keys: {', '.join(missing)}")

    columns = _texts(data["columns"], "columns")
    raw_rows = data["rows"]
    if not isinstance(raw_rows, list):
        raise ReadingError("rows must be a list of rows")
    rows = []
    for number, row in enumerate(raw_rows, 1):
        cells = _texts(row, f"row {number}")
        if len(cells) != len(columns):
            raise ReadingError(f"row {number} has {len(cells)} cells but the table has {len(columns)} columns")
        rows.append(cells)

    return Reading(
        title=_text(data["title"], "title"),
        subtitle=_text(data["subtitle"], "subtitle"),
        badges=_texts(data["badges"], "badges"),
        cards=_pairs(data["cards"], "cards"),
        columns=columns,
        rows=tuple(rows),
        panel_title=_text(data["panel_title"], "panel_title"),
        panel_fields=_pairs(data["panel_fields"], "panel_fields"),
    )


def _load(text: str) -> Any:
    body = text.strip()
    if body.startswith("```"):  # a fenced block is tolerated even though the schema asks for bare JSON
        body = body.split("\n", 1)[1] if "\n" in body else ""
        body = body.rsplit("```", 1)[0]
    try:
        return json.loads(body)
    except json.JSONDecodeError as error:
        raise ReadingError(f"the answer is not valid JSON ({error.msg} at position {error.pos})") from None


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ReadingError(f"{where} must be a string")
    return " ".join(value.split())


def _texts(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ReadingError(f"{where} must be a list of strings")
    return tuple(_text(item, f"{where} item") for item in value)


def _pairs(value: Any, where: str) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, list):
        raise ReadingError(f"{where} must be a list of label/value objects")
    out = []
    for item in value:
        if not isinstance(item, dict) or "label" not in item or "value" not in item:
            raise ReadingError(f"every item of {where} needs a label and a value")
        out.append((_text(item["label"], f"{where} label"), _text(item["value"], f"{where} value")))
    return tuple(out)
