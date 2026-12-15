"""Download up to title: scan a listing newest-first and download every video
before the first card whose listing text matches the typed title.

Runs on the headless engine (``engine/``): any site, card text as shown on the
listing page, files named after each video's own title. Fail-closed: no match,
no downloads. Design: ``docs/ai/design/2026-12-15-feature-headless-engine.md``.
"""

import asyncio
import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional

from config import recorded_card_text
from engine.naming import NameAllocator
from engine.reader import Card, analyze_site, page_url, read_cards
from engine.resolver import VideoResolver
from engine.session import EngineSession

_MAX_VIDEO_ATTEMPTS = 6

# --------------------------------------------------------------------------- #
# Pure helpers (no I/O)
# --------------------------------------------------------------------------- #

def normalize(text: str) -> str:
    """Lowercase and collapse runs of whitespace to single spaces, trimmed."""
    return re.sub(r"\s+", " ", (text or "")).strip().lower()

# Characters not allowed in Windows filenames (loose_key deletes them too).
_ILLEGAL_FS = r'\/:*?"<>|'
_ILLEGAL_RE = re.compile(f"[{re.escape(_ILLEGAL_FS)}]")


_MP4_SUFFIX_RE = re.compile(r"\.mp4\s*$", re.IGNORECASE)
_NON_WORD_RE = re.compile(r"[\W_]+")


def loose_key(text: str) -> str:
    """Reduce a card label or a downloaded file name to a comparable key.

    Drops a trailing ``.mp4``, folds look-alike characters (NFKC: full-width
    brackets, colons...), lowercases, and turns every run of non letters /
    digits into one space. ``[A] B: C?`` and the old-style file name
    ``A - B C.mp4`` both become ``a b c``.
    """
    text = _MP4_SUFFIX_RE.sub("", text or "")
    # Delete (not space out) what file names drop, so "[AC/DC] X:Y"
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
    marker: Optional[Card] = None                       # the matched card
    to_download: List[Card] = field(default_factory=list)
    pages_scanned: int = 0
    reason: str = ""       # "matched" | "not_understood" | "empty_page" |
                           # "cap_reached" | "render_failed" | "stopped"

    @property
    def first_card(self):
        """Return the newest card represented by a matched scan."""
        if self.to_download:
            return self.to_download[0]
        return self.marker


