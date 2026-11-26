"""Resumable, idempotent catalog ingestion pipeline for the Christian Science source library."""

from __future__ import annotations

import gzip
import json
import shutil
import tarfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from .ingest_cskit import _insert_page_line_work, ingest_bible_dir, ingest_shkts_dir
from .ingest_ia import (
    ingest_ia_hocr,
    parse_djvu_txt_pages,
    parse_djvu_xml_pages,
    parse_hocr_pages,
    parse_ia_searchtext_pages,
    parse_scandata_xml,
)
from .ingest_pdf import ingest_pdf_file
from .schema import init_db

USER_AGENT = "CSKit-CSLib/1.0 (public-domain historical research; polite downloader)"


def _download_file(url: str, dest: Path, force: bool = False, retries: int = 3) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0 and not force:
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            with requests.get(url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=(15, 45)) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in resp.iter_content(chunk_size=1024 * 128):
                        if chunk:
                            f.write(chunk)
            tmp.replace(dest)
            return dest
        except Exception as exc:
            last_err = exc
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            if attempt < retries:
                time.sleep(1.5 * attempt)
    raise RuntimeError(f"Failed downloading {url}: {last_err}") from last_err


def _fetch_github_tarball(repo: str, dest_dir: Path, force: bool = False) -> Path:
    """Download and extract a public GitHub repository tarball."""
    marker = dest_dir / ".extracted"
    if marker.exists() and not force:
        return dest_dir
    tar_path = dest_dir.parent / f"{repo.replace('/', '_')}.tar.gz"
    _download_file(f"https://api.github.com/repos/{repo}/tarball/master", tar_path, force=force)
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:gz") as tf:
        members = tf.getmembers()
        # Strip top-level github commit prefix folder
        for m in members:
            parts = Path(m.name).parts
            if len(parts) <= 1:
                continue
            rel = Path(*parts[1:])
            target = dest_dir / rel
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(m)
                if src is not None:
                    with target.open("wb") as out:
                        shutil.copyfileobj(src, out)
    marker.write_text("ok\n", encoding="utf-8")
    return dest_dir


def _fetch_ia_files(ia_id: str, raw_dir: Path, force: bool = False) -> Dict[str, Optional[Path]]:
    """
    Fetch open-access Internet Archive metadata plus fast per-leaf text bundle:
    prefers `_hocr_searchtext.txt.gz` + `_hocr_pageindex.json.gz` (1-2s per book!),
    falling back to `_chocr.html.gz` / `_hocr.html` or `_djvu.txt`.
    Enforces hard guardrail: refuses access-restricted-item == 'true'.
    """
    item_dir = raw_dir / "ia" / ia_id
    item_dir.mkdir(parents=True, exist_ok=True)
    meta_path = item_dir / "metadata.json"

    if not meta_path.exists() or force:
        resp = requests.get(f"https://archive.org/metadata/{ia_id}", headers={"User-Agent": USER_AGENT}, timeout=(15, 45))
        resp.raise_for_status()
        meta_path.write_text(resp.text, encoding="utf-8")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    md = meta.get("metadata", {})
    if str(md.get("access-restricted-item", "")).lower() == "true":
        raise PermissionError(f"Internet Archive item {ia_id!r} is access-restricted (not open public domain).")

    files = [f.get("name", "") for f in meta.get("files", [])]

    scan_name = next((f for f in files if f.endswith("_scandata.xml")), None)
    stxt_name = next((f for f in files if f.endswith("_hocr_searchtext.txt.gz")), None)
    pidx_name = next((f for f in files if f.endswith("_hocr_pageindex.json.gz")), None)
    djvu_xml_name = next((f for f in files if f.endswith("_djvu.xml")), None)
    chocr_name = next((f for f in files if f.endswith("_chocr.html.gz")), None)
    hocr_name = next((f for f in files if f.endswith("_hocr.html")), None)
    txt_name = next((f for f in files if f.endswith("_djvu.txt")), None)

    out: Dict[str, Optional[Path]] = {
        "scandata": None,
        "searchtext_gz": None,
        "pageindex_gz": None,
        "djvu_xml": None,
        "hocr": None,
        "djvu_txt": None,
    }

    if scan_name:
        out["scandata"] = _download_file(f"https://archive.org/download/{ia_id}/{scan_name}", item_dir / scan_name, force=force)

    if stxt_name and pidx_name:
        out["searchtext_gz"] = _download_file(f"https://archive.org/download/{ia_id}/{stxt_name}", item_dir / stxt_name, force=force)
        out["pageindex_gz"] = _download_file(f"https://archive.org/download/{ia_id}/{pidx_name}", item_dir / pidx_name, force=force)
    elif djvu_xml_name:
        out["djvu_xml"] = _download_file(f"https://archive.org/download/{ia_id}/{djvu_xml_name}", item_dir / djvu_xml_name, force=force)
    elif chocr_name:
        gz_path = _download_file(f"https://archive.org/download/{ia_id}/{chocr_name}", item_dir / chocr_name, force=force)
        hocr_path = item_dir / f"{ia_id}_hocr.html"
        if not hocr_path.exists() or force:
            with gzip.open(gz_path, "rb") as src, hocr_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
        out["hocr"] = hocr_path
    elif hocr_name:
        out["hocr"] = _download_file(f"https://archive.org/download/{ia_id}/{hocr_name}", item_dir / hocr_name, force=force)
    elif txt_name:
        out["djvu_txt"] = _download_file(f"https://archive.org/download/{ia_id}/{txt_name}", item_dir / txt_name, force=force)

    return out


