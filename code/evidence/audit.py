"""Loader self-checks that need no gold answers, so they cover every evidence file."""
from __future__ import annotations

from .loader import EvidenceStore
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
