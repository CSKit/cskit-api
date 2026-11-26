"""OpenAPI 3.1 specification and HTML documentation landing page for api.cskit.org."""

from __future__ import annotations

import html
from typing import Any, Dict

from . import __version__


DISCLAIMER = (
    "Independent open-source public-domain reference API maintained by the CSKit project. "
    "Not affiliated with, endorsed by, or officially connected to The First Church of Christ, Scientist "
    "or The Christian Science Publishing Society."
)


def build_openapi_spec(base_url: str = "https://api.cskit.org") -> Dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "CSKit Public-Domain Reference API",
            "version": __version__,
            "description": (
                "Extensible read-only JSON API serving pre-1931 U.S. public-domain Christian Science "
                "source literature and the King James Version Bible, plus full backwards compatibility "
                "with legacy CSKit / Pleasant Viewer /v1/text.json endpoints.\n\n"
                + DISCLAIMER
            ),
            "license": {"name": "Public Domain Texts / MIT API Code"},
        },
        "servers": [{"url": base_url, "description": "Production"}],
        "paths": {
            "/health": {
                "get": {
                    "summary": "Service health and corpus counts",
                    "responses": {"200": {"description": "Healthy"}},
                }
            },
            "/v1/text.json": {
                "get": {
                    "summary": "Legacy CSKit / Pleasant Viewer citation text lookup",
                    "description": (
                        "Drop-in replacement for cskit-server /v1/text.json. Accepts pipe-delimited "
                        "'<volume> <citation>' pairs, partial-verse starter/terminator trims "
                        "(e.g. 'bible Mat 10:8 freely', 'science_health 35:19-21 and (to .)'), "
                        "optional JSONP callback, and all 36 ingested public-domain works."
                    ),
                    "parameters": [
                        {
                            "name": "citations",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string"},
                            "example": "bible Mat 10:8 freely|science_health 494:10-11",
                        },
                        {
                            "name": "format",
                            "in": "query",
                            "schema": {"type": "string", "enum": ["plain_text", "html"], "default": "plain_text"},
                        },
                        {
                            "name": "callback",
                            "in": "query",
                            "description": "Optional JSONP callback function name",
                            "schema": {"type": "string"},
                        },
                    ],
                    "responses": {"200": {"description": "Array of resolved citation objects"}},
                }
            },
            "/v1/parse_citation.json": {
                "get": {
                    "summary": "Parse a citation into structured components",
                    "parameters": [
                        {"name": "volume", "in": "query", "required": True, "schema": {"type": "string"}},
                        {"name": "citation", "in": "query", "required": True, "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "Parsed citation structure"}},
                }
            },
            "/v2/meta": {
                "get": {
                    "summary": "Corpus statistics, tier summary, rights basis, and capabilities",
                    "responses": {"200": {"description": "Corpus metadata"}},
                }
            },
            "/v2/works": {
                "get": {
                    "summary": "List all ingested public-domain works",
                    "parameters": [
                        {"name": "tier", "in": "query", "schema": {"type": "integer"}},
                        {"name": "author", "in": "query", "schema": {"type": "string"}},
                        {"name": "precision", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "List of works"}},
                }
            },
            "/v2/works/{work_id}": {
                "get": {
                    "summary": "Work metadata and chapters/sections",
                    "parameters": [{"name": "work_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Work detail"}, "404": {"description": "Not found"}},
                }
            },
            "/v2/works/{work_id}/page/{page_label}": {
                "get": {
                    "summary": "Read an entire printed page line by line with marginal headings",
                    "parameters": [
                        {"name": "work_id", "in": "path", "required": True, "schema": {"type": "string"}},
                        {"name": "page_label", "in": "path", "required": True, "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "Page lines and metadata"}},
                }
            },
            "/v2/works/kjv/book/{book_slug}/{chapter}": {
                "get": {
                    "summary": "Read an entire KJV Bible chapter verse by verse",
                    "parameters": [
                        {"name": "book_slug", "in": "path", "required": True, "schema": {"type": "string"}},
                        {"name": "chapter", "in": "path", "required": True, "schema": {"type": "integer"}},
                    ],
                    "responses": {"200": {"description": "Chapter verses"}},
                }
            },
            "/v2/cite": {
                "get": {
                    "summary": "Resolve one or more citations across all 36 public-domain works",
                    "parameters": [
                        {
                            "name": "q",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string"},
                            "example": "John 8:32; SH 494:10-11; Mis. 185:1-5",
                        },
                        {
                            "name": "expand_single_line",
                            "in": "query",
                            "schema": {"type": "boolean", "default": False},
                        },
                        {
                            "name": "include_lines",
                            "in": "query",
                            "schema": {"type": "boolean", "default": True},
                        },
                    ],
                    "responses": {"200": {"description": "Resolved citations"}},
                }
            },
            "/v2/search": {
                "get": {
                    "summary": "BM25 ranked full-text search across the public-domain library",
                    "parameters": [
                        {"name": "q", "in": "query", "required": True, "schema": {"type": "string"}},
                        {"name": "work", "in": "query", "description": "Comma-separated work IDs", "schema": {"type": "string"}},
                        {"name": "tier", "in": "query", "description": "Comma-separated tiers (1-5)", "schema": {"type": "string"}},
                        {"name": "author", "in": "query", "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 20, "maximum": 100}},
                        {"name": "offset", "in": "query", "schema": {"type": "integer", "default": 0}},
                    ],
                    "responses": {"200": {"description": "Ranked search results"}},
                }
            },
            "/v2/concord": {
                "get": {
                    "summary": "Concord-style canonical occurrence index",
                    "parameters": [
                        {"name": "term", "in": "query", "required": True, "schema": {"type": "string"}},
                        {"name": "work", "in": "query", "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 50, "maximum": 200}},
                    ],
                    "responses": {"200": {"description": "Ordered occurrences"}},
                }
            },
            "/v2/context": {
                "get": {
                    "summary": "Surrounding lines or verses before and after a citation",
                    "parameters": [
                        {"name": "q", "in": "query", "required": True, "schema": {"type": "string"}},
                        {"name": "before", "in": "query", "schema": {"type": "integer", "default": 8, "maximum": 50}},
                        {"name": "after", "in": "query", "schema": {"type": "integer", "default": 8, "maximum": 50}},
                    ],
                    "responses": {"200": {"description": "Surrounding context lines"}},
                }
            },
            "/v2/lesson": {
                "post": {
                    "summary": "Assemble a structured reading or Bible Lesson packet",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "example": {
                                    "title": "Wednesday Reading",
                                    "sections": [
                                        {"title": "Bible", "citations": ["Mat 10:8 freely", "John 8:32"]},
                                        {"title": "Science and Health", "citations": ["SH 494:10-11"]},
                                    ],
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Assembled sections and passages"}},
                }
            },
        },
    }


def render_landing_html(stats: Dict[str, Any]) -> str:
    works = int(stats.get("work_count", 0))
    units = int(stats.get("total_units", 0))
    passages = int(stats.get("total_passages", 0))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><rect width='32' height='32' rx='6' fill='%231f5c7a'/><text x='16' y='22' font-family='Georgia,serif' font-size='16' font-weight='bold' fill='white' text-anchor='middle'>CS</text></svg>" />
  <title>CSKit API — Public-Domain Reference &amp; Citation Service</title>
  <style>
    :root {{
      --bg: #f8f7f4;
      --card: #ffffff;
      --ink: #1e242b;
      --muted: #5a6470;
      --accent: #1f5c7a;
      --border: #e2e0da;
      --code-bg: #f1efe9;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Georgia, sans-serif;
      background: var(--bg);
      color: var(--ink);
      line-height: 1.6;
    }}
    .wrap {{ max-width: 860px; margin: 0 auto; padding: 2.5rem 1.25rem 3.5rem; }}
    header {{ border-bottom: 1px solid var(--border); padding-bottom: 1.5rem; margin-bottom: 2rem; }}
    .eyebrow {{
      font-size: 0.8rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--accent);
      font-weight: 600;
      margin: 0 0 0.4rem;
    }}
    h1 {{ font-size: 2rem; line-height: 1.2; margin: 0 0 0.75rem; }}
    .lead {{ font-size: 1.05rem; color: var(--muted); margin: 0; }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 0.85rem;
      margin: 1.75rem 0 2rem;
    }}
    .stat {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.9rem 1rem;
    }}
    .stat strong {{ display: block; font-size: 1.35rem; color: var(--ink); }}
    .stat span {{ font-size: 0.85rem; color: var(--muted); }}
    h2 {{ font-size: 1.25rem; margin: 2rem 0 0.75rem; }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 1.1rem 1.25rem;
      margin-bottom: 1rem;
    }}
    .ep {{ margin: 0.65rem 0; padding-bottom: 0.65rem; border-bottom: 1px solid var(--border); }}
    .ep:last-child {{ border-bottom: 0; padding-bottom: 0; margin-bottom: 0; }}
    code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.9em;
      background: var(--code-bg);
      padding: 0.15em 0.4em;
      border-radius: 4px;
    }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .try {{ display: block; margin-top: 0.25rem; font-size: 0.9rem; word-break: break-all; }}
    footer {{
      margin-top: 2.5rem;
      padding-top: 1.25rem;
      border-top: 1px solid var(--border);
      font-size: 0.88rem;
      color: var(--muted);
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <p class="eyebrow">CSKit Open-Source API &middot; v{html.escape(__version__)}</p>
      <h1>Public-Domain Reference &amp; Citation API</h1>
      <p class="lead">
        Fast, read-only JSON access to pre-1931 U.S. public-domain Christian Science literature and the King James Version Bible,
        with drop-in compatibility for Pleasant Viewer and CSKit clients.
      </p>
    </header>

    <section class="stats" aria-label="Corpus counts">
      <div class="stat"><strong>{works:,}</strong><span>Public-domain works</span></div>
      <div class="stat"><strong>{units:,}</strong><span>Indexed lines &amp; verses</span></div>
      <div class="stat"><strong>{passages:,}</strong><span>Full-text passages</span></div>
      <div class="stat"><strong>CORS + JSONP</strong><span>Browser-ready</span></div>
    </section>

    <h2>Legacy CSKit / Pleasant Viewer Endpoints (v1)</h2>
    <div class="card">
      <div class="ep">
        <code>GET /v1/text.json?citations=...</code> — Pipe-delimited citation lookup with starter/terminator word trims and JSONP support.
        <a class="try" href="/v1/text.json?citations=bible%20Mat%2010:8%20freely%7Cscience_health%20494:10-11">Try: Mat 10:8 freely &amp; Science and Health 494:10-11</a>
      </div>
      <div class="ep">
        <code>GET /v1/parse_citation.json?volume=...&amp;citation=...</code> — Parse a citation into structured book/page/line data.
        <a class="try" href="/v1/parse_citation.json?volume=bible_kjv&amp;citation=Mat%2010:8%20freely">Try: parse Mat 10:8 freely</a>
      </div>
    </div>

    <h2>Extensible Source Library Endpoints (v2)</h2>
    <div class="card">
      <div class="ep">
        <code>GET /v2/works</code> — List all ingested public-domain works with rights basis and citation precision.
        <a class="try" href="/v2/works">Try: /v2/works</a>
      </div>
      <div class="ep">
        <code>GET /v2/cite?q=...</code> — Resolve semicolon- and comma-separated citations across all works.
        <a class="try" href="/v2/cite?q=John%208:32;%20SH%20494:10-11">Try: John 8:32; SH 494:10-11</a>
      </div>
      <div class="ep">
        <code>GET /v2/search?q=...</code> — Ranked full-text search with exact page:line matching and snippets.
        <a class="try" href="/v2/search?q=divine+Love&amp;work=sh&amp;limit=5">Try: search &ldquo;divine Love&rdquo; in SH</a>
      </div>
      <div class="ep">
        <code>GET /v2/concord?term=...</code> — Canonical ordered concordance across one or all works.
        <a class="try" href="/v2/concord?term=shepherd&amp;work=sh&amp;limit=10">Try: concordance for &ldquo;shepherd&rdquo;</a>
      </div>
      <div class="ep">
        <code>GET /v2/context?q=...</code> — Surrounding lines or verses before and after a citation.
        <a class="try" href="/v2/context?q=SH%20494:10-11&amp;before=5&amp;after=5">Try: context around SH 494:10-11</a>
      </div>
      <div class="ep">
        <code>GET /v2/works/{{work_id}}/page/{{page_label}}</code> — Read a full printed page line by line.
        <a class="try" href="/v2/works/sh/page/494">Try: Science and Health page 494</a>
      </div>
      <div class="ep">
        <code>POST /v2/lesson</code> — Assemble a structured reading or study packet from JSON sections.
      </div>
    </div>

    <h2>Machine-Readable Discovery</h2>
    <div class="card">
      <div class="ep"><a href="/openapi.json"><code>/openapi.json</code></a> — OpenAPI 3.1 specification</div>
      <div class="ep"><a href="/v2/meta"><code>/v2/meta</code></a> — Corpus statistics, tiers, and provenance</div>
      <div class="ep"><a href="/health"><code>/health</code></a> — Health check</div>
    </div>

    <footer>
      <p>{html.escape(DISCLAIMER)}</p>
    </footer>
  </div>
</body>
</html>
"""
