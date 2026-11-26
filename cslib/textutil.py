"""Text normalization, Roman numerals, de-hyphenation, and exact page:line span mapping."""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence, Tuple

ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
ROMAN_RE = re.compile(r"^[ivxlcdm]+$", re.IGNORECASE)

# Hyphenated compound prefixes commonly preserved across line breaks in 19th/early-20th c. CS prose
PRESERVE_HYPHEN_PREFIXES = {
    "self",
    "all",
    "god",
    "christ",
    "soul",
    "prophet",
    "well",
    "ill",
    "non",
    "co",
    "anti",
    "so",
    "man",
    "heaven",
    "earth",
    "world",
    "truth",
    "mind",
    "spirit",
    "love",
    "life",
}
PRESERVE_TO_COMPOUNDS = {"day", "night", "morrow", "day's", "night's", "morrow's"}


def roman_to_int(s: str) -> int:
    s_clean = s.strip().lower()
    if not s_clean or not ROMAN_RE.match(s_clean):
        raise ValueError(f"Not a valid Roman numeral: {s!r}")
    total = 0
    prev = 0
    for ch in reversed(s_clean):
        val = ROMAN_VALUES[ch]
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    if total <= 0:
        raise ValueError(f"Invalid Roman numeral: {s!r}")
    return total


def page_sort_key(page_label: str) -> int:
    """Sort Roman frontmatter (vii..xii -> -993..-988) strictly before Arabic pages (1..700)."""
    s = str(page_label).strip()
    if s.isdigit():
        return int(s)
    m = re.match(r"^(\d+)", s)
    if m:
        return int(m.group(1))
    if ROMAN_RE.match(s):
        return -1000 + roman_to_int(s)
    # Fallback for unnumbered/frontmatter labels like 'front-1' or 'leaf-5'
    m2 = re.search(r"(\d+)", s)
    return -2000 + (int(m2.group(1)) if m2 else 0)


def _should_keep_hyphen(prev_text: str, next_text: str) -> bool:
    """Decide whether a trailing hyphen at end-of-line is a real compound hyphen vs soft line wrap."""
    # Extract the trailing word fragment before the hyphen
    m_prev = re.search(r"([A-Za-z]+)-$", prev_text)
    m_next = re.match(r"^([A-Za-z']+)", next_text)
    if not m_prev or not m_next:
        return True
    left = m_prev.group(1).lower()
    right = m_next.group(1).lower()
    # Hyphenated capitalized second part (e.g. "Christ-idea", "God-crowned", "Soul-filled")
    if next_text[0].isupper():
        return True
    if left == "to" and right in PRESERVE_TO_COMPOUNDS:
        return True
    if left in PRESERVE_HYPHEN_PREFIXES:
        # Guard against "self-im-" + "molation": check if left itself was preceded by a hyphen!
        if re.search(r"-[A-Za-z]+-$", prev_text):
            return False
        return True
    return False


def join_lines_with_spans(
    lines: Sequence[Tuple[str, int, str]],
) -> Tuple[str, List[Tuple[int, int, str, int]]]:
    """
    Join printed lines into clean readable & searchable text while tracking exact
    (char_start, char_end, page_label, line_num) spans for every original line.
    """
    parts: List[str] = []
    spans: List[Tuple[int, int, str, int]] = []
    cursor = 0
    prev_joined_without_space = False

    for idx, (page_label, line_num, raw_text) in enumerate(lines):
        text = re.sub(r"\s+", " ", (raw_text or "").strip())
        if not text:
            continue

        next_text = ""
        if idx + 1 < len(lines):
            next_text = re.sub(r"\s+", " ", (lines[idx + 1][2] or "").strip())

        # Check if this line ends with a soft line-wrap hyphen
        is_soft_hyphen = (
            bool(next_text)
            and text.endswith("-")
            and not text.endswith("--")
            and not text.endswith(" -")
            and not _should_keep_hyphen(text, next_text)
        )

        piece = text[:-1] if is_soft_hyphen else text

        # Insert space if needed from previous line
        if parts and not prev_joined_without_space:
            parts.append(" ")
            cursor += 1

        start = cursor
        parts.append(piece)
        cursor += len(piece)
        spans.append((start, cursor, str(page_label), int(line_num)))

        prev_joined_without_space = is_soft_hyphen or (
            bool(next_text) and text.endswith("-") and not text.endswith("--") and not text.endswith(" -")
        )

    return "".join(parts), spans


def _normalize_for_match(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def locate_span_lines(
    spans: Sequence[Sequence],
    char_start: int,
    char_end: int,
) -> Optional[Tuple[Tuple[str, int], Tuple[str, int]]]:
    """Map a character range [char_start, char_end) in joined text to exact (start_page, start_line), (end_page, end_line)."""
    first = None
    last = None
    for s_start, s_end, page_label, line_num in spans:
        if s_end <= char_start:
            continue
        if s_start >= char_end:
            break
        if first is None:
            first = (str(page_label), int(line_num))
        last = (str(page_label), int(line_num))
    if first is None or last is None:
        return None
    return first, last


def locate_phrase_lines(
    joined_text: str,
    spans: Sequence[Sequence],
    phrase: str,
) -> Optional[Tuple[Tuple[str, int], Tuple[str, int]]]:
    """Find a phrase (case-insensitive, whitespace-normalized) inside joined_text and return exact page:line endpoints."""
    if not joined_text or not phrase or not spans:
        return None
    # Strip FTS5 quotes/operators if passed
    cleaned = re.sub(r'["*()]', "", phrase).strip()
    if not cleaned:
        return None

    low_text = joined_text.lower()
    low_phrase = cleaned.lower()
    pos = low_text.find(low_phrase)
    if pos != -1:
        return locate_span_lines(spans, pos, pos + len(low_phrase))

    # Fallback: try matching individual significant tokens and spanning earliest..latest match in the tightest window
    tokens = [t for t in re.findall(r"[a-z0-9']+", low_phrase) if t not in {"and", "or", "not", "near", "the", "of", "in", "to", "a"}]
    if not tokens:
        return None

    matches: List[Tuple[int, int]] = []
    for tok in tokens:
        m = re.search(rf"\b{re.escape(tok)}\w*", low_text)
        if m:
            matches.append((m.start(), m.end()))
    if not matches:
        return None
    min_s = min(m[0] for m in matches)
    max_e = max(m[1] for m in matches)
    return locate_span_lines(spans, min_s, max_e)


def format_page_line_range(
    abbrev: str,
    page_start: str,
    line_start: Optional[int],
    page_end: Optional[str] = None,
    line_end: Optional[int] = None,
) -> str:
    """Format canonical Christian Science page:line citation, e.g. 'SH 494:10-11' or 'SH 494:30-495:2'."""
    p_end = page_end or page_start
    if line_start is None:
        if p_end == page_start:
            return f"{abbrev} {page_start}"
        return f"{abbrev} {page_start}-{p_end}"
    l_end = line_end if line_end is not None else line_start
    if p_end == page_start:
        if l_end == line_start:
            return f"{abbrev} {page_start}:{line_start}"
        return f"{abbrev} {page_start}:{line_start}-{l_end}"
    return f"{abbrev} {page_start}:{line_start}-{p_end}:{l_end}"
