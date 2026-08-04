"""CLI for marker-range download.

Scan a category listing newest-first and download every video from page 1 up to
but excluding the first card whose ``[Author] Title`` label contains the given
substring, then stop. Fail-closed: if the marker isn't found within the page
cap, nothing is downloaded.

Usage:
    python series_downloader.py <category_url> --title "<partial title>"
    python series_downloader.py <category_url> --title "porcelain" --max-pages 20
    python series_downloader.py <category_url> --title "porcelain" --dry-run

--dry-run scans and prints the resolved download list without downloading —
use it to sanity-check the marker before a real run.

Requires: pip install -r requirements.txt && crawl4ai-setup
"""

import argparse
import asyncio
import sys

from config import load_config
from marker_range import MarkerRangeDownloader

# Windows consoles default to cp1252 and choke on stray unicode in titles.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


async def _run(args) -> int:
    config = load_config()
    downloader = MarkerRangeDownloader(config, log_callback=print)

    if args.dry_run:
        result = await downloader.scan(args.url, args.title, max_pages=args.max_pages)
        if not result.matched:
            print(f"\n[dry-run] Marker '{args.title}' NOT found after "
                  f"{result.pages_scanned} page(s) ({result.reason}). "
                  f"Nothing would be downloaded.")
            return 1
        print(f"\n[dry-run] Marker matched: {result.marker.label}")
        print(f"[dry-run] Would download {len(result.to_download)} video(s):")
        for card in result.to_download:
            src = card.mp4_url or "(detail-page fallback)"
            print(f"  {card.page:>2}.{card.position:<2} {card.author} - {card.title}")
            print(f"       {src}")
        return 0

    summary = await downloader.run(args.url, args.title, max_pages=args.max_pages)
    print("\n" + "=" * 50)
    if not summary.get("matched"):
        print(f"Marker '{args.title}' not found "
              f"({summary.get('pages_scanned', 0)} page(s) scanned). "
              f"Downloaded nothing.")
        return 1
    print(f"Downloaded: {summary['completed']}  "
          f"Failed: {summary['failed']}  Skipped: {summary['skipped']}")
    print("=" * 50)
    return 0 if summary["failed"] == 0 else 1


def main() -> int:
    p = argparse.ArgumentParser(
        description="Download videos newer than a marker video (by partial title).")
    p.add_argument("url", help="Category/listing URL (newest-first).")
    p.add_argument("--title", required=True,
                   help="Partial title of the excluded stop-marker video (case-insensitive).")
    p.add_argument("--max-pages", type=int, default=None,
                   help="Max listing pages to scan (default: config marker_scan_max_pages=50).")
    p.add_argument("--dry-run", action="store_true",
                   help="Scan and print the resolved list without downloading.")
    args = p.parse_args()
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
