"""Production read-only HTTP server for api.cskit.org (CSKit v1 + Source Library v2).

Zero third-party dependencies — built on Python 3.12's ThreadingHTTPServer and sqlite3.
Uses thread-local read-only SQLite connections so concurrent reads never lock or mutate data.
"""

from __future__ import annotations

import argparse
import collections
import html
import json
import logging
import os
import re
import signal
import sqlite3
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from cslib.citations import BIBLE_BOOK_DISPLAY, BibleCitation, PageLineCitation, normalize_bible_book
from cslib.query import CSLibrary
from cslib.textutil import format_page_line_range, join_lines_with_spans

from . import __version__
from .fragments import (
    MAX_CITATION_LEN,
    RichCitation,
    apply_fragment_trims,
    format_legacy_citation_label,
    parse_rich_citation,
)
from .openapi import DISCLAIMER, build_openapi_spec, render_landing_html


log = logging.getLogger("cskit_api")

JSONP_CALLBACK_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$.]{0,63}$")
MAX_QUERY_LEN = 4096
MAX_CITATIONS_PER_REQ = 50
MAX_POST_BYTES = 65536
# One entry can hold many citations ("Ps 1; 2; 3"), so the work behind a request is capped too.
# A whole book of the Bible is about 2,500 lines.
MAX_PARTS_PER_REQ = 500
MAX_LINES_PER_REQ = 25000


class RequestTooLarge(Exception):
    """The request asks for more text than one response should carry."""


class ResolveBudget:
    """Counts the citations and lines resolved for one request and stops it at the limits."""

    def __init__(self, lib: "ReadOnlyCSLibrary"):
        self.lib = lib
        self.parts = 0
        self.lines = 0

    def resolve(self, rich_list: List[RichCitation], expand_single_line: bool) -> List[Dict[str, Any]]:
        self.parts += len(rich_list)
        if self.parts > MAX_PARTS_PER_REQ:
            raise RequestTooLarge(f"This request has too many citations (maximum {MAX_PARTS_PER_REQ})")
        out = []
        for rc in rich_list:
            item = self.lib.resolve_rich(rc, expand_single_line=expand_single_line)
            self.lines += len(item.get("lines") or [])
            if self.lines > MAX_LINES_PER_REQ:
                raise RequestTooLarge("This request asks for too much text. Split it into smaller requests")
            out.append(item)
        return out


