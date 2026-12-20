"""Download up to title: scan a listing newest-first and download every video
before the first card whose listing text matches the typed title.

Runs on the headless engine (``engine/``): any site, card text as shown on the
listing page, files named after each video's own title. Fail-closed: no match,
no downloads. Design: ``docs/ai/design/2026-12-15-feature-headless-engine.md``.
"""

import asyncio
import re
import unicodedata
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import List, Optional

from config import recorded_card_text
from engine import site_profile
from engine.naming import NameAllocator
from engine.reader import Card, analyze_site, page_url, read_cards
from engine.resolver import VideoResolver
from engine.session import EngineSession
from engine.signin import SIGN_IN_WALL_MESSAGE, SignInWallError
from engine.site_profile import is_sign_in_wall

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
                           # "cap_reached" | "render_failed" | "stopped" |
                           # "signin_required" (a confirmed login wall)
    watched_skipped: int = 0  # watched predecessors omitted from the queue

    @property
    def first_card(self):
        """Return the newest card represented by a matched scan."""
        if self.to_download:
            return self.to_download[0]
        return self.marker


@asynccontextmanager
async def _session_scope(config, log, borrowed):
    """Use a borrowed session without closing it; otherwise own a fresh one."""
    if borrowed is not None:
        yield borrowed
    else:
        async with EngineSession(config, log) as own:
            yield own


