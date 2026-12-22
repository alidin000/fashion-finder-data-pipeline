"""Accent-insensitive Hungarian/English matching and relevance for shopper search.

Retailer titles and colours are mostly Hungarian; shoppers often type English or
leave out accents. Each query word may match itself or a translation, compared
word by word rather than as a raw substring, so "red" no longer hits "Redőzött".
"""

from __future__ import annotations

import re
from functools import lru_cache

from .hungarian import (
    COLOURS,
    ENGLISH_GENDERS,
    GARMENTS,
    MATERIALS,
    PATTERNS,
    SENSES,
    analyse,
    english_text,
    lemma_of,
    lookup,
)
from .taxonomy import fold

TRANSLATIONS = {
    # Clothing words, for offers whose category is not mapped yet.
    "jacket": ("dzseki",),
    "coat": ("kabat",),
    "dress": ("ruha",),
    "sweater": ("pulover",),
    "jumper": ("pulover",),
    "jeans": ("farmernadrag",),  # "farmer" alone also names denim jackets
    "denim": ("farmer",),
    "trousers": ("nadrag",),
    "pants": ("nadrag",),
    "skirt": ("szoknya",),
    "shorts": ("rovidnadrag",),
    "shoe": ("cipo",),
    "bag": ("taska",),
    "blouse": ("bluz",),
    "boot": ("csizma", "bakancs"),
    "tshirt": ("polo",),  # "póló" is the Hungarian T-shirt; see _T_SHIRT
    "tee": ("polo",),
    "hoodie": ("kapucnis",),
    "trainer": ("sportcipo", "edzocipo"),
    "flipflop": ("papucs",),
    # Sports. Checked against the catalogue on 2026-12-19: "stoplis" (studded) is in 110
    # football boot descriptions; "futófelület" (outsole) is in 216 shoe descriptions,
    # so running asks for the garment compounds, not any word starting "futó".
    "football": ("foci", "futball", "stoplis"),
    "soccer": ("foci", "futball", "stoplis"),
    "running": ("futocipo", "futonadrag", "futopolo", "futoruha"),
    "hiking": ("turacipo", "turabakancs", "turazas"),
    "trekking": ("turacipo", "turabakancs"),
    "tennis": ("tenisz",),
    "yoga": ("joga",),
    "training": ("edzo",),
    "gym": ("edzo", "fitnesz"),
    "fitness": ("fitnesz", "edzo"),
    "basketball": ("kosarlabda",),
    "ski": ("sikabat", "sinadrag", "sidzseki", "siruha", "sialso", "sisapka", "sikesztyu"),
    "swimwear": ("furdoruha", "bikini"),
    # Colours.
    "black": ("fekete",),
    "white": ("feher",),
    "red": ("piros", "voros"),
    "blue": ("kek",),
    "navy": ("sotetkek",),
    "green": ("zold",),
    "yellow": ("sarga",),
    "brown": ("barna",),
    "grey": ("szurke",),
    "gray": ("szurke",),
    "beige": ("bezs",),
    "pink": ("rozsaszin",),
    "purple": ("lila",),
    "orange": ("narancs",),
    "cream": ("krem",),
    "burgundy": ("bordo",),
}
# Whole-word cues: football boot titles name their stud type, "Predator League FG".
WHOLE_TRANSLATIONS = {
    "football": ("fg", "ag", "sg", "tf"),
    "soccer": ("fg", "ag", "sg", "tf"),
}
# Hungarian → English, for Hungarian queries against English titles (Zara /hu/en/)
# and for text-to-photo search, whose model only understands English.
REVERSE: dict[str, str] = {}
for _english, _hungarian in TRANSLATIONS.items():
    for _word in _hungarian:
        REVERSE.setdefault(_word, _english)


def _derived() -> dict[str, tuple[str, ...]]:
    """More English → Hungarian words from the look-search dictionary.

    Only single English words that TRANSLATIONS does not already cover, so its
    deliberate choices ("jeans" is not every "farmer") stand.
    """
    found: dict[str, list[str]] = {}
    pairs = [(word, english) for word, (english, _) in GARMENTS.items()]
    for table in (COLOURS, MATERIALS, PATTERNS):
        pairs += list(table.items())
    for hungarian, english in pairs:
        if " " in english or "-" in english or english in TRANSLATIONS or " " in hungarian:
            continue
        found.setdefault(english, []).append(fold(hungarian))
    return {english: tuple(words) for english, words in found.items()}