class RateLimiter:
    """Lightweight sliding-window per-IP rate limiter."""

    def __init__(self, max_requests: int = 180, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: Dict[str, Deque[float]] = {}
        self._last_sweep = time.monotonic()

    def allow(self, ip: str) -> Tuple[bool, int]:
        if self.max_requests <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            if now - self._last_sweep > 120:
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
                for k in stale:
                    del self._hits[k]
                self._last_sweep = now

            dq = self._hits.get(ip)
            if dq is None:
                dq = collections.deque()
                self._hits[ip] = dq
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0


class ReadOnlyCSLibrary(CSLibrary):
    """Thread-safe read-only CSLibrary subclass using thread-local URI mode=ro connections."""

    def __init__(self, db_path: str | Path):
        super().__init__(db_path)
        self._local = threading.local()
        self._db_uri = f"file:{self.db_path.resolve()}?mode=ro"
        self._cached_stats: Optional[Dict[str, Any]] = None
        self._cached_aliases: Optional[Dict[str, str]] = None

    def _ro_conn(self) -> sqlite3.Connection:
        conn: Optional[sqlite3.Connection] = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._db_uri, uri=True, timeout=10.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            self._local.conn = conn
        return conn

    def _conn(self) -> sqlite3.Connection:
        # Parent methods call conn.close() in finally; return a fresh read-only conn for them
        conn = sqlite3.connect(self._db_uri, uri=True, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def cached_stats(self) -> Dict[str, Any]:
        if self._cached_stats is None:
            self._cached_stats = self.stats()
        return self._cached_stats

    def cached_work_aliases(self) -> Dict[str, str]:
        if self._cached_aliases is None:
            conn = self._ro_conn()
            self._cached_aliases = self._extra_work_aliases(conn)
        return self._cached_aliases

    def resolve_rich(
        self,
        rc: RichCitation,
        expand_single_line: bool = False,
    ) -> Dict[str, Any]:
        """Resolve a RichCitation with optional single-line paragraph expansion and starter/terminator trimming."""
        conn = self._ro_conn()
        res = self._resolve_one(conn, rc.citation)

        # In Concord / CSKit v1 mode, a single-line S&H (or prose) citation like '494:10'
        # reads to the end of that paragraph unless 'only' is specified.
        if (
            expand_single_line
            and not rc.only_line
            and isinstance(rc.citation, PageLineCitation)
            and rc.citation.line_start is not None
            and rc.citation.page_start == rc.citation.page_end
            and (rc.citation.line_end is None or rc.citation.line_end == rc.citation.line_start)
            and res["found"]
            and res["lines"]
        ):
            start_seq = res["lines"][0]["unit_seq"]
            work_id = rc.citation.work_id
            # Fetch up to 60 subsequent lines until the next paragraph_start
            subsequent = conn.execute(
                """
                SELECT * FROM units
                WHERE work_id = ? AND unit_seq >= ? AND unit_seq <= ?
                ORDER BY unit_seq ASC
                """,
                (work_id, start_seq, start_seq + 60),
            ).fetchall()
            para_rows = []
            for idx, row in enumerate(subsequent):
                if idx > 0 and row["paragraph_start"]:
                    break
                para_rows.append(row)

            if len(para_rows) > len(res["lines"]):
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
                    for r in para_rows
                ]
                joined_text, _ = join_lines_with_spans(
                    [(l["page_label"], l["line_num"], l["text"]) for l in lines]
                )
                flyouts: List[str] = []
                urls: List[str] = []
                for l in lines:
                    if l["flyout_text"] and l["flyout_text"] not in flyouts:
                        flyouts.append(l["flyout_text"])
                    if l["source_page_url"] and l["source_page_url"] not in urls:
                        urls.append(l["source_page_url"])
                work_row = conn.execute(
                    "SELECT abbrev FROM works WHERE work_id = ?", (work_id,)
                ).fetchone()
                abbrev = work_row["abbrev"] if work_row else work_id
                res["lines"] = lines
                res["joined_text"] = joined_text
                res["flyout_headings"] = flyouts
                res["source_page_urls"] = urls
                res["canonical_citation"] = format_page_line_range(
                    abbrev,
                    lines[0]["page_label"],
                    lines[0]["line_num"],
                    lines[-1]["page_label"],
                    lines[-1]["line_num"],
                )

        if res["found"] and (rc.starter or rc.terminator):
            res["full_joined_text"] = res["joined_text"]
            res["joined_text"] = apply_fragment_trims(res["joined_text"], rc.starter, rc.terminator)

        res["legacy_volume"] = rc.legacy_volume_id
        res["legacy_citation"] = format_legacy_citation_label(rc.citation)
        return res

    def get_work_detail(self, work_id: str) -> Optional[Dict[str, Any]]:
        conn = self._ro_conn()
        w = conn.execute("SELECT * FROM works WHERE work_id = ?", (work_id,)).fetchone()
        if not w:
            return None
        work = dict(w)
        work["aliases"] = json.loads(work.pop("aliases_json", "[]") or "[]")
        sections = [
            dict(r)
            for r in conn.execute(
                """
                SELECT section_id, slug, title, section_type, sort_order, page_start, page_end
                FROM sections
                WHERE work_id = ?
                ORDER BY sort_order ASC
                """,
                (work_id,),
            ).fetchall()
        ]
        work["sections"] = sections
        return work

    def get_page(self, work_id: str, page_label: str) -> Optional[Dict[str, Any]]:
        conn = self._ro_conn()
        w = conn.execute("SELECT * FROM works WHERE work_id = ?", (work_id,)).fetchone()
        if not w:
            return None
        rows = conn.execute(
            """
            SELECT u.citation, u.page_label, u.line_num, u.text, u.flyout_text,
                   u.paragraph_start, u.unit_seq, u.source_page_url, s.title AS section_title
            FROM units u
            LEFT JOIN sections s ON s.section_id = u.section_id
            WHERE u.work_id = ? AND LOWER(u.page_label) = LOWER(?)
            ORDER BY u.unit_seq ASC
            """,
            (work_id, page_label.strip()),
        ).fetchall()
        if not rows:
            return None
        lines = [
            {
                "citation": r["citation"],
                "page_label": r["page_label"],
                "line_num": r["line_num"],
                "text": r["text"],
                "flyout_text": r["flyout_text"],
                "paragraph_start": bool(r["paragraph_start"]),
                "source_page_url": r["source_page_url"],
            }
            for r in rows
        ]
        joined_text, _ = join_lines_with_spans([(l["page_label"], l["line_num"], l["text"]) for l in lines])
        flyouts = list(dict.fromkeys(l["flyout_text"] for l in lines if l["flyout_text"]))
        return {
            "work_id": work_id,
            "work_title": w["title"],
            "author": w["author"],
            "citation_precision": w["citation_precision"],
            "page_label": rows[0]["page_label"],
            "section_title": rows[0]["section_title"] or "",
            "flyout_headings": flyouts,
            "source_page_url": rows[0]["source_page_url"],
            "joined_text": joined_text,
            "lines": lines,
        }

    def get_bible_chapter(self, book_slug_or_alias: str, chapter: int) -> Optional[Dict[str, Any]]:
        slug = normalize_bible_book(book_slug_or_alias) or book_slug_or_alias.strip().lower()
        conn = self._ro_conn()
        rows = conn.execute(
            """
            SELECT citation, book_slug, chapter_num, verse_num, text
            FROM units
            WHERE work_id = 'kjv' AND book_slug = ? AND chapter_num = ?
            ORDER BY unit_seq ASC
            """,
            (slug, chapter),
        ).fetchall()
        if not rows:
            return None
        return {
            "work_id": "kjv",
            "work_title": "The Holy Bible (King James Version)",
            "book_slug": slug,
            "book": BIBLE_BOOK_DISPLAY.get(slug, slug),
            "chapter": chapter,
            "verse_count": len(rows),
            "verses": [
                {
                    "citation": r["citation"],
                    "verse": r["verse_num"],
                    "text": r["text"],
                }
                for r in rows
            ],
        }


def _format_text(text: str, fmt: str) -> str:
    if fmt == "html":
        escaped = html.escape(text)
        # Convert _italic_ conventions if present
        escaped = re.sub(r"_([^_]+)_", r"<em>\1</em>", escaped)
        return escaped.replace("\n", "<br>")
    return text


def _clean_work_row(w: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(w)
    out["aliases"] = json.loads(out.pop("aliases_json", "[]") or "[]")
    return out


class CSKitAPIHandler(BaseHTTPRequestHandler):
    server_version = f"CSKitAPI/{__version__}"
    protocol_version = "HTTP/1.1"
    timeout = 120  # seconds; drops stalled connections so they cannot use up the service's threads

    @property
    def lib(self) -> ReadOnlyCSLibrary:
        return self.server.lib  # type: ignore[attr-defined]

    @property
    def limiter(self) -> RateLimiter:
        return self.server.limiter  # type: ignore[attr-defined]

    @property
    def public_base_url(self) -> str:
        return self.server.public_base_url  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        log.info("%s - %s", self._client_ip(), fmt % args)

    def _client_ip(self) -> str:
        xff = self.headers.get("X-Forwarded-For", "")
        if xff and self.client_address[0] in ("127.0.0.1", "::1"):
            # Apache appends the address it saw. Everything before that is the caller's own claim.
            return xff.split(",")[-1].strip()[:64]
        return self.client_address[0]

    def _has_body(self) -> bool:
        return self.headers.get("Content-Length", "0").strip() != "0" or "Transfer-Encoding" in self.headers

    def _common_headers(self, content_type: str, length: int, cache_seconds: int = 0) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-CSKit-API-Version", __version__)
        if self._has_body():
            # Unread body bytes must never be parsed as the next request on this connection.
            self.send_header("Connection", "close")
        if cache_seconds > 0:
            self.send_header("Cache-Control", f"public, max-age={cache_seconds}")
        else:
            self.send_header("Cache-Control", "no-store")

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        cache_seconds: int = 0,
        extra_headers: Optional[Dict[str, str]] = None,
        head_only: bool = False,
    ) -> None:
        self.send_response(status)
        self._common_headers(content_type, len(body), cache_seconds=cache_seconds)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        payload: Any,
        callback: Optional[str] = None,
        cache_seconds: int = 0,
        head_only: bool = False,
    ) -> None:
        raw_json = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if callback:
            if not JSONP_CALLBACK_RE.match(callback):
                err = json.dumps({"error": "Invalid JSONP callback identifier"}).encode("utf-8")
                self._send_bytes(400, err, "application/json; charset=utf-8", head_only=head_only)
                return
            # Prefix with /**/ to mitigate Rosetta Flash / content-sniffing attacks
            body = f"/**/{callback}(".encode("utf-8") + raw_json + b");"
            self._send_bytes(
                status,
                body,
                "application/javascript; charset=utf-8",
                cache_seconds=cache_seconds,
                head_only=head_only,
            )
            return
        self._send_bytes(
            status,
            raw_json,
            "application/json; charset=utf-8",
            cache_seconds=cache_seconds,
            head_only=head_only,
        )

    def _send_error_json(
        self, status: int, message: str, callback: Optional[str] = None, head_only: bool = False
    ) -> None:
        self._send_json(status, {"error": message, "status": status}, callback=callback, head_only=head_only)

    def _check_rate_limit(self, head_only: bool = False) -> bool:
        allowed, retry_after = self.limiter.allow(self._client_ip())
        if not allowed:
            body = json.dumps({"error": "Rate limit exceeded", "retry_after": retry_after}).encode("utf-8")
            self._send_bytes(
                429,
                body,
                "application/json; charset=utf-8",
                extra_headers={"Retry-After": str(retry_after)},
                head_only=head_only,
            )
            return False
        return True

    def do_OPTIONS(self) -> None:
        self._send_bytes(204, b"", "text/plain; charset=utf-8")

    def do_HEAD(self) -> None:
        self._dispatch_get(head_only=True)

    def do_GET(self) -> None:
        self._dispatch_get(head_only=False)

    def do_POST(self) -> None:
        if not self._check_rate_limit():
            return
        try:
            self._dispatch_post()
        except (RequestTooLarge, OverflowError) as exc:
            self._send_error_json(400, self._limit_message(exc))
        except Exception as exc:
            log.exception("Unhandled error for POST %s: %s", self.path[:200], exc)
            self._send_error_json(500, "Internal server error")

    @staticmethod
    def _limit_message(exc: Exception) -> str:
        return str(exc) if isinstance(exc, RequestTooLarge) else "A number in this request is out of range"

    def _dispatch_post(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path != "/v2/lesson":
            self._send_error_json(404, f"POST not supported for {path}")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_error_json(400, "Invalid Content-Length")
            return
        if length <= 0 or length > MAX_POST_BYTES:
            self._send_error_json(400, f"Request body must be between 1 and {MAX_POST_BYTES} bytes")
            return
        raw = self.rfile.read(length)
        try:
            spec = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_error_json(400, "Invalid JSON payload")
            return
        if not isinstance(spec, dict) or not isinstance(spec.get("sections"), list):
            self._send_error_json(400, "Payload must be a JSON object with a 'sections' array")
            return
        if any(isinstance(s, dict) and not isinstance(s.get("citations", []), list) for s in spec["sections"]):
            self._send_error_json(400, "Each section's 'citations' must be an array of strings")
            return
        total_cits = sum(len(s.get("citations", [])) for s in spec["sections"] if isinstance(s, dict))
        if total_cits > MAX_CITATIONS_PER_REQ:
            self._send_error_json(400, f"Maximum {MAX_CITATIONS_PER_REQ} citations per request")
            return

        expand = bool(spec.get("expand_single_line", False))
        aliases = self.lib.cached_work_aliases()
        budget = ResolveBudget(self.lib)
        assembled_sections = []
        for sec in spec["sections"]:
            if not isinstance(sec, dict):
                continue
            readings = []
            for cit_str in sec.get("citations", []):
                if not isinstance(cit_str, str) or not cit_str.strip():
                    continue
                try:
                    rich_list = parse_rich_citation(cit_str, extra_works=aliases)
                    readings.extend(budget.resolve(rich_list, expand))
                except ValueError as e:
                    readings.append({"requested": cit_str, "found": False, "error": str(e)})
            assembled_sections.append({"title": str(sec.get("title", "")), "readings": readings})

        self._send_json(
            200,
            {
                "title": str(spec.get("title", "Study Packet")),
                "subject": spec.get("subject"),
                "sections": assembled_sections,
            },
        )

    def _dispatch_get(self, head_only: bool = False) -> None:
        if not self._check_rate_limit(head_only=head_only):
            return

        parsed = urllib.parse.urlsplit(self.path)
        if len(parsed.query) > MAX_QUERY_LEN:
            self._send_error_json(400, "Query string too long", head_only=head_only)
            return

        params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)

        def q1(name: str, default: str = "") -> str:
            vals = params.get(name)
            return vals[0] if vals else default

        def qint(name: str, default: int, lo: int, hi: int) -> int:
            raw = q1(name, "")
            if not raw:
                return default
            try:
                return max(lo, min(hi, int(raw)))
            except ValueError:
                return default

        path = parsed.path.rstrip("/") or "/"
        callback = q1("callback") or None

        try:
            # --- Root & Discovery ---
            if path == "/":
                stats = self.lib.cached_stats()
                wants_json = q1("format") == "json" or (
                    "application/json" in (self.headers.get("Accept") or "")
                    and "text/html" not in (self.headers.get("Accept") or "")
                )
                if wants_json:
                    self._send_json(
                        200,
                        {
                            "service": "cskit-api",
                            "version": __version__,
                            "disclaimer": DISCLAIMER,
                            "works": stats["work_count"],
                            "units": stats["total_units"],
                            "passages": stats["total_passages"],
                            "docs": f"{self.public_base_url}/",
                            "openapi": f"{self.public_base_url}/openapi.json",
                            "endpoints": {
                                "v1_text": "/v1/text.json?citations=bible+Mat+10:8+freely",
                                "v1_parse_citation": "/v1/parse_citation.json?volume=bible_kjv&citation=Mat+10:8+freely",
                                "v2_meta": "/v2/meta",
                                "v2_works": "/v2/works",
                                "v2_cite": "/v2/cite?q=John+8:32;+SH+494:10-11",
                                "v2_search": "/v2/search?q=divine+Love&work=sh",
                                "v2_concord": "/v2/concord?term=shepherd&work=sh",
                                "v2_context": "/v2/context?q=SH+494:10-11",
                                "v2_lesson": "POST /v2/lesson",
                            },
                        },
                        callback=callback,
                        cache_seconds=300,
                        head_only=head_only,
                    )
                    return
                body = render_landing_html(stats).encode("utf-8")
                self._send_bytes(200, body, "text/html; charset=utf-8", cache_seconds=300, head_only=head_only)
                return

            if path == "/favicon.ico":
                self._send_bytes(204, b"", "image/x-icon", cache_seconds=86400, head_only=head_only)
                return

            if path == "/health":
                stats = self.lib.cached_stats()
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "service": "cskit-api",
                        "version": __version__,
                        "works": stats["work_count"],
                        "units": stats["total_units"],
                        "passages": stats["total_passages"],
                    },
                    head_only=head_only,
                )
                return

            if path == "/openapi.json":
                self._send_json(
                    200,
                    build_openapi_spec(self.public_base_url),
                    cache_seconds=600,
                    head_only=head_only,
                )
                return

            # --- Legacy CSKit v1 Endpoints ---
            if path in ("/v1/text.json", "/v1/text"):
                self._handle_v1_text(q1, callback, head_only=head_only)
                return

            if path in ("/v1/parse_citation.json", "/v1/parse_citation"):
                self._handle_v1_parse(q1, callback, head_only=head_only)
                return

            # --- Extensible v2 Endpoints ---
            if path == "/v2/meta":
                stats = self.lib.cached_stats()
                self._send_json(
                    200,
                    {
                        "service": "cskit-api",
                        "version": __version__,
                        "disclaimer": DISCLAIMER,
                        "rights_policy": "Strictly pre-1931 U.S. public-domain and open-licensed source texts.",
                        "work_count": stats["work_count"],
                        "total_units": stats["total_units"],
                        "total_passages": stats["total_passages"],
                        "total_pages": stats["total_pages"],
                        "by_tier": stats["by_tier"],
                    },
                    callback=callback,
                    cache_seconds=300,
                    head_only=head_only,
                )
                return

            if path == "/v2/works":
                tier_raw = q1("tier")
                tier = int(tier_raw) if tier_raw.isdecimal() else None
                author_q = q1("author").strip().lower()
                prec_q = q1("precision").strip().lower()
                works = [_clean_work_row(w) for w in self.lib.works(tier=tier)]
                if author_q:
                    works = [w for w in works if author_q in (w.get("author") or "").lower()]
                if prec_q:
                    works = [w for w in works if prec_q == (w.get("citation_precision") or "").lower()]
                self._send_json(
                    200,
                    {"count": len(works), "works": works},
                    callback=callback,
                    cache_seconds=300,
                    head_only=head_only,
                )
                return

            # /v2/works/kjv/book/{slug}/{chapter}
            m_bible = re.fullmatch(r"/v2/works/kjv/book/([^/]+)/(\d{1,4})", path)
            if m_bible:
                book_slug = urllib.parse.unquote(m_bible.group(1))
                chap_num = int(m_bible.group(2))
                res = self.lib.get_bible_chapter(book_slug, chap_num)
                if not res:
                    self._send_error_json(404, f"Chapter not found: {book_slug} {chap_num}", callback, head_only)
                    return
                self._send_json(200, res, callback=callback, cache_seconds=600, head_only=head_only)
                return

            # /v2/works/{work_id}/page/{page_label}
            m_page = re.fullmatch(r"/v2/works/([^/]+)/page/([^/]+)", path)
            if m_page:
                wid = urllib.parse.unquote(m_page.group(1))
                plabel = urllib.parse.unquote(m_page.group(2))
                res = self.lib.get_page(wid, plabel)
                if not res:
                    self._send_error_json(404, f"Page not found: {wid} page {plabel}", callback, head_only)
                    return
                self._send_json(200, res, callback=callback, cache_seconds=600, head_only=head_only)
                return

            # /v2/works/{work_id}
            m_work = re.fullmatch(r"/v2/works/([^/]+)", path)
            if m_work:
                wid = urllib.parse.unquote(m_work.group(1))
                detail = self.lib.get_work_detail(wid)
                if not detail:
                    self._send_error_json(404, f"Work not found: {wid}", callback, head_only)
                    return
                self._send_json(200, detail, callback=callback, cache_seconds=300, head_only=head_only)
                return

            if path == "/v2/cite":
                raw_q = q1("q") or q1("citations")
                if not raw_q.strip():
                    self._send_error_json(400, "Missing required query parameter 'q'", callback, head_only)
                    return
                expand = q1("expand_single_line").lower() in ("1", "true", "yes")
                include_lines = q1("include_lines", "true").lower() not in ("0", "false", "no")
                entries = [e.strip() for e in raw_q.split("|") if e.strip()]
                if len(entries) > MAX_CITATIONS_PER_REQ:
                    self._send_error_json(400, f"Maximum {MAX_CITATIONS_PER_REQ} citation groups", callback, head_only)
                    return
                aliases = self.lib.cached_work_aliases()
                budget = ResolveBudget(self.lib)
                results = []
                for entry in entries:
                    try:
                        rich_list = parse_rich_citation(entry, extra_works=aliases)
                        for item in budget.resolve(rich_list, expand):
                            if not include_lines:
                                item = {k: v for k, v in item.items() if k != "lines"}
                            results.append(item)
                    except ValueError as e:
                        results.append({"requested": entry, "found": False, "error": str(e)})
                self._send_json(
                    200,
                    {"query": raw_q, "count": len(results), "results": results},
                    callback=callback,
                    cache_seconds=300,
                    head_only=head_only,
                )
                return

            if path == "/v2/search":
                query = q1("q").strip()
                if not query:
                    self._send_error_json(400, "Missing required query parameter 'q'", callback, head_only)
                    return
                work_param = q1("work").strip()
                work_ids = [w.strip() for w in work_param.split(",") if w.strip()] if work_param else None
                tier_param = q1("tier").strip()
                tiers = [int(t) for t in tier_param.split(",") if t.strip().isdecimal()] if tier_param else None
                author = q1("author").strip() or None
                limit = qint("limit", 20, 1, 100)
                offset = qint("offset", 0, 0, 500)
                try:
                    raw_hits = self.lib.search(
                        query, work_ids=work_ids, tiers=tiers, author=author, limit=limit + offset
                    )
                except sqlite3.OperationalError as e:
                    self._send_error_json(400, f"Invalid search query syntax: {e}", callback, head_only)
                    return
                sliced = raw_hits[offset : offset + limit]
                self._send_json(
                    200,
                    {
                        "query": query,
                        "limit": limit,
                        "offset": offset,
                        "count": len(sliced),
                        "results": sliced,
                    },
                    callback=callback,
                    cache_seconds=120,
                    head_only=head_only,
                )
                return

            if path == "/v2/concord":
                term = q1("term") or q1("q")
                term = term.strip()
                if not term:
                    self._send_error_json(400, "Missing required query parameter 'term'", callback, head_only)
                    return
                work_id = q1("work").strip() or None
                limit = qint("limit", 50, 1, 200)
                try:
                    hits = self.lib.concord(term, work_id=work_id, limit=limit)
                except sqlite3.OperationalError as e:
                    self._send_error_json(400, f"Invalid concordance term: {e}", callback, head_only)
                    return
                self._send_json(
                    200,
                    {"term": term, "work": work_id, "count": len(hits), "results": hits},
                    callback=callback,
                    cache_seconds=300,
                    head_only=head_only,
                )
                return

            if path == "/v2/context":
                raw_q = q1("q").strip()
                if not raw_q:
                    self._send_error_json(400, "Missing required query parameter 'q'", callback, head_only)
                    return
                if len(raw_q) > MAX_CITATION_LEN:
                    self._send_error_json(400, "Citation is too long", callback, head_only)
                    return
                before = qint("before", 8, 0, 50)
                after = qint("after", 8, 0, 50)
                try:
                    ctx = self.lib.context(raw_q, before=before, after=after)
                except ValueError as e:
                    self._send_error_json(400, str(e), callback, head_only)
                    return
                self._send_json(
                    200,
                    {"query": raw_q, "before": before, "after": after, "results": ctx},
                    callback=callback,
                    cache_seconds=300,
                    head_only=head_only,
                )
                return

            self._send_error_json(404, f"Endpoint not found: {path}", callback, head_only)
        except (RequestTooLarge, OverflowError) as exc:
            self._send_error_json(400, self._limit_message(exc), callback, head_only)
        except Exception as exc:
            log.exception("Unhandled error for %s: %s", self.path, exc)
            self._send_error_json(500, "Internal server error", callback, head_only)

    def _handle_v1_text(self, q1, callback: Optional[str], head_only: bool = False) -> None:
        raw_citations = q1("citations").strip()
        if not raw_citations:
            self._send_error_json(400, "Missing required query parameter 'citations'", callback, head_only)
            return

        fmt = (q1("text_format") or q1("format") or "plain_text").strip().lower()
        entries = [e.strip() for e in raw_citations.split("|") if e.strip()]
        if not entries:
            self._send_error_json(400, "No citations provided", callback, head_only)
            return
        if len(entries) > MAX_CITATIONS_PER_REQ:
            self._send_error_json(400, f"Maximum {MAX_CITATIONS_PER_REQ} citations per request", callback, head_only)
            return

        aliases = self.lib.cached_work_aliases()
        budget = ResolveBudget(self.lib)
        response_items: List[Dict[str, Any]] = []

        for entry in entries:
            try:
                rich_list = parse_rich_citation(entry, extra_works=aliases)
            except ValueError as e:
                response_items.append(
                    {
                        "volume": "unknown",
                        "citation": entry,
                        "text": "",
                        "error": str(e),
                    }
                )
                continue

            # If a single pipe-separated entry expanded into multiple comma/semicolon parts
            # (e.g. 'bible 1 Cor 13:4-5, 13'), join their texts cleanly into one legacy item
            # so Pleasant Viewer's data[0] receives the complete passage for that input line!
            resolved_parts = budget.resolve(rich_list, True)
            found_parts = [p for p in resolved_parts if p["found"]]
            if not found_parts:
                first = resolved_parts[0]
                response_items.append(
                    {
                        "volume": first.get("legacy_volume", first.get("work_id", "unknown")),
                        "citation": first.get("legacy_citation", entry),
                        "canonical_citation": first.get("canonical_citation", entry),
                        "work_id": first.get("work_id"),
                        "text": "",
                        "error": first.get("error", "Citation not found"),
                    }
                )
                continue

            first = found_parts[0]
            combined_text = "\n\n".join(p["joined_text"] for p in found_parts if p["joined_text"])
            combined_label = (
                first["legacy_citation"]
                if len(found_parts) == 1
                else "; ".join(p["legacy_citation"] for p in found_parts)
            )
            combined_canon = (
                first["canonical_citation"]
                if len(found_parts) == 1
                else "; ".join(p["canonical_citation"] for p in found_parts)
            )

            response_items.append(
                {
                    "volume": first["legacy_volume"],
                    "citation": combined_label,
                    "canonical_citation": combined_canon,
                    "work_id": first["work_id"],
                    "work_title": first.get("work_title", ""),
                    "text": _format_text(combined_text, fmt),
                }
            )

        self._send_json(200, response_items, callback=callback, cache_seconds=300, head_only=head_only)

    def _handle_v1_parse(self, q1, callback: Optional[str], head_only: bool = False) -> None:
        volume = q1("volume").strip()
        citation = q1("citation").strip()
        if not volume or not citation:
            self._send_error_json(400, "Missing required query parameters 'volume' and 'citation'", callback, head_only)
            return
        aliases = self.lib.cached_work_aliases()
        try:
            rich_list = parse_rich_citation(citation, explicit_volume=volume, extra_works=aliases)
        except ValueError as e:
            self._send_error_json(400, f"Invalid citation '{citation}' for volume '{volume}': {e}", callback, head_only)
            return

        parsed_items = []
        for rc in rich_list:
            c = rc.citation
            item: Dict[str, Any] = {
                "volume": rc.legacy_volume_id,
                "work_id": c.work_id,
                "formatted": c.format(),
                "starter": {"fragment": rc.starter.fragment, "cardinality": rc.starter.cardinality}
                if rc.starter
                else None,
                "terminator": {"fragment": rc.terminator.fragment, "cardinality": rc.terminator.cardinality}
                if rc.terminator
                else None,
                "only_line": rc.only_line,
            }
            if isinstance(c, BibleCitation):
                item.update(
                    {
                        "type": "bible",
                        "book": c.book_display,
                        "book_slug": c.book_slug,
                        "chapter_start": c.chapter_start,
                        "verse_start": c.verse_start,
                        "chapter_end": c.chapter_end,
                        "verse_end": c.verse_end,
                    }
                )
            else:
                item.update(
                    {
                        "type": "page_line",
                        "abbrev": c.abbrev,
                        "page_start": c.page_start,
                        "line_start": c.line_start,
                        "page_end": c.page_end,
                        "line_end": c.line_end,
                    }
                )
            parsed_items.append(item)

        payload: Any = parsed_items[0] if len(parsed_items) == 1 else {"citations": parsed_items}
        self._send_json(200, payload, callback=callback, cache_seconds=600, head_only=head_only)


class CSKitAPIServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        db_path: Path,
        public_base_url: str = "https://api.cskit.org",
        rate_limit_per_min: int = 180,
    ):
        self.lib = ReadOnlyCSLibrary(db_path)
        self.lib.cached_stats()
        self.lib.cached_work_aliases()
        self.limiter = RateLimiter(max_requests=rate_limit_per_min, window_seconds=60)
        self.public_base_url = public_base_url.rstrip("/")
        super().__init__(server_address, CSKitAPIHandler)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="CSKit public-domain reference HTTP API server")
    parser.add_argument("--host", default=os.environ.get("CSKIT_API_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("CSKIT_API_PORT", "3230")))
    parser.add_argument(
        "--db",
        default=os.environ.get(
            "CSKIT_DB_PATH",
            str(Path(__file__).resolve().parent.parent / "data" / "cs-library.db"),
        ),
    )
    parser.add_argument(
        "--public-url",
        default=os.environ.get("CSKIT_PUBLIC_URL", "https://api.cskit.org"),
    )
    parser.add_argument(
        "--rate-limit",
        type=int,
        default=int(os.environ.get("CSKIT_RATE_LIMIT_PER_MIN", "180")),
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stdout,
    )

    server = CSKitAPIServer(
        (args.host, args.port),
        db_path=Path(args.db),
        public_base_url=args.public_url,
        rate_limit_per_min=args.rate_limit,
    )

    def _shutdown(signum: int, _frame: Any) -> None:
        log.info("Received signal %s; shutting down cleanly...", signum)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    stats = server.lib.cached_stats()
    log.info(
        "CSKit API v%s listening on http://%s:%d (db=%s, works=%d, units=%d)",
        __version__,
        args.host,
        args.port,
        args.db,
        stats["work_count"],
        stats["total_units"],
    )
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
