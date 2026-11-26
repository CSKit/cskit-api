"""Tests for line joining, de-hyphenation, and exact page:line span mapping."""

from cslib.textutil import join_lines_with_spans, locate_phrase_lines, page_sort_key


def test_page_sort_key_orders_roman_before_arabic():
    pages = ["1", "vii", "xii", "2", "10", "ix", "494"]
    ordered = sorted(pages, key=page_sort_key)
    assert ordered == ["vii", "ix", "xii", "1", "2", "10", "494"]


def test_join_lines_dehyphenates_and_preserves_exact_line_spans():
    lines = [
        ("494", 10, "Divine Love always has met and always will meet every"),
        ("494", 11, "human need. It is not well to imagine that Jesus demon-"),
        ("494", 12, "strated the divine power to heal only for a select number"),
        ("494", 13, "or for a limited period of time, since to all mankind and"),
        ("494", 14, "in every hour, divine Love supplies all good."),
    ]
    joined, spans = join_lines_with_spans(lines)
    assert "demonstrated the divine power" in joined
    assert "demon- strated" not in joined

    # "every human need" spans lines 10..11
    start_ref, end_ref = locate_phrase_lines(joined, spans, "every human need")
    assert start_ref == ("494", 10)
    assert end_ref == ("494", 11)

    # "demonstrated" spans lines 11..12
    start_ref, end_ref = locate_phrase_lines(joined, spans, "demonstrated")
    assert start_ref == ("494", 11)
    assert end_ref == ("494", 12)

    # Full sentence "Divine Love always has met and always will meet every human need." -> 494:10-11
    start_ref, end_ref = locate_phrase_lines(
        joined, spans, "Divine Love always has met and always will meet every human need."
    )
    assert start_ref == ("494", 10)
    assert end_ref == ("494", 11)


def test_join_lines_keeps_real_compound_hyphens():
    lines = [
        ("468", 11, "manifestation, for God is All-in-all. Spirit is immortal"),
        ("vii", 1, "To those leaning on the sustaining infinite, to-day is"),
        ("vii", 2, "big with blessings."),
    ]
    joined, _ = join_lines_with_spans(lines)
    assert "All-in-all" in joined
    assert "to-day is big" in joined
