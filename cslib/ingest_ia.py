"""Internet Archive hOCR / scandata / DjVuTXT parser & ingestor with page scan provenance."""

from __future__ import annotations

import re
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET

from lxml import html as lxml_html

from .ingest_cskit import _insert_page_line_work
from .schema import init_db
from .textutil import ROMAN_RE, page_sort_key

BBOX_RE = re.compile(r"bbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)")
PPAGENO_RE = re.compile(r"ppageno\s+(\d+)")

_EN_STOP = {"the", "and", "of", "to", "in", "is", "that", "for", "be", "with", "this", "shall", "not", "by", "or"}
_DE_FR_STOP = {
    "der", "die", "das", "und", "ist", "nicht", "ein", "eine", "zu", "von", "mit", "den", "des", "dem", "sich", "auf", "fur", "für", "kirche", "wissenschaft", "abschnitt",
    "le", "la", "les", "et", "est", "des", "du", "dans", "pour", "pas", "qui", "que", "une", "eglise", "église", "science",
}


def is_probably_non_english(text: str) -> bool:
    """Detect facing German/French translation pages in bilingual Christian Science editions."""
    words = re.findall(r"[a-zA-Zäöüßéèêàç]+", text.lower())
    if len(words) < 12:
        return False
    en_hits = sum(1 for w in words if w in _EN_STOP)
    other_hits = sum(1 for w in words if w in _DE_FR_STOP)
    return other_hits >= 5 and other_hits > en_hits * 1.4


def parse_scandata_xml(xml_text: str) -> Dict[int, str]:
    """Extract {leaf_num: printed_page_number} from Internet Archive scandata.xml."""
    mapping: Dict[int, str] = {}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return mapping
    for page_el in root.iter("page"):
        leaf_attr = page_el.attrib.get("leafNum")
        if not leaf_attr or not leaf_attr.isdigit():
            continue
        leaf_num = int(leaf_attr)
        pnum_el = page_el.find("pageNumber")
        if pnum_el is not None and pnum_el.text and pnum_el.text.strip():
            mapping[leaf_num] = pnum_el.text.strip()
    return mapping


def _extract_bbox(title: str) -> Optional[Tuple[int, int, int, int]]:
    m = BBOX_RE.search(title or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))


def _infer_header_page_number(text: str) -> Optional[str]:
    """Detect printed page numbers in a running header (e.g., '42 MANUAL OF THE MOTHER CHURCH' or 'SCIENCE AND HEALTH 602')."""
    s = text.strip()
    if not s:
        return None
    if s.isdigit() and 1 <= int(s) <= 2000:
        return str(int(s))
    m_lead = re.match(r"^(\d{1,4})\s+[A-Z]", s)
    if m_lead:
        return str(int(m_lead.group(1)))
    m_trail = re.search(r"[A-Za-z.']\s+(\d{1,4})$", s)
    if m_trail:
        return str(int(m_trail.group(1)))
    if len(s) <= 6 and ROMAN_RE.match(s):
        return s.lower()
    return None


def _is_running_header(text: str, bbox: Tuple[int, int, int, int], page_h: int, is_first: bool) -> bool:
    """Identify printed running headers & folios at top of page."""
    if page_h <= 0:
        return False
    _x0, y0, _x1, y1 = bbox
    top_ratio = y0 / page_h
    if top_ratio > 0.16:
        return False
    s = text.strip()
    if not s:
        return True
    # Pure page number at top
    if s.isdigit() or (len(s) <= 6 and ROMAN_RE.match(s)):
        return True
    if is_first and top_ratio < 0.14:
        # Running header typically has page number + uppercase title, or is mostly uppercase
        if _infer_header_page_number(s) is not None:
            return True
        letters = [c for c in s if c.isalpha()]
        if letters and (sum(1 for c in letters if c.isupper()) / len(letters)) >= 0.78:
            return True
    return False


def _is_marginal_line_number(text: str, bbox: Tuple[int, int, int, int], page_w: int, body_left: float, body_right: float) -> bool:
    """Filter out printed marginal line numbers (1, 3, 6, 9, ..., 30) and single-glyph margin noise."""
    s = text.strip()
    if not s:
        return True
    x0, _y0, x1, _y1 = bbox
    width_ratio = (x1 - x0) / max(page_w, 1)
    # Narrow token sitting completely outside main text column
    outside_margin = (x1 < body_left + 10) or (x0 > body_right - 10)
    if outside_margin and width_ratio < 0.12:
        if re.match(r"^[0-9ilIO|.,:;'\-_*]{1,4}$", s):
            return True
    # Also filter standalone 1-2 digit line numbers anywhere if tiny width
    if s.isdigit() and int(s) <= 36 and width_ratio < 0.05 and outside_margin:
        return True
    return False


