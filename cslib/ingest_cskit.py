"""Ingestors for Apache-2.0 CSKit structured datasets (Science and Health + KJV Bible)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .citations import BIBLE_BOOKS
from .schema import clear_work, init_db
from .textutil import format_page_line_range, join_lines_with_spans, page_sort_key

# Official 1910 standard pagination chapters of Science and Health with Key to the Scriptures
SH_CHAPTERS: List[Tuple[str, str, str, str]] = [
    ("preface", "Preface", "vii", "xii"),
    ("ch01-prayer", "Chapter I: Prayer", "1", "17"),
    ("ch02-atonement", "Chapter II: Atonement and Eucharist", "18", "55"),
    ("ch03-marriage", "Chapter III: Marriage", "56", "69"),
    ("ch04-spiritualism", "Chapter IV: Christian Science versus Spiritualism", "70", "99"),
    ("ch05-animal-magnetism", "Chapter V: Animal Magnetism Unmasked", "100", "106"),
    ("ch06-science-theology-medicine", "Chapter VI: Science, Theology, Medicine", "107", "164"),
    ("ch07-physiology", "Chapter VII: Physiology", "165", "200"),
    ("ch08-footsteps-of-truth", "Chapter VIII: Footsteps of Truth", "201", "254"),
    ("ch09-creation", "Chapter IX: Creation", "255", "267"),
    ("ch10-science-of-being", "Chapter X: Science of Being", "268", "340"),
    ("ch11-some-objections-answered", "Chapter XI: Some Objections Answered", "341", "361"),
    ("ch12-christian-science-practice", "Chapter XII: Christian Science Practice", "362", "442"),
    ("ch13-teaching-christian-science", "Chapter XIII: Teaching Christian Science", "443", "464"),
    ("ch14-recapitulation", "Chapter XIV: Recapitulation", "465", "497"),
    ("ch15-genesis", "Chapter XV: Genesis", "501", "557"),
    ("ch16-apocalypse", "Chapter XVI: The Apocalypse", "558", "578"),
    ("ch17-glossary", "Chapter XVII: Glossary", "579", "599"),
    ("ch18-fruitage", "Chapter XVIII: Fruitage", "600", "700"),
]


def _sh_chapter_for_page(page_label: str) -> Tuple[str, str]:
    p_sort = page_sort_key(page_label)
    for slug, title, p_start, p_end in SH_CHAPTERS:
        if page_sort_key(p_start) <= p_sort <= page_sort_key(p_end):
            return slug, title
    return ("other", "Other")


def _insert_page_line_work(
    conn,
    work_meta: Dict[str, Any],
    pages: Sequence[Dict[str, Any]],
    chapter_resolver=None,
    chapters_meta: Optional[Sequence[Tuple[str, str, str, str]]] = None,
) -> Dict[str, int]:
    """Shared transactional loader for page:line works (CSKit verified OR hOCR)."""
    work_id = work_meta["work_id"]
    abbrev = work_meta["abbrev"]
    now = datetime.now(timezone.utc).isoformat()

    clear_work(conn, work_id)
    conn.execute(
        """
        INSERT INTO works (
            work_id, abbrev, aliases_json, title, author, pub_year, edition,
            tier, citation_precision, rights_basis, source_type, source_url, ia_id, notes, ingested_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            work_id,
            abbrev,
            json.dumps(work_meta.get("aliases", [])),
            work_meta["title"],
            work_meta["author"],
            work_meta.get("pub_year"),
            work_meta.get("edition"),
            int(work_meta.get("tier", 1)),
            work_meta.get("citation_precision", "page_line_verified"),
            work_meta["rights_basis"],
            work_meta.get("source_type", "cskit_shkts"),
            work_meta.get("source_url"),
            work_meta.get("ia_id"),
            work_meta.get("notes"),
            now,
        ),
    )

    section_ids: Dict[str, int] = {}
    section_titles: Dict[int, str] = {}
    if chapters_meta:
        for idx, (slug, title, p_start, p_end) in enumerate(chapters_meta, start=1):
            cur = conn.execute(
                """
                INSERT INTO sections (work_id, slug, title, section_type, sort_order, page_start, page_end)
                VALUES (?, ?, ?, 'chapter', ?, ?, ?)
                """,
                (work_id, slug, title, idx, p_start, p_end),
            )
            section_ids[slug] = cur.lastrowid
            section_titles[cur.lastrowid] = title

    sorted_pages = sorted(pages, key=lambda p: (page_sort_key(str(p["page_label"])), int(p.get("leaf_num") or 0)))

    unit_seq = 0
    unit_count = 0
    passage_count = 0

    # Accumulate paragraph buffers across line & page boundaries (flushed on paragraph_start or section change)
    buf_units: List[Dict[str, Any]] = []
    buf_section_id: Optional[int] = None

    def flush_paragraph() -> None:
        nonlocal passage_count
        if not buf_units:
            return
        line_tuples = [(u["page_label"], u["line_num"], u["text"]) for u in buf_units]
        joined_text, spans = join_lines_with_spans(line_tuples)
        if not joined_text.strip():
            buf_units.clear()
            return

        first_u = buf_units[0]
        last_u = buf_units[-1]
        c_start = format_page_line_range(abbrev, first_u["page_label"], first_u["line_num"])
        c_end = format_page_line_range(abbrev, last_u["page_label"], last_u["line_num"])
        c_range = format_page_line_range(
            abbrev,
            first_u["page_label"],
            first_u["line_num"],
            last_u["page_label"],
            last_u["line_num"],
        )
        flyouts = []
        for u in buf_units:
            ft = (u.get("flyout_text") or "").strip()
            if ft and ft not in flyouts:
                flyouts.append(ft)
        sec_title = section_titles.get(buf_section_id, "") if buf_section_id else ""

        cur = conn.execute(
            """
            INSERT INTO passages (
                work_id, section_id, section_title, citation_start, citation_end, citation_range,
                page_start, line_start, page_end, line_end, unit_seq_start, unit_seq_end,
                flyout_headings, text, spans_json, source_page_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                work_id,
                buf_section_id,
                sec_title,
                c_start,
                c_end,
                c_range,
                first_u["page_label"],
                first_u["line_num"],
                last_u["page_label"],
                last_u["line_num"],
                first_u["unit_seq"],
                last_u["unit_seq"],
                " | ".join(flyouts),
                joined_text,
                json.dumps(spans),
                first_u.get("source_page_url"),
            ),
        )
        pid = cur.lastrowid
        conn.executemany(
            "UPDATE units SET passage_id = ? WHERE unit_id = ?",
            [(pid, u["unit_id"]) for u in buf_units],
        )
        passage_count += 1
        buf_units.clear()

    for page in sorted_pages:
        p_label = str(page["page_label"])
        p_sort = page_sort_key(p_label)
        leaf_num = page.get("leaf_num")
        source_page_url = page.get("source_page_url")

        sec_id = None
        if chapter_resolver:
            c_slug, c_title = chapter_resolver(p_label)
            if c_slug not in section_ids:
                cur = conn.execute(
                    """
                    INSERT INTO sections (work_id, slug, title, section_type, sort_order, page_start, page_end)
                    VALUES (?, ?, ?, 'chapter', ?, ?, ?)
                    """,
                    (work_id, c_slug, c_title, len(section_ids) + 1, p_label, p_label),
                )
                section_ids[c_slug] = cur.lastrowid
                section_titles[cur.lastrowid] = c_title
            sec_id = section_ids[c_slug]

        if sec_id != buf_section_id and buf_units:
            flush_paragraph()
        buf_section_id = sec_id

        for idx, line in enumerate(page.get("lines", []), start=1):
            line_num = int(line.get("line_num", idx))
            text = (line.get("text") or "").strip()
            if not text:
                continue
            flyout = line.get("flyout_text")
            if flyout:
                flyout = str(flyout).strip() or None
            para_start = 1 if line.get("paragraph_start") else 0

            if para_start and buf_units:
                flush_paragraph()
            # Safety cap: keep OCR paragraphs bounded if a work lacks indentation signals
            elif len(buf_units) >= 18 and not text[0].islower():
                flush_paragraph()

            unit_seq += 1
            citation = format_page_line_range(abbrev, p_label, line_num)
            cur = conn.execute(
                """
                INSERT INTO units (
                    work_id, section_id, page_label, page_sort, line_num, unit_seq,
                    citation, text, flyout_text, paragraph_start, leaf_num, source_page_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    sec_id,
                    p_label,
                    p_sort,
                    line_num,
                    unit_seq,
                    citation,
                    text,
                    flyout,
                    para_start,
                    leaf_num,
                    source_page_url,
                ),
            )
            unit_count += 1
            buf_units.append(
                {
                    "unit_id": cur.lastrowid,
                    "unit_seq": unit_seq,
                    "page_label": p_label,
                    "line_num": line_num,
                    "text": text,
                    "flyout_text": flyout,
                    "source_page_url": source_page_url,
                }
            )

    flush_paragraph()

    conn.execute(
        "UPDATE works SET unit_count = ?, passage_count = ?, page_count = ? WHERE work_id = ?",
        (unit_count, passage_count, len(sorted_pages), work_id),
    )
    conn.commit()
    return {"units": unit_count, "passages": passage_count, "pages": len(sorted_pages)}


