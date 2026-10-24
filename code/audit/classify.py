"""Deterministic request classifier: does the message actually ask for deletion?

Rules, not a model. Returning a Classification keeps the interface stable if a model replaces it later.
A request counts as authorizing deletion when it asks for the account or its data to be deleted, or asks for a
deletion to be verified or finished. Explicit refusals ("do not close the account") are removed before looking for
deletion signals, and when nothing asks for deletion the answer is "no": nothing destructive is authorized by default.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# A negation followed, within a few words, by a deletion verb: "not asking for deletion", "don't delete",
# "without removing any of my records", "Do not close the account".
NEGATED = re.compile(
    r"""\b(?:do\s+not|don'?t|doesn'?t|did\s+not|didn'?t|is\s+not|isn'?t|am\s+not|not|never|without|no\s+need\s+to|
        rather\s+than|instead\s+of)\b
        (?:\W+\w+){0,4}?\W+
        (?:delet\w*|eras\w*|purg\w*|clos(?:e|ed|ing|ure)|remov\w*)""",
    re.IGNORECASE | re.VERBOSE,
)

OBJECT = r"(?:account|profile|personal|data|information|records?|copy|copies|traces?|details|search\s+result|export|file|listing)"

# Signals that the person wants the account or its data gone, or wants that verified or finished.
POSITIVE = re.compile(
    rf"""
    \b(?:delet\w*|eras(?:e|ed|ure|ing)|purg\w*)\b
    | \bclos(?:e|ed|ing|ure)\b
    | \bremov\w*\W+(?:\w+\W+){{0,5}}?{OBJECT}                 # remove the profile / remove records linked to...
    | \b{OBJECT}\W+(?:\w+\W+){{0,6}}?(?:remov\w*|gone)\b      # the account ... has already been removed / is gone
    | \bpermanent(?:ly)?\s+remov\w*
    | eliminar | eliminaci[oó]n | exclu(?:ir|s[aã]o) | supprim\w+ | suppression | l[öo]sch\w+ | cancell\w+
    | 삭제 | 削除 | 删除 | удал\w+
    """,
    re.IGNORECASE | re.VERBOSE,
)


@dataclass(frozen=True)
class Classification:
    authorizes_deletion: bool
    reason: str


def classify(request_text: str) -> Classification:
    text = unicodedata.normalize("NFC", request_text).strip()
    remaining = NEGATED.sub(" ", text)
    if POSITIVE.search(remaining):
        return Classification(True, "asks for deletion, or for a deletion to be verified or finished")
    if NEGATED.search(text):
        return Classification(False, "explicitly declines deletion")
    return Classification(False, "does not ask for deletion")