def _is_bottom_folio(text: str, bbox: Tuple[int, int, int, int], page_h: int) -> bool:
    if page_h <= 0:
        return False
    _x0, y0, _x1, _y1 = bbox
    if y0 / page_h < 0.88:
        return False
    s = text.strip()
    return s.isdigit() or (len(s) <= 6 and bool(ROMAN_RE.match(s)))


def parse_hocr_pages(
    hocr_html: str,
    ia_id: str,
    scandata_pages: Optional[Dict[int, str]] = None,
    min_leaf: Optional[int] = None,
    max_leaf: Optional[int] = None,
    page_range: Optional[Tuple[int, int]] = None,
    english_only: bool = False,
) -> List[Dict[str, Any]]:
    """
    Parse Internet Archive hOCR HTML into structured page/line dicts with running headers
    and marginal line numbers stripped and Archive.org leaf scan URLs attached.
    """
    doc = lxml_html.fromstring(hocr_html)
    scandata = scandata_pages or {}
    parsed_pages: List[Dict[str, Any]] = []

    for p_idx, page_div in enumerate(doc.xpath("//div[contains(@class, 'ocr_page')]")):
        title_attr = page_div.attrib.get("title", "")
        p_bbox = _extract_bbox(title_attr) or (0, 0, 2000, 3200)
        page_w = max(p_bbox[2] - p_bbox[0], 1)
        page_h = max(p_bbox[3] - p_bbox[1], 1)

        m_leaf = PPAGENO_RE.search(title_attr)
        leaf_num = int(m_leaf.group(1)) if m_leaf else p_idx

        if min_leaf is not None and leaf_num < min_leaf:
            continue
        if max_leaf is not None and leaf_num > max_leaf:
            continue

        raw_lines: List[Tuple[Tuple[int, int, int, int], str]] = []
        for line_el in page_div.xpath(".//span[contains(@class, 'ocr_line')]"):
            l_bbox = _extract_bbox(line_el.attrib.get("title", "")) or (0, 0, 0, 0)
            words = [w.text_content().strip() for w in line_el.xpath(".//span[contains(@class, 'ocrx_word')]")]
            line_text = " ".join(w for w in words if w)
            if not line_text:
                line_text = " ".join(line_el.text_content().split())
            if line_text:
                raw_lines.append((l_bbox, line_text))

        if not raw_lines:
            continue

        # Sort lines vertically (top-to-bottom), breaking ties left-to-right
        raw_lines.sort(key=lambda item: (item[0][1], item[0][0]))

        # Estimate main body column left/right bounds from lines wider than 25% of page width
        wide_lines = [b for b, _t in raw_lines if (b[2] - b[0]) > 0.25 * page_w]
        if wide_lines:
            body_left = statistics.median([b[0] for b in wide_lines])
            body_right = statistics.median([b[2] for b in wide_lines])
        else:
            body_left = 0.15 * page_w
            body_right = 0.85 * page_w

        # Determine printed page number (prefer scandata.xml, else running header, else leaf)
        printed_page: Optional[str] = scandata.get(leaf_num)
        body_lines: List[Dict[str, Any]] = []

        for idx, (bbox, text) in enumerate(raw_lines):
            if _is_running_header(text, bbox, page_h, is_first=(idx == 0)):
                if not printed_page:
                    inferred = _infer_header_page_number(text)
                    if inferred:
                        printed_page = inferred
                continue
            if _is_bottom_folio(text, bbox, page_h):
                if not printed_page:
                    inferred = _infer_header_page_number(text)
                    if inferred:
                        printed_page = inferred
                continue
            if _is_marginal_line_number(text, bbox, page_w, body_left, body_right):
                continue

            # Detect paragraph indent relative to body_left
            indent = bbox[0] - body_left
            para_start = (len(body_lines) == 0) or (indent > 0.025 * page_w and indent < 0.25 * page_w)
            body_lines.append(
                {
                    "line_num": len(body_lines) + 1,
                    "text": text,
                    "flyout_text": None,
                    "paragraph_start": para_start,
                }
            )

        if not body_lines:
            continue

        page_label = printed_page or f"leaf-{leaf_num}"
        if page_range is not None:
            if not page_label.isdigit():
                continue
            p_int = int(page_label)
            if p_int < page_range[0] or p_int > page_range[1]:
                continue

        parsed_pages.append(
            {
                "leaf_num": leaf_num,
                "page_label": page_label,
                "source_page_url": f"https://archive.org/details/{ia_id}/page/n{leaf_num}",
                "lines": body_lines,
            }
        )

    # Deduplicate pages if OCR had duplicate page labels (keep richer body)
    by_label: Dict[str, Dict[str, Any]] = {}
    ordered_labels: List[str] = []
    for p in parsed_pages:
        lbl = p["page_label"]
        if lbl not in by_label:
            by_label[lbl] = p
            ordered_labels.append(lbl)
        elif len(p["lines"]) > len(by_label[lbl]["lines"]):
            by_label[lbl] = p

    return [by_label[lbl] for lbl in ordered_labels]


