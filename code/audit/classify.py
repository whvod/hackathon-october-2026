"""Deterministic request classifier: does the message actually ask for deletion?

Rules, not a model. Returning a Classification keeps the interface stable if a model replaces it later.
A request counts as authorizing deletion when it asks for the account or its data to be deleted, or asks for a
deletion to be verified or finished. Explicit refusals ("do not close the account") are removed before looking for
deletion signals, in English and in every other language the classifier reads, and when nothing asks for deletion the
answer is "no": nothing destructive is authorized by default. A language it does not read (Hindi, for example) is
therefore not a deletion request; no request in the dataset is in one.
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

# Refusals in the other languages the classifier reads, so "Ne supprimez pas mon compte" is a refusal as well.
# Korean, Japanese and German put the negation after the verb, so their patterns look on both sides.
NEGATED_OTHER = re.compile(
    # The words between a negation and the verb are separated by spaces only, so a comma ends the clause:
    # "Ich nutze das Konto nicht mehr, bitte löschen Sie es" is a request, not a refusal.
    r"""(?:\bne[ ]+|\bn')(?:\w+[ ]+){0,4}?(?:supprim|effac|ferm|cl[oô]tur)\w*     # fr: ne supprimez pas, ne veux pas supprimer
        | \bsans\s+(?:supprim|effac)\w*                                          # fr: sans supprimer
        | \bno[ ]+(?:\w+[ ]+){0,3}?(?:elimin|borr)\w*                            # es: no eliminen, no quiero borrar
        | \bsin\s+(?:elimin|borr)\w*                                             # es: sin eliminar
        | \bn[ãa]o[ ]+(?:\w+[ ]+){0,3}?(?:exclu|elimin|apag|remov)\w*            # pt: não excluam, não quero apagar
        | \bsem\s+(?:exclu|elimin|apag|remov)\w*                                 # pt: sem excluir
        | \b(?:nicht|kein\w*)[ ]+(?:\w+[ ]+){0,3}?l[öo]sch\w*                    # de: nicht löschen, keine Löschung
        | \bl[öo]sch\w*(?:[ ]+\w+){0,4}?[ ]+nicht\b                              # de: löschen Sie mein Konto nicht
        | \bне[ ]+(?:\w+[ ]+){0,3}?удал\w*                                       # ru: не удаляйте
        | 삭제[^.!?。]{0,12}?(?:지\s*(?:마|말|않)|안\s*(?:해|하))                    # ko: 삭제하지 마세요, 삭제를 원하지 않습니다
        | (?:削除|删除|刪除)[^.!?。！？]{0,8}?(?:しないで|しない|しません|せず|不要)    # ja: 削除しないでください
        | (?:不要|别|別|请勿|請勿|勿|不用|不需要|不想)\s*\S{0,4}?(?:删除|刪除)         # zh: 不要删除, 请勿删除""",
    re.IGNORECASE | re.VERBOSE,
)

# Typographic apostrophes (phones and word processors type "don’t") are read as the ASCII one.
APOSTROPHES = str.maketrans({c: "'" for c in "\u2018\u2019\u02bc\u2032\uff07"})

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
    text = unicodedata.normalize("NFC", request_text).translate(APOSTROPHES).strip()
    remaining = NEGATED_OTHER.sub(" ", NEGATED.sub(" ", text))
    if POSITIVE.search(remaining):
        return Classification(True, "asks for deletion, or for a deletion to be verified or finished")
    if NEGATED.search(text) or NEGATED_OTHER.search(text):
        return Classification(False, "explicitly declines deletion")
    return Classification(False, "does not ask for deletion")
