"""Orchestrator - coordinates the full download flow for all videos on a page."""

import asyncio
from typing import List, Optional
from playwright.async_api import Page

from browser import BrowserManager
from discoverer import VideoDiscoverer
from downloader import YtDlpDownloader
from player import VideoPlayer
from network_monitor import NetworkMonitor
from paginator import Paginator
from config import get_site_profile
from auto_profiler import AutoProfiler


class DownloadOrchestrator:
    """Orchestrates the full video download flow:
    1. Discover video links on a page
    2. For each video: open tab → play → IDM download → close tab
    3. Sequential processing with fallback to network capture + IDM CLI
    """

    def __init__(self, config: dict, browser_manager: BrowserManager, log_callback=None):
        self.config = config
        self.browser = browser_manager
        self.log = log_callback or print
        self._stop_requested = False
        self._current_status = "idle"
        self._progress = {"total": 0, "completed": 0, "failed": 0, "skipped": 0}

    def request_stop(self):
        """Signal the orchestrator to stop after current video."""
        self._stop_requested = True
        self.log("Stop requested - will finish current video then stop")

    @property
    def status(self) -> str:
        return self._current_status

    @property
    def progress(self) -> dict:
        return self._progress.copy()

    async def run(self, page_url: str) -> dict:
        """Run the full download flow for all videos found on page_url.
        
        If pagination is enabled, processes multiple pages sequentially.
        Returns a summary dict with results.
        """
        self._stop_requested = False
        self._current_status = "discovering"
        self._progress = {"total": 0, "completed": 0, "failed": 0, "skipped": 0}

        results = {
            "page_url": page_url,
            "videos_found": 0,
            "downloaded": [],
            "failed": [],
            "skipped": [],
            "pages_processed": 0,
        }

        # Step 1: Navigate to the page with video list
        self.log(f"Navigating to: {page_url}")
        main_page = await self.browser.new_page()
        if not await self._goto_with_retry(main_page, page_url):
            await main_page.close()
            return results

        # Scroll to bottom so lazy-loaded cards and pagination render fully
        await self._scroll_to_bottom(main_page)

        # Auto-profile: for sites not covered by a specific profile, derive one
        # on the fly so discovery/pagination understand the page. Fail-closed:
        # if a profile can't be confidently derived, download nothing. Sites
        # with a known specific profile (e.g. example-site) skip this entirely.
        profiler = AutoProfiler(self.config, self.log)
        if not await profiler.ensure_profile(page_url):
            self.log("Could not derive a profile for this site — "
                     "downloading nothing.")
            await main_page.close()
            self._current_status = "done"
            return results

        # Determine pagination range
        paginator = Paginator(self.config, self.log)
        if paginator.is_enabled():
            start_page, end_page = paginator.get_page_range()
            self.log(f"Pagination enabled: pages {start_page} to {end_page}")

            # Navigate to start page if > 1
            if start_page > 1:
                success = await paginator.navigate_to_start_page(main_page, page_url)
                if not success:
                    self.log("ERROR: Could not navigate to start page")
                    await main_page.close()
                    return results

            # Process each page
            for page_num in range(start_page, end_page + 1):
                if self._stop_requested:
                    self.log(f"Stopped by user at page {page_num}")
                    break

                self.log(f"\n{'='*50}")
                self.log(f"PAGE {page_num} of {end_page}")
                self.log(f"{'='*50}")

                # Discover and download videos on current page
                page_results = await self._process_current_page(main_page, page_url)
                results["videos_found"] += page_results["found"]
                results["downloaded"].extend(page_results["downloaded"])
                results["failed"].extend(page_results["failed"])
                results["skipped"].extend(page_results["skipped"])
                results["pages_processed"] += 1

                if self._stop_requested:
                    break

                # Navigate to next page (unless this is the last page)
                if page_num < end_page:
                    next_page = page_num + 1
                    nav_success = await paginator.navigate_to_page(main_page, page_url, next_page)
                    if not nav_success:
                        self.log(f"Could not navigate to page {next_page}. Stopping pagination.")
                        break
                    # Scroll to bottom so pagination bar and all cards are visible
                    await self._scroll_to_bottom(main_page)
        else:
            # No pagination — single page mode (original behavior)
            page_results = await self._process_current_page(main_page, page_url)
            results["videos_found"] = page_results["found"]
            results["downloaded"] = page_results["downloaded"]
            results["failed"] = page_results["failed"]
            results["skipped"] = page_results["skipped"]
            results["pages_processed"] = 1

        # Cleanup
        await main_page.close()
        self._current_status = "done"

        # Summary
        self.log(f"\n{'='*50}")
        self.log(f"FINAL SUMMARY:")
        self.log(f"  Pages processed: {results['pages_processed']}")
        self.log(f"  Total found:     {results['videos_found']}")
        self.log(f"  Downloaded:      {len(results['downloaded'])}")
        self.log(f"  Failed:          {len(results['failed'])}")
        self.log(f"  Skipped:         {len(results['skipped'])}")
        self.log(f"{'='*50}")

        return results

    async def _process_current_page(self, main_page, page_url: str) -> dict:
        """Discover and download all videos on the current page.
        
        Returns dict with found, downloaded, failed, skipped counts.
        """
        page_results = {"found": 0, "downloaded": [], "failed": [], "skipped": []}

        # Discover video links on current page
        self.log("Discovering video links on current page...")
        discoverer = VideoDiscoverer(self.config, self.log)
        video_links = await discoverer.discover_video_links(main_page, page_url)

        page_results["found"] = len(video_links)
        self._progress["total"] += len(video_links)
        self.log(f"Found {len(video_links)} video links on this page")

        if not video_links:
            self.log("No video links found on this page.")
            return page_results

        # Process each video sequentially
        self._current_status = "downloading"
        for i, video_url in enumerate(video_links):
            if self._stop_requested:
                self.log(f"Stopped by user at video {i+1}/{len(video_links)}")
                remaining = video_links[i:]
                page_results["skipped"] = remaining
                self._progress["skipped"] += len(remaining)
                break

            self.log(f"\n--- Video {i+1}/{len(video_links)} ---")
            self.log(f"URL: {video_url}")

            success = await self._process_single_video(video_url)

            if success:
                page_results["downloaded"].append(video_url)
                self._progress["completed"] += 1
                self.log(f"  ✓ Download triggered successfully")
            else:
                page_results["failed"].append(video_url)
                self._progress["failed"] += 1
                self.log(f"  ✗ Failed to download")

            # Delay between videos
            delay = self.config.get("timeout_between_videos", 3000) / 1000
            if i < len(video_links) - 1 and not self._stop_requested:
                self.log(f"  Waiting {delay}s before next video...")
                await asyncio.sleep(delay)

        return page_results

    async def _process_single_video(self, video_url: str) -> bool:
        """Process a single video URL.

        Primary path: yt-dlp is tried directly on the page URL.  No browser
        tab is opened when yt-dlp has a native extractor for the site
        (YouTube, Vimeo, etc.).

        Fallback path (used for sites like example-site.com):
          1. Open a browser tab and load the detail page.
          2. Look for a direct <a href=...mp4> download link on the page.
          3. If not found, trigger video playback and capture the stream URL
             from network traffic.
          4. Hand the resolved direct URL to yt-dlp (with headers/cookies
             captured from the browser session).
        """
        downloader = YtDlpDownloader(self.config, self.log)

        # ---- Primary path ----
        if downloader.is_likely_supported(video_url):
            self.log("  yt-dlp: native extractor available — downloading directly...")
            return await downloader.download(video_url)

        # ---- Browser fallback ----
        self.log(f"  No native extractor — opening browser tab: {video_url}")
        video_page = None
        try:
            video_page = await self.browser.new_page()
            network = NetworkMonitor(self.config, self.log)
            network.start_monitoring(video_page)

            try:
                await video_page.goto(
                    video_url,
                    wait_until="domcontentloaded",
                    timeout=self.config.get("timeout_page_load", 60000),
                )
            except Exception as e:
                if "timeout" in str(e).lower():
                    self.log(f"  Page load timed out, retrying once: {video_url}")
                    try:
                        await video_page.goto(
                            video_url,
                            wait_until="domcontentloaded",
                            timeout=self.config.get("timeout_page_load", 60000),
                        )
                    except Exception as e2:
                        self.log(f"  ERROR loading video page after retry: {e2}")
                        network.stop_monitoring(video_page)
                        return False
                else:
                    self.log(f"  ERROR loading video page: {e}")
                    network.stop_monitoring(video_page)
                    return False

            await asyncio.sleep(2)

            # Strategy 1: find a direct video link on the page
            direct_url = await self._extract_direct_video_link(video_page, video_url)
            if direct_url:
                network.stop_monitoring(video_page)
                self.log(f"  Direct link found: {direct_url[:80]}")
                cookies = await network.export_cookies(self.browser.context, video_url)
                return await downloader.download(direct_url, cookies=cookies)

            # Strategy 2: trigger playback and capture stream URL
            self.log("  No direct link — triggering playback to capture stream URL...")
            player = VideoPlayer(self.config, self.log)
            await player.wait_for_video_ready(
                video_page,
                timeout_ms=self.config.get("timeout_video_play", 5000),
            )
            await player.trigger_play(video_page, video_url)
            await asyncio.sleep(3)

            network.stop_monitoring(video_page)
            best_video = network.get_best_video_url()
            if best_video:
                self.log(f"  Captured stream: {best_video['url'][:80]}")
                cookies = await network.export_cookies(self.browser.context, video_url)
                return await downloader.download(
                    best_video["url"],
                    extra_headers=best_video.get("request_headers"),
                    cookies=cookies,
                )

            self.log("  No video URL found via any method")
            return False

        except Exception as e:
            self.log(f"  ERROR: {e}")
            return False
        finally:
            if video_page:
                try:
                    await video_page.close()
                except Exception:
                    pass

    async def _extract_direct_video_link(
        self, page: Page, page_url: str
    ) -> Optional[str]:
        """Look for a direct video download URL on the page.

        Checks, in order:
        1. A site-profile-configured CSS selector (``direct_link_selector``).
        2. Any <a href> pointing to a file with a video extension.
        """
        profile = get_site_profile(self.config, page_url)
        selector = profile.get("direct_link_selector", "")

        if selector:
            try:
                el = await page.query_selector(selector)
                if el:
                    href = await el.get_attribute("href")
                    if href and href.startswith("http"):
                        return href
            except Exception:
                pass

        # Generic fallback: any <a> whose href contains a video extension
        try:
            found = await page.evaluate("""
                () => {
                    const exts = ['.mp4', '.webm', '.mkv', '.avi', '.flv', '.mov'];
                    for (const a of document.querySelectorAll('a[href]')) {
                        const href = a.href.toLowerCase();
                        if (exts.some(ext => href.includes(ext))) {
                            return a.href;
                        }
                    }
                    return null;
                }
            """)
            if found:
                return found
        except Exception:
            pass

        return None

    async def _goto_with_retry(self, page: Page, url: str) -> bool:
        """Navigate to url with one automatic retry on timeout.

        Returns True on success, False if both attempts fail.
        """
        timeout = self.config.get("timeout_page_load", 60000)
        for attempt in (1, 2):
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
                await asyncio.sleep(2)
                return True
            except Exception as e:
                if attempt == 1 and "timeout" in str(e).lower():
                    self.log(f"  Page load timed out, retrying: {url}")
                else:
                    self.log(f"  ERROR: Failed to load page: {e}")
                    return False
        return False

    async def _scroll_to_bottom(self, page: Page) -> None:
        """Scroll the page to the bottom in steps so lazy-loaded content renders.

        Driven from Python so each step gets a real async sleep before the
        next height check — avoiding the race where JS measures scrollHeight
        before the browser has painted new content.
        """
        try:
            prev_height = -1
            for _ in range(40):  # max 40 steps (~20 s at 500 ms each)
                await page.evaluate(
                    "window.scrollTo(0, Math.max("
                    "document.body.scrollHeight,"
                    "document.documentElement.scrollHeight))"
                )
                await asyncio.sleep(0.5)
                height = await page.evaluate(
                    "Math.max(document.body.scrollHeight,"
                    "document.documentElement.scrollHeight)"
                )
                if height == prev_height:
                    break
                prev_height = height
            # Scroll back to top so the page looks normal before discovery
            await page.evaluate("window.scrollTo(0, 0)")
            await asyncio.sleep(0.5)
        except Exception:
            pass
