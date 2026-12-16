"""The 66-book canon: codes, chapter counts, names (pt/en/es), and reference parsing.

References are written ``jhn 3:16-18`` / ``gen 1-3`` / ``psa 119`` in files; reading accepts any of
the three languages' names and ``:`` or ``.`` as the chapter/verse separator (``João 3.16``).
"""
from __future__ import annotations

import re
from typing import Optional

from .common import fold_accents

# code, chapters, Portuguese abbreviation (the one the shipped chapter files use)
_CORE = """gen 50 Gn|exo 40 Ex|lev 27 Lv|num 36 Nm|deu 34 Dt|jos 24 Js|jdg 21 Jz|rut 4 Rt|1sa 31 1Sm|2sa 24 2Sm
1ki 22 1Rs|2ki 25 2Rs|1ch 29 1Cr|2ch 36 2Cr|ezr 10 Ed|neh 13 Ne|est 10 Et|job 42 Jó|psa 150 Sl|pro 31 Pv
ecc 12 Ec|sng 8 Ct|isa 66 Is|jer 52 Jr|lam 5 Lm|ezk 48 Ez|dan 12 Dn|hos 14 Os|jol 3 Jl|amo 9 Am|oba 1 Ob
jon 4 Jn|mic 7 Mq|nam 3 Na|hab 3 Hc|zep 3 Sf|hag 2 Ag|zec 14 Zc|mal 4 Ml|mat 28 Mt|mrk 16 Mc|luk 24 Lc
jhn 21 Jo|act 28 At|rom 16 Rm|1co 16 1Co|2co 13 2Co|gal 6 Gl|eph 6 Ef|php 4 Fp|col 4 Cl|1th 5 1Ts|2th 3 2Ts
1ti 6 1Tm|2ti 4 2Tm|tit 3 Tt|phm 1 Fm|heb 13 Hb|jas 5 Tg|1pe 5 1Pe|2pe 3 2Pe|1jn 5 1Jo|2jn 1 2Jo|3jn 1 3Jo
jud 1 Jd|rev 22 Ap"""

_PT = ("Gênesis,Êxodo,Levítico,Números,Deuteronômio,Josué,Juízes,Rute,1 Samuel,2 Samuel,1 Reis,2 Reis,"
       "1 Crônicas,2 Crônicas,Esdras,Neemias,Ester,Jó,Salmos,Provérbios,Eclesiastes,Cânticos,Isaías,Jeremias,"
       "Lamentações,Ezequiel,Daniel,Oseias,Joel,Amós,Obadias,Jonas,Miqueias,Naum,Habacuque,Sofonias,Ageu,"
       "Zacarias,Malaquias,Mateus,Marcos,Lucas,João,Atos,Romanos,1 Coríntios,2 Coríntios,Gálatas,Efésios,"
       "Filipenses,Colossenses,1 Tessalonicenses,2 Tessalonicenses,1 Timóteo,2 Timóteo,Tito,Filemom,Hebreus,"
       "Tiago,1 Pedro,2 Pedro,1 João,2 João,3 João,Judas,Apocalipse").split(",")
_EN = ("Genesis,Exodus,Leviticus,Numbers,Deuteronomy,Joshua,Judges,Ruth,1 Samuel,2 Samuel,1 Kings,2 Kings,"
       "1 Chronicles,2 Chronicles,Ezra,Nehemiah,Esther,Job,Psalms,Proverbs,Ecclesiastes,Song of Solomon,Isaiah,"
       "Jeremiah,Lamentations,Ezekiel,Daniel,Hosea,Joel,Amos,Obadiah,Jonah,Micah,Nahum,Habakkuk,Zephaniah,"
       "Haggai,Zechariah,Malachi,Matthew,Mark,Luke,John,Acts,Romans,1 Corinthians,2 Corinthians,Galatians,"
       "Ephesians,Philippians,Colossians,1 Thessalonians,2 Thessalonians,1 Timothy,2 Timothy,Titus,Philemon,"
       "Hebrews,James,1 Peter,2 Peter,1 John,2 John,3 John,Jude,Revelation").split(",")
_ES = ("Génesis,Éxodo,Levítico,Números,Deuteronomio,Josué,Jueces,Rut,1 Samuel,2 Samuel,1 Reyes,2 Reyes,"
       "1 Crónicas,2 Crónicas,Esdras,Nehemías,Ester,Job,Salmos,Proverbios,Eclesiastés,Cantares,Isaías,"
       "Jeremías,Lamentaciones,Ezequiel,Daniel,Oseas,Joel,Amós,Abdías,Jonás,Miqueas,Nahúm,Habacuc,Sofonías,"
       "Hageo,Zacarías,Malaquías,Mateo,Marcos,Lucas,Juan,Hechos,Romanos,1 Corintios,2 Corintios,Gálatas,"
       "Efesios,Filipenses,Colosenses,1 Tesalonicenses,2 Tesalonicenses,1 Timoteo,2 Timoteo,Tito,Filemón,"
       "Hebreos,Santiago,1 Pedro,2 Pedro,1 Juan,2 Juan,3 Juan,Judas,Apocalipsis").split(",")
_EXTRA = {"sng": ["Cantares de Salomão", "Cantares", "Cantico dos Canticos", "Canticos"],
          "act": ["Atos dos Apóstolos"], "psa": ["Salmo", "Psalm"], "rev": ["Apocalipse de João", "Revelations"]}


def _norm(s: str) -> str:
    return re.sub(r"[\s.\-_]+", "", fold_accents(s).lower())


def _exact(s: str) -> str:
    return re.sub(r"[\s.\-_]+", "", s.lower())


