"""Canonical parser for Bible and Christian Science (Concord-style) citations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Union

from .textutil import ROMAN_RE, roman_to_int


@dataclass(frozen=True)
class BibleCitation:
    work_id: str
    book_slug: str
    book_display: str
    chapter_start: int
    verse_start: Optional[int]
    chapter_end: int
    verse_end: Optional[int]

    def format(self) -> str:
        if self.verse_start is None:
            if self.chapter_end == self.chapter_start:
                return f"{self.book_display} {self.chapter_start}"
            return f"{self.book_display} {self.chapter_start}-{self.chapter_end}"
        if self.chapter_end == self.chapter_start:
            if self.verse_end is None or self.verse_end == self.verse_start:
                return f"{self.book_display} {self.chapter_start}:{self.verse_start}"
            return f"{self.book_display} {self.chapter_start}:{self.verse_start}-{self.verse_end}"
        return f"{self.book_display} {self.chapter_start}:{self.verse_start}-{self.chapter_end}:{self.verse_end}"


@dataclass(frozen=True)
class PageLineCitation:
    work_id: str
    abbrev: str
    page_start: str
    line_start: Optional[int]
    page_end: str
    line_end: Optional[int]

    def format(self) -> str:
        if self.line_start is None:
            if self.page_end == self.page_start:
                return f"{self.abbrev} {self.page_start}"
            return f"{self.abbrev} {self.page_start}-{self.page_end}"
        if self.page_end == self.page_start:
            if self.line_end is None or self.line_end == self.line_start:
                return f"{self.abbrev} {self.page_start}:{self.line_start}"
            return f"{self.abbrev} {self.page_start}:{self.line_start}-{self.line_end}"
        return f"{self.abbrev} {self.page_start}:{self.line_start}-{self.page_end}:{self.line_end}"


Citation = Union[BibleCitation, PageLineCitation]

# Canonical KJV Bible books in order: (slug, display_name, aliases)
BIBLE_BOOKS: List[Tuple[str, str, List[str]]] = [
    ("genesis", "Genesis", ["gen", "ge", "gn"]),
    ("exodus", "Exodus", ["exod", "ex", "exo"]),
    ("leviticus", "Leviticus", ["lev", "le", "lv"]),
    ("numbers", "Numbers", ["num", "nu", "nm", "nb"]),
    ("deuteronomy", "Deuteronomy", ["deut", "dt", "deu"]),
    ("joshua", "Joshua", ["josh", "jos", "jsh"]),
    ("judges", "Judges", ["judg", "jdg", "jg", "jdgs"]),
    ("ruth", "Ruth", ["rth", "ru"]),
    ("i_samuel", "1 Samuel", ["1 sam", "1 samuel", "i sam", "i samuel", "1st samuel", "1st sam", "1sa"]),
    ("ii_samuel", "2 Samuel", ["2 sam", "2 samuel", "ii sam", "ii samuel", "2nd samuel", "2nd sam", "2sa"]),
    ("i_kings", "1 Kings", ["1 kgs", "1 kings", "1 ki", "i kings", "i kgs", "i ki", "1st kings", "1st kgs", "1ki"]),
    ("ii_kings", "2 Kings", ["2 kgs", "2 kings", "2 ki", "ii kings", "ii kgs", "ii ki", "2nd kings", "2nd kgs", "2ki"]),
    ("i_chronicles", "1 Chronicles", ["1 chron", "1 chr", "1 chronicles", "i chron", "i chr", "i chronicles", "1st chronicles", "1ch"]),
    ("ii_chronicles", "2 Chronicles", ["2 chron", "2 chr", "2 chronicles", "ii chron", "ii chr", "ii chronicles", "2nd chronicles", "2ch"]),
    ("ezra", "Ezra", ["ezr"]),
    ("nehemiah", "Nehemiah", ["neh", "ne"]),
    ("esther", "Esther", ["esth", "est", "es"]),
    ("job", "Job", ["jb"]),
    ("psalms", "Psalms", ["ps", "psa", "psm", "pss", "psalm"]),
    ("proverbs", "Proverbs", ["prov", "pro", "pr", "prv"]),
    ("ecclesiastes", "Ecclesiastes", ["eccl", "ecc", "eccles", "qoh"]),
    ("song_of_solomon", "Song of Solomon", ["song", "sos", "sng", "song of songs", "cant", "canticles"]),
    ("isaiah", "Isaiah", ["isa", "is"]),
    ("jeremiah", "Jeremiah", ["jer", "je", "jr"]),
    ("lamentations", "Lamentations", ["lam", "la"]),
    ("ezekiel", "Ezekiel", ["ezek", "eze", "ezk"]),
    ("daniel", "Daniel", ["dan", "da", "dn"]),
    ("hosea", "Hosea", ["hos", "ho"]),
    ("joel", "Joel", ["jl", "joe"]),
    ("amos", "Amos", ["am", "amo"]),
    ("obadiah", "Obadiah", ["obad", "ob", "oba"]),
    ("jonah", "Jonah", ["jon", "jnh"]),
    ("micah", "Micah", ["mic", "mi"]),
    ("nahum", "Nahum", ["nah", "na"]),
    ("habakkuk", "Habakkuk", ["hab", "hb"]),
    ("zephaniah", "Zephaniah", ["zeph", "zep", "zp"]),
    ("haggai", "Haggai", ["hag", "hg"]),
    ("zechariah", "Zechariah", ["zech", "zec", "zc"]),
    ("malachi", "Malachi", ["mal", "ml"]),
    ("matthew", "Matthew", ["matt", "mat", "mt"]),
    ("mark", "Mark", ["mk", "mrk", "mr"]),
    ("luke", "Luke", ["lk", "luk", "lu"]),
    ("john", "John", ["jn", "jhn", "joh"]),
    ("acts", "Acts", ["act", "ac", "acts of the apostles"]),
    ("romans", "Romans", ["rom", "ro", "rm"]),
    ("i_corinthians", "1 Corinthians", ["1 cor", "1 corinthians", "i cor", "i corinthians", "1st corinthians", "1co"]),
    ("ii_corinthians", "2 Corinthians", ["2 cor", "2 corinthians", "ii cor", "ii corinthians", "2nd corinthians", "2co"]),
    ("galatians", "Galatians", ["gal", "ga"]),
    ("ephesians", "Ephesians", ["eph", "ep"]),
    ("philippians", "Philippians", ["phil", "php", "pp"]),
    ("colossians", "Colossians", ["col", "co"]),
    ("i_thessalonians", "1 Thessalonians", ["1 thess", "1 thes", "1 thessalonians", "i thess", "i thessalonians", "1st thessalonians", "1th"]),
    ("ii_thessalonians", "2 Thessalonians", ["2 thess", "2 thes", "2 thessalonians", "ii thess", "ii thessalonians", "2nd thessalonians", "2th"]),
    ("i_timothy", "1 Timothy", ["1 tim", "1 ti", "1 timothy", "i tim", "i timothy", "1st timothy"]),
    ("ii_timothy", "2 Timothy", ["2 tim", "2 ti", "2 timothy", "ii tim", "ii timothy", "2nd timothy"]),
    ("titus", "Titus", ["tit", "ti"]),
    ("philemon", "Philemon", ["philem", "phm", "phlm"]),
    ("hebrews", "Hebrews", ["heb", "he"]),
    ("james", "James", ["jas", "jm", "jam"]),
    ("i_peter", "1 Peter", ["1 pet", "1 pe", "1 pt", "1 peter", "i pet", "i peter", "1st peter"]),
    ("ii_peter", "2 Peter", ["2 pet", "2 pe", "2 pt", "2 peter", "ii pet", "ii peter", "2nd peter"]),
    ("i_john", "1 John", ["1 john", "1 jn", "1 jo", "i john", "i jn", "1st john"]),
    ("ii_john", "2 John", ["2 john", "2 jn", "2 jo", "ii john", "ii jn", "2nd john"]),
    ("iii_john", "3 John", ["3 john", "3 jn", "3 jo", "iii john", "iii jn", "3rd john"]),
    ("jude", "Jude", ["jud", "jd"]),
    ("revelation", "Revelation", ["rev", "re", "rv", "revelations", "apocalypse"]),
]

BIBLE_BOOK_DISPLAY: Dict[str, str] = {slug: disp for slug, disp, _ in BIBLE_BOOKS}
BIBLE_BOOK_ORDER: Dict[str, int] = {slug: i + 1 for i, (slug, _, _) in enumerate(BIBLE_BOOKS)}

_BIBLE_ALIAS_MAP: Dict[str, str] = {}
for _slug, _disp, _aliases in BIBLE_BOOKS:
    for _name in [_slug, _slug.replace("_", " "), _disp, *_aliases]:
        _key = re.sub(r"[.\s]+", " ", _name.strip().lower())
        _BIBLE_ALIAS_MAP[_key] = _slug
        _BIBLE_ALIAS_MAP[_key.replace(" ", "")] = _slug

# Canonical Christian Science work aliases (Concord abbreviations + full names)
WORK_REGISTRY: List[Tuple[str, str, List[str]]] = [
    ("sh", "SH", ["sh", "s&h", "shkts", "science and health", "science & health", "science and health with key to the scriptures"]),
    ("sh-1875", "SH-1875", ["sh-1875", "sh1875", "science and health 1875", "1st edition science and health"]),
    ("mis", "Mis.", ["mis", "mis.", "misc", "miscellaneous writings", "miscellaneous writings 1883-1896"]),
    ("my", "My.", ["my", "my.", "miscellany", "first church of christ, scientist, and miscellany", "the first church of christ, scientist, and miscellany"]),
    ("man", "Man.", ["man", "man.", "manual", "church manual", "manual of the mother church"]),
    ("ret", "Ret.", ["ret", "ret.", "retrospection", "retrospection and introspection"]),
    ("un", "Un.", ["un", "un.", "unity", "unity of good"]),
    ("pul", "Pul.", ["pul", "pul.", "pulpit", "pulpit and press"]),
    ("rud", "Rud.", ["rud", "rud.", "rudimental", "rudimental divine science"]),
    ("no", "No.", ["no", "no.", "no and yes"]),
    ("pan", "Pan.", ["pan", "pan.", "pantheism", "christian science versus pantheism"]),
    ("msg00", "'00", ["'00", "msg00", "message 1900", "message to the mother church 1900"]),
    ("msg01", "'01", ["'01", "msg01", "message 1901", "message to the mother church 1901"]),
    ("msg02", "'02", ["'02", "msg02", "message 1902", "message to the mother church 1902"]),
    ("hea", "Hea.", ["hea", "hea.", "christian healing"]),
    ("peo", "Peo.", ["peo", "peo.", "people's idea of god", "the people's idea of god"]),
    ("po", "Po.", ["po", "po.", "poems"]),
    ("cc", "CC", ["cc", "christ and christmas"]),
    ("pw", "PW", ["pw", "prose works", "prose works other than science and health"]),
    ("hymnal-1909", "Hymnal-1909", ["hymnal-1909", "hymnal 1909"]),
    ("kimball-lectures-1921", "Kimball-1921", ["kimball-lectures-1921", "kimball", "lectures and articles"]),
    ("kimball-answers-1909", "Kimball-1909", ["kimball-answers-1909"]),
    ("hanna-legislation-1906", "Hanna-1906", ["hanna-legislation-1906"]),
    ("tomlinson-rev-1922", "Tomlinson-1922", ["tomlinson-rev-1922", "tomlinson"]),
    ("csj", "CSJ", ["csj", "christian science journal"]),
    ("css", "CSS", ["css", "christian science sentinel"]),
]

WORK_ABBREV: Dict[str, str] = {wid: abbrev for wid, abbrev, _ in WORK_REGISTRY}
_WORK_ALIAS_MAP: Dict[str, str] = {}
for _wid, _abbrev, _aliases in WORK_REGISTRY:
    for _a in [_wid, _abbrev, *_aliases]:
        _k = re.sub(r"\s+", " ", _a.strip().lower())
        _WORK_ALIAS_MAP[_k] = _wid
        _WORK_ALIAS_MAP[_k.rstrip(".")] = _wid


def normalize_bible_book(name: str) -> Optional[str]:
    key = re.sub(r"[.\s]+", " ", name.strip().lower()).strip()
    if key in _BIBLE_ALIAS_MAP:
        return _BIBLE_ALIAS_MAP[key]
    compact = key.replace(" ", "")
    return _BIBLE_ALIAS_MAP.get(compact)


def normalize_work_id(name: str) -> Optional[str]:
    key = re.sub(r"\s+", " ", name.strip().lower()).strip()
    if key in _WORK_ALIAS_MAP:
        return _WORK_ALIAS_MAP[key]
    stripped = key.rstrip(".")
    if stripped in _WORK_ALIAS_MAP:
        return _WORK_ALIAS_MAP[stripped]
    return None


def _is_page_token(tok: str) -> bool:
    t = tok.strip().lower()
    return t.isdigit() or bool(ROMAN_RE.match(t))


def _parse_page_line_ref(ref: str, work_id: str, abbrev: str) -> PageLineCitation:
    """Parse the page[:line][-page[:line]|-line] portion of a CS citation."""
    s = ref.strip().replace("–", "-").replace("—", "-")
    # Pattern: page_start[:line_start] [ - (page_end:line_end | line_end | page_end) ]
    m = re.match(
        r"^(?P<ps>[ivxlcdm]+|\d+)(?::(?P<ls>\d+))?(?:\s*-\s*(?:(?P<pe>[ivxlcdm]+|\d+):(?P<le>\d+)|(?P<end_num>[ivxlcdm]+|\d+)))?$",
        s,
        re.IGNORECASE,
    )
    if not m:
        raise ValueError(f"Invalid page:line reference {ref!r} for work {work_id}")

    ps = m.group("ps").lower() if not m.group("ps").isdigit() else str(int(m.group("ps")))
    ls = int(m.group("ls")) if m.group("ls") else None

    if m.group("pe"):
        pe = m.group("pe").lower() if not m.group("pe").isdigit() else str(int(m.group("pe")))
        le = int(m.group("le"))
    elif m.group("end_num"):
        end_tok = m.group("end_num")
        if ls is not None:
            # e.g. 494:10-11 -> same page, line_end = 11
            pe = ps
            le = int(end_tok)
        else:
            # e.g. 494-495 -> whole page range
            pe = end_tok.lower() if not end_tok.isdigit() else str(int(end_tok))
            le = None
    else:
        pe = ps
        le = ls

    return PageLineCitation(
        work_id=work_id,
        abbrev=abbrev,
        page_start=ps,
        line_start=ls,
        page_end=pe,
        line_end=le,
    )


def _parse_bible_ref(ref: str, book_slug: str) -> BibleCitation:
    """Parse chapter[:verse][-chapter:verse|-verse] portion of a Bible citation."""
    s = ref.strip().replace("–", "-").replace("—", "-")
    m = re.match(
        r"^(?P<cs>\d+)(?::(?P<vs>\d+))?(?:\s*-\s*(?:(?P<ce>\d+):(?P<ve>\d+)|(?P<end_num>\d+)))?$",
        s,
    )
    if not m:
        raise ValueError(f"Invalid Bible reference {ref!r} for book {book_slug}")
    cs = int(m.group("cs"))
    vs = int(m.group("vs")) if m.group("vs") else None
    if m.group("ce"):
        ce = int(m.group("ce"))
        ve = int(m.group("ve"))
    elif m.group("end_num"):
        if vs is not None:
            ce = cs
            ve = int(m.group("end_num"))
        else:
            ce = int(m.group("end_num"))
            ve = None
    else:
        ce = cs
        ve = vs
    return BibleCitation(
        work_id="kjv",
        book_slug=book_slug,
        book_display=BIBLE_BOOK_DISPLAY[book_slug],
        chapter_start=cs,
        verse_start=vs,
        chapter_end=ce,
        verse_end=ve,
    )


def parse_citation(raw: str, default_work_id: Optional[str] = None, extra_works: Optional[Dict[str, str]] = None) -> Citation:
    """Parse a single Bible or Christian Science work citation."""
    s = re.sub(r"\s+", " ", raw.strip())
    if not s:
        raise ValueError("Empty citation string")

    # Separate prefix (work or book name) from numeric/roman ref tail
    # Find the rightmost whitespace separating a name from the reference part
    m = re.match(
        r"^(?P<prefix>.+?)\s+(?P<ref>(?:[ivxlcdm]+|\d+)(?::\d+)?(?:\s*[-–—]\s*(?:[ivxlcdm]+|\d+)(?::\d+)?)?)$",
        s,
        re.IGNORECASE,
    )
    if m:
        prefix = m.group("prefix").strip()
        ref = m.group("ref").strip()

        # 1. Check known CS works first
        wid = normalize_work_id(prefix)
        if wid:
            return _parse_page_line_ref(ref, wid, WORK_ABBREV.get(wid, wid))

        # 2. Check extra dynamic works from DB/catalog (e.g. csj-vol01)
        if extra_works:
            p_low = prefix.lower().rstrip(".")
            if p_low in extra_works:
                ewid = extra_works[p_low]
                return _parse_page_line_ref(ref, ewid, prefix)

        # 3. Check Bible books
        bslug = normalize_bible_book(prefix)
        if bslug:
            return _parse_bible_ref(ref, bslug)

        # 4. Allow raw slug-like work_id (e.g. 'csj-vol01 42:1-5')
        if re.match(r"^[a-z0-9][a-z0-9_-]{1,40}$", prefix.lower()):
            return _parse_page_line_ref(ref, prefix.lower(), prefix)

    # No recognized prefix -> if default_work_id provided, parse as bare page:line ref
    if default_work_id:
        return _parse_page_line_ref(s, default_work_id, WORK_ABBREV.get(default_work_id, default_work_id))

    raise ValueError(f"Could not parse citation: {raw!r}")


def parse_citation_list(raw: str, extra_works: Optional[Dict[str, str]] = None) -> List[Citation]:
    """
    Parse semicolon- and comma-separated Christian Science citation lists with inheritance, e.g.:
      'SH 494:10-11; 468:9-15; 495:1-2'
      'Gen. 1:1-3, 26-27; John 1:1-5'
    """
    results: List[Citation] = []
    last_work_id: Optional[str] = None
    last_bible_book: Optional[str] = None
    last_bible_chapter: Optional[int] = None
    last_page: Optional[str] = None

    for semi_part in re.split(r"\s*;\s*", raw.strip()):
        if not semi_part:
            continue
        comma_parts = [p.strip() for p in semi_part.split(",") if p.strip()]
        for idx, part in enumerate(comma_parts):
            if idx == 0:
                # First piece in a semicolon segment: try full parse first, else inherit work or Bible book
                try:
                    cit = parse_citation(part, extra_works=extra_works)
                except ValueError:
                    if last_bible_book and re.match(r"^\d+:", part):
                        cit = _parse_bible_ref(part, last_bible_book)
                    elif last_work_id:
                        cit = _parse_page_line_ref(part, last_work_id, WORK_ABBREV.get(last_work_id, last_work_id))
                    else:
                        raise
            else:
                # Comma continuation: e.g. '26-27' after 'Gen. 1:1-3', or '20-25' after 'SH 494:10-11'
                if re.match(r"^\d+(?:\s*[-–—]\s*\d+)?$", part):
                    if last_bible_book and last_bible_chapter is not None:
                        cit = _parse_bible_ref(f"{last_bible_chapter}:{part}", last_bible_book)
                    elif last_work_id and last_page is not None:
                        cit = _parse_page_line_ref(f"{last_page}:{part}", last_work_id, WORK_ABBREV.get(last_work_id, last_work_id))
                    else:
                        cit = parse_citation(part, default_work_id=last_work_id, extra_works=extra_works)
                else:
                    try:
                        cit = parse_citation(part, extra_works=extra_works)
                    except ValueError:
                        if last_bible_book and re.match(r"^\d+:", part):
                            cit = _parse_bible_ref(part, last_bible_book)
                        elif last_work_id:
                            cit = _parse_page_line_ref(part, last_work_id, WORK_ABBREV.get(last_work_id, last_work_id))
                        else:
                            raise

            results.append(cit)
            if isinstance(cit, BibleCitation):
                last_bible_book = cit.book_slug
                last_bible_chapter = cit.chapter_end
                last_work_id = None
                last_page = None
            else:
                last_work_id = cit.work_id
                last_page = cit.page_end
                last_bible_book = None
                last_bible_chapter = None

    return results
