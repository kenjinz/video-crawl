"""Site Analyzer — turn a link into a downloader-ready reference doc + profile.

Give it a listing/category URL; it renders the page with crawl4ai, derives the
video-detail URL pattern, CSS selectors, and pagination, optionally samples one
detail page for the direct `.mp4` link, and writes:

  * docs/sites/<domain>.md   — a web-structure.md-style reference
  * (prints the config profile block to stdout too)

Usage:
    python site_analyzer.py <listing_url>
    python site_analyzer.py <listing_url> --detail <video_url>
    python site_analyzer.py <listing_url> --auto-detail        # pick first found
    python site_analyzer.py <listing_url> -o docs/sites/foo.md

Requires: pip install -r requirements.txt  &&  crawl4ai-setup
"""

import argparse
import asyncio
import os
import subprocess
import sys

from analyzer.crawl import render_page
from analyzer.derive import analyze
from analyzer.emit import render_doc, render_profile_json, default_doc_path


def _assert_local_only(path: str, force: bool) -> None:
    """Refuse to write a site doc to a path git would actually track.

    The generated docs name the exact sites being scraped, so they must stay
    local. We ask git whether the target path is ignored; if it is NOT ignored
    (i.e. it would be committed/pushed), we abort unless --force is given.

    Fails safe: if git is unavailable or the check errors, we still abort unless
    --force, rather than risk leaking a site name into a public repo.
    """
    if force:
        print("  ! --force: skipping the local-only (gitignore) safety check.",
              file=sys.stderr)
        return

    abspath = os.path.abspath(path)
    try:
        # Exit 0 => path is ignored (safe). Exit 1 => not ignored (would be pushed).
        proc = subprocess.run(
            ["git", "check-ignore", "-q", abspath],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            capture_output=True,
        )
    except (FileNotFoundError, OSError) as e:
        print(f"  ! Could not verify gitignore status ({e}).", file=sys.stderr)
        print("    Refusing to write outside a git-ignored path. Use a path under",
              file=sys.stderr)
        print("    docs/sites/ or pass --force to override.", file=sys.stderr)
        raise SystemExit(2)

    if proc.returncode == 0:
        return  # ignored — safe to write locally

    # Not ignored — this file would be committed/pushed. Block it.
    print(f"  ! REFUSING to write: {path}", file=sys.stderr)
    print("    This path is NOT git-ignored, so the site name could be pushed to a",
          file=sys.stderr)
    print("    public repo. Write under docs/sites/ (ignored by default), or pass",
          file=sys.stderr)
    print("    --force if you have reviewed this and accept the risk.", file=sys.stderr)
    raise SystemExit(2)


async def _run(args) -> int:
    print(f"[1/3] Rendering listing page: {args.url}")
    listing = await render_page(args.url, wait_ms=args.wait, verbose=args.verbose)
    if not listing.success:
        print(f"  ! Failed to render listing: {listing.error}", file=sys.stderr)
        return 1
    print(f"  ok — {len(listing.internal_links)} internal links, "
          f"{len(listing.images)} images")

    # Decide which detail page to sample.
    detail = None
    detail_url = args.detail
    if not detail_url and args.auto_detail:
        from analyzer.derive import derive_video_patterns
        _, samples = derive_video_patterns(listing)
        if samples:
            detail_url = samples[0]
            print(f"[2/3] Auto-selected detail page: {detail_url}")
    if detail_url:
        if not args.auto_detail:
            print(f"[2/3] Rendering detail page: {detail_url}")
        detail = await render_page(detail_url, wait_ms=args.wait, verbose=args.verbose)
        if not detail.success:
            print(f"  ! Detail render failed ({detail.error}); continuing without it.",
                  file=sys.stderr)
            detail = None
    else:
        print("[2/3] No detail page sampled (pass --detail <url> or --auto-detail).")

    print("[3/3] Deriving structure...")
    analysis = analyze(listing, detail)

    doc = render_doc(analysis)
    out_path = args.output or default_doc_path(analysis)

    # Safety gate: the doc names the scraped site — never write it somewhere git
    # would push. Verified against .gitignore before touching disk.
    _assert_local_only(out_path, args.force)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)

    print()
    print(f"✔ Wrote reference doc: {out_path}")
    print()
    print("── Config profile (paste into config.py site_profiles) ──")
    print(render_profile_json(analysis))
    if analysis.notes:
        print()
        print("⚠ Notes:")
        for n in analysis.notes:
            print(f"  - {n}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Turn a video listing URL into a downloader reference doc + config profile.",
    )
    parser.add_argument("url", help="Listing/category page URL to analyze.")
    parser.add_argument("--detail", metavar="URL",
                        help="Specific video detail URL to sample for the .mp4 link.")
    parser.add_argument("--auto-detail", action="store_true",
                        help="Automatically sample the first discovered detail page.")
    parser.add_argument("-o", "--output", metavar="PATH",
                        help="Output doc path (default: docs/sites/<domain>.md).")
    parser.add_argument("--wait", type=int, default=2000,
                        help="ms to wait for lazy content before capturing (default 2000).")
    parser.add_argument("--force", action="store_true",
                        help="Bypass the local-only (gitignore) safety check. Use only "
                             "if you have reviewed where the doc is written.")
    parser.add_argument("--verbose", action="store_true", help="Verbose crawl4ai output.")
    args = parser.parse_args()

    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