def _extract_ia_pages(ia_id: str, bundle: Dict[str, Optional[Path]], entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    page_range = tuple(entry["page_range"]) if entry.get("page_range") else None
    english_only = bool(entry.get("english_only", False))
    scandata = {}
    if bundle["scandata"] and bundle["scandata"].is_file():
        scandata = parse_scandata_xml(bundle["scandata"].read_text(encoding="utf-8", errors="replace"))

    if bundle["searchtext_gz"] and bundle["pageindex_gz"]:
        stxt = gzip.decompress(bundle["searchtext_gz"].read_bytes()).decode("utf-8", errors="replace")
        pidx = json.loads(gzip.decompress(bundle["pageindex_gz"].read_bytes()).decode("utf-8", errors="replace"))
        return parse_ia_searchtext_pages(
            stxt, pidx, ia_id=ia_id, scandata_pages=scandata, page_range=page_range, english_only=english_only
        )
    if bundle.get("djvu_xml"):
        return parse_djvu_xml_pages(
            bundle["djvu_xml"].read_text(encoding="utf-8", errors="replace"),
            ia_id=ia_id,
            scandata_pages=scandata,
            page_range=page_range,
        )
    if bundle["hocr"]:
        return parse_hocr_pages(
            bundle["hocr"].read_text(encoding="utf-8", errors="replace"),
            ia_id=ia_id,
            scandata_pages=scandata,
            min_leaf=entry.get("min_leaf"),
            max_leaf=entry.get("max_leaf"),
            page_range=page_range,
        )
    if bundle["djvu_txt"]:
        return parse_djvu_txt_pages(bundle["djvu_txt"].read_text(encoding="utf-8", errors="replace"), ia_id=ia_id)
    raise RuntimeError(f"No OCR text bundle found for Internet Archive item {ia_id!r}")


def load_catalog(catalog_path: str | Path) -> List[Dict[str, Any]]:
    data = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    return data.get("works", [])


def ingest_work(
    entry: Dict[str, Any],
    db_path: Path,
    raw_dir: Path,
    force: bool = False,
) -> Dict[str, Any]:
    """Ingest a single catalog entry cleanly into SQLite."""
    t0 = time.time()
    source_type = entry["source_type"]
    work_id = entry["work_id"]

    if source_type == "cskit_kjv":
        repo_dir = _fetch_github_tarball(entry["github_repo"], raw_dir / "github" / "cskit-biblekjv-rb", force=force)
        stats = ingest_bible_dir(db_path, repo_dir / "resources" / "bible" / "kjv", entry)
    elif source_type == "cskit_shkts":
        repo_dir = _fetch_github_tarball(entry["github_repo"], raw_dir / "github" / "cskit-shkts-rb", force=force)
        extra_pages = None
        fruitage_ia = entry.get("fruitage_ia_id")
        if fruitage_ia:
            bundle = _fetch_ia_files(fruitage_ia, raw_dir, force=force)
            extra_pages = _extract_ia_pages(fruitage_ia, bundle, {"page_range": [600, 700]})
        stats = ingest_shkts_dir(db_path, repo_dir / "resources" / "science_health", entry, extra_pages=extra_pages)
    elif source_type == "ia_hocr":
        ia_id = entry["ia_id"]
        bundle = _fetch_ia_files(ia_id, raw_dir, force=force)
        pages = _extract_ia_pages(ia_id, bundle, entry)
        conn = init_db(db_path)
        try:
            meta = dict(entry)
            meta.setdefault("citation_precision", "page_line_ocr")
            stats = _insert_page_line_work(conn, meta, pages)
        finally:
            conn.close()
    elif source_type == "pdf":
        pdf_path = Path(entry["local_path"])
        if not pdf_path.is_file():
            raise FileNotFoundError(f"Local PDF not found: {pdf_path}")
        stats = ingest_pdf_file(db_path, pdf_path, entry)
    else:
        raise ValueError(f"Unsupported source_type: {source_type!r}")

    return {
        "work_id": work_id,
        "status": "ok",
        "elapsed_s": round(time.time() - t0, 2),
        **stats,
    }


def ingest_catalog(
    db_path: str | Path,
    catalog_path: str | Path,
    raw_dir: str | Path,
    work_ids: Optional[Sequence[str]] = None,
    tiers: Optional[Sequence[int]] = None,
    force: bool = False,
    verbose: bool = True,
) -> List[Dict[str, Any]]:
    db_p = Path(db_path)
    raw_p = Path(raw_dir)
    conn = init_db(db_p)
    already_ingested = {r["work_id"] for r in conn.execute("SELECT work_id FROM works").fetchall()}
    conn.close()

    entries = load_catalog(catalog_path)
    selected: List[Dict[str, Any]] = []
    for e in entries:
        if work_ids and e["work_id"] not in work_ids:
            continue
        if tiers and int(e["tier"]) not in tiers:
            continue
        if not work_ids and not tiers and not e.get("default_ingest", True):
            continue
        selected.append(e)

    results: List[Dict[str, Any]] = []
    for e in selected:
        wid = e["work_id"]
        if wid in already_ingested and not force:
            if verbose:
                print(f"[skip] {wid} (already ingested; pass --force to rebuild)", flush=True)
            results.append({"work_id": wid, "status": "skipped"})
            continue
        if verbose:
            print(f"[ingest] {wid} — {e['title']} ...", flush=True)
        try:
            res = ingest_work(e, db_p, raw_p, force=force)
            if verbose:
                print(f"  -> OK: {res}", flush=True)
            results.append(res)
        except Exception as exc:
            if verbose:
                print(f"  -> ERROR ({wid}): {exc}", flush=True)
            results.append({"work_id": wid, "status": "error", "error": str(exc)})
    return results
