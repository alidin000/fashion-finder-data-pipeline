"""What kind of thing an offer is, for the All deals page: fashion, electronics, home…

A shop's definition names its department. A shop that sells one kind of thing (IKEA:
home) puts every offer there. A marketplace such as eMAG is ``mixed``: an offer is
fashion when it has a clothing category or its own category or title names a garment
the search knows ("Női termoleggings"); the others are read from the shop's own category and the title,
in Hungarian or English. What no word names is "other".
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from .taxonomy import CATEGORIES, fold
from .text_match import item_types

DEPARTMENTS: dict[str, str] = {
    "fashion": "Fashion",
    "electronics": "Electronics",
    "home": "Home & garden",
    "beauty": "Beauty & health",
    "toys": "Toys & kids",
    "books": "Books & media",
    "sport": "Sport & outdoor",
    "pets": "Pets",
    "food": "Food & drink",
    "other": "Other",
}
# A shop's department: one of the above, or "mixed" for a marketplace.
SOURCE_DEPARTMENTS = frozenset({*DEPARTMENTS, "mixed"}) - {"other"}

# Folded word stems. A stem of four letters or more matches a word that starts or ends
# with it, which covers Hungarian endings ("asztalok") and compounds ("vászonkép",
# "kutyaeledel"). A shorter stem, or one marked "=", must be the whole word: "tv",
# and "tablet=" so that "vitamin tabletta" stays out of electronics. "bőr" (leather)
# and "bor" (wine) fold the same, and "méz" (honey) and "mez" (jersey) too, so
# neither is a stem.
# Earlier departments win a tie: "kutyaágy" is for pets, "játékkonzol" is electronics.
# Packed lines keep the word lists readable; the formatter would put one per line.
# fmt: off
_STEMS: dict[str, tuple[str, ...]] = {
    # Garments the search's dictionary lacks; it knows the rest (item_types).
    "fashion": (
        "melltarto", "kezeslabas", "fehernemu", "alsonemu", "pizsama", "harisnya",
        "bugyi", "furdoruha", "haloing", "also=", "boxeralso", "alaoltozet", "kontos",
        "ov=", "borov", "szabadido", "overall",
    ),
    "pets": (
        "kutya", "macska", "cica", "allateledel", "allatfelszereles", "akvarium",
        "terrarium", "ragcsalo", "horcsog", "papagaj", "nyakorv", "poraz", "macskaalom",
        "kisallat",
    ),
    "electronics": (
        "telefon", "okostelefon", "mobiltelefon", "laptop", "notebook", "tablet=",
        "monitor", "televizio", "tv", "szamitogep", "pc", "fulhallgato", "hangszoro", "hangfal", "kamera",
        "fenykepezogep", "nyomtato", "router", "konzol", "playstation", "xbox",
        "nintendo", "okosora", "toltokabel", "tolto", "billentyuzet", "eger",
        "processzor", "videokartya", "ssd", "merevlemez", "pendrive", "memoriakartya",
        "hutoszekreny", "hutogep", "fagyaszto", "mosogep", "szaritogep", "mosogatogep",
        "porszivo", "mikrohullamu", "kavefozo", "kavegep", "vizforralo", "turmixgep",
        "konyhagep", "robotgep", "legsuto", "klima", "elektronika", "gamer", "headset",
        "bluetooth", "usb", "hdmi", "smartphone", "headphones", "speaker", "keyboard",
        "mouse", "camera", "printer", "charger", "projektor", "drone", "dron",
        "powerbank", "akkumulator", "haztartasi gep", "elektromos", "ventilator",
        "radiator", "hosugarzo", "holegfuvo", "paramentesito", "legtisztito",
        # A game or DJ "kontroller" ends in "roller" (a sport stem): electronics wins the tie.
        "kontroller", "controller",
        # Laptop lines whose names end in "book" (a books stem): electronics wins the tie.
        "macbook", "chromebook", "elitebook", "probook", "zenbook", "vivobook",
        "thinkbook", "expertbook", "ideapad", "thinkpad",
    ),
    "toys": (
        "jatek", "jatekszer", "lego=", "pluss", "kirako", "puzzle", "tarsasjatek",
        "baba", "babakocsi", "pelenka", "cumi", "bebi", "jatekfigura", "toy", "toys",
    ),
    "books": (
        "konyv", "regeny", "hangoskonyv", "ekonyv", "ebook", "dvd", "bluray", "cd",
        "bakelit", "vinyl", "kotta", "folyoirat", "magazin", "szotar", "tankonyv",
        "mesekonyv", "album", "book", "novel",
    ),
    "beauty": (
        "parfum", "illatszer", "kozmetikum", "kozmetika", "smink", "ruzs",
        "szempillaspiral", "arckrem", "testapolo", "krem", "sampon", "hajbalzsam",
        "hajfestek", "hajszarito", "hajvasalo", "borotva", "fogkefe", "fogkrem",
        "dezodor", "tusfurdo", "szappan", "vitamin", "magnezium", "tabletta", "kapszula",
        "etrendkiegeszito", "gyogyszer",
        "egeszseg", "koromlakk", "napkrem", "perfume", "shampoo", "lipstick",
    ),
    "sport": (
        "sporteszkoz", "fitnesz", "fitness", "kerekpar", "bicikli", "roller", "labda",
        "sulyzo", "joga", "jogamatrac", "futopad", "szobabicikli", "kemping", "sator",
        "halozsak", "horgasz", "horgaszbot", "sieles", "korcsolya", "tenisz",
        "edzogep", "trambulin", "bike", "camping",
    ),
    "food": (
        "elelmiszer", "kave", "tea", "csokolade", "edesseg", "vorosbor", "feherbor",
        "pezsgo", "uditoital",
        "asvanyviz", "fuszer", "teszta", "liszt", "cukor", "sajt", "kolbasz",
        "snack", "chips", "keksz", "muzli", "konzerv", "coffee", "chocolate", "wine",
    ),
    "home": (
        "butor", "kanape", "fotel", "asztal", "szek", "agy", "matrac", "parna", "takaro",
        "agynemu", "fuggony", "szonyeg", "lampa", "izzo", "vilagitas", "polc", "szekreny",
        "komod", "konyha", "edeny", "serpenyo", "labas", "tanyer", "pohar", "bogre",
        "evoeszkoz", "torolkozo", "furdoszoba", "zuhany", "csaptelep", "kert", "kerti",
        "funyiro", "locsolo", "noveny", "viragcserep", "dekoracio", "gyertya",
        "festmeny", "vaszonkep", "kepkeret", "poszter", "falmatrica", "szerszam",
        "furogep", "csavar", "festek", "ragaszto", "barkacs", "tapeta", "csempe",
        "tarolo", "haztartas", "takaritas", "lakberendezes", "festohenger", "spakli",
        "spatula", "vakolat", "gipsz", "gitt=", "glett", "furniture", "lamp",
        "sofa", "garden",
    ),
}
# fmt: on
_WORD = re.compile(r"[a-z0-9]+")


def _prefix(stem: str) -> bool:
    return len(stem) >= 4 and " " not in stem and not stem.endswith("=")


def _index() -> list[tuple[str, frozenset[str], tuple[str, ...]]]:
    """Per department: whole-word stems, and stems that may start or end a word."""
    return [
        (
            key,
            frozenset(stem.rstrip("=") for stem in stems if not _prefix(stem)),
            tuple(stem for stem in stems if _prefix(stem)),
        )
        for key, stems in _STEMS.items()
    ]


_INDEX = _index()


@lru_cache(maxsize=65_536)
def department_of_text(text: str) -> str | None:
    """The department the words of one text name most, or None."""
    folded = fold(text)
    words = _WORD.findall(folded)
    best: tuple[int, str] | None = None
    for key, whole, parts in _INDEX:
        hits = sum(
            word in whole or any(word.startswith(stem) or word.endswith(stem) for stem in parts)
            for word in words
        ) + sum(phrase in folded for phrase in whole if " " in phrase)
        if hits and (best is None or hits > best[0]):
            best = (hits, key)
    return best[1] if best else None


# "Kiegészítő" (accessory) alone names car, baby and gym add-ons as often as fashion
# ones (Kifli files cotton buds under "Cumisüvegek, kiegészítő termékek", GymBeam a
# wrist wrap under "Kiegészítők", 2026-12-22). It counts only beside a fashion word.
_ACCESSORY_WORD = re.compile(r"\bkiegeszito\w*")
_FASHION_CONTEXT = re.compile(r"\b(?:noi|ferfi|divat\w*)\b")


def _garments(text: str) -> frozenset[str]:
    """The garment types a mixed shop's text names, without the generic accessory word."""
    folded = fold(text)
    if not _FASHION_CONTEXT.search(folded):
        folded = _ACCESSORY_WORD.sub(" ", folded)
    return item_types(folded) - {"gear"}


def department_for(row: dict[str, Any], source_department: str) -> str:
    """The department of one offer row from a shop of ``source_department``."""
    if source_department != "mixed":
        return source_department
    texts = (row.get("source_category"), row.get("title"))
    if row.get("category") in CATEGORIES or any(_garments(text) for text in texts if text):
        return "fashion"
    for text in texts:
        if text and (found := department_of_text(text)):
            return found
    return "other"
