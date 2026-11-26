"""Canonical citation accuracy verification suite against the ingested production database."""

from pathlib import Path

import pytest

from cslib.query import CSLibrary

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "cs-library.db"


@pytest.fixture(scope="module")
def lib() -> CSLibrary:
    if not DB_PATH.exists():
        pytest.skip("Production database data/cs-library.db not built yet")
    return CSLibrary(DB_PATH)


def test_sh_famous_exact_page_and_line_citations(lib: CSLibrary):
    # SH vii:1-2 (Opening sentence of Preface)
    r = lib.cite("SH vii:1-2")[0]
    assert r["found"]
    assert r["lines"][0]["text"].startswith("To those leaning on the sustaining infinite, to-day is")
    assert "big with blessings." in r["joined_text"]

    # SH 1:1-4 (Opening sentence of Chapter I: Prayer)
    r = lib.cite("SH 1:1-4")[0]
    assert r["found"]
    assert "THE prayer that reforms the sinner and heals the sick" in r["joined_text"]
    assert "an unselfed love." in r["joined_text"]

    # SH 468:9-15 (The scientific statement of being — Answer lines 9..15)
    r = lib.cite("SH 468:9-15")[0]
    assert r["found"]
    assert "There is no life, truth, intelligence, nor substance in matter." in r["joined_text"]
    assert "Therefore man is not material; he is spiritual." in r["joined_text"]

    # SH 494:10-11 ("Divine Love always has met and always will meet every human need.")
    r = lib.cite("SH 494:10-11")[0]
    assert r["found"]
    assert r["lines"][0]["text"].startswith("Divine Love always has met and always will meet every")
    assert r["lines"][1]["text"].startswith("human need.")

    # SH 587:5-8 (Glossary definition of GOD)
    r = lib.cite("SH 587:5-8")[0]
    assert r["found"]
    assert r["lines"][0]["text"].startswith("GOD. The great I AM;")
    assert "Principle; Mind; Soul; Spirit; Life; Truth; Love" in r["joined_text"]

    # SH 497:3-27 (The Tenets of Christian Science)
    r = lib.cite("SH 497:3-27")[0]
    assert r["found"]
    assert "As adherents of Truth, we take the inspired Word of the Bible" in r["joined_text"]


def test_kjv_famous_bible_citations(lib: CSLibrary):
    r1 = lib.cite("Gen. 1:1")[0]
    assert r1["joined_text"] == "In the beginning God created the heaven and the earth."

    r2 = lib.cite("Ps. 91:1-2")[0]
    assert "He that dwelleth in the secret place of the most High" in r2["joined_text"]

    r3 = lib.cite("John 8:32")[0]
    assert r3["joined_text"] == "And ye shall know the truth, and the truth shall make you free."

    r4 = lib.cite("1 John 4:8")[0]
    assert "God is love." in r4["joined_text"]


def test_cross_line_search_resolves_exact_sh_lines(lib: CSLibrary):
    hits = lib.search('"always will meet every human need"', work_ids=["sh"])
    assert len(hits) >= 1
    assert hits[0]["matched_citation"] == "SH 494:10-11"

    hits2 = lib.search('"scientific statement of being"', work_ids=["sh"])
    assert any("SH 468:" in h["matched_citation"] for h in hits2)


def test_sh_fruitage_and_english_manual_and_teachers_present(lib: CSLibrary):
    # Fruitage (pp. 600-700) present in SH
    f = lib.cite("SH 600")[0]
    assert f["found"]
    assert "FRUITAGE" in f["joined_text"].upper() or "TESTIMONY" in f["joined_text"].upper() or "HEALING" in f["joined_text"].upper()

    # Manual p. 40 is English (not German facing page)
    m = lib.cite("Man. 40")[0]
    assert m["found"]
    assert "Motives and Acts" in m["joined_text"]
    assert "DISZIPLIN" not in m["joined_text"]

    # Early teachers & periodicals are searchable
    t_hits = lib.search("dominion", tiers=[4], limit=5)
    assert len(t_hits) >= 1
    p_hits = lib.search("healing", tiers=[5], limit=5)
    assert len(p_hits) >= 1
