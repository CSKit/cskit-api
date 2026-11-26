"""SQLite + FTS5 schema for the Christian Science source library."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS works (
    work_id TEXT PRIMARY KEY,
    abbrev TEXT NOT NULL,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    pub_year INTEGER,
    edition TEXT,
    tier INTEGER NOT NULL,
    citation_precision TEXT NOT NULL, -- 'verse' | 'page_line_verified' | 'page_line_ocr' | 'page_ocr'
    rights_basis TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_url TEXT,
    ia_id TEXT,
    notes TEXT,
    unit_count INTEGER NOT NULL DEFAULT 0,
    passage_count INTEGER NOT NULL DEFAULT 0,
    page_count INTEGER NOT NULL DEFAULT 0,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sections (
    section_id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    title TEXT NOT NULL,
    section_type TEXT NOT NULL DEFAULT 'chapter', -- 'book' | 'chapter' | 'article' | 'volume' | 'frontmatter'
    sort_order INTEGER NOT NULL,
    page_start TEXT,
    page_end TEXT,
    UNIQUE(work_id, slug)
);

-- Atomic citable units: one row per Bible verse OR per printed page line
CREATE TABLE IF NOT EXISTS units (
    unit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE,
    section_id INTEGER REFERENCES sections(section_id) ON DELETE SET NULL,
    book_slug TEXT,          -- Bible only (e.g. 'genesis', 'i_john')
    chapter_num INTEGER,     -- Bible chapter number
    verse_num INTEGER,       -- Bible verse number
    page_label TEXT,         -- Printed page label ('vii', '494', '42')
    page_sort INTEGER NOT NULL DEFAULT 0,
    line_num INTEGER NOT NULL DEFAULT 0,
    unit_seq INTEGER NOT NULL, -- Monotonic sequence within work for fast range queries
    citation TEXT NOT NULL,    -- Canonical citation e.g. 'SH 494:10' or 'John 8:32'
    text TEXT NOT NULL,
    flyout_text TEXT,
    paragraph_start INTEGER NOT NULL DEFAULT 0,
    passage_id INTEGER,        -- Back-link to joined paragraph/passage row
    leaf_num INTEGER,          -- Archive.org scan leaf number if OCR
    source_page_url TEXT       -- Verifiable page scan URL if available
);

CREATE INDEX IF NOT EXISTS idx_units_work_seq ON units(work_id, unit_seq);
CREATE INDEX IF NOT EXISTS idx_units_work_page_line ON units(work_id, page_sort, line_num);
CREATE INDEX IF NOT EXISTS idx_units_work_pagelabel ON units(work_id, page_label, line_num);
CREATE INDEX IF NOT EXISTS idx_units_bible ON units(work_id, book_slug, chapter_num, verse_num);
CREATE INDEX IF NOT EXISTS idx_units_passage ON units(passage_id);

-- Joined de-hyphenated paragraphs (or Bible verses) for accurate phrase search & RAG retrieval
CREATE TABLE IF NOT EXISTS passages (
    passage_id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE,
    section_id INTEGER REFERENCES sections(section_id) ON DELETE SET NULL,
    section_title TEXT NOT NULL DEFAULT '',
    citation_start TEXT NOT NULL,
    citation_end TEXT NOT NULL,
    citation_range TEXT NOT NULL,
    page_start TEXT,
    line_start INTEGER,
    page_end TEXT,
    line_end INTEGER,
    unit_seq_start INTEGER NOT NULL,
    unit_seq_end INTEGER NOT NULL,
    flyout_headings TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    spans_json TEXT NOT NULL DEFAULT '[]', -- [[char_start, char_end, page_label, line_num], ...]
    source_page_url TEXT
);

CREATE INDEX IF NOT EXISTS idx_passages_work ON passages(work_id, unit_seq_start);

CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
    text,
    flyout_headings,
    section_title,
    citation_range,
    work_id UNINDEXED,
    content='passages',
    content_rowid='passage_id',
    tokenize='porter unicode61'
);

CREATE VIRTUAL TABLE IF NOT EXISTS units_fts USING fts5(
    text,
    citation,
    work_id UNINDEXED,
    content='units',
    content_rowid='unit_id',
    tokenize='unicode61'
);

-- Keep FTS indexes synchronized via triggers
CREATE TRIGGER IF NOT EXISTS passages_ai AFTER INSERT ON passages BEGIN
    INSERT INTO passages_fts(rowid, text, flyout_headings, section_title, citation_range, work_id)
    VALUES (new.passage_id, new.text, new.flyout_headings, new.section_title, new.citation_range, new.work_id);
END;

CREATE TRIGGER IF NOT EXISTS passages_ad AFTER DELETE ON passages BEGIN
    INSERT INTO passages_fts(passages_fts, rowid, text, flyout_headings, section_title, citation_range, work_id)
    VALUES ('delete', old.passage_id, old.text, old.flyout_headings, old.section_title, old.citation_range, old.work_id);
END;

CREATE TRIGGER IF NOT EXISTS units_ai AFTER INSERT ON units BEGIN
    INSERT INTO units_fts(rowid, text, citation, work_id)
    VALUES (new.unit_id, new.text, new.citation, new.work_id);
END;

CREATE TRIGGER IF NOT EXISTS units_ad AFTER DELETE ON units BEGIN
    INSERT INTO units_fts(units_fts, rowid, text, citation, work_id)
    VALUES ('delete', old.unit_id, old.text, old.citation, old.work_id);
END;

CREATE TABLE IF NOT EXISTS cross_refs (
    ref_id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_work_id TEXT NOT NULL,
    from_citation TEXT NOT NULL,
    to_work_id TEXT NOT NULL,
    to_citation TEXT NOT NULL,
    ref_type TEXT NOT NULL DEFAULT 'quotation',
    notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_cross_refs_from ON cross_refs(from_work_id, from_citation);
CREATE INDEX IF NOT EXISTS idx_cross_refs_to ON cross_refs(to_work_id, to_citation);
"""


def connect_db(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str | Path) -> sqlite3.Connection:
    conn = connect_db(db_path)
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def clear_work(conn: sqlite3.Connection, work_id: str) -> None:
    """Remove an existing work cleanly before re-ingesting (idempotent)."""
    conn.execute("DELETE FROM passages WHERE work_id = ?", (work_id,))
    conn.execute("DELETE FROM units WHERE work_id = ?", (work_id,))
    conn.execute("DELETE FROM sections WHERE work_id = ?", (work_id,))
    conn.execute("DELETE FROM works WHERE work_id = ?", (work_id,))
    conn.commit()