def parse_djvu_xml_pages(
    xml_text: str,
    ia_id: str,
    scandata_pages: Optional[Dict[int, str]] = None,
    page_range: Optional[Tuple[int, int]] = None,
    english_only: bool = False,
) -> List[Dict[str, Any]]:
    """
    Parse Internet Archive `_djvu.xml` (<OBJECT> per leaf, <PARAGRAPH>, <LINE>, <WORD>)
    with exact per-leaf boundaries, header page-number extraction, and Archive.org scan links.
    """
    scandata = scandata_pages or {}
    root = ET.fromstring(xml_text)
    raw_pages: List[Dict[str, Any]] = []

    for leaf_num, obj in enumerate(root.iter("OBJECT")):
        # Extract leaf number from <PARAM name="PAGE" value="..._0045.djvu"/> if present
        page_leaf = leaf_num
        for param in obj.findall("PARAM"):
            if param.attrib.get("name") == "PAGE":
                m_l = re.search(r"_(\d+)\.djvu", param.attrib.get("value", ""))
                if m_l:
                    page_leaf = int(m_l.group(1))
                break

        para_lines: List[Tuple[bool, str]] = []
        for para in obj.iter("PARAGRAPH"):
            first_in_para = True
            for line in para.iter("LINE"):
                words = [(w.text or "").strip() for w in line.iter("WORD")]
                txt = " ".join(w for w in words if w).strip()
                if txt:
                    para_lines.append((first_in_para, txt))
                    first_in_para = False

        if not para_lines:
            continue

        printed_page: Optional[str] = scandata.get(page_leaf)
        body_start = 0
        first_txt = para_lines[0][1]
        inferred = _infer_header_page_number(first_txt)
        if inferred is not None:
            if not printed_page:
                printed_page = inferred
            body_start = 1
        else:
            letters = [c for c in first_txt if c.isalpha()]
            if letters and (sum(1 for c in letters if c.isupper()) / len(letters)) >= 0.88 and len(first_txt) <= 50 and len(para_lines) > 3:
                body_start = 1

        lines: List[Dict[str, Any]] = []
        for is_pstart, raw_ln in para_lines[body_start:]:
            if re.match(r"^[0-9ilIO|.,:;'\-_*]{1,4}$", raw_ln):
                continue
            cleaned = re.sub(r"^(?:1|3|6|9|12|15|18|21|24|27|30)\s+(?=[A-Za-z\"'(])", "", raw_ln).strip()
            if not cleaned:
                continue
            lines.append(
                {
                    "line_num": len(lines) + 1,
                    "text": cleaned,
                    "flyout_text": None,
                    "paragraph_start": bool(is_pstart or len(lines) == 0),
                }
            )
        if not lines:
            continue
        if english_only and is_probably_non_english(" ".join(l["text"] for l in lines)):
            continue

        raw_pages.append(
            {
                "leaf_num": page_leaf,
                "page_label": printed_page,
                "source_page_url": f"https://archive.org/details/{ia_id}/page/n{page_leaf}",
                "lines": lines,
            }
        )

    # Monotonic page interpolation
    for i, p in enumerate(raw_pages):
        if p["page_label"] is not None:
            continue
        prev_num = int(raw_pages[i - 1]["page_label"]) if (i > 0 and raw_pages[i - 1]["page_label"] and str(raw_pages[i - 1]["page_label"]).isdigit()) else None
        if prev_num is not None and (p["leaf_num"] - raw_pages[i - 1]["leaf_num"]) == 1:
            p["page_label"] = str(prev_num + 1)
        else:
            p["page_label"] = f"leaf-{p['leaf_num']}"

    filtered = []
    for p in raw_pages:
        lbl = str(p["page_label"])
        if page_range is not None:
            if not lbl.isdigit():
                continue
            if int(lbl) < page_range[0] or int(lbl) > page_range[1]:
                continue
        filtered.append(p)
    return filtered