def ingest_shkts_dir(
    db_path: str | Path,
    sh_dir: str | Path,
    work_meta: Dict[str, Any],
    extra_pages: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, int]:
    """Ingest CSKit Science and Health page JSON files (+ optional Fruitage pages from IA)."""
    conn = init_db(db_path)
    pages: List[Dict[str, Any]] = []
    for pfile in sorted(Path(sh_dir).glob("*.json")):
        data = json.loads(pfile.read_text(encoding="utf-8"))
        p_num = str(data.get("number") or pfile.stem)
        lines = []
        for idx, ln in enumerate(data.get("lines", []), start=1):
            lines.append(
                {
                    "line_num": idx,
                    "text": ln.get("text", ""),
                    "flyout_text": ln.get("flyout_text"),
                    "paragraph_start": bool(ln.get("paragraph_start")),
                }
            )
        pages.append({"page_label": p_num, "lines": lines})

    if extra_pages:
        existing_labels = {p["page_label"] for p in pages}
        for ep in extra_pages:
            if str(ep["page_label"]) not in existing_labels:
                pages.append(ep)

    meta = dict(work_meta)
    meta.setdefault("citation_precision", "page_line_verified")
    meta.setdefault("source_type", "cskit_shkts")

    try:
        return _insert_page_line_work(
            conn,
            meta,
            pages,
            chapter_resolver=_sh_chapter_for_page,
            chapters_meta=SH_CHAPTERS,
        )
    finally:
        conn.close()


