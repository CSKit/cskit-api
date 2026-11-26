"""End-to-end tests for SQLite schema, CSKit/hOCR ingestion, exact citation lookup, FTS5 search, and concordance."""

import json
from pathlib import Path

from cslib.ingest_cskit import ingest_bible_dir, ingest_shkts_dir
from cslib.ingest_ia import parse_djvu_xml_pages, parse_hocr_pages, parse_ia_searchtext_pages
from cslib.query import CSLibrary
from cslib.schema import init_db


def _build_fixture_db(tmp_path: Path) -> CSLibrary:
    db_path = tmp_path / "test.db"
    init_db(db_path)

    # Minimal Science and Health fixture (2 pages with marginal headings & hyphenation)
    sh_dir = tmp_path / "sh"
    sh_dir.mkdir()
    (sh_dir / "494.json").write_text(
        json.dumps(
            {
                "number": "494",
                "lines": [
                    {"text": "intact in his perfect state.", "flyout_text": None, "paragraph_start": False},
                    {"text": "Divine Love always has met and always will meet every", "flyout_text": "Inexhaustible divine Love", "paragraph_start": True},
                    {"text": "human need. It is not well to imagine that Jesus demon-", "flyout_text": None, "paragraph_start": False},
                    {"text": "strated the divine power to heal only for a select number.", "flyout_text": None, "paragraph_start": False},
                ],
            }
        ),
        encoding="utf-8",
    )
    (sh_dir / "495.json").write_text(
        json.dumps(
            {
                "number": "495",
                "lines": [
                    {"text": "God will heal the sick through man, whenever man is", "flyout_text": None, "paragraph_start": True},
                    {"text": "governed by God.", "flyout_text": None, "paragraph_start": False},
                ],
            }
        ),
        encoding="utf-8",
    )

    # Minimal KJV Bible fixture
    kjv_dir = tmp_path / "kjv"
    (kjv_dir / "john").mkdir(parents=True)
    (kjv_dir / "john" / "8.json").write_text(
        json.dumps(
            {
                "number": 8,
                "verses": [
                    {"text": "And ye shall know the truth, and the truth shall make you free."},
                    {"text": "They answered him, We be Abraham's seed."},
                ],
            }
        ),
        encoding="utf-8",
    )

    ingest_shkts_dir(
        db_path,
        sh_dir,
        work_meta={
            "work_id": "sh",
            "abbrev": "SH",
            "title": "Science and Health with Key to the Scriptures",
            "author": "Mary Baker Eddy",
            "pub_year": 1910,
            "tier": 1,
            "edition": "1910 Authorized Standard Pagination",
            "rights_basis": "US public domain (1910); JSON Apache-2.0",
            "source_url": "https://github.com/CSOBerkeley/cskit-shkts-rb",
        },
    )
    ingest_bible_dir(
        db_path,
        kjv_dir,
        work_meta={
            "work_id": "kjv",
            "abbrev": "KJV",
            "title": "Holy Bible (King James Version)",
            "author": "King James Version",
            "pub_year": 1611,
            "tier": 1,
            "edition": "King James Version",
            "rights_basis": "Public domain; JSON Apache-2.0",
            "source_url": "https://github.com/CSOBerkeley/cskit-biblekjv-rb",
        },
    )
    return CSLibrary(db_path)


def test_exact_citation_lookup_and_cross_page(tmp_path: Path):
    lib = _build_fixture_db(tmp_path)

    res = lib.cite("SH 494:2-3")
    assert len(res) == 1
    item = res[0]
    assert item["canonical_citation"] == "SH 494:2-3"
    assert len(item["lines"]) == 2
    assert item["lines"][0]["line_num"] == 2
    assert "every human need" in item["joined_text"]
    assert "Inexhaustible divine Love" in item["flyout_headings"]

    # Cross-page citation
    cross = lib.cite("SH 494:4-495:2")
    assert len(cross[0]["lines"]) == 3
    assert cross[0]["lines"][0]["page_label"] == "494"
    assert cross[0]["lines"][-1]["page_label"] == "495"

    # Bible verse lookup
    bible = lib.cite("John 8:1")
    assert bible[0]["canonical_citation"] == "John 8:1"
    assert "truth shall make you free" in bible[0]["joined_text"]