class MarkerRangeDownloader:
    """Scan a listing newest-first; download up to (excluding) the first match."""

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

    async def _render_twice(self, session, url: str, n: int):
        """Render with one retry: a transient failure is not the catalog's end."""
        page = await session.render(url)
        if not page.success and not self._stop_requested:
            self.log(f"[scan] page {n} render failed ({page.error}); retrying...")
            page = await session.render(url)
        return page

    async def scan(self, category_url: str, query: str,
                   max_pages: Optional[int] = None, exact: bool = True,
                   session=None) -> MarkerScanResult:
        """Scan pages 1..max_pages for ``query``; collect cards before the first match."""
        if session is None:
            async with EngineSession(self.config, self.log) as own:
                return await self.scan(category_url, query, max_pages, exact, own)

        cap = self._max_pages(max_pages)
        delay = (self.config.get("pagination") or {}).get("delay_between_pages", 0) / 1000.0
        to_download: list = []
        pages_scanned = 0
        model = None
        page = None
        previous_first = ""

        for n in range(1, cap + 1):
            if self._stop_requested:
                return MarkerScanResult(False, None, [], pages_scanned, "stopped")

            if n == 1:
                url = category_url
                self.log(f"[scan] page {n}: {url}")
                page = await self._render_twice(session, url, n)
            elif model.pagination == "template":
                url = page_url(category_url, n, model.template)
                self.log(f"[scan] page {n}: {url}")
                page = await self._render_twice(session, url, n)
            elif model.pagination == "click":
                self.log(f"[scan] page {n}: clicking to it")
                page = await session.click_next(n, previous_first)
                if page is None:
                    self.log(f"[scan] page {n} could not be reached — stopping.")
                    return MarkerScanResult(False, None, [], pages_scanned, "empty_page")
            else:
                self.log("[scan] this listing has no further pages — stopping.")
                return MarkerScanResult(False, None, [], pages_scanned, "empty_page")
            pages_scanned += 1
            self._progress["scanned"] = pages_scanned

            if self._stop_requested:
                return MarkerScanResult(False, None, [], pages_scanned, "stopped")
            if not page.success:
                self.log(f"[scan] page {n} failed to render twice — aborting "
                         f"(fail-closed, downloading nothing).")
                return MarkerScanResult(False, None, [], pages_scanned, "render_failed")

            if model is None:
                model = analyze_site(page, self.config)
                if not model.confident:
                    self.log("Could not understand this site — downloading nothing.")
                    return MarkerScanResult(False, None, [], pages_scanned, "not_understood")
                if model.pagination == "template":
                    first_url = page_url(category_url, 1, model.template)
                    if first_url != (page.url or category_url) and first_url != category_url:
                        page = await self._render_twice(session, first_url, 1)
                        if not page.success:
                            return MarkerScanResult(False, None, [], pages_scanned,
                                                    "render_failed")

            cards = read_cards(page, model, n)
            if not cards:
                self.log(f"[scan] page {n} has no video cards — stopping.")
                return MarkerScanResult(False, None, [], pages_scanned, "empty_page")
            if cards[0].detail_url == previous_first:
                self.log(f"[scan] page {n} repeats page {n - 1} — stopping.")
                return MarkerScanResult(False, None, [], pages_scanned, "empty_page")
            previous_first = cards[0].detail_url

            for card in cards:
                if label_matches(card.text, query, exact):
                    self._progress["queued"] = len(to_download)
                    self.log(f"[scan] marker matched on page {n} "
                             f"position {card.position}: {card.text}")
                    return MarkerScanResult(True, card, to_download, pages_scanned, "matched")
                to_download.append(card)

            if n < cap and delay:
                await asyncio.sleep(delay)

        self.log(f"[scan] marker not found in {pages_scanned} page(s).")
        return MarkerScanResult(False, None, [], pages_scanned, "cap_reached")

    async def download(self, result: MarkerScanResult, session=None) -> dict:
        """Download every card in ``result.to_download``, newest first, with retries."""
        cards = result.to_download if result.matched else []
        summary = {"matched": result.matched, "completed": 0,
                   "failed": 0, "failures": [], "skipped": 0, "total": len(cards),
                   "checkpoint_candidate": "", "pages_scanned": result.pages_scanned,
                   "reason": result.reason, "downloads": []}
        if result.matched and not cards:
            summary["checkpoint_candidate"] = result.marker.text
        if not cards:
            return summary
        if session is None:
            async with EngineSession(self.config, self.log) as own:
                return await self._download(cards, summary, own)
        return await self._download(cards, summary, session)

    async def _download(self, cards: List[Card], summary: dict, session) -> dict:
        resolver = VideoResolver(session, self.config, self.log, NameAllocator())
        for card in cards:
            if self._stop_requested:
                break
            self.log(f"[dl] {card.position}. {card.text}")
            reason = ""
            for attempt in range(1, _MAX_VIDEO_ATTEMPTS + 1):
                if self._stop_requested:
                    break
                try:
                    outcome = await resolver.fetch(card)
                except Exception as exc:  # noqa: BLE001 - retried like any failure
                    self.log(f"[dl] Error for {card.detail_url}: {exc}")
                    outcome = None
                if outcome is not None and outcome.ok:
                    if summary["completed"] == 0:
                        summary["checkpoint_candidate"] = card.text
                    summary["completed"] += 1
                    summary["downloads"].append({"filename": outcome.filename,
                                                 "card_text": card.text})
                    self._progress["completed"] = summary["completed"]
                    reason = ""
                    break
                reason = outcome.reason if outcome is not None else "Download failed"
                if self._stop_requested:
                    break
                if attempt < _MAX_VIDEO_ATTEMPTS:
                    self.log(f"[dl] {card.text}: {reason} (attempt {attempt}/"
                             f"{_MAX_VIDEO_ATTEMPTS}); retrying")
            else:
                summary["failures"].append({
                    "title": card.text, "reason": reason, "url": card.detail_url})
                self.log(f"[dl] FAILED after {_MAX_VIDEO_ATTEMPTS} attempts: "
                         f"{card.text} — {reason} ({card.detail_url})")
                summary["failed"] += 1
                self._progress["failed"] = summary["failed"]

        if self._stop_requested:
            summary["reason"] = "stopped"
            summary["skipped"] = summary["total"] - summary["completed"] - summary["failed"]
        return summary

    async def run(self, category_url: str, query: str,
                  max_pages: Optional[int] = None, exact: bool = True) -> dict:
        """Scan for the marker, then download the range only if it was found.

        A pasted name of a file this app downloaded from this listing is
        translated to that video's card text first (spec G7a).
        """
        recorded = recorded_card_text(self.config, category_url, loose_key(query))
        if recorded:
            self.log("Using the card text recorded for this downloaded file name.")
            query = recorded
        async with EngineSession(self.config, self.log) as session:
            scan = await self.scan(category_url, query, max_pages, exact, session)
            if scan.matched:
                self.log(f"Marker matched: '{scan.marker.text}'. "
                         f"Downloading {len(scan.to_download)} video(s).")
            elif scan.reason != "stopped":
                self.log(f"Marker '{query}' not found after scanning "
                         f"{scan.pages_scanned} page(s) — downloading nothing.")
            summary = await self.download(scan, session)
        summary["exact_match"] = exact
        return summary


def build_page_url(base_url: str, n: int, template: str = "") -> str:
    """Kept for ``paginator.py`` until it is retired; see engine.reader.page_url."""
    return page_url(base_url, n, template or "{base}page/{n}/")
