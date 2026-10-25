"""Loader self-checks that need no gold answers, so they cover every evidence file."""
from __future__ import annotations

from .loader import LOADERS, EvidenceStore
from .model import EMAIL_RE, HASH_RE, USER_RE
from .model import RESOURCE_MENTION_RE as MENTION_RE


def unsurfaced_mentions(store: EvidenceStore) -> dict[str, set[str]]:
    """Resource ids that appear in a file's text but come out of its loader as no observation.

    A resource counts as surfaced when it is an observation's own resource id or a linked-resource token. A screenshot
    shows many records that are not the subject's, so only the ones the data catalog anchors are expected from it.
    """
    anchored = {o.resource_id for o in store.link_rows}
    lost = {}
    for file_id, file in store.files.items():
        if not file.supported:
            continue
        mentioned = set(MENTION_RE.findall(file.text()))
        if file.is_screenshot:
            mentioned &= anchored
        observations = store.by_file.get(file_id, [])
        surfaced = {o.resource_id for o in observations} | {v for o in observations for k, v in o.tokens if k == "resource"}
        if mentioned - surfaced:
            lost[file_id] = mentioned - surfaced
    return lost


def dropped_identifiers(store: EvidenceStore, known: set[tuple[str, str]]) -> dict[str, set[tuple[str, str]]]:
    """Identifiers of known people that a text file contains but that no observation from it carries.

    `known` holds (kind, value) pairs: ("email", lower-case address), ("hash", lower-case sha-256) and ("user", reference).
    An identifier on no observation can never link a record to its person, so a file shape the parser does not understand
    shows up here as a missing identifier, with no gold needed. PDFs and images are read by other means and are left out.
    """
    lost = {}
    for file_id, file in store.files.items():
        if file.suffix not in LOADERS:
            continue
        text = file.text()
        in_text = (
            {("email", m.group(0).lower()) for m in EMAIL_RE.finditer(text)}
            | {("hash", m.group(0).lower()) for m in HASH_RE.finditer(text)}
            | {("user", m.group(0)) for m in USER_RE.finditer(text)}
        )
        carried = {token for o in store.by_file.get(file_id, []) for token in o.tokens}
        missing = (in_text & known) - carried
        if missing:
            lost[file_id] = missing
    return lost