def test_search_finds_cross_line_and_dehyphenated_terms_with_exact_lines(tmp_path: Path):
    lib = _build_fixture_db(tmp_path)

    # Cross-line phrase "every human need"
    hits = lib.search('"every human need"')
    assert len(hits) >= 1
    assert hits[0]["work_id"] == "sh"
    assert hits[0]["matched_citation"] == "SH 494:2-3"

    # De-hyphenated word "demonstrated" spanning lines 3..4
    hits2 = lib.search("demonstrated")
    assert len(hits2) == 1
    assert hits2[0]["matched_citation"] == "SH 494:3-4"

    # Concordance search
    conc = lib.concord("heal", work_id="sh")
    assert len(conc) == 2
    assert conc[0]["citation"] == "SH 494:4"
    assert conc[1]["citation"] == "SH 495:1"


def test_parse_hocr_filters_running_header_and_numbers_body_lines():
    hocr_sample = """
    <html><body>
      <div class="ocr_page" id="page_000045" title="bbox 0 0 2000 3200; ppageno 45">
        <span class="ocr_line" title="bbox 300 220 1700 290"><span class="ocrx_word">42</span> <span class="ocrx_word">MANUAL OF THE MOTHER CHURCH</span></span>
        <span class="ocr_line" title="bbox 300 420 1680 480"><span class="ocrx_word">A</span> <span class="ocrx_word">Rule</span> <span class="ocrx_word">for</span> <span class="ocrx_word">Motives</span> <span class="ocrx_word">and</span> <span class="ocrx_word">Acts.</span></span>
        <span class="ocr_line" title="bbox 300 500 1680 560"><span class="ocrx_word">SECTION</span> <span class="ocrx_word">1.</span> <span class="ocrx_word">Neither</span> <span class="ocrx_word">animosity</span></span>
        <span class="ocr_line" title="bbox 1760 500 1830 550"><span class="ocrx_word">3</span></span>
        <span class="ocr_line" title="bbox 300 580 1680 640"><span class="ocrx_word">nor</span> <span class="ocrx_word">mere</span> <span class="ocrx_word">personal</span> <span class="ocrx_word">attachment</span></span>
      </div>
    </body></html>
    """
    pages = parse_hocr_pages(hocr_sample, ia_id="manualofmotherch00eddyrich", scandata_pages={45: "42"})
    assert len(pages) == 1
    p = pages[0]
    assert p["page_label"] == "42"
    assert p["leaf_num"] == 45
    assert p["source_page_url"] == "https://archive.org/details/manualofmotherch00eddyrich/page/n45"
    # Running header and marginal line number "3" should be excluded from body lines
    texts = [ln["text"] for ln in p["lines"]]
    assert texts == [
        "A Rule for Motives and Acts.",
        "SECTION 1. Neither animosity",
        "nor mere personal attachment",
    ]


def test_parse_ia_searchtext_extracts_page_number_and_strips_margin_numbers():
    p0 = "40  CHURCH  MANUAL\nA Rule for Motives and Acts.\n3 Neither animosity nor mere personal attachment\n"
    p1 = "41  CHURCH  MANUAL\nDaily Prayer.\n"
    stxt = p0 + p1
    pidx = [[0, len(p0), 0, 0], [len(p0), len(stxt), 0, 0]]
    pages = parse_ia_searchtext_pages(stxt, pidx, ia_id="manualofmotherch00eddyrich")
    assert len(pages) == 2
    assert pages[0]["page_label"] == "40"
    assert pages[0]["lines"][1]["text"] == "Neither animosity nor mere personal attachment"
    assert pages[1]["page_label"] == "41"
    assert pages[1]["source_page_url"] == "https://archive.org/details/manualofmotherch00eddyrich/page/n1"


def test_parse_djvu_xml_pages_preserves_leaf_and_lines():
    xml_sample = """<DjVuXML><BODY>
      <OBJECT><PARAM name="PAGE" value="book_0025.djvu"/>
        <HIDDENTEXT><PAGECOLUMN><REGION>
          <PARAGRAPH><LINE><WORD>21</WORD><WORD>RETROSPECTION</WORD></LINE></PARAGRAPH>
          <PARAGRAPH>
            <LINE><WORD>It</WORD><WORD>is</WORD><WORD>well</WORD><WORD>to</WORD><WORD>know.</WORD></LINE>
          </PARAGRAPH>
        </REGION></PAGECOLUMN></HIDDENTEXT>
      </OBJECT>
    </BODY></DjVuXML>"""
    pages = parse_djvu_xml_pages(xml_sample, ia_id="cu31924029486234")
    assert len(pages) == 1
    assert pages[0]["page_label"] == "21"
    assert pages[0]["leaf_num"] == 25
    assert pages[0]["lines"][0]["text"] == "It is well to know."