DERIVED = _derived()
# Every English word the tables know, singular and plural; never part of a Hungarian compound.
_ENGLISH_WORDS = frozenset(
    form
    for english in {*TRANSLATIONS, *DERIVED, *REVERSE.values()}
    for form in (english, english + "s", english + "es")
)
# Endings a short Hungarian word may carry and still count as that whole word.
WHOLE_WORD_ENDINGS = frozenset(
    ("k", "t", "ok", "ek", "ak", "ot", "et", "at", "ja", "je", "ra", "re", "val", "vel", "ban")
)

SEARCH_FIELDS = ("title", "brand", "description", "category", "source_category", "colour_names")
FIELD_WEIGHTS = {
    "title": 3.0,
    "category": 2.0,
    "source_category": 2.0,
    "colour_names": 1.5,
    "brand": 1.0,
    "description": 0.5,
}
_WORD = re.compile(r"\w+")
# English possessive in a query ("women's coat"); left alone, the "s" would become a word.
_POSSESSIVE = re.compile(r"(?<=\w)['’]s\b")
# "T-shirt" splits into "t" and "shirt", and no title has the word "t".
_T_SHIRT = re.compile(r"\bt[\s-]?shirts?\b", re.IGNORECASE)
# English words that ask for nothing: "shoes for men" must not require the word "for".
ENGLISH_FILLERS = frozenset(
    [
        "a",
        "an",
        "the",
        "for",
        "with",
        "and",
        "or",
        "of",
        "in",
        "on",
        "to",
        "my",
        "me",
        "i",
        "want",
        "need",
        "some",
        "any",
        "looking",
        "please",
    ]
)

# An option is (text, whole): `whole` options must equal a word (English plurals
# allowed); the others may also start or end a word, which covers Hungarian
# endings ("kabátok") and compound heads ("gyapjúkabát").
Option = tuple[str, bool]
Term = tuple[Option, ...]


def row_text(row: dict) -> str:
    return " ".join(str(row.get(field) or "") for field in SEARCH_FIELDS)


def words_of(text: str) -> tuple[str, ...]:
    """Folded words of ``text``, uncached: for reading many texts once (``prepared``)."""
    return tuple(_WORD.findall(fold(text)))


@lru_cache(maxsize=65_536)
def _words(text: str) -> tuple[str, ...]:
    """Folded words; cached, because every search re-reads the same titles."""
    return words_of(text)


def _hungarian_stems(word: str) -> tuple[str, ...]:
    return (
        word,
        *(word.removesuffix(end) for end in ("ok", "ek", "ak", "k") if word.endswith(end)),
    )


def is_gender_word(word: str) -> bool:
    """A folded word that says who an item is for: "men", "női", "gyerek"."""
    lemma = lemma_of(word)
    return word in ENGLISH_GENDERS or bool(lemma and SENSES[lemma].kind == "gender")


def query_terms(query: str | None) -> list[Term]:
    """Return, for each query word, the options that can satisfy it."""
    return [term for _, term in query_words(query)]


def query_words(query: str | None) -> list[tuple[str, Term]]:
    """Each query word that must match, with the options that can satisfy it.

    Who an item is for ("női", "men's") is never a required word: offers carry no gender
    field and most shop titles leave it out, so "női kabát" would otherwise match nothing.
    ``smart_query`` reads it as a filter that only drops items made for someone else.
    English fillers ("shoes for men") are left out too.

    Hungarian writes compounds as one word ("focicipő" for football shoes), so two
    neighbouring words also accept their joined forms: "football shoes" finds "focicipő".
    """
    found = []
    for word in _words(_POSSESSIVE.sub("", _T_SHIRT.sub("tshirt", query or ""))):
        # A lone letter ("H&M" gives "h" and "m") is never a word a title has.
        if len(word) < 2 or word in ENGLISH_FILLERS or is_gender_word(word):
            continue
        found.append((word, _options(word)))
    joined = [set(term) for _, term in found]
    for index in range(len(found) - 1):
        compounds = {
            (head + tail, False)
            for head in _hungarian_forms(found[index][0], found[index][1])
            for tail in _hungarian_forms(found[index + 1][0], found[index + 1][1])
            if head not in tail and tail not in head
        }
        joined[index] |= compounds
        joined[index + 1] |= compounds
    return [(word, tuple(sorted(options))) for (word, _), options in zip(found, joined)]


