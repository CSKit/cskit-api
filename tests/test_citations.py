"""Tests for Christian Science & Bible citation parsing and normalization."""

import pytest

from cslib.citations import (
    BibleCitation,
    PageLineCitation,
    normalize_bible_book,
    parse_citation,
    parse_citation_list,
    roman_to_int,
)


def test_roman_numerals():
    assert roman_to_int("vii") == 7
    assert roman_to_int("XII") == 12
    assert roman_to_int("iv") == 4
    assert roman_to_int("xl") == 40
    with pytest.raises(ValueError):
        roman_to_int("notroman")


def test_parse_sh_single_line_and_range():
    c1 = parse_citation("SH 494:10")
    assert isinstance(c1, PageLineCitation)
    assert c1.work_id == "sh"
    assert c1.page_start == "494"
    assert c1.line_start == 10
    assert c1.page_end == "494"
    assert c1.line_end == 10

    c2 = parse_citation("Science and Health 468:9-15")
    assert isinstance(c2, PageLineCitation)
    assert c2.work_id == "sh"
    assert c2.page_start == "468"
    assert c2.line_start == 9
    assert c2.page_end == "468"
    assert c2.line_end == 15


def test_parse_sh_cross_page_and_roman_preface():
    c1 = parse_citation("SH vii:1-2")
    assert isinstance(c1, PageLineCitation)
    assert c1.work_id == "sh"
    assert c1.page_start == "vii"
    assert c1.line_start == 1
    assert c1.page_end == "vii"
    assert c1.line_end == 2

    c2 = parse_citation("S&H 494:30-495:2")
    assert isinstance(c2, PageLineCitation)
    assert c2.work_id == "sh"
    assert c2.page_start == "494"
    assert c2.line_start == 30
    assert c2.page_end == "495"
    assert c2.line_end == 2

    # Whole page citation
    c3 = parse_citation("SH 494")
    assert isinstance(c3, PageLineCitation)
    assert c3.page_start == "494"
    assert c3.line_start is None
    assert c3.page_end == "494"
    assert c3.line_end is None


def test_parse_prose_works_abbreviations():
    c1 = parse_citation("Mis. 185:7-14")
    assert isinstance(c1, PageLineCitation)
    assert c1.work_id == "mis"
    assert c1.page_start == "185"
    assert c1.line_start == 7
    assert c1.line_end == 14

    c2 = parse_citation("Man. 42:4")
    assert isinstance(c2, PageLineCitation)
    assert c2.work_id == "man"
    assert c2.page_start == "42"
    assert c2.line_start == 4

    c3 = parse_citation("My. 210:2-11")
    assert isinstance(c3, PageLineCitation)
    assert c3.work_id == "my"

    c4 = parse_citation("'01 1:1-5")
    assert isinstance(c4, PageLineCitation)
    assert c4.work_id == "msg01"


def test_parse_bible_citations():
    b1 = parse_citation("John 8:32")
    assert isinstance(b1, BibleCitation)
    assert b1.work_id == "kjv"
    assert b1.book_slug == "john"
    assert b1.chapter_start == 8
    assert b1.verse_start == 32
    assert b1.chapter_end == 8
    assert b1.verse_end == 32

    b2 = parse_citation("Ps. 91:1-4")
    assert isinstance(b2, BibleCitation)
    assert b2.book_slug == "psalms"
    assert b2.chapter_start == 91
    assert b2.verse_start == 1
    assert b2.verse_end == 4

    b3 = parse_citation("1 John 4:8")
    assert isinstance(b3, BibleCitation)
    assert b3.book_slug == "i_john"
    assert b3.chapter_start == 4
    assert b3.verse_start == 8

    b4 = parse_citation("II Cor. 12:9")
    assert isinstance(b4, BibleCitation)
    assert b4.book_slug == "ii_corinthians"
    assert b4.chapter_start == 12
    assert b4.verse_start == 9

    b5 = parse_citation("Gen. 1:26-2:3")
    assert isinstance(b5, BibleCitation)
    assert b5.book_slug == "genesis"
    assert b5.chapter_start == 1
    assert b5.verse_start == 26
    assert b5.chapter_end == 2
    assert b5.verse_end == 3


def test_parse_citation_list_with_inheritance():
    # Weekly Bible Lesson style: semicolon-separated citations inheriting work/book/chapter
    items = parse_citation_list("SH 494:10-11; 468:9-15; 495:1-2")
    assert len(items) == 3
    assert all(isinstance(x, PageLineCitation) and x.work_id == "sh" for x in items)
    assert (items[0].page_start, items[0].line_start, items[0].line_end) == ("494", 10, 11)
    assert (items[1].page_start, items[1].line_start, items[1].line_end) == ("468", 9, 15)
    assert (items[2].page_start, items[2].line_start, items[2].line_end) == ("495", 1, 2)

    # Comma-separated verses in Bible
    bitems = parse_citation_list("Gen. 1:1-3, 26-27; John 1:1-5")
    assert len(bitems) == 3
    assert bitems[0].book_slug == "genesis" and (bitems[0].verse_start, bitems[0].verse_end) == (1, 3)
    assert bitems[1].book_slug == "genesis" and (bitems[1].chapter_start, bitems[1].verse_start, bitems[1].verse_end) == (1, 26, 27)
    assert bitems[2].book_slug == "john" and (bitems[2].chapter_start, bitems[2].verse_start, bitems[2].verse_end) == (1, 1, 5)


def test_normalize_bible_book_variants():
    assert normalize_bible_book("Psalm") == "psalms"
    assert normalize_bible_book("Ps.") == "psalms"
    assert normalize_bible_book("Song of Songs") == "song_of_solomon"
    assert normalize_bible_book("1st Kings") == "i_kings"
    assert normalize_bible_book("Rev") == "revelation"
