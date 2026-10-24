"""Document loader: text extracted from a PDF becomes the same observations as every other source.

A document names the records it concerns, either by resource id (`support_001`) or by a label that the activity
stream's catalog rows tie to a resource (statement NST-2026-0718-1842 -> export_1842). Identifiers printed in the
document attach to those records. Lines shaped like table rows keep their own identifiers, so one person's row never
lends identifiers to another's.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from .model import (
    RESOURCE_MENTION_RE,
    Loaded,
    Observation,
    category_for,
    resource_prefix,
    system_for,
    tokens_from,
)

PDF_AVAILABLE = importlib.util.find_spec("pypdf") is not None  # optional dependency, see requirements.txt
PHONE_RE = re.compile(r"\+\d[\d\s().\-]{6,}\d")


def extract_pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def _tokens(text: str) -> frozenset:
    phones = {("phone", re.sub(r"\D", "", m.group(0))) for m in PHONE_RE.finditer(text)}
    return tokens_from({"text": text}) | frozenset(phones)


def load_pdf(file_id: str, path: Path, captured_at: str, labels: dict[str, Observation]) -> Loaded:
    try:
        text = extract_pdf_text(path)
    except Exception as error:  # noqa: BLE001 - a damaged PDF is reported, it must not stop the whole run
        return Loaded(problems=[f"unreadable PDF: {type(error).__name__}: {error}"])
    return parse_document(file_id, text, captured_at, labels)


def parse_document(file_id: str, text: str, captured_at: str, labels: dict[str, Observation]) -> Loaded:
    """Observations for the records a document names. `labels` maps a catalog label to the resource it identifies."""
    loaded = Loaded()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    title = lines[0] if lines else ""
    is_attachment = re.search(r"\battachment", text, re.IGNORECASE) is not None
    rows = [line for line in lines if line.count("|") >= 2]
    prose = "\n".join(line for line in lines if line.count("|") < 2)

    def named(chunk: str) -> dict[str, tuple[str, str]]:
        found = {rid: (system_for(rid), category_for(rid)) for rid in RESOURCE_MENTION_RE.findall(chunk)}
        for label, link in labels.items():
            if re.search(rf"(?<![\w-]){re.escape(label)}(?![\w-])", chunk):
                found[link.resource_id] = (link.system_id, link.category)
        for rid, (system, category) in list(found.items()):
            if resource_prefix(rid) == "support" and is_attachment:
                found[rid] = (system, "SUPPORT_ATTACHMENT")  # a document about an uploaded file is the attachment record
        return found

    def observe(resource_id: str, system: str, category: str, chunk: str, where: str) -> None:
        loaded.observations.append(
            Observation(
                file_id=file_id,
                system_id=system,
                resource_id=resource_id,
                category=category,
                state="PRESENT",  # the document shows the record exists
                observed_at=captured_at,
                captured_at=captured_at,
                where=where,
                collection="document",
                fields={"title": title},
                tokens=_tokens(chunk),
            )
        )

    for resource_id, (system, category) in named(prose).items():
        observe(resource_id, system, category, prose, "document")
    for number, row in enumerate(rows, 1):
        for resource_id, (system, category) in named(row).items():
            observe(resource_id, system, category, row, f"table row {number}")
    return loaded
