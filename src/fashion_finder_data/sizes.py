"""Shop sizes on one scale, and the sizes a shopper types.

Shops spell one size many ways: ``EU: 40 x US: 7.5 x UK: 6.5 x CM: 25.5``, ``40``,
``EU 40``, ``40,0``. Filters and size chips compare the common label, ``40``.
"""

from __future__ import annotations

import re
from functools import lru_cache

_LETTER_SIZES = ("XXXS", "XXS", "XS", "S", "M", "L", "XL", "XXL", "XXXL", "4XL", "5XL", "6XL")
_LETTER_RANK = {size: rank for rank, size in enumerate(_LETTER_SIZES)}
_LETTER = r"(?:x{0,3}s|m|x{0,3}l|[2-6]xl)"
_NUMBER = r"\d{2,3}(?:[.,]5)?"
_SIZE_WORD = r"(?:size|méret|meret|méretű|meretu|méretben|meretben)"
_SUFFIX = r"(?:-?\s?(?:es|as|os|ös|ës))"
# "size 42", "méret: M", "42-es", "M-es méret", "42 méret". Case-insensitive.
SIZE_PATTERNS = (
    re.compile(rf"\b{_SIZE_WORD}\s*:?\s*(?P<v>{_LETTER}|{_NUMBER})\b", re.IGNORECASE),
    re.compile(
        rf"(?<![\w&])(?P<v>{_LETTER}|{_NUMBER}){_SUFFIX}(?:\s+{_SIZE_WORD})?(?!\w)",
        re.IGNORECASE,
    ),
    re.compile(rf"(?<![\w&])(?P<v>{_LETTER}|{_NUMBER})\s+{_SIZE_WORD}\b", re.IGNORECASE),
    # A capital letter size on its own ("dress M"), never after "&" as in "H&M".
    re.compile(r"(?<![\w&])(?P<v>XXXS|XXS|XS|S|M|L|XL|XXL|XXXL|[2-6]XL)(?![\w&])"),
    # A bare 30–50 is a shoe or EU clothing size, unless money or a measure follows.
    re.compile(
        r"(?<![\w.,])(?P<v>(?:3\d|4\d|50)(?:[.,]5)?)"
        r"(?!\s*(?:[\d.,]|ft\b|huf\b|forint|%|cm\b|mm\b|ml\b|db\b|l\b|kg\b|g\b|ezer|e\b|k\b))",
        re.IGNORECASE,
    ),
)
_ONE_SIZE = re.compile(
    r"^(?:one\s*size|onesize|os|uni|univerz[aá]lis|egy\s*m[eé]ret|egym[eé]ret)$", re.IGNORECASE
)
_EU = re.compile(r"\bEU\s*:?\s*(\d{2}(?:[.,]\d)?(?:\s+\d/\d)?)", re.IGNORECASE)
# A shoe size with its width letter, "41.5 D"; bra sizes ("75 B") have bands of 60+.
_WIDTH = re.compile(r"^((?:1[6-9]|[2-4]\d|50)(?:[.,]\d)?) ?[A-H]{1,2}$", re.IGNORECASE)
# "36_23" and "36_2_3" mean 36 2/3.
_UNDERSCORE_THIRDS = re.compile(r"^(\d{2})_(\d)_?(\d)$")
_PLAIN_NUMBER = re.compile(r"^(?:EU\s*)?(\d{1,3}(?:[.,]\d+)?)(?:\s*EU)?$", re.IGNORECASE)


@lru_cache(maxsize=8192)
def size_labels(raw: str) -> tuple[str, ...]:
    """One shop size on a common scale: ``EU: 40 x US: 7`` → ``40``; ``M/L`` → ``M``, ``L``."""
    value = re.sub(r"\s+", " ", raw).strip()
    if not value:
        return ()
    if _ONE_SIZE.match(value):
        return ("One size",)
    eu = _EU.search(value)
    if eu:
        return (_number(eu.group(1)),)
    thirds = _UNDERSCORE_THIRDS.match(value)
    if thirds:
        return (f"{thirds[1]} {thirds[2]}/{thirds[3]}",)
    width = _WIDTH.match(value)
    if width:
        return (_number(width.group(1)),)
    plain = _PLAIN_NUMBER.match(value)
    if plain:
        return (_number(plain.group(1)),)
    letter = _letter(value)
    if letter:
        return (letter,)
    parts = [part.strip() for part in value.split("/")]
    if len(parts) > 1 and all(" " not in part for part in parts):
        labels = [label for part in parts for label in size_labels(part)]
        if len(labels) == len(parts):
            return tuple(dict.fromkeys(labels))
    return (value,)


def _number(text: str) -> str:
    value = text.replace(",", ".")
    if "." in value and " " not in value:
        value = value.rstrip("0").rstrip(".")
    return value


def _letter(text: str) -> str | None:
    value = text.upper().replace(" ", "")
    value = {"2XL": "XXL", "3XL": "XXXL", "2XS": "XXS", "3XS": "XXXS"}.get(value, value)
    return value if value in _LETTER_RANK else None


def size_order(label: str) -> tuple:
    """Natural order: letters XXS…6XL, then numbers ascending, then one size, then the rest."""
    if label in _LETTER_RANK:
        return (0, _LETTER_RANK[label], "")
    try:
        return (1, float(label), "")
    except ValueError:
        pass
    if label == "One size":
        return (2, 0, "")
    return (3, 0, label.casefold())


@lru_cache(maxsize=16_384)
def offer_size_labels(sizes: tuple[str, ...]) -> frozenset[str]:
    return frozenset(label for size in sizes for label in size_labels(size))


def matches_size(wanted: str, sizes: list[str] | tuple[str, ...]) -> bool:
    """``40`` matches ``EU: 40 x US: 7``; ``M`` matches ``M/L``; ``4`` never matches ``40``."""
    labels = size_labels(wanted)
    if not labels:
        return False
    return labels[0] in offer_size_labels(tuple(sizes))


def size_fit(wanted: str, sizes: list[str] | tuple[str, ...]) -> int | None:
    """0 when the offer lists the size, 1 when it lists no sizes at all, else None.

    Most shops publish no size list (62% of offers on 2026-12-19), so an offer without
    one may well come in the size; it ranks after the offers that list it.
    """
    if not sizes:
        return 1
    return 0 if matches_size(wanted, sizes) else None
