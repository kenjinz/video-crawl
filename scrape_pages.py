"""Multi-page full-content scraper for understanding a site.

Unlike ``site_analyzer.py`` (which derives a thin config profile), this dumps
the FULL markdown of every page it visits, plus a JSON sidecar with the raw
links / images / metadata crawl4ai extracted. The goal is rich context to
design new downloader features from.

It visits:
  * one or more listing pages (optionally a page range),
  * a set of detail pages — given explicitly, and/or auto-discovered from the
    listing pages up to --max-detail.

Output (all git-ignored under docs/sites/<domain>/):
  docs/sites/<domain>/listing_p1.md        + .json
  docs/sites/<domain>/video_<slug>.md      + .json
  docs/sites/<domain>/INDEX.md             (what was scraped)

Usage:
  python scrape_pages.py https://example-site.com/video-category/amv/ \
      --pages 1-2 --max-detail 5
  python scrape_pages.py <listing> --detail <url1> --detail <url2>
"""

import argparse
import asyncio
import json
import os
import re
import sys
from urllib.parse import urlparse, urljoin

# Windows consoles default to cp1252 and choke on stray unicode in progress
# output. Force UTF-8 on our streams so a long scrape never dies on a print().
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

from analyzer.crawl import render_page, PageResult
from analyzer.derive import derive_video_patterns


def _slug(url: str) -> str:
    """Filesystem-safe short name for a URL's last path segment."""
    path = urlparse(url).path.strip("/")
    seg = path.split("/")[-1] if path else "index"
    seg = re.sub(r"[^A-Za-z0-9._-]", "_", seg) or "index"
    return seg[:60]


def _listing_urls(base: str, pages_spec: str) -> list:
    """Expand a --pages spec (e.g. '1-3' or '2') into listing URLs.

    Page 1 is the base URL as-is; page N uses the ViewTube /page/N/ convention.
    """
    if not pages_spec:
        return [base]
    m = re.match(r"^(\d+)(?:-(\d+))?$", pages_spec.strip())
    if not m:
        print(f"  ! bad --pages '{pages_spec}', using page 1 only", file=sys.stderr)
        return [base]
    start = int(m.group(1))
    end = int(m.group(2) or m.group(1))
    urls = []
    base_norm = base if base.endswith("/") else base + "/"
    for n in range(start, end + 1):
        urls.append(base_norm if n == 1 else f"{base_norm}page/{n}/")
    return urls


def _save(page: PageResult, out_dir: str, name: str) -> dict:
    """Write <name>.md (full markdown) + <name>.json (structured extras)."""
    md_path = os.path.join(out_dir, f"{name}.md")
    json_path = os.path.join(out_dir, f"{name}.json")

    header = (
        f"<!-- scraped: {page.url} | status={page.status_code} "
        f"| success={page.success} -->\n\n"
    )
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(header + (page.markdown or "_(no markdown captured)_"))

    sidecar = {
        "url": page.url,
        "success": page.success,
        "status_code": page.status_code,
        "metadata": page.metadata,
        "internal_links": page.internal_links,
        "external_links": page.external_links,
        "images": page.images,
        "videos": page.videos,
        "error": page.error,
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(sidecar, f, indent=2, ensure_ascii=False)

    return {"name": name, "url": page.url, "md": md_path,
            "ok": page.success, "md_len": len(page.markdown or "")}


async def _run(args) -> int:
    domain = urlparse(args.url).netloc
    out_dir = os.path.join("docs", "sites", domain)
    os.makedirs(out_dir, exist_ok=True)

    manifest = []
    discovered_details = []

    # --- Listing pages -----------------------------------------------------
    listing_urls = _listing_urls(args.url, args.pages)
    for i, lurl in enumerate(listing_urls, start=1):
        print(f"[listing {i}/{len(listing_urls)}] {lurl}")
        page = await render_page(lurl, wait_ms=args.wait, verbose=args.verbose)
        if not page.success:
            print(f"  ! failed: {page.error}", file=sys.stderr)
            manifest.append(_save(page, out_dir, f"listing_p{i}"))
            continue
        rec = _save(page, out_dir, f"listing_p{i}")
        rec["kind"] = "listing"
        manifest.append(rec)
        print(f"  ok — {rec['md_len']} chars md, {len(page.internal_links)} links")

        # Harvest detail URLs from this listing for auto-discovery.
        _, samples = derive_video_patterns(page)
        for s in samples:
            if s not in discovered_details:
                discovered_details.append(s)

    # --- Detail pages ------------------------------------------------------
    detail_urls = list(args.detail or [])
    if args.max_detail > 0:
        for u in discovered_details:
            if u not in detail_urls:
                detail_urls.append(u)
            if len(detail_urls) >= args.max_detail:
                break

    if not detail_urls:
        print("  (no detail pages to scrape — pass --detail or raise --max-detail)")
    for i, durl in enumerate(detail_urls, start=1):
        print(f"[detail {i}/{len(detail_urls)}] {durl}")
        page = await render_page(durl, wait_ms=args.wait, verbose=args.verbose)
        rec = _save(page, out_dir, f"video_{_slug(durl)}")
        rec["kind"] = "detail"
        manifest.append(rec)
        status = "ok" if page.success else f"FAIL: {page.error}"
        print(f"  {status} — {rec['md_len']} chars md")

    # --- Index -------------------------------------------------------------
    index_path = os.path.join(out_dir, "INDEX.md")
    lines = [f"# Scrape index — {domain}", "",
             f"Scraped {len(manifest)} page(s). Full markdown + JSON sidecar per page.",
             "", "| Kind | Name | URL | OK | md chars |", "|---|---|---|---|---|"]
    for m in manifest:
        lines.append(
            f"| {m.get('kind','?')} | `{m['name']}` | {m['url']} | "
            f"{'yes' if m['ok'] else 'NO'} | {m['md_len']} |"
        )
    with open(index_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print()
    print(f"[done] Scraped {len(manifest)} page(s) -> {out_dir}")
    print(f"  Index: {index_path}")
    ok = sum(1 for m in manifest if m["ok"])
    print(f"  {ok}/{len(manifest)} succeeded")
    return 0 if ok else 1


def main() -> int:
    p = argparse.ArgumentParser(description="Scrape multiple pages to full markdown for analysis.")
    p.add_argument("url", help="Listing/category base URL (page 1).")
    p.add_argument("--pages", default="1", help="Listing page range, e.g. '1-3' or '2'. Default '1'.")
    p.add_argument("--detail", action="append", metavar="URL",
                   help="Explicit detail URL to scrape (repeatable).")
    p.add_argument("--max-detail", type=int, default=5,
                   help="Max auto-discovered detail pages to scrape (default 5; 0 = none).")
    p.add_argument("--wait", type=int, default=2500, help="ms to wait for lazy content (default 2500).")
    p.add_argument("--verbose", action="store_true", help="Verbose crawl4ai output.")
    args = p.parse_args()
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
