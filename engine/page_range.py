"""Page range on the headless engine: every video on pages From..To.

Fail closed (spec G8): an unreadable site or an unreachable page From downloads
nothing; a later page that can't be reached ends the run with what it has.
"""

import asyncio
from typing import List, Optional

from analyzer.crawl import PageResult
from engine.naming import NameAllocator
from engine.reader import Card, SiteModel, analyze_site, page_url, read_cards
from engine.resolver import VideoResolver
from engine.session import EngineSession


class PageRangeRun:
    """One Page range run. ``request_stop`` finishes the current video, then stops."""

    def __init__(self, config: dict, log, session_cls=EngineSession,
                 resolver_cls=VideoResolver):
        self.config = config
        self.log = log
        self.session_cls = session_cls
        self.resolver_cls = resolver_cls
        self._stop = False

    def request_stop(self) -> None:
        self._stop = True
        self.log("Stop requested - will finish current video then stop")

    async def run(self, page_url_in: str) -> dict:
        results = {"page_url": page_url_in, "videos_found": 0, "downloaded": [],
                   "failed": [], "skipped": [], "pages_processed": 0, "downloads": [],
                   "checkpoint_candidate": ""}
        pagination = self.config.get("pagination") or {}
        start = max(1, int(pagination.get("start_page", 1)))
        end = max(start, int(pagination.get("end_page", start)))

        async with self.session_cls(self.config, self.log) as session:
            self.log(f"Reading: {page_url_in}")
            first = await session.render(page_url_in)
            if not first.success:
                self.log(f"ERROR loading page: {first.error}")
                return results
            model = analyze_site(first, self.config)
            if not model.confident:
                self.log("Could not understand this site — downloading nothing.")
                return results

            resolver = self.resolver_cls(session, self.config, self.log, NameAllocator())
            current = await self._reach(session, model, page_url_in, first, 1, start)
            if current is None:
                if self._stop:
                    self.log(f"Stopped by user before page {start}")
                else:
                    self.log(f"ERROR: Could not reach page {start} — downloading nothing.")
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
                if n == 1 and fresh:
                    newest = fresh[0]
                self.log(f"\n{'=' * 50}\nPAGE {n} of {end}\n{'=' * 50}")
                await self._download_page(resolver, fresh, results)
                results["pages_processed"] += 1
                previous_first = cards[0].detail_url if cards else previous_first
                if self._stop or n == end:
                    break
                await asyncio.sleep(pagination.get("delay_between_pages", 0) / 1000)
                current = await self._reach(session, model, page_url_in, current, n, n + 1,
                                            previous_first)
                if current is None:
                    if self._stop:
                        self.log(f"Stopped by user at page {n + 1}")
                    else:
                        self.log(f"Could not reach page {n + 1}. Stopping pagination.")
                    break

        # Like Download up to title, the title point only moves after a complete
        # run: from page 1 (else it could move backwards), not stopped, and with
        # every video downloaded, so nothing newer than it is left behind.
        if (newest is not None and not self._stop and not results["failed"]
                and not results["skipped"] and newest.detail_url in results["downloaded"]):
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

    async def _download_page(self, resolver, cards: List[Card], results: dict) -> None:
        results["videos_found"] += len(cards)
        if not cards:
            self.log("No video links found on this page.")
            return
        delay = self.config.get("timeout_between_videos", 3000) / 1000
        for i, card in enumerate(cards):
            if self._stop:
                remaining = [c.detail_url for c in cards[i:]]
                self.log(f"Stopped by user at video {i + 1}/{len(cards)}")
                results["skipped"].extend(remaining)
                return
            self.log(f"\n--- Video {i + 1}/{len(cards)} ---")
            self.log(f"URL: {card.detail_url}")
            try:
                outcome = await resolver.fetch(card)
            except Exception as exc:  # noqa: BLE001 - one video must not end the run
                self.log(f"  ERROR: {exc}")
                outcome = None
            if outcome is not None and outcome.ok:
                results["downloaded"].append(card.detail_url)
                results["downloads"].append({"filename": outcome.filename,
                                             "card_text": card.text})
                self.log("  ✓ Download triggered successfully")
            else:
                results["failed"].append(card.detail_url)
                self.log("  ✗ Failed to download")
            if i < len(cards) - 1 and not self._stop and delay:
                self.log(f"  Waiting {delay}s before next video...")
                await asyncio.sleep(delay)

    def _summary(self, results: dict) -> None:
        self.log(f"\n{'=' * 50}")
        self.log("FINAL SUMMARY:")
        self.log(f"  Pages processed: {results['pages_processed']}")
        self.log(f"  Total found:     {results['videos_found']}")
        self.log(f"  Downloaded:      {len(results['downloaded'])}")
        self.log(f"  Failed:          {len(results['failed'])}")
        self.log(f"  Skipped:         {len(results['skipped'])}")
        self.log(f"{'=' * 50}")
