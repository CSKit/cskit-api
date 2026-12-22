"""CSKit / Concord partial-passage citation parser & fragment trimmer.

Supports standard Christian Science Bible Lesson / Quarterly / CSKit citation syntax:
  - Starter fragment:   'Mat 10:8 freely'          -> starts at 1st 'freely'
  - Cardinal starter:   'Gen 1:1-5 2nd God'        -> starts at 2nd 'God'
  - Terminator:         '35:19-21 (to .)'          -> ends inclusively at 1st '.'
  - Cardinal terminator:'35:19-21 2nd and (to 3rd .)'
  - Single-line only:   '494:10 only'              -> line 10 only (no paragraph expansion)
  - Cross-page wrap:    '330:11-2'                 -> page 330 line 11 through page 331 line 2
  - Legacy volume tags: 'bible', 'bible_kjv', 'kjv', 'yltbible', 'science_health', 'sh', etc.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from cslib.citations import (
    BIBLE_BOOK_DISPLAY,
    BibleCitation,
    Citation,
    PageLineCitation,
    WORK_ABBREV,
    normalize_bible_book,
    normalize_work_id,
    parse_citation,
    parse_citation_list,
)
from cslib.textutil import roman_to_int


def _int_to_roman(n: int) -> str:
    if n <= 0:
        return str(n)
    pairs = (
        (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
        (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
        (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
    )
    out: List[str] = []
    for val, sym in pairs:
        while n >= val:
            out.append(sym)
            n -= val
    return "".join(out)


ORDINAL_RE = re.compile(r"^(?P<num>\d+)(?:st|nd|rd|th)$", re.IGNORECASE)

# Matches trailing "(to ...)" terminator clause
TERMINATOR_RE = re.compile(r"\(\s*to\s+(?P<spec>[^)]+?)\s*\)\s*$", re.IGNORECASE)

# Legacy CSKit volume names mapped to canonical cslib work_ids
LEGACY_VOLUME_MAP: Dict[str, Tuple[str, str]] = {
    "bible": ("kjv", "bible_kjv"),
    "bible_kjv": ("kjv", "bible_kjv"),
    "kjv": ("kjv", "bible_kjv"),
    "yltbible": ("kjv", "bible_kjv"),  # graceful fallback when YLT is not loaded
    "bible_ylt": ("kjv", "bible_kjv"),
    "science_health": ("sh", "science_health"),
    "science_and_health": ("sh", "science_health"),
    "sh": ("sh", "science_health"),
    "s&h": ("sh", "science_health"),
    "shkts": ("sh", "science_health"),
}


@dataclass(frozen=True)
class FragmentSpec:
    fragment: str
    cardinality: int = 1


@dataclass(frozen=True)
class RichCitation:
    raw: str
    volume_hint: Optional[str]
    legacy_volume_id: str
    citation: Citation
    starter: Optional[FragmentSpec] = None
    terminator: Optional[FragmentSpec] = None
    only_line: bool = False


def _parse_fragment_spec(raw: str) -> Optional[FragmentSpec]:
    s = raw.strip()
    if not s:
        return None
    parts = s.split(None, 1)
    if len(parts) == 2:
        m = ORDINAL_RE.match(parts[0])
        if m:
            return FragmentSpec(fragment=parts[1].strip(), cardinality=max(1, int(m.group("num"))))
    return FragmentSpec(fragment=s, cardinality=1)


# Parsing time grows with the square of the length, so a long string of digits or numerals could
# hold the interpreter for minutes. Real entries, even long lesson lists, are far shorter.
MAX_CITATION_LEN = 500


def _next_page_label(page_label: str) -> str:
    if page_label.isdigit():
        return str(int(page_label) + 1)
    val = roman_to_int(page_label)
    if val is not None:
        return _int_to_roman(val + 1)
    return page_label


def _extract_modifiers(text: str) -> Tuple[str, Optional[FragmentSpec], Optional[FragmentSpec], bool]:
    """Strip trailing '(to ...)', 'only', and starter word fragments from a citation tail."""
    s = re.sub(r"\s+", " ", text.strip())
    terminator: Optional[FragmentSpec] = None
    starter: Optional[FragmentSpec] = None
    only_line = False

    # 1. Extract trailing "(to ...)" terminator if present
    m_term = TERMINATOR_RE.search(s)
    if m_term:
        terminator = _parse_fragment_spec(m_term.group("spec"))
        s = s[: m_term.start()].strip()

    # 2. Extract standalone trailing "only" modifier (e.g. "494:10 only")
    m_only = re.search(r"\bonly\s*$", s, re.IGNORECASE)
    if m_only:
        only_line = True
        s = s[: m_only.start()].strip()

    # 3. Separate core citation (ending in numeric/roman ref) from trailing starter words
    # Example: "Mat 10:8 freely" -> core="Mat 10:8", starter="freely"
    # Example: "35:19-21 2nd and" -> core="35:19-21", starter="2nd and"
    # Example: "1 Cor 13:4-5, 13" -> no starter
    # Find the LAST reference token (digits/roman with optional :digits and optional -ref)
    # followed by non-ref trailing text.
    m_core = re.match(
        r"^(?P<core>.*?(?:[ivxlcdm]+|\d+)(?::\d+)?(?:\s*[-–—]\s*(?:[ivxlcdm]+|\d+)(?::\d+)?)?)\s+(?P<tail>(?:\d+(?:st|nd|rd|th)\s+)?[^\d\-–—:,;()\[\]].*)$",
        s,
        re.IGNORECASE,
    )
    if m_core:
        core_candidate = m_core.group("core").strip()
        tail_candidate = m_core.group("tail").strip()
        # Guard against splitting numbered Bible book names like "1 John 4:8" or "2 Cor 5:17":
        # Strip any leading ordinal ("2nd ", "3rd ") from tail_candidate before checking for digits
        # (so "2nd and" is accepted as a starter, while "John 4:8" is NOT split off from "1").
        tail_body = re.sub(r"^\d+(?:st|nd|rd|th)\s+", "", tail_candidate, flags=re.IGNORECASE)
        if not re.search(r"\d", tail_body):
            # Make sure core_candidate actually ends with a chapter/verse or page/line ref, not a bare leading "1"/"2"/"3"
            if ":" in core_candidate or not re.fullmatch(r"[123]|i{1,3}", core_candidate, re.IGNORECASE):
                starter = _parse_fragment_spec(tail_candidate)
                s = core_candidate

    return s, starter, terminator, only_line


def _expand_cross_page_wrap(cit: Citation) -> Citation:
    """Handle Concord shorthand like '330:11-2' where line_end < line_start -> '330:11-331:2'."""
    if isinstance(cit, PageLineCitation):
        if (
            cit.page_start == cit.page_end
            and cit.line_start is not None
            and cit.line_end is not None
            and cit.line_end < cit.line_start
        ):
            return PageLineCitation(
                work_id=cit.work_id,
                abbrev=cit.abbrev,
                page_start=cit.page_start,
                line_start=cit.line_start,
                page_end=_next_page_label(cit.page_start),
                line_end=cit.line_end,
            )
    return cit


def split_volume_and_citation(
    entry: str, extra_works: Optional[Dict[str, str]] = None
) -> Tuple[Optional[str], str, str]:
    """Split an optional leading volume tag (e.g. 'bible Mat 10:8' or 'science_health 494:10-11').

    Returns (work_id_or_none, legacy_volume_id, citation_remainder).
    """
    s = re.sub(r"\s+", " ", entry.strip())
    if not s:
        return None, "", ""

    parts = s.split(" ", 1)
    first = parts[0].strip()
    rest = parts[1].strip() if len(parts) > 1 else ""
    first_low = first.lower().rstrip(".")

    if rest:
        if first_low in LEGACY_VOLUME_MAP:
            wid, leg = LEGACY_VOLUME_MAP[first_low]
            return wid, leg, rest
        # Check canonical work IDs / abbreviations (e.g. 'mis', 'man', 'ret', 'sh-1875')
        wid = normalize_work_id(first)
        if wid and not normalize_bible_book(first):
            leg = "science_health" if wid == "sh" else wid
            return wid, leg, rest
        if extra_works and first_low in extra_works:
            ewid = extra_works[first_low]
            leg = "science_health" if ewid == "sh" else ("bible_kjv" if ewid == "kjv" else ewid)
            return ewid, leg, rest

    # No explicit legacy volume prefix: detect whether it's bare page:line (Science & Health)
    # e.g. '494:10-11', 'vii:1', '468:9'
    if re.match(r"^(?:[ivxlcdm]+|\d+):\d+", s, re.IGNORECASE):
        return "sh", "science_health", s

    return None, "", s


def parse_rich_citation(
    raw_entry: str,
    explicit_volume: Optional[str] = None,
    extra_works: Optional[Dict[str, str]] = None,
) -> List[RichCitation]:
    """Parse one citation entry (possibly containing comma/semicolon continuations & starter/terminator trims)."""
    s = raw_entry.strip()
    if not s:
        return []
    if len(s) > MAX_CITATION_LEN:
        raise ValueError(f"Citation is too long (maximum {MAX_CITATION_LEN} characters)")

    work_hint: Optional[str] = None
    legacy_vol: str = ""
    remainder = s

    if explicit_volume:
        v_low = explicit_volume.strip().lower().rstrip(".")
        if v_low in LEGACY_VOLUME_MAP:
            work_hint, legacy_vol = LEGACY_VOLUME_MAP[v_low]
        else:
            wid = normalize_work_id(v_low) or (extra_works.get(v_low) if extra_works else None) or v_low
            work_hint = wid
            legacy_vol = "science_health" if wid == "sh" else ("bible_kjv" if wid == "kjv" else wid)
    else:
        work_hint, legacy_vol, remainder = split_volume_and_citation(s, extra_works=extra_works)

    core, starter, terminator, only_line = _extract_modifiers(remainder)

    # Prepend work prefix if a non-Bible work was explicitly specified and core is bare page:line
    parse_target = core
    if work_hint and work_hint != "kjv":
        if re.match(r"^(?:[ivxlcdm]+|\d+)(?::\d+)?(?:\s*[-–—]|$|\s*,|\s*;)", core, re.IGNORECASE):
            prefix = WORK_ABBREV.get(work_hint, work_hint)
            parse_target = f"{prefix} {core}"

    parsed_list = parse_citation_list(parse_target, extra_works=extra_works)
    out: List[RichCitation] = []
    for idx, cit in enumerate(parsed_list):
        cit = _expand_cross_page_wrap(cit)
        leg = legacy_vol
        if not leg:
            if isinstance(cit, BibleCitation):
                leg = "bible_kjv"
            elif cit.work_id == "sh":
                leg = "science_health"
            else:
                leg = cit.work_id
        # Apply starter to first segment and terminator to last segment
        out.append(
            RichCitation(
                raw=s,
                volume_hint=work_hint,
                legacy_volume_id=leg,
                citation=cit,
                starter=starter if idx == 0 else None,
                terminator=terminator if idx == len(parsed_list) - 1 else None,
                only_line=only_line,
            )
        )
    return out


def _find_nth_match(text: str, fragment: str, cardinality: int) -> Optional[re.Match[str]]:
    """Locate the Nth occurrence of a starter/terminator fragment.

    Punctuation fragments ('.', ',', ';', ':', '?', '!') match literally.
    Word fragments match at word boundaries (case-insensitive) with fallback to substring match.
    """
    frag = fragment.strip()
    if not frag:
        return None
    is_punct = all(not ch.isalnum() for ch in frag)
    if is_punct:
        pat = re.compile(re.escape(frag))
    else:
        pat = re.compile(r"\b" + re.escape(frag) + r"\b", re.IGNORECASE)
    matches = list(pat.finditer(text))
    if not matches and not is_punct:
        # Fallback: prefix/substring match (e.g. 'freely' or partial word)
        pat_sub = re.compile(re.escape(frag), re.IGNORECASE)
        matches = list(pat_sub.finditer(text))
    if not matches:
        return None
    idx = min(max(cardinality, 1), len(matches)) - 1
    return matches[idx]


def apply_fragment_trims(
    text: str,
    starter: Optional[FragmentSpec] = None,
    terminator: Optional[FragmentSpec] = None,
) -> str:
    """Trim passage text by optional starter and terminator fragments."""
    result = text
    if starter:
        m = _find_nth_match(result, starter.fragment, starter.cardinality)
        if m:
            result = result[m.start() :]
    if terminator:
        m = _find_nth_match(result, terminator.fragment, terminator.cardinality)
        if m:
            result = result[: m.end()]
    return result.strip()


def format_legacy_citation_label(cit: Citation) -> str:
    """Format citation label cleanly for Pleasant Viewer / legacy CSKit consumers.

    Pleasant Viewer prepends its own detected book label ('KJV ', 'S&H ', etc.),
    so for Science & Health we return '494:10-11' (not 'SH 494:10-11') to avoid 'S&H SH 494:10-11'.
    For Bible we return 'Matthew 10:8'. For other works we return the canonical citation.
    """
    if isinstance(cit, BibleCitation):
        return cit.format()
    if cit.work_id == "sh":
        full = cit.format()
        return re.sub(r"^SH\s+", "", full)
    return cit.format()
