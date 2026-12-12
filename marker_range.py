"""Marker-range download: scan a category listing newest-first and download
every video from page 1 up to but excluding the first card whose ``[Author]
Title`` label contains a user-supplied substring.

This module holds both the pure, network-free helpers (easy to unit-test) and
the :class:`MarkerRangeDownloader` orchestrator. See
``docs/ai/design/2026-07-17-feature-marker-range-download.md``.
"""

import asyncio
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import urlparse

from analyzer.crawl import render_page
from config import get_site_profile
from downloader import YtDlpDownloader

_MAX_VIDEO_ATTEMPTS = 6

# --------------------------------------------------------------------------- #
# Pure helpers (no I/O)
# --------------------------------------------------------------------------- #

def normalize(text: str) -> str:
    """Lowercase and collapse runs of whitespace to single spaces, trimmed."""
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def split_label(label: str) -> tuple[str, str]:
    """Split a ``[Author] Title`` card label into ``(author, title)``.

    Only the leading ``[...]`` group is treated as the author; any later
    brackets stay in the title. Returns ``("", label)`` when there is no leading
    bracket.
    """
    label = (label or "").strip()
    m = re.match(r"^\[([^\]]*)\]\s*(.*)$", label)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", label


_MP4_SUFFIX_RE = re.compile(r"\.mp4\s*$", re.IGNORECASE)
_NON_WORD_RE = re.compile(r"[\W_]+")


def loose_key(text: str) -> str:
    """Reduce a card label or a downloaded file name to a comparable key.

    Drops a trailing ``.mp4``, folds look-alike characters (NFKC: full-width
    brackets, colons...), lowercases, and turns every run of non letters /
    digits into one space. ``[A] B: C?`` and ``A - B C.mp4`` (the name
    :func:`safe_filename` gives it) both become ``a b c``.
    """
    text = _MP4_SUFFIX_RE.sub("", text or "")
    # Delete (not space out) what safe_filename deletes, so "[AC/DC] X:Y"
    # and its file "ACDC - XY.mp4" reduce to the same key.
    text = _ILLEGAL_RE.sub("", text)
    text = unicodedata.normalize("NFKC", text).casefold()
    return _NON_WORD_RE.sub(" ", text).strip()


def label_matches(card_label: str, query: str, exact: bool = True) -> bool:
    """Substring test of ``query`` in the full card label (author + title).

    ``exact`` (default): case- and whitespace-insensitive only. Otherwise both
    sides go through :func:`loose_key`, so a pasted download file name
    matches its card; a query with no letters or digits never matches.
    """
    if not query:
        return False
    if exact:
        return normalize(query) in normalize(card_label)
    key = loose_key(query)
    return bool(key) and key in loose_key(card_label)


_PAGE_SUFFIX_RE = re.compile(r"page/\d+/")
_DEFAULT_PAGE_TEMPLATE = "{base}page/{n}/"


def build_page_url(base_url: str, n: int, template: str = "") -> str:
    """Construct the listing URL for page ``n``.

    Page 1 returns the base URL (normalized, existing ``/page/N/`` suffix
    removed). Later pages fill ``template`` (default ``{base}page/{n}/``) with
    the normalized base and page number. Shared with ``paginator.py`` so both
    code paths agree on pagination URLs.
    """
    base = _PAGE_SUFFIX_RE.sub("", base_url.rstrip("/") + "/")
    if n <= 1:
        return base
    tmpl = template or _DEFAULT_PAGE_TEMPLATE
    return tmpl.replace("{base}", base).replace("{n}", str(n))


_COVER_RE = re.compile(r"_cover\.(jpg|jpeg|png|webp)$", re.IGNORECASE)
_THUMB_SIZE_RE = re.compile(r"-\d+x\d+(?=\.\w+$)")


def cover_to_mp4(cover_url: str) -> str:
    """Derive the direct ``.mp4`` URL from a ViewTube listing cover image URL.

    Rule (verified against example-site.com): strip any WordPress thumbnail size
    suffix (``-210x120`` before the extension), replace ``_cover.<ext>`` with
    ``.mp4``, then collapse a resulting ``..mp4`` (happens when the title ends
    with a period) to ``.mp4``.

    Returns ``""`` when the input is not a derivable ``_cover`` URL.
    """
    if not cover_url:
        return ""
    url = _THUMB_SIZE_RE.sub("", cover_url)
    if not _COVER_RE.search(url):
        return ""
    url = _COVER_RE.sub(".mp4", url)
    return url.replace("..mp4", ".mp4")


# Characters not allowed in Windows filenames.
_ILLEGAL_FS = r'\/:*?"<>|'
_ILLEGAL_RE = re.compile(f"[{re.escape(_ILLEGAL_FS)}]")


