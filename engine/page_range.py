"""Page range on the headless engine: every video on pages From..To.

Fail closed (spec G8): an unreadable site or an unreachable page From downloads
nothing; a later page that can't be reached ends the run with what it has.
"""

import asyncio
from contextlib import asynccontextmanager
from typing import List, Optional

from analyzer.crawl import PageResult
from engine import site_profile
from engine.naming import NameAllocator
from engine.reader import Card, SiteModel, analyze_site, page_url, read_cards
from engine.resolver import VideoResolver
from engine.session import EngineSession
from engine.signin import SIGN_IN_WALL_MESSAGE, SignInWallError
from engine.site_profile import is_sign_in_wall


@asynccontextmanager
async def _session_scope(config, log, session_cls, borrowed):
    """Use a borrowed session without closing it; otherwise own a fresh one."""
    if borrowed is not None:
        yield borrowed
    else:
        async with session_cls(config, log) as own:
            yield own


class PageRangeRun:
    """One Page range run. ``request_stop`` finishes the current video, then stops."""

    def __init__(self, config: dict, log, session_cls=EngineSession,
                 resolver_cls=VideoResolver, on_progress=None, *,
                 session=None, first_page=None):
        self.config = config
        self.log = log
        self.session_cls = session_cls
        self.resolver_cls = resolver_cls
        self.on_progress = on_progress
        self._borrowed_session = session
        self._borrowed_first_page = first_page
        self._current_id = None
        self._stop = False

    def _emit(self, event: dict) -> None:
        if self.on_progress is not None:
            self.on_progress(event)

    def _on_percent(self, pct: float) -> None:
        self._emit({"kind": "percent", "id": self._current_id, "percent": pct})

    def request_stop(self) -> None:
        self._stop = True
        self.log("Stop requested - will finish current video then stop")

    def _stop_for_sign_in_wall(self, results: dict) -> None:
        """A confirmed login wall: guidance out; nothing else proceeds.

        The run fails closed with what it already has, the checkpoint never
        advances, and a public run never reaches this path.
        """
        self.log(f"ERROR: {SIGN_IN_WALL_MESSAGE}")
        results["signin_required"] = True

    async def run(self, page_url_in: str) -> dict:
        results = {"page_url": page_url_in, "videos_found": 0, "downloaded": [],
                   "failed": [], "skipped": [], "pages_processed": 0, "downloads": [],
                   "checkpoint_candidate": "", "watched_skipped": 0}
        pagination = self.config.get("pagination") or {}
        start = max(1, int(pagination.get("start_page", 1)))
        end = max(start, int(pagination.get("end_page", start)))
        signed = site_profile.is_enabled(self.config, page_url_in)
        # A borrowed first listing is consumed exactly once at the initial
        # render; the caller's verified session stays open through the flow.
        first_page = self._borrowed_first_page
        self._borrowed_first_page = None

        async with _session_scope(self.config, self.log, self.session_cls,
                                  self._borrowed_session) as session:
            if signed:
                # A signed job never logs a raw URL: query, fragment,
                # credentials or a tokenized path never ride along.
                self.log(f"Reading: {site_profile.log_safe_url(page_url_in)}")
            else:
                self.log(f"Reading: {page_url_in}")
            try:
                first = (first_page if first_page is not None
                         else await session.render(page_url_in))
            except SignInWallError:
                if not signed:
                    raise
                self._stop_for_sign_in_wall(results)
                return results
            if signed and is_sign_in_wall(first):
                # Before listing analysis: a confirmed wall is not a site we
                # "could not understand", and it never downloads anything.
                self._stop_for_sign_in_wall(results)
                return results
            if not first.success:
                if signed:
                    # Render error text can embed the tokenized URL.
                    self.log("ERROR loading page: details withheld")
                else:
                    self.log(f"ERROR loading page: {first.error}")
                return results
            model = analyze_site(first, self.config)
            if not model.confident:
                self.log("Could not understand this site — downloading nothing.")
                return results

            extra = {"on_percent": self._on_percent} if self.on_progress else {}
            resolver = self.resolver_cls(session, self.config, self.log, NameAllocator(),
                                         **extra)
            try:
                current = await self._reach(session, model, page_url_in, first, 1, start)
            except SignInWallError:
                if not signed:
                    raise
                self._stop_for_sign_in_wall(results)
                return results
            if current is None:
                if self._stop:
                    self.log(f"Stopped by user before page {start}")
                else:
                    self.log(f"ERROR: Could not reach page {start} — downloading nothing.")
                return results
            if signed and is_sign_in_wall(current):
                self._stop_for_sign_in_wall(results)
                return results
            if start != end:
                self.log(f"Pagination enabled: pages {start} to {end}")

            # Every video seen so far this run, so none is downloaded twice. When
            # the range starts after page 1, page 1's videos count as seen: a
            # wrong page template that serves page 1 again then downloads nothing.
            seen = set()
            if start > 1:
                seen.update(c.detail_url for c in read_cards(first, model, 1))
            previous_first = ""
            newest = None  # page 1's first video, the title point candidate
            for n in range(start, end + 1):
                if self._stop:
                    self.log(f"Stopped by user at page {n}")
                    break
                cards = read_cards(current, model, n)
                fresh = [c for c in cards if c.detail_url not in seen]
                if cards and not fresh:
                    self.log(f"Page {n} repeats page {max(1, n - 1)} — stopping.")
                    break
                if len(fresh) < len(cards):
                    self.log(f"Skipping {len(cards) - len(fresh)} video(s) already "
                             "seen on an earlier page.")
                seen.update(c.detail_url for c in fresh)
                # Watched cards stay found and seen, but only eligible ones
                # are download work: stop remainders, video markers, delays,
                # failures and records cover real work only.
                eligible = [c for c in fresh if not c.watched]
                watched_now = len(fresh) - len(eligible)
                results["videos_found"] += len(fresh)
                if watched_now:
                    results["watched_skipped"] += watched_now
                    self.log(f"Skipping {watched_now} watched video(s) on this page.")
                if n == 1 and eligible:
                    newest = eligible[0]
                self.log(f"\n{'=' * 50}\nPAGE {n} of {end}\n{'=' * 50}")
                if not fresh:
                    self.log("No video links found on this page.")
                else:
                    # A page of only watched cards still shows (and advances
                    # the page counter) with an empty video list.
                    self._emit({"kind": "page", "page": n, "pages_total": end,
                                "videos": [{"id": (c.page, c.position),
                                            "title": c.text or f"Video {c.position}"}
                                           for c in eligible],
                                "watched": watched_now})
                    await self._download_page(resolver, eligible, results, signed)
                if results.get("signin_required"):
                    return results
                results["pages_processed"] += 1
                previous_first = cards[0].detail_url if cards else previous_first
                if self._stop or n == end:
                    break
                await asyncio.sleep(pagination.get("delay_between_pages", 0) / 1000)
                try:
                    current = await self._reach(session, model, page_url_in, current, n, n + 1,
                                                previous_first)
                except SignInWallError:
                    if not signed:
                        raise
                    self._stop_for_sign_in_wall(results)
                    return results
                if current is None:
                    if self._stop:
                        self.log(f"Stopped by user at page {n + 1}")
                    else:
                        self.log(f"Could not reach page {n + 1}. Stopping pagination.")
                    break
                if signed and is_sign_in_wall(current):
                    self._stop_for_sign_in_wall(results)
                    return results

        # Like Download up to title, the title point only moves after a complete
        # run: from page 1 (else it could move backwards), not stopped, and with
        # every video downloaded, so nothing newer than it is left behind.
        # A confirmed sign-in wall always blocks it.
        if (newest is not None and not self._stop and not results["failed"]
                and not results["skipped"] and not results.get("signin_required")
                and newest.detail_url in results["downloaded"]):
            results["checkpoint_candidate"] = newest.text
        self._summary(results)
        return results

    async def _reach(self, session, model: SiteModel, base: str, page: PageResult,
                     at: int, target: int, first_url: str = "") -> Optional[PageResult]:
        """The listing page ``target``, starting from page ``at``; None if unreachable."""
        if target == at:
            return page
        if model.pagination == "template":
            url = page_url(base, target, model.template)
            result = await session.render(url)
            return result if result.success else None
        if model.pagination == "click":
            for n in range(at + 1, target + 1):
                if self._stop:
                    return None
                if not first_url:
                    cards = read_cards(page, model, n - 1)
                    first_url = cards[0].detail_url if cards else ""
                page = await session.click_next(n, first_url)
                if page is None:
                    return None
                first_url = ""
            return page
        return None

    async def _download_page(self, resolver, cards: List[Card], results: dict,
                             signed: bool = False) -> None:
        # videos_found is counted by the caller: every fresh card is found,
        # even one this run skips as already watched.
        if not cards:
            return
        delay = self.config.get("timeout_between_videos", 3000) / 1000
        for i, card in enumerate(cards):
            if self._stop:
                remaining = [c.detail_url for c in cards[i:]]
                self.log(f"Stopped by user at video {i + 1}/{len(cards)}")
                results["skipped"].extend(remaining)
                for c in cards[i:]:
                    self._video(c, "skipped")
                return
            self.log(f"\n--- Video {i + 1}/{len(cards)} ---")
            if signed:
                # A signed card URL can carry tokens: the origin says enough.
                self.log(f"URL: {site_profile.log_safe_url(card.detail_url)}")
            else:
                self.log(f"URL: {card.detail_url}")
            self._current_id = (card.page, card.position)
            self._video(card, "active")
            try:
                outcome = await resolver.fetch(card)
            except SignInWallError:
                # A confirmed wall (detected on a signed page, or yt-dlp
                # naming the account requirement itself) is not one failed
                # video: the run ends with its guidance, nothing
                # else downloads and the checkpoint stays where it was.
                self._stop_for_sign_in_wall(results)
                return
            except Exception as exc:  # noqa: BLE001 - one video must not end the run
                if signed:
                    # Exception text can embed the tokenized card URL.
                    self.log("  ERROR: this video could not be processed")
                else:
                    self.log(f"  ERROR: {exc}")
                outcome = None
            if outcome is not None and outcome.ok:
                results["downloaded"].append(card.detail_url)
                results["downloads"].append({"filename": outcome.filename,
                                             "card_text": card.text})
                self._video(card, "done")
                self.log("  ✓ Download triggered successfully")
            else:
                results["failed"].append(card.detail_url)
                self._video(card, "failed")
                self.log("  ✗ Failed to download")
            if i < len(cards) - 1 and not self._stop and delay:
                if self.on_progress is None:
                    self.log(f"  Waiting {delay}s before next video...")
                await asyncio.sleep(delay)

    def _video(self, card: Card, state: str) -> None:
        self._emit({"kind": "video", "id": (card.page, card.position), "state": state})

    def _summary(self, results: dict) -> None:
        self.log(f"\n{'=' * 50}")
        self.log("FINAL SUMMARY:")
        self.log(f"  Pages processed: {results['pages_processed']}")
        self.log(f"  Total found:     {results['videos_found']}")
        self.log(f"  Downloaded:      {len(results['downloaded'])}")
        self.log(f"  Failed:          {len(results['failed'])}")
        self.log(f"  Skipped:         {len(results['skipped'])}")
        self.log(f"  Watched skipped: {results['watched_skipped']}")
        self.log(f"{'=' * 50}")