def _hungarian_forms(word: str, options: Term) -> set[str]:
    """The Hungarian forms among a word's options, the only ones written as compounds."""
    english = {word, word[:-1], word.removesuffix("es")} if word in _ENGLISH_WORDS else set()
    english |= {text for text, _ in options if text in _ENGLISH_WORDS}
    return {text for text, _ in options if len(text) >= 3 and text not in english}


def _options(word: str) -> Term:
    # Short words such as "red" or "bag" must be whole words.
    options: set[Option] = {(word, len(word) < 4)}
    # "boots" also matches a title's "boot"; "dress" keeps its double s.
    if word.endswith("s") and not word.endswith("ss") and len(word) >= 5:
        options.add((word[:-1], False))
    for stem in (word, word.removesuffix("es"), word.removesuffix("s")):
        options.update((hungarian, False) for hungarian in TRANSLATIONS.get(stem, ()))
        options.update((cue, True) for cue in WHOLE_TRANSLATIONS.get(stem, ()))
        # Short derived words ("öv", belt) must be whole, or "bor" would hit "bordó".
        options.update((hungarian, len(hungarian) < 5) for hungarian in DERIVED.get(stem, ()))
    for stem in _hungarian_stems(word):
        if stem in REVERSE:
            options.add((REVERSE[stem], True))
    # A Hungarian ending ("kabátot") also matches the dictionary form and its English.
    lemma = lemma_of(word)
    if lemma and SENSES[lemma].kind not in {"filler", "connector"}:
        if lemma != word:
            options.add((lemma, len(lemma) < 4))
        english = SENSES[lemma].english
        if english and " " not in english and "-" not in english:
            options.add((english.removesuffix("'s"), True))
        if lemma in REVERSE:
            options.add((REVERSE[lemma], True))
    return tuple(sorted(options))


def _quality(options: Term, words: tuple[str, ...]) -> float:
    """1.0 for an exact word, 0.6 for a partial word, 0.0 for no match."""
    best = 0.0
    for text, whole in options:
        for word in words:
            if word in (text, text + "s", text + "es"):
                return 1.0
            if whole and word.startswith(text) and word[len(text) :] in WHOLE_WORD_ENDINGS:
                best = max(best, 0.9)
            if not whole and (
                word.startswith(text) or word.endswith(text) or (len(text) >= 5 and text in word)
            ):
                best = 0.6
    return best


def accepting(options: Term, vocabulary: frozenset[str] | set[str]) -> frozenset[str]:
    """The words of ``vocabulary`` that satisfy one query word: those ``_quality`` scores
    above 0 on their own. A score depends on the word alone, so a catalogue can work this
    out once per query word instead of once per offer (``prepared.Catalogue.accepted``).
    """
    found: set[str] = set()
    for text, whole in options:
        found.update(word for word in (text, text + "s", text + "es") if word in vocabulary)
        if whole:
            found.update(word for end in WHOLE_WORD_ENDINGS if (word := text + end) in vocabulary)
        elif len(text) >= 5:
            # A word that starts or ends with the text also contains it.
            found.update(word for word in vocabulary if text in word)
        else:
            found.update(
                word for word in vocabulary if word.startswith(text) or word.endswith(text)
            )
    return frozenset(found)


def matches_terms(terms: list[Term], text: str | tuple[str, ...]) -> bool:
    """Every query word must appear, in some accepted form, somewhere in ``text``.

    ``text`` may also be its folded words already, as the prepared catalogue keeps them.
    """
    words = text if isinstance(text, tuple) else _words(text)
    return all(_quality(options, words) > 0 for options in terms)


def relevance(terms: list[Term], row: dict) -> float:
    """Score how well a row matches: title hits count most, exact words beat partial ones."""
    return field_relevance(
        terms, {field: _words(str(row.get(field) or "")) for field in FIELD_WEIGHTS}
    )


