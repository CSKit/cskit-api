"""Local public-domain PDF ingestor (e.g., 1875 1st Edition of Science and Health)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from pypdf import PdfReader

from .ingest_cskit import _insert_page_line_work
from .schema import init_db


def ingest_pdf_file(
    db_path: str | Path,
    pdf_path: str | Path,
    work_meta: Dict[str, Any],
) -> Dict[str, int]:
    """Extract page-by-page, line-by-line text from a local public-domain PDF."""
    reader = PdfReader(str(pdf_path))
    pages: List[Dict[str, Any]] = []

    for idx, page in enumerate(reader.pages, start=1):
        raw = page.extract_text() or ""
        raw_lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if not raw_lines:
            continue
        lines = [
            {
                "line_num": l_idx,
                "text": text,
                "flyout_text": None,
                "paragraph_start": (l_idx == 1),
            }
            for l_idx, text in enumerate(raw_lines, start=1)
        ]
        pages.append(
            {
                "leaf_num": idx,
                "page_label": str(idx),
                "source_page_url": work_meta.get("source_url"),
                "lines": lines,
            }
        )

    meta = dict(work_meta)
    meta.setdefault("citation_precision", "page_ocr")
    meta.setdefault("source_type", "pdf")

    conn = init_db(db_path)
    try:
        return _insert_page_line_work(conn, meta, pages)
    finally:
        conn.close()