def safe_filename(author: str, title: str, ext: str = "mp4") -> str:
    """Build ``Author - Title.<ext>`` with filesystem-illegal characters removed.

    Empty author yields ``Title.<ext>`` (no leading separator).
    """
    author = _ILLEGAL_RE.sub("", author or "").strip()
    title = _ILLEGAL_RE.sub("", title or "").strip()
    stem = f"{author} - {title}" if author else title
    stem = re.sub(r"\s+", " ", stem).strip() or "video"
    return f"{stem}.{ext}"


# --------------------------------------------------------------------------- #
# Scan / stop orchestration
# --------------------------------------------------------------------------- #

def marker_run_is_complete(summary: dict) -> bool:
    '''Return whether a marker run can safely advance its checkpoint.'''
    total = summary.get('total')
    completed = summary.get('completed', 0)
    failed = summary.get('failed', 0)
    return (
        summary.get('matched') is True
        and summary.get('reason') == 'matched'
        and summary.get('skipped') == 0
        and total == completed + failed
        and (total == 0 or completed > 0)
        and bool(summary.get('checkpoint_candidate'))
    )


@dataclass
class MarkerScanResult:
    """Outcome of scanning listing pages for the marker."""

    matched: bool
    marker: Optional["object"] = None          # the matched VideoCard, or None
    to_download: List["object"] = field(default_factory=list)  # VideoCards
    pages_scanned: int = 0
    reason: str = ""       # "matched" | "not_found" | "empty_page" |
                           # "cap_reached" | "stopped"


    @property
    def first_card(self):
        '''Return the newest card represented by a matched scan.'''
        if self.to_download:
            return self.to_download[0]
        return self.marker