def parse_djvu_txt_pages(txt: str, ia_id: str, english_only: bool = False) -> List[Dict[str, Any]]:
    """Fallback parser for Archive.org _djvu.txt split by form-feed (\x0c) page breaks."""
    raw_pages = txt.split("\x0c")
    pages: List[Dict[str, Any]] = []
    for leaf_num, raw in enumerate(raw_pages):
        lines_raw = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if not lines_raw:
            continue
        # Check if first line is a running header with page number
        printed_page = _infer_header_page_number(lines_raw[0])
        body_start = 1 if printed_page and len(lines_raw) > 1 else 0
        lines = [
            {
                "line_num": i,
                "text": text,
                "flyout_text": None,
                "paragraph_start": (i == 1),
            }
            for i, text in enumerate(lines_raw[body_start:], start=1)
        ]
        if not lines:
            continue
        if english_only and is_probably_non_english(" ".join(l["text"] for l in lines)):
            continue
        pages.append(
            {
                "leaf_num": leaf_num,
                "page_label": printed_page or f"leaf-{leaf_num}",
                "source_page_url": f"https://archive.org/details/{ia_id}/page/n{leaf_num}",
                "lines": lines,
            }
        )
    return pages


def parse_ia_searchtext_pages(
    searchtext: str,
    pageindex: Sequence[Sequence[int]],
    ia_id: str,
    scandata_pages: Optional[Dict[int, str]] = None,
    page_range: Optional[Tuple[int, int]] = None,
    english_only: bool = False,
) -> List[Dict[str, Any]]:
    """
    Fast, exact per-leaf parser for Archive.org `_hocr_searchtext.txt.gz` + `_hocr_pageindex.json.gz`.
    Each entry in pageindex is [text_start, text_end, hocr_start, hocr_end] for leaf_num.
    """
    scandata = scandata_pages or {}
    raw_pages: List[Dict[str, Any]] = []

    for leaf_num, entry in enumerate(pageindex):
        if len(entry) < 2:
            continue
        s, e = int(entry[0]), int(entry[1])
        if e <= s:
            continue
        chunk = searchtext[s:e]
        raw_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in chunk.splitlines()]
        raw_lines = [ln for ln in raw_lines if ln]
        if not raw_lines:
            continue

        printed_page: Optional[str] = scandata.get(leaf_num)
        body_start = 0

        # Inspect top 1-2 lines for running header & printed page number
        first = raw_lines[0]
        inferred = _infer_header_page_number(first)
        if inferred is not None:
            if not printed_page:
                printed_page = inferred
            body_start = 1
            # Second line is often an ALL-CAPS chapter sub-header (e.g. "SCIENCE OF BEING" / "CHURCH OFFICERS")
            if len(raw_lines) > 2:
                sec = raw_lines[1]
                letters = [c for c in sec if c.isalpha()]
                if letters and (sum(1 for c in letters if c.isupper()) / len(letters)) >= 0.85 and len(sec) <= 55:
                    # Keep short ALL-CAPS section headers inside body? Better to keep them if they look like real headings,
                    # skip only if they repeat a running header! Actually keeping them is harmless and helpful for context.
                    pass
        else:
            letters = [c for c in first if c.isalpha()]
            is_chapter_or_preface = bool(re.match(r"^(?:CHAPTER\b|PREFAC|FRUITAGE|GLOSSARY)", first, re.IGNORECASE))
            if not is_chapter_or_preface and letters and (sum(1 for c in letters if c.isupper()) / len(letters)) >= 0.88 and len(first) <= 50 and len(raw_lines) > 3:
                body_start = 1

        # Clean lines & strip marginal line numbers printed at line starts in Eddy books (3, 6, 9, ..., 30)
        lines: List[Dict[str, Any]] = []
        for raw_ln in raw_lines[body_start:]:
            # Drop standalone page/margin numbers
            if re.match(r"^[0-9ilIO|.,:;'\-_*]{1,4}$", raw_ln):
                continue
            cleaned = re.sub(r"^(?:1|3|6|9|12|15|18|21|24|27|30)\s+(?=[A-Za-z\"'(])", "", raw_ln).strip()
            if not cleaned:
                continue
            lines.append(
                {
                    "line_num": len(lines) + 1,
                    "text": cleaned,
                    "flyout_text": None,
                    "paragraph_start": (len(lines) == 0 or len(cleaned) > 0),
                }
            )

        if not lines:
            continue
        if english_only and is_probably_non_english(" ".join(l["text"] for l in lines)):
            continue

        # In hocr_searchtext, each newline is typically a paragraph or line block; mark paragraph_start cleanly
        for i, ln in enumerate(lines):
            if i == 0:
                ln["paragraph_start"] = True
            else:
                prev_txt = lines[i - 1]["text"]
                # Start a new passage block if previous ended a sentence or block is already long
                ln["paragraph_start"] = prev_txt.endswith((".", "?", "!", '"', "”", ":")) or len(prev_txt) > 180

        raw_pages.append(
            {
                "leaf_num": leaf_num,
                "page_label": printed_page,  # may be None; interpolated below
                "source_page_url": f"https://archive.org/details/{ia_id}/page/n{leaf_num}",
                "lines": lines,
            }
        )

    # Monotonic page-number interpolation for occasional leaves where OCR dropped the header number
    for i, p in enumerate(raw_pages):
        if p["page_label"] is not None:
            continue
        prev_num = None
        next_num = None
        if i > 0 and raw_pages[i - 1]["page_label"] and str(raw_pages[i - 1]["page_label"]).isdigit():
            prev_num = int(raw_pages[i - 1]["page_label"])
        if i + 1 < len(raw_pages) and raw_pages[i + 1]["page_label"] and str(raw_pages[i + 1]["page_label"]).isdigit():
            next_num = int(raw_pages[i + 1]["page_label"])
        if prev_num is not None and next_num is not None and next_num - prev_num == 2:
            p["page_label"] = str(prev_num + 1)
        elif prev_num is not None and (p["leaf_num"] - raw_pages[i - 1]["leaf_num"]) == 1:
            p["page_label"] = str(prev_num + 1)
        else:
            p["page_label"] = f"leaf-{p['leaf_num']}"

    # Filter by page_range if requested
    filtered: List[Dict[str, Any]] = []
    for p in raw_pages:
        lbl = str(p["page_label"])
        if page_range is not None:
            if not lbl.isdigit():
                continue
            p_int = int(lbl)
            if p_int < page_range[0] or p_int > page_range[1]:
                continue
        filtered.append(p)

    # Deduplicate pages with identical page_label (keep the richer body)
    by_label: Dict[str, Dict[str, Any]] = {}
    ordered_labels: List[str] = []
    for p in filtered:
        lbl = str(p["page_label"])
        if lbl not in by_label:
            by_label[lbl] = p
            ordered_labels.append(lbl)
        elif sum(len(l["text"]) for l in p["lines"]) > sum(len(l["text"]) for l in by_label[lbl]["lines"]):
            by_label[lbl] = p

    return [by_label[lbl] for lbl in ordered_labels]


def ingest_ia_hocr(
    db_path: str | Path,
    hocr_path: str | Path,
    work_meta: Dict[str, Any],
    scandata_path: Optional[str | Path] = None,
    min_leaf: Optional[int] = None,
    max_leaf: Optional[int] = None,
    page_range: Optional[Tuple[int, int]] = None,
) -> Dict[str, int]:
    """Ingest an Internet Archive hOCR file into the SQLite source library."""
    scandata = {}
    if scandata_path and Path(scandata_path).is_file():
        scandata = parse_scandata_xml(Path(scandata_path).read_text(encoding="utf-8", errors="replace"))

    hocr_text = Path(hocr_path).read_text(encoding="utf-8", errors="replace")
    pages = parse_hocr_pages(
        hocr_text,
        ia_id=work_meta["ia_id"],
        scandata_pages=scandata,
        min_leaf=min_leaf,
        max_leaf=max_leaf,
        page_range=page_range,
    )
    meta = dict(work_meta)
    meta.setdefault("citation_precision", "page_line_ocr")
    meta.setdefault("source_type", "ia_hocr")

    conn = init_db(db_path)
    try:
        return _insert_page_line_work(conn, meta, pages)
    finally:
        conn.close()