def field_relevance(terms: list[Term], fields: dict[str, tuple[str, ...]]) -> float:
    """``relevance`` from each field's folded words."""
    return sum(
        max(weight * _quality(options, fields[field]) for field, weight in FIELD_WEIGHTS.items())
        for options in terms
    )


# Things that are not clothing; a search for a garment never wants them. The football shop
# sells balls ("futball-labda"), shin guards and goalkeeper gloves next to its boots and
# names its own shop as their category (2026-12-19), so the words alone matched them all.
# CCC sells shoe care ("Cipőápoló", which also ends in "póló") among its shoes.
# Not "lábszárvédő": Calzedonia sells leg warmers under that name.
GEAR_ENDINGS = ("labda", "sipcsontvedo", "apolo", "talpbetet", "cipofuzo")
GEAR_WORDS = frozenset(("ball", "balls", "shinguard", "shinguards", "shinpad", "shinpads"))
# Kinds a shopper treats as one: a "kabát" search wants the parka a shop files as a
# jacket, and Hungarian shops call a hoodie a "kapucnis felső" (hooded top).
RELATED_TYPES = {
    "coats": {"jackets"},
    "jackets": {"coats"},
    "shirts": {"blouses", "tops"},
    "blouses": {"shirts", "tops"},
    "tops": {"shirts", "blouses", "sweaters"},
    "sweaters": {"tops"},
    "trousers": {"jeans"},
    "jeans": {"trousers"},
}
# Garment words long enough to be the last part of a compound: "focicipő" is a shoe.
_HEADS = sorted(
    {
        (fold(word), category)
        for word, (_, category) in GARMENTS.items()
        if category and " " not in word and len(fold(word)) >= 4
    },
    key=lambda item: -len(item[0]),
)


@lru_cache(maxsize=65_536)
def item_types(text: str) -> frozenset[str]:
    """The kinds of item ``text`` names: clothing categories ("shoes"), or "gear".

    A compound counts by its last part, so "focicipő" names shoes and "kapuskesztyű"
    accessories even where the dictionary lacks the first part.
    """
    types = {
        word.category
        for word in analyse(text)
        if word.kind == "garment"
        and word.category
        # A short stem with an ending is too often a model name: "SALTON" is not "sál".
        and (word.language == "en" or len(word.lemma or "") >= 4 or fold(word.text) == word.lemma)
    }
    for word in _words(text):
        if word in GEAR_WORDS or word.endswith(GEAR_ENDINGS):
            types.add("gear")
        elif lookup(word) is None:
            types.update(
                next(
                    (
                        (category,)
                        for tail, category in _HEADS
                        if word.endswith(tail) and len(word) > len(tail)
                    ),
                    (),
                )
            )
    return frozenset(types)


def fits_type(
    wanted: frozenset[str], title: str, category: str | None = None, brand: str | None = None
) -> bool:
    """False when the title names kinds of item and none is the kind searched for.

    The title is what the shop calls the item. A title that names no kind (a model name
    such as "Predator League FG") still fits; its other text decides. So does an offer
    the shop itself files under the wanted kind. The brand is not read as a kind:
    "POLO RALPH LAUREN-Sukienka" is a dress, and "Top Secret" sells more than tops.
    Gear outranks a garment named beside it: "Cipőápoló … SNEAKERS WHITENER" is shoe
    care, not sneakers, whatever the shop files it under.
    """
    if not wanted:
        return True
    accepted = wanted.union(*(RELATED_TYPES.get(kind, ()) for kind in wanted))
    if brand and brand.strip():
        title = re.sub(re.escape(brand.strip()), " ", title, flags=re.IGNORECASE)
    named = item_types(title)
    if "gear" in named and "gear" not in accepted:
        return False
    return not named or category in accepted or bool(named & accepted)


def english_query(text: str) -> str:
    """Translate Hungarian fashion words for an English-only model; see ``hungarian``."""
    return english_text(analyse(text))


def matches_colour(wanted: str, colours: list[str]) -> bool:
    terms = query_terms(wanted)
    return any(matches_terms(terms, colour) for colour in colours)
