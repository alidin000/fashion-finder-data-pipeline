"""Read a shopper's words the way a shop assistant would.

"men's football shoes 42" asks for football shoes, made for men, in size 42. The words
that must appear in an offer are only "football shoes"; "men's" and "42" become filters.
This module finds those filters, puts a shop's many size spellings on one scale, and
decides which offers are made for whom.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from .hungarian import ENGLISH_GENDERS, GENDERS
from .sizes import SIZE_PATTERNS, size_labels
from .taxonomy import fold
from .text_match import Term, _words, is_gender_word, matches_terms, query_terms, query_words

GENDER_CHOICES = ("women", "men", "kids")

# Words in an offer's title, category or address that say who it is for.
_ROW_GENDER_WORDS = {
    "women": {"noi", "nok", "noknek", "women", "womens", "woman", "ladies", "holgy", "damen"},
    "men": {"ferfi", "ferfiak", "ferfiaknak", "men", "mens", "man", "herren"},
    "kids": {
        "gyerek",
        "gyermek",
        "gyerekek",
        "lany",
        "lanyka",
        "fiu",
        "kislany",
        "kisfiu",
        "kids",
        "kid",
        "girls",
        "boys",
        "baby",
        "baba",
        "junior",
        "tini",
    },
}
# Hungarian compounds that start with the word: "férfiing", "gyerekcipő".
_ROW_GENDER_PREFIXES = {"men": ("ferfi",), "kids": ("gyerek", "gyermek")}

# "shoes for men" without "men" leaves a dangling "for".
_FILLER = r"(?:for|a|an|the|and|or|with|in|to|of)"
_DANGLING = re.compile(rf"^(?:{_FILLER}\s+)+|(?:\s+{_FILLER})+$", re.IGNORECASE)
_GENDER_TOKEN = re.compile(r"\w+(?:['’]s)?")


@dataclass
class Understood:
    """What the words asked for. ``words`` must match; the rest are filters."""

    query: str
    words: list[tuple[str, Term]] = field(default_factory=list)
    gender: str | None = None
    size: str | None = None

    def as_dict(self, dropped: list[str]) -> dict:
        return {
            "query": self.query,
            "words": [word for word, _ in self.words if word not in dropped],
            "gender": self.gender,
            "size": self.size,
            "dropped": dropped,
        }


def understand(query: str | None) -> Understood:
    text = query or ""
    size, text = _take_size(text)
    gender, text = _take_gender(text)
    text = _DANGLING.sub("", re.sub(r"\s+", " ", text).strip(" ,;"))
    return Understood(query=text, words=query_words(text), gender=gender, size=size)


def _take_size(text: str) -> tuple[str | None, str]:
    for pattern in SIZE_PATTERNS:
        match = pattern.search(text)
        # Only with other words: a lone "42" is more likely a search for a model number.
        if match and text[: match.start()].strip() + text[match.end() :].strip():
            labels = size_labels(match.group("v"))
            if labels:
                return labels[0], text[: match.start()] + " " + text[match.end() :]
    return None, text


def _take_gender(text: str) -> tuple[str | None, str]:
    found: list[str] = []
    kept = []
    last = 0
    for match in _GENDER_TOKEN.finditer(text):
        word = fold(re.sub(r"['’]s$", "", match.group()))
        if not is_gender_word(word):
            continue
        gender = ENGLISH_GENDERS.get(word) or _hungarian_gender(word)
        if gender:
            found.append(gender)
        kept.append(text[last : match.start()])
        last = match.end()
    kept.append(text[last:])
    # "unisex", or "men's and women's": nothing to filter by.
    choice = found[0] if found and len(set(found)) == 1 else None
    return choice, "".join(kept)


def _hungarian_gender(word: str) -> str | None:
    for hungarian, (_, gender) in GENDERS.items():
        if fold(hungarian) == word or word.startswith(fold(hungarian)):
            return gender
    return None


@lru_cache(maxsize=65_536)
def _genders_of(text: str) -> tuple[frozenset[str], bool]:
    words = set(_words(text))
    found = {
        gender
        for gender, names in _ROW_GENDER_WORDS.items()
        if not names.isdisjoint(words)
        or any(word.startswith(_ROW_GENDER_PREFIXES.get(gender, ("\0",))) for word in words)
    }
    return frozenset(found), "unisex" in words


def offer_genders(row: dict) -> tuple[frozenset[str], bool]:
    """Who an offer says it is for, from its title, categories and address; and unisex."""
    path = urlsplit(row.get("source_url") or "").path.replace("-", " ").replace("_", " ")
    text = " ".join(str(row.get(name) or "") for name in ("title", "category", "source_category"))
    return _genders_of(f"{text} {path}")


def made_for(wanted: str, genders: frozenset[str], unisex: bool) -> bool:
    """Keep an offer unless it names only someone else. Most titles name nobody."""
    return not genders or unisex or wanted in genders


def relax(
    words: list[tuple[str, Term]],
    texts: Sequence[Any],
    match: Callable[[list[Term], Any], bool] = matches_terms,
) -> tuple[list[Term], list[str]]:
    """When no offer has every word, leave words out until some offer matches.

    Words no offer has go first; then the most common word, which says least about what
    was meant ("red football shirt" keeps "football shirt"). Returns the terms to require
    and the words left out, in the order typed. Never leaves out every word. ``texts``
    are offer texts, or whatever ``match`` reads (the search passes its results).
    """
    hits = [sum(1 for text in texts if match([term], text)) for _, term in words]
    kept = [(word, term, count) for (word, term), count in zip(words, hits) if count]
    if not kept:
        return [term for _, term in words], []
    while len(kept) > 1 and not any(match([term for _, term, _ in kept], text) for text in texts):
        kept.remove(max(kept, key=lambda item: item[2]))
    left = {word for word, _, _ in kept}
    return [term for _, term, _ in kept], [word for word, _ in words if word not in left]


# The colour chips, in English; each also finds its Hungarian names ("fekete" for black).
BASIC_COLOURS = (
    "black",
    "white",
    "grey",
    "beige",
    "brown",
    "red",
    "pink",
    "orange",
    "yellow",
    "green",
    "blue",
    "navy",
    "purple",
    "cream",
    "burgundy",
)
_COLOUR_TERMS = {name: query_terms(name) for name in BASIC_COLOURS}


@lru_cache(maxsize=16_384)
def basic_colours(colour_names: str) -> frozenset[str]:
    """The basic colours an offer's colour list (as stored, JSON) names."""
    names = json.loads(colour_names)
    return frozenset(
        basic
        for basic, terms in _COLOUR_TERMS.items()
        if any(matches_terms(terms, name) for name in names)
    )