def ingest_bible_dir(
    db_path: str | Path,
    kjv_dir: str | Path,
    work_meta: Dict[str, Any],
) -> Dict[str, int]:
    """Ingest CSKit King James Version Bible book/chapter/verse JSON files."""
    conn = init_db(db_path)
    work_id = work_meta["work_id"]
    abbrev = work_meta["abbrev"]
    now = datetime.now(timezone.utc).isoformat()

    try:
        clear_work(conn, work_id)
        conn.execute(
            """
            INSERT INTO works (
                work_id, abbrev, aliases_json, title, author, pub_year, edition,
                tier, citation_precision, rights_basis, source_type, source_url, ia_id, notes, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                work_id,
                abbrev,
                json.dumps(work_meta.get("aliases", ["Bible", "KJV"])),
                work_meta["title"],
                work_meta["author"],
                work_meta.get("pub_year", 1611),
                work_meta.get("edition", "King James Version"),
                int(work_meta.get("tier", 1)),
                "verse",
                work_meta["rights_basis"],
                "cskit_kjv",
                work_meta.get("source_url"),
                None,
                work_meta.get("notes"),
                now,
            ),
        )

        kjv_root = Path(kjv_dir)
        unit_seq = 0
        unit_count = 0
        passage_count = 0
        chapter_count = 0

        for sort_idx, (book_slug, book_display, _aliases) in enumerate(BIBLE_BOOKS, start=1):
            book_dir = kjv_root / book_slug
            if not book_dir.is_dir():
                continue

            cur = conn.execute(
                """
                INSERT INTO sections (work_id, slug, title, section_type, sort_order)
                VALUES (?, ?, ?, 'book', ?)
                """,
                (work_id, book_slug, book_display, sort_idx),
            )
            sec_id = cur.lastrowid

            chapter_files = sorted(book_dir.glob("*.json"), key=lambda p: int(p.stem))
            for ch_file in chapter_files:
                ch_data = json.loads(ch_file.read_text(encoding="utf-8"))
                ch_num = int(ch_data.get("number") or ch_file.stem)
                chapter_count += 1
                for v_idx, v_obj in enumerate(ch_data.get("verses", []), start=1):
                    v_text = (v_obj.get("text") or "").strip()
                    if not v_text:
                        continue
                    unit_seq += 1
                    citation = f"{book_display} {ch_num}:{v_idx}"
                    p_label = f"{book_slug}:{ch_num}"
                    cur_u = conn.execute(
                        """
                        INSERT INTO units (
                            work_id, section_id, book_slug, chapter_num, verse_num,
                            page_label, page_sort, line_num, unit_seq, citation, text, paragraph_start
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                        """,
                        (
                            work_id,
                            sec_id,
                            book_slug,
                            ch_num,
                            v_idx,
                            p_label,
                            sort_idx * 1000 + ch_num,
                            v_idx,
                            unit_seq,
                            citation,
                            v_text,
                        ),
                    )
                    uid = cur_u.lastrowid
                    spans = [[0, len(v_text), p_label, v_idx]]
                    cur_p = conn.execute(
                        """
                        INSERT INTO passages (
                            work_id, section_id, section_title, citation_start, citation_end, citation_range,
                            page_start, line_start, page_end, line_end, unit_seq_start, unit_seq_end,
                            flyout_headings, text, spans_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
                        """,
                        (
                            work_id,
                            sec_id,
                            book_display,
                            citation,
                            citation,
                            citation,
                            p_label,
                            v_idx,
                            p_label,
                            v_idx,
                            unit_seq,
                            unit_seq,
                            v_text,
                            json.dumps(spans),
                        ),
                    )
                    conn.execute("UPDATE units SET passage_id = ? WHERE unit_id = ?", (cur_p.lastrowid, uid))
                    unit_count += 1
                    passage_count += 1

        conn.execute(
            "UPDATE works SET unit_count = ?, passage_count = ?, page_count = ? WHERE work_id = ?",
            (unit_count, passage_count, chapter_count, work_id),
        )
        conn.commit()
        return {"units": unit_count, "passages": passage_count, "chapters": chapter_count}
    finally:
        conn.close()