class MarkerRangeDownloader:
    """Scan a listing newest-first; download up to (excluding) the first match."""

    def __init__(self, config: dict, log_callback=None, on_progress=None, *,
                 session=None, first_page=None):
        self.config = config
        self.log = log_callback or print
        self.on_progress = on_progress
        self._borrowed_session = session
        self._borrowed_first_page = first_page
        self._current_id = None
        self._stop_requested = False
        self._progress = {"scanned": 0, "queued": 0, "completed": 0, "failed": 0}

    def request_stop(self) -> None:
        """Signal the downloader to stop at the next safe point."""
        self._stop_requested = True

    def _emit(self, event: dict) -> None:
        if self.on_progress is not None:
            self.on_progress(event)

    def _video(self, card, state: str) -> None:
        self._emit({"kind": "video", "id": (card.page, card.position), "state": state})

    def _on_percent(self, pct: float) -> None:
        self._emit({"kind": "percent", "id": self._current_id, "percent": pct})

    @property
    def progress(self) -> dict:
        return dict(self._progress)

    def _max_pages(self, override: Optional[int]) -> int:
        if override is not None:
            return override
        return int(self.config.get("marker_scan_max_pages", 50))

    def _wall_result(self, pages_scanned: int) -> MarkerScanResult:
        self.log(f"ERROR: {SIGN_IN_WALL_MESSAGE}")
        return MarkerScanResult(False, None, [], pages_scanned, "signin_required")

    async def _render_twice(self, session, url: str, n: int, signed: bool = False):
        """Render with one retry: a transient failure is not the catalog's end."""
        page = await session.render(url)
        if not page.success and not self._stop_requested:
            if signed:
                # Render error text can embed the tokenized URL.
                self.log(f"[scan] page {n} render failed; retrying...")
            else:
                self.log(f"[scan] page {n} render failed ({page.error}); retrying...")
            page = await session.render(url)
        return page

    async def scan(self, category_url: str, query: str,
                   max_pages: Optional[int] = None, exact: bool = True,
                   session=None) -> MarkerScanResult:
        """Scan pages 1..max_pages for ``query``; collect cards before the first match."""
        if session is None:
            if self._borrowed_session is not None:
                session = self._borrowed_session
            else:
                async with EngineSession(self.config, self.log) as own:
                    return await self.scan(category_url, query, max_pages, exact, own)

        cap = self._max_pages(max_pages)
        delay = (self.config.get("pagination") or {}).get("delay_between_pages", 0) / 1000.0
        signed = site_profile.is_enabled(self.config, category_url)
        to_download: list = []
        pages_scanned = 0
        model = None
        page = None
        previous_first = ""
        seen: set = set()  # every video URL scanned so far, so none is queued twice
        watched_skipped = 0  # watched predecessors counted past, never queued

        for n in range(1, cap + 1):
            if self._stop_requested:
                return MarkerScanResult(False, None, [], pages_scanned, "stopped")

            if n == 1:
                url = category_url
                if signed:
                    # A signed listing URL can carry tokens: the origin
                    # says enough, and the page number tells the rest.
                    self.log(f"[scan] page {n}: {site_profile.log_safe_url(url)}")
                else:
                    self.log(f"[scan] page {n}: {url}")
                first_page = self._borrowed_first_page
                self._borrowed_first_page = None
                if first_page is not None:
                    # Consumed exactly once: the verified probe already
                    # rendered this initial listing in the borrowed session.
                    page = first_page
                else:
                    try:
                        page = await self._render_twice(session, url, n, signed)
                    except SignInWallError:
                        if not signed:
                            raise
                        return self._wall_result(pages_scanned)
            elif model.pagination == "template":
                url = page_url(category_url, n, model.template)
                if signed:
                    self.log(f"[scan] page {n}: {site_profile.log_safe_url(url)}")
                else:
                    self.log(f"[scan] page {n}: {url}")
                try:
                    page = await self._render_twice(session, url, n, signed)
                except SignInWallError:
                    if not signed:
                        raise
                    return self._wall_result(pages_scanned)
            elif model.pagination == "click":
                self.log(f"[scan] page {n}: clicking to it")
                try:
                    page = await session.click_next(n, previous_first)
                except SignInWallError:
                    if not signed:
                        raise
                    return self._wall_result(pages_scanned)
                if page is None:
                    self.log(f"[scan] page {n} could not be reached — stopping.")
                    return MarkerScanResult(False, None, [], pages_scanned, "empty_page")
            else:
                self.log("[scan] this listing has no further pages — stopping.")
                return MarkerScanResult(False, None, [], pages_scanned, "empty_page")
            pages_scanned += 1
            self._progress["scanned"] = pages_scanned

            if signed and is_sign_in_wall(page):
                # A confirmed login wall is its own fail-closed outcome, not
                # a misread site or a broken render; nothing is downloaded.
                self.log(f"ERROR: {SIGN_IN_WALL_MESSAGE}")
                return MarkerScanResult(False, None, [], pages_scanned,
                                        "signin_required")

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
                        try:
                            page = await self._render_twice(session, first_url, 1)
                        except SignInWallError:
                            if not signed:
                                raise
                            return self._wall_result(pages_scanned)
                        if not page.success:
                            return MarkerScanResult(False, None, [], pages_scanned,
                                                    "render_failed")

            cards = read_cards(page, model, n)
            if not cards:
                self.log(f"[scan] page {n} has no video cards — stopping.")
                return MarkerScanResult(False, None, [], pages_scanned, "empty_page")
            fresh = [c for c in cards if c.detail_url not in seen]
            if not fresh:
                self.log(f"[scan] page {n} repeats page {n - 1} — stopping.")
                return MarkerScanResult(False, None, [], pages_scanned, "empty_page")
            seen.update(c.detail_url for c in fresh)
            previous_first = cards[0].detail_url

            for card in fresh:
                if label_matches(card.text, query, exact):
                    self._progress["queued"] = len(to_download)
                    self.log(f"[scan] marker matched on page {n} "
                             f"position {card.position}: {card.text}")
                    return MarkerScanResult(True, card, to_download, pages_scanned,
                                            "matched", watched_skipped=watched_skipped)
                # At the queue boundary only: a watched predecessor is
                # counted and omitted, never fetched.
                if card.watched:
                    watched_skipped += 1
                else:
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
                   "watched_skipped": result.watched_skipped if result.matched else 0,
                   "checkpoint_candidate": "", "pages_scanned": result.pages_scanned,
                   "reason": result.reason, "downloads": []}
        if result.matched and result.watched_skipped:
            self.log(f"[dl] {result.watched_skipped} watched video(s) skipped "
                     "before the marker.")
        if not cards:
            if self._stop_requested:
                # A stop is honored before an empty queue too: the run is
                # stopped and nothing advances.
                summary["reason"] = "stopped"
                return summary
            if result.matched and not result.watched_skipped:
                # Nothing before the marker: it is itself the checkpoint.
                summary["checkpoint_candidate"] = result.marker.text
            return summary
        if session is None:
            if self._borrowed_session is not None:
                return await self._download(cards, summary,
                                            self._borrowed_session)
            async with EngineSession(self.config, self.log) as own:
                return await self._download(cards, summary, own)
        return await self._download(cards, summary, session)

    async def _download(self, cards: List[Card], summary: dict, session) -> dict:
        extra = {"on_percent": self._on_percent} if self.on_progress else {}
        resolver = VideoResolver(session, self.config, self.log, NameAllocator(), **extra)
        signed_job = bool(site_profile.runtime_origin(self.config))
        if self.on_progress:
            groups: dict = {}
            for card in cards:
                groups.setdefault(card.page, []).append(card)
            for page, group in groups.items():
                self._emit({"kind": "page", "page": page, "pages_total": None,
                            "videos": [{"id": (c.page, c.position), "title": c.text or f"Video {c.position}"}
                                       for c in group],
                            "watched": 0})
        for idx, card in enumerate(cards):
            if self._stop_requested:
                for rest in cards[idx:]:
                    self._video(rest, "skipped")
                break
            self.log(f"[dl] {card.position}. {card.text}")
            self._current_id = (card.page, card.position)
            self._video(card, "active")
            reason = ""
            settled = False
            for attempt in range(1, _MAX_VIDEO_ATTEMPTS + 1):
                if self._stop_requested:
                    break
                try:
                    outcome = await resolver.fetch(card)
                except SignInWallError:
                    # A confirmed wall (detected on a signed detail page, or
                    # yt-dlp naming the account requirement itself): no
                    # retries, no further downloads, guidance out.
                    self.log(f"ERROR: {SIGN_IN_WALL_MESSAGE}")
                    summary["reason"] = "signin_required"
                    return summary
                except Exception as exc:  # noqa: BLE001 - retried like any failure
                    if signed_job:
                        # Exception text can embed the tokenized card URL.
                        self.log("[dl] Error: this video could not be processed")
                    else:
                        self.log(f"[dl] Error for {card.detail_url}: {exc}")
                    outcome = None
                if outcome is not None and outcome.ok:
                    if summary["completed"] == 0:
                        summary["checkpoint_candidate"] = card.text
                    summary["completed"] += 1
                    summary["downloads"].append({"filename": outcome.filename,
                                                 "card_text": card.text})
                    self._progress["completed"] = summary["completed"]
                    self._video(card, "done")
                    settled = True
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
                if signed_job:
                    # A signed card URL can carry tokens: the origin says
                    # enough; the structured summary keeps the full URL.
                    self.log(f"[dl] FAILED after {_MAX_VIDEO_ATTEMPTS} attempts: "
                             f"{card.text} — {reason} "
                             f"({site_profile.log_safe_url(card.detail_url)})")
                else:
                    self.log(f"[dl] FAILED after {_MAX_VIDEO_ATTEMPTS} attempts: "
                             f"{card.text} — {reason} ({card.detail_url})")
                summary["failed"] += 1
                self._progress["failed"] = summary["failed"]
                self._video(card, "failed")
                settled = True
            if not settled:  # stopped mid-retries: the card never finished
                self._video(card, "skipped")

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
        async with _session_scope(self.config, self.log,
                                  self._borrowed_session) as session:
            scan = await self.scan(category_url, query, max_pages, exact, session)
            if scan.matched:
                self.log(f"Marker matched: '{scan.marker.text}'. "
                         f"Downloading {len(scan.to_download)} video(s).")
            elif scan.reason not in ("stopped", "signin_required"):
                self.log(f"Marker '{query}' not found after scanning "
                         f"{scan.pages_scanned} page(s) — downloading nothing.")
            summary = await self.download(scan, session)
        summary["exact_match"] = exact
        return summary