class Book:
    __slots__ = ("order", "code", "chapters", "abbr", "pt", "en", "es")

    def __init__(self, order, code, chapters, abbr, pt, en, es):
        self.order, self.code, self.chapters, self.abbr, self.pt, self.en, self.es = \
            order, code, chapters, abbr, pt, en, es

    def name(self, lang: str = "pt") -> str:
        return {"pt": self.pt, "en": self.en, "es": self.es}.get(lang, self.pt)

    def to_dict(self) -> dict:
        return {"code": self.code, "order": self.order, "chapters": self.chapters, "abbr": self.abbr,
                "name_pt": self.pt, "name_en": self.en, "name_es": self.es}

    def folder_name(self) -> str:
        """``01. Gênesis`` — how the shipped Bibles name book folders."""
        return f"{self.order:02d}. {self.pt}"

    def file_name(self, chapter: int) -> str:
        width = 3 if self.code == "psa" else 2
        return f"{self.abbr} {chapter:0{width}d}.md"


BOOKS: list = []
BY_CODE: dict = {}
_BY_NAME: dict = {}
for i, item in enumerate(_CORE.replace("\n", "|").split("|")):
    code, n, abbr = item.split()
    b = Book(i + 1, code, int(n), abbr, _PT[i], _EN[i], _ES[i])
    BOOKS.append(b)
    BY_CODE[code] = b
    for key in {code, abbr, b.pt, b.en, b.es, *(_EXTRA.get(code, []))}:
        _BY_NAME.setdefault(_norm(key), b)
_EXACT: dict = {}
for b in BOOKS:
    for key in {b.code, b.abbr, b.pt, b.en, b.es}:
        _EXACT.setdefault(_exact(key), b)
for b in BOOKS:
    _EXACT[_exact(b.abbr)] = b
# Abbreviations that collide (Jn Jonas vs. John): the Portuguese abbreviation wins as written above.
for b in BOOKS:
    _BY_NAME[_norm(b.abbr)] = b
_BY_NAME[_norm("jhn")] = BY_CODE["jhn"]
_BY_NAME[_norm("jon")] = BY_CODE["jon"]


def find_book(name: str) -> Optional[Book]:
    # Accents first: "Jó" (Job) and "Jo" (John) only differ by one.
    return _EXACT.get(_exact(name)) or _BY_NAME.get(_norm(name))


def strip_order_prefix(name: str) -> str:
    """``09. 1 Samuel`` -> ``1 Samuel``; ``01-genesis`` -> ``genesis``."""
    return re.sub(r"^\d+\s*[.\-]\s*", "", name).strip()


_REF = re.compile(
    r"^\s*(?P<book>[1-3]?\s*[^\W\d_][^\d:.\-–—]*?)\s*(?P<ch>\d+)"
    r"(?:\s*[:.]\s*(?P<v1>\d+)(?:\s*[-–]\s*(?P<v2>\d+))?|\s*[-–]\s*(?P<ch2>\d+))?\s*$")


def parse_ref(text: str):
    """-> dict(book, chapter, chapter_end, verse_start, verse_end) or None."""
    m = _REF.match(text.strip())
    if not m:
        return None
    b = find_book(m.group("book"))
    if not b:
        return None
    g = m.groupdict()
    ch = int(g["ch"])
    return {"book": b.code, "chapter": ch, "chapter_end": int(g["ch2"]) if g["ch2"] else ch,
            "verse_start": int(g["v1"]) if g["v1"] else None,
            "verse_end": int(g["v2"]) if g["v2"] else (int(g["v1"]) if g["v1"] else None)}


def format_ref(book: str, chapter: int, v1=None, v2=None, chapter_end=None) -> str:
    """The way references are written in files: code, a colon, ``jhn 3:16-18``."""
    s = f"{book} {chapter}"
    if v1:
        s += f":{v1}" + (f"-{v2}" if v2 and v2 != v1 else "")
    elif chapter_end and chapter_end != chapter:
        s += f"-{chapter_end}"
    return s


def display_ref(ref: dict, lang: str = "pt") -> str:
    """``João 3.16-18`` (pt), ``John 3:16-18`` (en/es) — display only; never written to files."""
    b = BY_CODE[ref["book"]]
    sep = "." if lang == "pt" else ":"
    s = f"{b.name(lang)} {ref['chapter']}"
    if ref.get("verse_start"):
        s += f"{sep}{ref['verse_start']}"
        if ref.get("verse_end") and ref["verse_end"] != ref["verse_start"]:
            s += f"-{ref['verse_end']}"
    elif ref.get("chapter_end") and ref["chapter_end"] != ref["chapter"]:
        s += f"-{ref['chapter_end']}"
    return s


def expand_chapters(ref: dict) -> list:
    """[(book, chapter)] a reference covers; a bare book (chapter 0) is the whole book."""
    b = BY_CODE[ref["book"]]
    last = min(ref["chapter_end"], b.chapters) if ref["chapter"] else b.chapters
    return [(b.code, c) for c in range(max(ref["chapter"], 1), last + 1)]


def compress(chapters: list) -> str:
    """[(gen,1),(gen,2),(exo,1)] -> ``gen 1-2, exo 1``."""
    parts, i = [], 0
    while i < len(chapters):
        book, start = chapters[i]
        j = i
        while j + 1 < len(chapters) and chapters[j + 1] == (book, chapters[j][1] + 1):
            j += 1
        end = chapters[j][1]
        parts.append(f"{book} {start}" if start == end else f"{book} {start}-{end}")
        i = j + 1
    return ", ".join(parts)
