"""Small, boring helpers that make values from different vendors comparable.

Most "conflicts" between vendors are not real disagreements, they are
formatting: ``"ACME LIMITED"`` vs ``"Acme Ltd."``, ``"ec1a 1bb"`` vs
``"EC1A1BB"``, ``"SMITH, Jane"`` vs ``"Jane Smith"``. These helpers decide
when two values mean the same thing, so the merge step only reports
conflicts a human should actually look at.
"""

from __future__ import annotations

import re
import unicodedata

# Longest first, so "limited liability company" wins over "limited".
_LEGAL_SUFFIXES = sorted(
    [
        "limited liability partnership",
        "limited liability company",
        "public limited company",
        "limited",
        "ltd",
        "plc",
        "llp",
        "llc",
        "inc",
        "incorporated",
        "corp",
        "corporation",
        "gmbh",
        "ag",
        "sa",
        "bv",
        "pvt",
        "private",
        "co",
        "company",
    ],
    key=len,
    reverse=True,
)
_SUFFIX_RE = re.compile(r"\b(" + "|".join(re.escape(s) for s in _LEGAL_SUFFIXES) + r")\b")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.casefold()


def company_key(name: str) -> str:
    """Comparison key for company names: case, accents, punctuation and legal
    suffixes removed. ``"Acme Widgets Ltd."`` -> ``"acme widgets"``."""
    # Drop dots first so "P.L.C." becomes "plc" rather than "p l c".
    text = _fold(name).replace("&", " and ").replace(".", "")
    text = re.sub(r"[^\w\s]", " ", text)
    text = _SUFFIX_RE.sub(" ", text)
    return " ".join(text.split())


def postcode_key(postcode: str | None) -> str | None:
    if not postcode:
        return None
    return re.sub(r"\s+", "", postcode).upper()


_HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "sir", "dame", "prof"}


def person_name(raw: str) -> str:
    """Normalise a person's name to "First Last".

    Companies House writes officers as ``"SURNAME, Forenames"`` and PSCs as
    ``"Mr Forenames Surname"``. Screening needs one shape.
    """
    raw = raw.strip()
    if "," in raw:
        surname, _, forenames = raw.partition(",")
        raw = f"{forenames.strip()} {surname.strip()}"
    words = [w for w in raw.split() if w.casefold().strip(".") not in _HONORIFICS]
    return " ".join(w.title() if w.isupper() or w.islower() else w for w in words)


def person_key(name: str) -> str:
    return " ".join(sorted(_fold(person_name(name)).split()))
