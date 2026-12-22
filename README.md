# CSKit API (`cskit-api`)

Extensible read-only JSON API and local SQLite + FTS5 research library (`cslib`) for pre-1931 U.S. public-domain Christian Science source literature and the King James Version Bible.

Powers [https://api.cskit.org/](https://api.cskit.org/), providing full backwards compatibility with legacy CSKit / Pleasant Viewer `/v1/text.json` endpoints alongside modern `/v2/*` endpoints for exact citation lookup, full-text search, concordance, context windows, and Bible Lesson / study-sheet assembly.

> **Disclaimer:** Independent open-source project maintained by CSKit. Not affiliated with, endorsed by, or officially connected to The First Church of Christ, Scientist or The Christian Science Publishing Society.

---

## Features

- **Zero-dependency HTTP API server** (Python 3.12 stdlib + SQLite FTS5) with built-in OpenAPI 3.1 spec (`/openapi.json`) and interactive docs (`/`).
- **Backwards-compatible `/v1` endpoints:**
  - `GET /v1/text.json` — Drop-in replacement for legacy `cskit-server` / Pleasant Viewer citation requests (pipe-delimited multi-citations, starter/terminator trims, `format=html|text`).
  - `GET /v1/parse_citation.json` — Parse citation strings into structured components.
- **Extensible `/v2` endpoints:**
  - `GET /v2/meta` — Corpus statistics and API metadata.
  - `GET /v2/works` — List all ingested public-domain works with provenance and citation precision metadata.
  - `GET /v2/cite?q=...` — Exact Bible `Book Chapter:Verse` and `Page:Line` citation lookup (supports semicolon/comma lesson syntax).
  - `GET /v2/search?q=...` — Full-text FTS5 search resolving across line breaks and hyphenated words back to exact `page:line` citations.
  - `GET /v2/concord?q=...` — Concord-style ordered concordance hits.
  - `GET /v2/context?q=...` — Surrounding context lines/verses around any citation.
  - `GET /v2/page` & `GET /v2/kjv/book` — Browse full pages or KJV books.
  - `POST /v2/lesson` — Assemble structured multi-section study sheets or Bible Lessons.
- **Reproducible public-domain ingestion pipeline (`cslib`):**
  - Declarative `catalog.json` manifest across 5 tiers with explicit copyright/provenance records (`rights_basis`, `citation_precision`, `source_url`).
  - Strictly pre-1931 U.S. public-domain texts and openly licensed (`Apache-2.0`) structured data; refuses any Internet Archive item marked `access-restricted-item: true`.

---

## Quick Start

### 1. Build the local SQLite database

The compiled database (`data/cs-library.db`) is not committed to git; build it reproducibly from `catalog.json`:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Ingest Tier 1 & 2 (KJV Bible, verified 1910 Science and Health, Eddy's published works)
./bin/cslib ingest --tier 1,2

# Or ingest specific works / all tiers
./bin/cslib works --catalog
./bin/cslib stats
```

### 2. Run the HTTP API server locally

```bash
CSKIT_DB_PATH="$PWD/data/cs-library.db" \
CSKIT_API_HOST=127.0.0.1 \
CSKIT_API_PORT=3230 \
python3.12 -m api.server
```

Then open `http://127.0.0.1:3230/` (or `http://127.0.0.1:3230/openapi.json`).

**Limits per request:** 50 entries, 500 citations, 25,000 lines of text, and 500 characters per entry. A request over a limit gets a `400` that says which one. Requests are also rate limited per address. Behind a reverse proxy on the same machine, the server uses the last address in `X-Forwarded-For`, which is the one the proxy added.

### 3. CLI & Python Library

```bash
# Exact citation lookup
./bin/cslib cite "SH 494:10-11; 468:9-15" --lines
./bin/cslib cite "Gen. 1:1-3, 26-27; John 8:32"

# Full-text search with exact page:line resolution
./bin/cslib search '"every human need"' --work sh
./bin/cslib concord "unselfed love" --work sh
./bin/cslib context "SH 494:10-11" --before 6 --after 6
```

```python
from cslib import CSLibrary

lib = CSLibrary("data/cs-library.db")
readings = lib.cite("SH 494:10-11; John 8:32")
hits = lib.search("spiritual sense", work_ids=["sh", "mis"], limit=10)
concordance = lib.concord("divine Principle", work_id="sh")
```

### 4. Run Tests

```bash
pytest tests/
```

---

## Architecture

- `api/` — Read-only HTTP server (`server.py`), legacy fragment parser (`fragments.py`), OpenAPI 3.1 generator & HTML docs (`openapi.py`), plus reference `systemd` unit (`cskit-api.service`) and deploy helper (`deploy.sh`).
- `cslib/` — Core SQLite + FTS5 schema, citation parser, query engine, CLI, and resumable catalog ingestion pipeline.
- `bin/cslib` — Executable CLI entrypoint.
- `catalog.json` — Declarative manifest of pre-1931 public-domain sources and citation precision levels (`verse`, `page_line_verified`, `page_line_ocr`, `page_ocr`).
- `tests/` — Unit and HTTP API integration tests.

---

## License

- **Code:** [MIT License](LICENSE)
- **Source texts:** Strictly pre-1931 U.S. public-domain publications and `Apache-2.0` structured source datasets (e.g., `CSOBerkeley/cskit-shkts-rb`). See `catalog.json` for item-level provenance.
