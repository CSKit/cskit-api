"""Comprehensive tests for CSKit API v1 (legacy) and v2 (extensible source library)."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from api.fragments import apply_fragment_trims, parse_rich_citation
from api.server import CSKitAPIServer

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "cs-library.db"


@pytest.fixture(scope="module")
def api_server():
    if not DB_PATH.exists():
        pytest.skip("cs-library.db not present")
    srv = CSKitAPIServer(("127.0.0.1", 0), db_path=DB_PATH, rate_limit_per_min=500)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()
    srv.server_close()


def _get(url: str, headers: dict | None = None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8")


def _post_json(url: str, payload: dict):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8")


def test_fragment_parser_starter_and_terminator():
    rcs = parse_rich_citation("bible Mat 10:8 freely")
    assert len(rcs) == 1
    assert rcs[0].legacy_volume_id == "bible_kjv"
    assert rcs[0].starter and rcs[0].starter.fragment == "freely" and rcs[0].starter.cardinality == 1

    rcs2 = parse_rich_citation("science_health 35:19-21 2nd and (to 3rd .)")
    assert len(rcs2) == 1
    assert rcs2[0].starter.fragment == "and" and rcs2[0].starter.cardinality == 2
    assert rcs2[0].terminator.fragment == "." and rcs2[0].terminator.cardinality == 3

    # Cross-page line wrap: 330:11-2 -> 330:11-331:2
    rcs3 = parse_rich_citation("science_health 330:11-2")
    assert rcs3[0].citation.page_start == "330"
    assert rcs3[0].citation.page_end == "331"
    assert rcs3[0].citation.line_end == 2


def test_fragment_trimmer():
    verse = "Heal the sick, cleanse the lepers, raise the dead, cast out devils: freely ye have received, freely give."
    assert apply_fragment_trims(verse, parse_rich_citation("bible Mat 10:8 freely")[0].starter) == (
        "freely ye have received, freely give."
    )
    rc = parse_rich_citation("bible Mat 10:8 (to :)")[0]
    assert apply_fragment_trims(verse, rc.starter, rc.terminator) == (
        "Heal the sick, cleanse the lepers, raise the dead, cast out devils:"
    )


def test_health_and_discovery(api_server):
    status, headers, body = _get(f"{api_server}/health")
    assert status == 200
    assert headers.get("Access-Control-Allow-Origin") == "*"
    data = json.loads(body)
    assert data["status"] == "ok"
    assert data["works"] >= 30
    assert data["units"] > 100000

    status_html, headers_html, body_html = _get(f"{api_server}/", headers={"Accept": "text/html"})
    assert status_html == 200
    assert "text/html" in headers_html["Content-Type"]
    assert "Not affiliated with" in body_html

    status_oa, _, body_oa = _get(f"{api_server}/openapi.json")
    assert status_oa == 200
    spec = json.loads(body_oa)
    assert spec["openapi"] == "3.1.0"
    assert "/v1/text.json" in spec["paths"]
    assert "/v2/search" in spec["paths"]


def test_v1_pleasant_viewer_default_and_pipe_multi(api_server):
    # Pleasant Viewer default example: "Mat 10:8 freely"
    q = urllib.parse.quote("bible Mat 10:8 freely")
    status, _, body = _get(f"{api_server}/v1/text.json?citations={q}")
    assert status == 200
    arr = json.loads(body)
    assert len(arr) == 1
    assert arr[0]["volume"] == "bible_kjv"
    assert arr[0]["citation"] == "Matthew 10:8"
    assert arr[0]["text"] == "freely ye have received, freely give."

    # Pipe-delimited multi-citation (like pleasantviewer_is_valid_citation)
    q2 = urllib.parse.quote("bible_kjv 1 John 4:8|science_health 494:10-11|")
    status2, _, body2 = _get(f"{api_server}/v1/text.json?citations={q2}&format=plain_text")
    assert status2 == 200
    arr2 = json.loads(body2)
    assert len(arr2) == 2
    assert "God is love" in arr2[0]["text"]
    assert arr2[1]["volume"] == "science_health"
    assert arr2[1]["citation"] == "494:10-11"
    assert "Divine Love always has met" in arr2[1]["text"]


def test_v1_single_line_paragraph_expansion_and_only(api_server):
    q_para = urllib.parse.quote("science_health 494:10")
    _, _, body_para = _get(f"{api_server}/v1/text.json?citations={q_para}")
    arr_para = json.loads(body_para)
    assert "always will meet every human need." in arr_para[0]["text"]

    q_only = urllib.parse.quote("science_health 494:10 only")
    _, _, body_only = _get(f"{api_server}/v1/text.json?citations={q_only}")
    arr_only = json.loads(body_only)
    assert len(arr_only[0]["text"]) < len(arr_para[0]["text"])


def test_v1_jsonp_valid_and_rejected(api_server):
    q = urllib.parse.quote("bible John 8:32")
    status, headers, body = _get(f"{api_server}/v1/text.json?citations={q}&callback=jQuery1234_56")
    assert status == 200
    assert "application/javascript" in headers["Content-Type"]
    assert body.startswith("/**/jQuery1234_56(") and body.endswith(");")

    # Malicious callback must be rejected
    bad_cb = urllib.parse.quote("alert(1)//")
    status_bad, _, _ = _get(f"{api_server}/v1/text.json?citations={q}&callback={bad_cb}")
    assert status_bad == 400


def test_v1_parse_citation(api_server):
    q = urllib.parse.urlencode({"volume": "bible_kjv", "citation": "Mat 10:8 freely"})
    status, _, body = _get(f"{api_server}/v1/parse_citation.json?{q}")
    assert status == 200
    data = json.loads(body)
    assert data["book"] == "Matthew"
    assert data["chapter_start"] == 10
    assert data["verse_start"] == 8
    assert data["starter"]["fragment"] == "freely"


def test_v2_works_pages_cite_search_concord_context_lesson(api_server):
    # Works list
    st, _, body = _get(f"{api_server}/v2/works?tier=1")
    assert st == 200
    wdata = json.loads(body)
    ids = {w["work_id"] for w in wdata["works"]}
    assert {"kjv", "sh"}.issubset(ids)

    # Work detail
    st, _, body = _get(f"{api_server}/v2/works/sh")
    assert st == 200
    sh = json.loads(body)
    assert len(sh["sections"]) >= 18

    # Page read
    st, _, body = _get(f"{api_server}/v2/works/sh/page/494")
    assert st == 200
    pg = json.loads(body)
    assert "Divine Love always has met" in pg["joined_text"]

    # Bible chapter read
    st, _, body = _get(f"{api_server}/v2/works/kjv/book/psalms/23")
    assert st == 200
    ps = json.loads(body)
    assert ps["verse_count"] == 6
    assert "shepherd" in ps["verses"][0]["text"].lower()

    # Multi-work cite
    q = urllib.parse.quote("John 8:32; SH 494:10-11; Mis. 185:1-5")
    st, _, body = _get(f"{api_server}/v2/cite?q={q}")
    assert st == 200
    cdata = json.loads(body)
    assert cdata["count"] == 3
    assert all(r["found"] for r in cdata["results"])

    # Search
    st, _, body = _get(f"{api_server}/v2/search?q=divine+Love+always+has+met&work=sh&limit=5")
    assert st == 200
    sdata = json.loads(body)
    assert sdata["count"] >= 1
    assert any("494" in r["matched_citation"] for r in sdata["results"])

    # Concordance
    st, _, body = _get(f"{api_server}/v2/concord?term=shepherd&work=sh&limit=10")
    assert st == 200
    conc = json.loads(body)
    assert conc["count"] >= 1

    # Context
    st, _, body = _get(f"{api_server}/v2/context?q={urllib.parse.quote('SH 494:10-11')}&before=3&after=3")
    assert st == 200
    ctx = json.loads(body)
    assert len(ctx["results"][0]["lines"]) >= 7

    # POST /v2/lesson
    st, _, body = _post_json(
        f"{api_server}/v2/lesson",
        {
            "title": "Test Wednesday Reading",
            "sections": [
                {"title": "Bible", "citations": ["Mat 10:8 freely", "John 8:32"]},
                {"title": "Science and Health", "citations": ["SH 494:10-11"]},
            ],
        },
    )
    assert st == 200
    ldata = json.loads(body)
    assert len(ldata["sections"]) == 2
    assert ldata["sections"][0]["readings"][0]["joined_text"] == "freely ye have received, freely give."
