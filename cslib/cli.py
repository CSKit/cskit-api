"""Command-line interface for the Christian Science public-domain source library."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, List, Optional

from .pipeline import ingest_catalog, load_catalog
from .query import CSLibrary

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT_DIR / "data" / "cs-library.db"
DEFAULT_RAW = ROOT_DIR / "data" / "raw"
DEFAULT_CATALOG = ROOT_DIR / "catalog.json"


def _parse_csv(val: Optional[str]) -> Optional[List[str]]:
    if not val:
        return None
    return [x.strip() for x in val.split(",") if x.strip()]


def _cmd_stats(args: argparse.Namespace) -> int:
    lib = CSLibrary(args.db)
    s = lib.stats()
    if args.json:
        print(json.dumps(s, indent=2))
        return 0
    print(f"Database: {s['db_path']} ({s['db_size_mb']} MB)")
    print(f"Works: {s['work_count']} | Units (verses/lines): {s['total_units']:,} | Passages: {s['total_passages']:,} | Pages/Chapters: {s['total_pages']:,}")
    print("\nBy tier:")
    for t in sorted(s["by_tier"]):
        b = s["by_tier"][t]
        print(f"  Tier {t}: {b['works']} works, {b['units']:,} units ({', '.join(b['work_ids'])})")
    return 0


def _cmd_works(args: argparse.Namespace) -> int:
    if args.catalog:
        entries = load_catalog(args.catalog_path)
        ingested = {}
        if Path(args.db).exists():
            for w in CSLibrary(args.db).works():
                ingested[w["work_id"]] = w
        out = []
        for e in entries:
            if args.tier is not None and int(e["tier"]) != args.tier:
                continue
            row = dict(e)
            row["ingested"] = e["work_id"] in ingested
            if row["ingested"]:
                row["unit_count"] = ingested[e["work_id"]]["unit_count"]
                row["page_count"] = ingested[e["work_id"]]["page_count"]
            out.append(row)
        if args.json:
            print(json.dumps(out, indent=2))
            return 0
        for r in out:
            mark = "OK" if r["ingested"] else "--"
            units = f" ({r['unit_count']:,} units)" if r["ingested"] else ""
            print(f"[{mark}] T{r['tier']} {r['work_id']:24s} {r['abbrev']:12s} {str(r.get('pub_year') or ''):5s} {r['title']}{units}")
        return 0

    lib = CSLibrary(args.db)
    rows = lib.works(tier=args.tier)
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    for r in rows:
        print(
            f"T{r['tier']} {r['work_id']:24s} {r['abbrev']:10s} {str(r['pub_year'] or ''):5s} "
            f"[{r['citation_precision']:18s}] {r['unit_count']:7,d} units | {r['title']}"
        )
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    work_ids = _parse_csv(args.work)
    tiers = [int(t) for t in _parse_csv(args.tier)] if args.tier else None
    results = ingest_catalog(
        db_path=args.db,
        catalog_path=args.catalog_path,
        raw_dir=args.raw_dir,
        work_ids=work_ids,
        tiers=tiers,
        force=args.force,
        verbose=not args.json,
    )
    if args.json:
        print(json.dumps(results, indent=2))
    errors = [r for r in results if r.get("status") == "error"]
    return 1 if errors else 0


def _cmd_cite(args: argparse.Namespace) -> int:
    lib = CSLibrary(args.db)
    results = lib.cite(args.citation)
    if args.json:
        print(json.dumps(results, indent=2))
        return 0
    for item in results:
        if not item.get("found"):
            print(f"[NOT FOUND] {item['requested']} ({item.get('error', 'no matching lines')})")
            continue
        hdr = f"=== {item['canonical_citation']} ({item['work_title']} — {item['citation_precision']}) ==="
        print(hdr)
        if item.get("flyout_headings"):
            print(f"Marginal headings: {' | '.join(item['flyout_headings'])}")
        if args.lines:
            for ln in item["lines"]:
                tag = f"{ln['page_label']}:{ln['line_num']}" if item["work_id"] != "kjv" else f"{ln['chapter_num']}:{ln['verse_num']}"
                fly = f"  [{ln['flyout_text']}]" if ln.get("flyout_text") else ""
                print(f"  {tag:>8s}  {ln['text']}{fly}")
        else:
            print(item["joined_text"])
        if item.get("source_page_urls"):
            print(f"Scan: {item['source_page_urls'][0]}")
        print()
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    lib = CSLibrary(args.db)
    work_ids = _parse_csv(args.work)
    tiers = [int(t) for t in _parse_csv(args.tier)] if args.tier else None
    hits = lib.search(args.query, work_ids=work_ids, tiers=tiers, author=args.author, limit=args.limit)
    if args.json:
        print(json.dumps(hits, indent=2))
        return 0
    if not hits:
        print("No matches.")
        return 0
    for i, h in enumerate(hits, start=1):
        sec = f" | {h['section_title']}" if h["section_title"] else ""
        fly = f" | [{h['flyout_headings']}]" if h["flyout_headings"] else ""
        print(f"{i:2d}. {h['matched_citation']} ({h['author']}, {h['pub_year'] or '?'}){sec}{fly}")
        print(f"    {h['text'] if args.full else h['snippet']}")
        if h.get("source_page_url"):
            print(f"    Scan: {h['source_page_url']}")
    return 0


def _cmd_concord(args: argparse.Namespace) -> int:
    lib = CSLibrary(args.db)
    hits = lib.concord(args.term, work_id=args.work, limit=args.limit)
    if args.json:
        print(json.dumps(hits, indent=2))
        return 0
    if not hits:
        print("No occurrences found.")
        return 0
    for h in hits:
        print(f"{h['citation']:16s}  {h['excerpt']}")
    return 0


def _cmd_context(args: argparse.Namespace) -> int:
    lib = CSLibrary(args.db)
    items = lib.context(args.citation, before=args.before, after=args.after)
    if args.json:
        print(json.dumps(items, indent=2))
        return 0
    for item in items:
        if not item.get("lines"):
            print(f"[NOT FOUND] {args.citation}")
            continue
        print(f"=== Context around {item['canonical_citation']} ({item['work_title']}) ===")
        for ln in item["lines"]:
            mark = ">" if ln["in_target"] else " "
            tag = f"{ln['page_label']}:{ln['line_num']}"
            fly = f"  [{ln['flyout_text']}]" if ln.get("flyout_text") else ""
            print(f"{mark} {tag:>8s}  {ln['text']}{fly}")
        print()
    return 0


def _cmd_lesson(args: argparse.Namespace) -> int:
    lib = CSLibrary(args.db)
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    assembled = lib.assemble_lesson(spec)
    if args.json:
        print(json.dumps(assembled, indent=2))
        return 0
    print(f"# {assembled['title']}")
    if assembled.get("subject"):
        print(f"Subject: {assembled['subject']}\n")
    for sec in assembled["sections"]:
        print(f"## {sec['title']}\n")
        for r in sec["readings"]:
            if not r.get("found"):
                print(f"- [NOT FOUND] {r['requested']}\n")
                continue
            print(f"**{r['canonical_citation']}**")
            print(r["joined_text"])
            print()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cslib", description="Christian Science Public-Domain Source Library CLI")
    p.add_argument("--db", default=str(DEFAULT_DB), help="Path to SQLite library database")
    p.add_argument("--catalog-path", default=str(DEFAULT_CATALOG), help="Path to catalog.json")
    p.add_argument("--raw-dir", default=str(DEFAULT_RAW), help="Directory for cached raw downloads")

    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("stats", help="Show library database summary and tier counts")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_stats)

    sp = sub.add_parser("works", help="List ingested works (or full catalog with --catalog)")
    sp.add_argument("--tier", type=int, default=None)
    sp.add_argument("--catalog", action="store_true", help="Show all works in catalog.json with ingest status")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_works)

    sp = sub.add_parser("ingest", help="Download and ingest public-domain works from catalog.json")
    sp.add_argument("--tier", help="Comma-separated tiers (e.g. 1,2)")
    sp.add_argument("--work", help="Comma-separated work_ids (e.g. kjv,sh,man)")
    sp.add_argument("--force", action="store_true", help="Re-download and re-ingest existing works")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_ingest)

    sp = sub.add_parser("cite", help="Look up exact citations (e.g. 'SH 494:10-11; John 8:32')")
    sp.add_argument("citation")
    sp.add_argument("--lines", action="store_true", help="Display raw line-by-line / verse-by-verse view")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_cite)

    sp = sub.add_parser("search", help="Full-text ranked search with exact page:line citations")
    sp.add_argument("query")
    sp.add_argument("--work", help="Comma-separated work_ids (e.g. sh,kjv)")
    sp.add_argument("--tier", help="Comma-separated tiers (e.g. 1,2)")
    sp.add_argument("--author", help="Filter by author substring")
    sp.add_argument("--limit", type=int, default=15)
    sp.add_argument("--full", action="store_true", help="Print full matched passages instead of snippets")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_search)

    sp = sub.add_parser("concord", help="Concord-style ordered concordance for a word or phrase")
    sp.add_argument("term")
    sp.add_argument("--work", help="Restrict to a single work_id (e.g. sh)")
    sp.add_argument("--limit", type=int, default=50)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_concord)

    sp = sub.add_parser("context", help="Show surrounding lines/verses around a citation")
    sp.add_argument("citation")
    sp.add_argument("--before", type=int, default=8)
    sp.add_argument("--after", type=int, default=8)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_context)

    sp = sub.add_parser("lesson", help="Assemble a study packet or Bible Lesson from a JSON citation list")
    sp.add_argument("spec", help="Path to lesson JSON file")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_lesson)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