class MarkerRangeDownloader:
    """Scan a category listing newest-first and download from page 1 up to but
    excluding the first card whose label matches a query substring.

    The scan renders each listing page with crawl4ai (``render_page``) and
    extracts ordered cards via ``analyzer.derive.extract_cards``.
    """

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print
        self._stop_requested = False
        self._progress = {"scanned": 0, "queued": 0, "completed": 0, "failed": 0}

    def request_stop(self) -> None:
        """Signal the downloader to stop at the next safe point."""
        self._stop_requested = True

    @property
    def progress(self) -> dict:
        return dict(self._progress)

    def _max_pages(self, override: Optional[int]) -> int:
        if override is not None:
            return override
        return int(self.config.get("marker_scan_max_pages", 50))

    async def scan(self, category_url: str, query: str,
                   max_pages: Optional[int] = None,
                   exact: bool = True) -> MarkerScanResult:
        """Scan pages 1..max_pages for ``query``; collect cards strictly before
        the first (newest) match. Returns a :class:`MarkerScanResult`.

        Fail-closed: if no card matches (cap reached or an empty page is hit
        first), ``matched`` is False and ``to_download`` is empty.
        """
        # Local import avoids a circular dependency at module load.
        from analyzer.derive import extract_cards

        cap = self._max_pages(max_pages)
        template = get_site_profile(self.config, category_url).get(
            "pagination_url_template", "")
        delay = self.config.get("pagination", {}).get("delay_between_pages", 0) / 1000.0

        to_download: list = []
        pages_scanned = 0

        for n in range(1, cap + 1):
            if self._stop_requested:
                return MarkerScanResult(False, None, [], pages_scanned, "stopped")

            url = build_page_url(category_url, n, template)
            self.log(f"[scan] page {n}: {url}")

            # Render with one retry. A transient failure must NOT be mistaken for
            # the end of the catalog (which would silently truncate the range).
            page = await render_page(url)
            pages_scanned += 1
            if not page.success and not self._stop_requested:
                self.log(f"[scan] page {n} render failed ({page.error}); retrying...")
                page = await render_page(url)
            if self._stop_requested:
                return MarkerScanResult(False, None, [], pages_scanned, "stopped")

            if not page.success:
                self.log(f"[scan] page {n} failed to render twice — aborting "
                         f"(fail-closed, downloading nothing).")
                return MarkerScanResult(
                    False, None, [], pages_scanned, "render_failed")

            cards = extract_cards(page, page=n)
            if not cards:
                self.log(f"[scan] page {n} has no video cards — stopping.")
                return MarkerScanResult(
                    False, None, [], pages_scanned, "empty_page")

            for card in cards:
                if label_matches(card.label, query, exact):
                    self._progress["queued"] = len(to_download)
                    self.log(
                        f"[scan] marker matched on page {n} "
                        f"position {card.position}: {card.label}")
                    return MarkerScanResult(
                        True, card, to_download, pages_scanned, "matched")
                to_download.append(card)

            if n < cap and delay:
                await asyncio.sleep(delay)

        self.log(f"[scan] marker not found in {pages_scanned} page(s).")
        return MarkerScanResult(False, None, [], pages_scanned, "cap_reached")

    async def _resolve_detail_mp4(self, detail_url: str) -> str:
        """Fallback: render a detail page and return its direct ``.mp4`` URL.

        Used when a card's cover image is not derivable. Returns ``""`` if no
        direct link is found.
        """
        from analyzer.derive import derive_detail_fields
        page = await render_page(detail_url)
        if not page.success:
            self.log(f"[dl] Detail page render failed for {detail_url}: {page.error}")
            return ""
        fields = derive_detail_fields(page)
        return fields.get("direct_mp4_example", "") or ""

    async def _attempt_video(self, card, downloader: YtDlpDownloader) -> str:
        """Return a failure reason, or an empty string on success."""
        mp4_url = card.mp4_url
        if not mp4_url:
            try:
                mp4_url = await self._resolve_detail_mp4(card.detail_url)
            except Exception as exc:
                self.log(f"[dl] Resolution error for {card.detail_url}: {exc}")
            if not mp4_url:
                return "Could not resolve a video URL"

        if self._stop_requested:
            return "Stopped"
        try:
            if await downloader.download(mp4_url):
                return ""
        except Exception as exc:
            self.log(f"[dl] Download error for {card.detail_url}: {exc}")
        return "Download failed"

    async def download(self, result: MarkerScanResult) -> dict:
        """Download every card in ``result.to_download`` via yt-dlp.

        Names each file ``Author - Title.mp4`` in ``download_dir``. Cards whose
        cover wasn't derivable fall back to the detail page. Each video gets
        up to five retries before the run moves on. Honors ``request_stop``.
        """
        cards = result.to_download if result.matched else []
        summary = {"matched": result.matched, "completed": 0,
                   "failed": 0, "failures": [], "skipped": 0, "total": len(cards),
                   "checkpoint_candidate": "", "pages_scanned": result.pages_scanned,
                   "reason": result.reason}
        if result.matched and not cards:
            summary["checkpoint_candidate"] = result.marker.label
        download_dir = self.config.get("download_dir", "")

        for card in cards:
            if self._stop_requested:
                break

            filename = safe_filename(card.author, card.title)
            # Escape '%' so yt-dlp treats the literal name, not a template field
            # (e.g. a title like "100% Pure"). Only the filename is escaped; the
            # download_dir is a real path and must not be.
            escaped = filename.replace("%", "%%")
            outtmpl = os.path.join(download_dir, escaped) if download_dir else escaped

            per_video_cfg = dict(self.config)
            per_video_cfg["outtmpl"] = outtmpl
            downloader = YtDlpDownloader(per_video_cfg, self.log)

            self.log(f"[dl] {card.position}. {filename}")
            for attempt in range(1, _MAX_VIDEO_ATTEMPTS + 1):
                if self._stop_requested:
                    break
                reason = await self._attempt_video(card, downloader)
                if not reason:
                    if summary["completed"] == 0:
                        summary["checkpoint_candidate"] = card.label
                    summary["completed"] += 1
                    self._progress["completed"] = summary["completed"]
                    break
                if self._stop_requested:
                    break
                if attempt < _MAX_VIDEO_ATTEMPTS:
                    self.log(f"[dl] {card.label}: {reason} (attempt {attempt}/"
                             f"{_MAX_VIDEO_ATTEMPTS}); retrying")
            else:
                summary["failures"].append({
                    "title": card.label, "reason": reason, "url": card.detail_url,
                })
                self.log(f"[dl] FAILED after {_MAX_VIDEO_ATTEMPTS} attempts: "
                         f"{card.label} — {reason} ({card.detail_url})")
                summary["failed"] += 1
                self._progress["failed"] = summary["failed"]

        if self._stop_requested:
            summary["reason"] = "stopped"
            summary["skipped"] = summary["total"] - summary["completed"] - summary["failed"]
        return summary

    async def run(self, category_url: str, query: str,
                  max_pages: Optional[int] = None,
                  exact: bool = True) -> dict:
        """Scan for the marker, then download the range only if it was found.

        Returns a summary dict (``matched``/``completed``/``failed``/…) shaped
        like ``DownloadOrchestrator.run()`` so the GUI can consume it uniformly.
        Fail-closed: no match → nothing is downloaded.
        """
        scan = await self.scan(category_url, query, max_pages, exact)
        if scan.matched:
            self.log(
                f"Marker matched: '{scan.marker.label}'. "
                f"Downloading {len(scan.to_download)} video(s).")
        elif scan.reason != "stopped":
            self.log(
                f"Marker '{query}' not found after scanning "
                f"{scan.pages_scanned} page(s) — downloading nothing.")
        summary = await self.download(scan)
        summary["exact_match"] = exact
        return summary
