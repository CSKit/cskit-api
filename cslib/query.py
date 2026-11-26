"""Query engine: exact citation resolution, FTS5 ranked search, concordance, context, and lesson assembly."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .citations import BibleCitation, Citation, PageLineCitation, parse_citation_list
from .schema import connect_db
from .textutil import format_page_line_range, join_lines_with_spans, locate_phrase_lines, locate_span_lines, page_sort_key


def _sanitize_fts_query(raw: str) -> str:
    """Preserve explicit quotes & FTS operators while making natural-language queries safe for FTS5."""
    s = raw.strip()
    if not s:
        return ""
    # If user explicitly supplied quotes or boolean operators, pass through carefully
    if '"' in s or any(op in s for op in (" AND ", " OR ", " NOT ", " NEAR")):
        return s
    # Otherwise tokenize words (preserving apostrophes inside words) into safe FTS5 terms
    tokens = re.findall(r"[A-Za-z0-9']+", s)
    if not tokens:
        return ""
    return " ".join(f'"{t}"' if "'" in t else t for t in tokens)


class CSLibrary:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise FileNotFoundError(f"Source library database not found: {self.db_path}")

    def _conn(self):
        return connect_db(self.db_path)

    def _extra_work_aliases(self, conn) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        for row in conn.execute("SELECT work_id, abbrev, aliases_json FROM works"):
            wid = row["work_id"]
            mapping[wid.lower()] = wid
            mapping[row["abbrev"].lower().rstrip(".")] = wid
            for a in json.loads(row["aliases_json"] or "[]"):
                mapping[str(a).lower().rstrip(".")] = wid
        return mapping

    def works(self, tier: Optional[int] = None) -> List[Dict[str, Any]]:
        conn = self._conn()
        try:
            sql = "SELECT * FROM works"
            params: List[Any] = []
            if tier is not None:
                sql += " WHERE tier = ?"
                params.append(tier)
            sql += " ORDER BY tier ASC, pub_year ASC, work_id ASC"
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def stats(self) -> Dict[str, Any]:
        conn = self._conn()
        try:
            works = [dict(r) for r in conn.execute("SELECT * FROM works ORDER BY tier, pub_year, work_id").fetchall()]
            total_units = sum(w["unit_count"] for w in works)
            total_passages = sum(w["passage_count"] for w in works)
            total_pages = sum(w["page_count"] for w in works)
            by_tier: Dict[int, Dict[str, Any]] = {}
            for w in works:
                t = w["tier"]
                bucket = by_tier.setdefault(t, {"works": 0, "units": 0, "passages": 0, "work_ids": []})
                bucket["works"] += 1
                bucket["units"] += w["unit_count"]
                bucket["passages"] += w["passage_count"]
                bucket["work_ids"].append(w["work_id"])
            return {
                "db_path": str(self.db_path),
                "db_size_mb": round(self.db_path.stat().st_size / (1024 * 1024), 2),
                "work_count": len(works),
                "total_units": total_units,
                "total_passages": total_passages,
                "total_pages": total_pages,
                "by_tier": by_tier,
                "works": works,
            }
        finally:
            conn.close()

    def _resolve_one(self, conn, cit: Citation) -> Dict[str, Any]:
        work_row = conn.execute("SELECT * FROM works WHERE work_id = ?", (cit.work_id,)).fetchone()
        if not work_row:
            return {
                "requested": cit.format(),
                "work_id": cit.work_id,
                "found": False,
                "error": f"Work {cit.work_id!r} is not ingested yet.",
                "lines": [],
                "joined_text": "",
                "flyout_headings": [],
            }

        if isinstance(cit, BibleCitation):
            if cit.verse_start is None:
                rows = conn.execute(
                    """
                    SELECT * FROM units
                    WHERE work_id = ? AND book_slug = ?
                      AND chapter_num >= ? AND chapter_num <= ?
                    ORDER BY unit_seq ASC
                    """,
                    (cit.work_id, cit.book_slug, cit.chapter_start, cit.chapter_end),
                ).fetchall()
            elif cit.chapter_start == cit.chapter_end:
                v_end = cit.verse_end if cit.verse_end is not None else cit.verse_start
                rows = conn.execute(
                    """
                    SELECT * FROM units
                    WHERE work_id = ? AND book_slug = ?
                      AND chapter_num = ? AND verse_num >= ? AND verse_num <= ?
                    ORDER BY unit_seq ASC
                    """,
                    (cit.work_id, cit.book_slug, cit.chapter_start, cit.verse_start, v_end),
                ).fetchall()
            else:
                v_end = cit.verse_end if cit.verse_end is not None else 999
                rows = conn.execute(
                    """
                    SELECT * FROM units
                    WHERE work_id = ? AND book_slug = ?
                      AND (
                        (chapter_num = ? AND verse_num >= ?)
                        OR (chapter_num > ? AND chapter_num < ?)
                        OR (chapter_num = ? AND verse_num <= ?)
                      )
                    ORDER BY unit_seq ASC
                    """,
                    (
                        cit.work_id,
                        cit.book_slug,
                        cit.chapter_start,
                        cit.verse_start,
                        cit.chapter_start,
                        cit.chapter_end,
                        cit.chapter_end,
                        v_end,
                    ),
                ).fetchall()

            lines = [
                {
                    "citation": r["citation"],
                    "chapter_num": r["chapter_num"],
                    "verse_num": r["verse_num"],
                    "line_num": r["verse_num"],
                    "page_label": r["page_label"],
                    "text": r["text"],
                    "unit_seq": r["unit_seq"],
                }
                for r in rows
            ]
            joined_text = " ".join(r["text"] for r in rows)
            return {
                "requested": cit.format(),
                "canonical_citation": cit.format(),
                "work_id": cit.work_id,
                "work_title": work_row["title"],
                "author": work_row["author"],
                "citation_precision": work_row["citation_precision"],
                "found": bool(lines),
                "lines": lines,
                "joined_text": joined_text,
                "flyout_headings": [],
                "source_page_urls": [],
            }

        # PageLineCitation
        ps_sort = page_sort_key(cit.page_start)
        pe_sort = page_sort_key(cit.page_end)
        if cit.line_start is None:
            rows = conn.execute(
                """
                SELECT * FROM units
                WHERE work_id = ? AND page_sort >= ? AND page_sort <= ?
                ORDER BY unit_seq ASC
                """,
                (cit.work_id, ps_sort, pe_sort),
            ).fetchall()
        elif ps_sort == pe_sort:
            l_end = cit.line_end if cit.line_end is not None else cit.line_start
            rows = conn.execute(
                """
                SELECT * FROM units
                WHERE work_id = ? AND page_sort = ? AND line_num >= ? AND line_num <= ?
                ORDER BY unit_seq ASC
                """,
                (cit.work_id, ps_sort, cit.line_start, l_end),
            ).fetchall()
        else:
            l_end = cit.line_end if cit.line_end is not None else 999
            rows = conn.execute(
                """
                SELECT * FROM units
                WHERE work_id = ? AND (
                    (page_sort = ? AND line_num >= ?)
                    OR (page_sort > ? AND page_sort < ?)
                    OR (page_sort = ? AND line_num <= ?)
                )
                ORDER BY unit_seq ASC
                """,
                (cit.work_id, ps_sort, cit.line_start, ps_sort, pe_sort, pe_sort, l_end),
            ).fetchall()

        lines = [
            {
                "citation": r["citation"],
                "page_label": r["page_label"],
                "line_num": r["line_num"],
                "text": r["text"],
                "flyout_text": r["flyout_text"],
                "paragraph_start": bool(r["paragraph_start"]),
                "unit_seq": r["unit_seq"],
                "source_page_url": r["source_page_url"],
            }
            for r in rows
        ]
        joined_text, _ = join_lines_with_spans([(l["page_label"], l["line_num"], l["text"]) for l in lines])
        flyouts: List[str] = []
        urls: List[str] = []
        for l in lines:
            if l["flyout_text"] and l["flyout_text"] not in flyouts:
                flyouts.append(l["flyout_text"])
            if l["source_page_url"] and l["source_page_url"] not in urls:
                urls.append(l["source_page_url"])

        canon = cit.format()
        if lines:
            canon = format_page_line_range(
                work_row["abbrev"],
                lines[0]["page_label"],
                lines[0]["line_num"],
                lines[-1]["page_label"],
                lines[-1]["line_num"],
            )

        return {
            "requested": cit.format(),
            "canonical_citation": canon,
            "work_id": cit.work_id,
            "work_title": work_row["title"],
            "author": work_row["author"],
            "citation_precision": work_row["citation_precision"],
            "found": bool(lines),
            "lines": lines,
            "joined_text": joined_text,
            "flyout_headings": flyouts,
            "source_page_urls": urls,
        }

    def cite(self, citation_str: str) -> List[Dict[str, Any]]:
        conn = self._conn()
        try:
            extra = self._extra_work_aliases(conn)
            parsed = parse_citation_list(citation_str, extra_works=extra)
            return [self._resolve_one(conn, c) for c in parsed]
        finally:
            conn.close()

    def search(
        self,
        query: str,
        work_ids: Optional[Sequence[str]] = None,
        tiers: Optional[Sequence[int]] = None,
        author: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        fts_q = _sanitize_fts_query(query)
        if not fts_q:
            return []

        conn = self._conn()
        try:
            where = ["passages_fts MATCH ?"]
            params: List[Any] = [fts_q]
            if work_ids:
                placeholders = ",".join("?" for _ in work_ids)
                where.append(f"p.work_id IN ({placeholders})")
                params.extend(work_ids)
            if tiers:
                placeholders = ",".join("?" for _ in tiers)
                where.append(f"w.tier IN ({placeholders})")
                params.extend([int(t) for t in tiers])
            if author:
                where.append("LOWER(w.author) LIKE ?")
                params.append(f"%{author.lower()}%")

            sql = f"""
                SELECT
                    p.passage_id,
                    p.work_id,
                    w.abbrev,
                    w.title AS work_title,
                    w.author,
                    w.pub_year,
                    w.tier,
                    w.citation_precision,
                    p.section_title,
                    p.citation_range,
                    p.flyout_headings,
                    p.text,
                    p.spans_json,
                    p.source_page_url,
                    bm25(passages_fts, 10.0, 4.0, 2.0, 1.0) AS score,
                    snippet(passages_fts, 0, '[', ']', '...', 28) AS snippet
                FROM passages_fts
                JOIN passages p ON p.passage_id = passages_fts.rowid
                JOIN works w ON w.work_id = p.work_id
                WHERE {' AND '.join(where)}
                ORDER BY score ASC
                LIMIT ?
            """
            params.append(int(limit))
            rows = conn.execute(sql, params).fetchall()

            results: List[Dict[str, Any]] = []
            for r in rows:
                matched_citation = r["citation_range"]
                if r["work_id"] != "kjv":
                    spans = json.loads(r["spans_json"] or "[]")
                    located = locate_phrase_lines(r["text"], spans, query)
                    if located:
                        (p_s, l_s), (p_e, l_e) = located
                        matched_citation = format_page_line_range(r["abbrev"], p_s, l_s, p_e, l_e)

                results.append(
                    {
                        "work_id": r["work_id"],
                        "work_title": r["work_title"],
                        "author": r["author"],
                        "pub_year": r["pub_year"],
                        "tier": r["tier"],
                        "citation_precision": r["citation_precision"],
                        "section_title": r["section_title"],
                        "matched_citation": matched_citation,
                        "passage_citation": r["citation_range"],
                        "flyout_headings": r["flyout_headings"],
                        "snippet": r["snippet"],
                        "text": r["text"],
                        "source_page_url": r["source_page_url"],
                        "score": round(float(r["score"]), 4),
                    }
                )
            return results
        finally:
            conn.close()

    def concord(
        self,
        term: str,
        work_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Concord-style canonical ordered concordance listing every occurrence with exact page:line or verse citation."""
        cleaned = term.strip()
        if not cleaned:
            return []
        fts_q = f'"{cleaned}"' if " " in cleaned else _sanitize_fts_query(cleaned)
        conn = self._conn()
        try:
            where = ["passages_fts MATCH ?"]
            params: List[Any] = [fts_q]
            if work_id:
                where.append("p.work_id = ?")
                params.append(work_id)

            sql = f"""
                SELECT p.*, w.abbrev, w.tier, w.citation_precision
                FROM passages_fts
                JOIN passages p ON p.passage_id = passages_fts.rowid
                JOIN works w ON w.work_id = p.work_id
                WHERE {' AND '.join(where)}
                ORDER BY w.tier ASC, p.work_id ASC, p.unit_seq_start ASC
                LIMIT ?
            """
            params.append(int(limit * 2))
            rows = conn.execute(sql, params).fetchall()

            pattern = re.compile(re.escape(cleaned), re.IGNORECASE)
            hits: List[Dict[str, Any]] = []
            for r in rows:
                text = r["text"]
                spans = json.loads(r["spans_json"] or "[]")
                for m in pattern.finditer(text):
                    if r["work_id"] == "kjv":
                        cit = r["citation_range"]
                    else:
                        loc2 = locate_span_lines(spans, m.start(), m.end())
                        if loc2:
                            (p_s, l_s), (p_e, l_e) = loc2
                            cit = format_page_line_range(r["abbrev"], p_s, l_s, p_e, l_e)
                        else:
                            cit = r["citation_range"]

                    ctx_start = max(0, m.start() - 55)
                    ctx_end = min(len(text), m.end() + 55)
                    excerpt = text[ctx_start:ctx_end].strip()
                    if ctx_start > 0:
                        excerpt = "..." + excerpt
                    if ctx_end < len(text):
                        excerpt = excerpt + "..."

                    hits.append(
                        {
                            "work_id": r["work_id"],
                            "citation": cit,
                            "passage_citation": r["citation_range"],
                            "section_title": r["section_title"],
                            "excerpt": excerpt,
                            "source_page_url": r["source_page_url"],
                        }
                    )
                    if len(hits) >= limit:
                        return hits
            return hits
        finally:
            conn.close()

    def context(self, citation_str: str, before: int = 8, after: int = 8) -> List[Dict[str, Any]]:
        """Return surrounding lines/verses before and after a citation."""
        conn = self._conn()
        try:
            resolved = self.cite(citation_str)
            out: List[Dict[str, Any]] = []
            for item in resolved:
                if not item["found"]:
                    out.append(item)
                    continue
                seq_start = item["lines"][0]["unit_seq"]
                seq_end = item["lines"][-1]["unit_seq"]
                rows = conn.execute(
                    """
                    SELECT * FROM units
                    WHERE work_id = ? AND unit_seq >= ? AND unit_seq <= ?
                    ORDER BY unit_seq ASC
                    """,
                    (item["work_id"], max(1, seq_start - before), seq_end + after),
                ).fetchall()
                ctx_lines = [
                    {
                        "citation": r["citation"],
                        "page_label": r["page_label"],
                        "line_num": r["line_num"],
                        "text": r["text"],
                        "flyout_text": r["flyout_text"],
                        "in_target": seq_start <= r["unit_seq"] <= seq_end,
                    }
                    for r in rows
                ]
                out.append(
                    {
                        "canonical_citation": item["canonical_citation"],
                        "work_id": item["work_id"],
                        "work_title": item["work_title"],
                        "lines": ctx_lines,
                    }
                )
            return out
        finally:
            conn.close()

    def assemble_lesson(self, lesson_spec: Dict[str, Any]) -> Dict[str, Any]:
        """Assemble a Bible Lesson or topical study packet from a structured citation spec."""
        assembled_sections = []
        for sec in lesson_spec.get("sections", []):
            readings = []
            for cit_str in sec.get("citations", []):
                readings.extend(self.cite(cit_str))
            assembled_sections.append(
                {
                    "title": sec.get("title", ""),
                    "readings": readings,
                }
            )
        return {
            "title": lesson_spec.get("title", "Study Packet"),
            "subject": lesson_spec.get("subject"),
            "sections": assembled_sections,
        }
