"""Orchestrator - coordinates the full download flow for all videos on a page."""

import asyncio
from typing import List, Optional, Callable
from playwright.async_api import Page

from browser import BrowserManager
from discoverer import VideoDiscoverer
from player import VideoPlayer
from idm_interactor import IDMInteractor
from network_monitor import NetworkMonitor
from paginator import Paginator
from config import get_site_profile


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
        try:
            await main_page.goto(
                page_url,
                wait_until="domcontentloaded",
                timeout=self.config.get("timeout_page_load", 30000)
            )
        except Exception as e:
            self.log(f"ERROR: Failed to load page: {e}")
            await main_page.close()
            return results

        # Wait for page to fully render
        await asyncio.sleep(3)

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
                    # Wait for new page content to load
                    await asyncio.sleep(2)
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
        """Process a single video: open tab → play → IDM download → close tab.
        
        Returns True if download was triggered successfully.
        """
        video_page = None
        try:
            # Open video in new tab
            video_page = await self.browser.new_page()

            # Start network monitoring as fallback
            network = NetworkMonitor(self.config, self.log)
            network.start_monitoring(video_page)

            # Navigate to video page
            try:
                await video_page.goto(
                    video_url,
                    wait_until="domcontentloaded",
                    timeout=self.config.get("timeout_page_load", 30000)
                )
            except Exception as e:
                self.log(f"  ERROR loading video page: {e}")
                network.stop_monitoring(video_page)
                return False

            # Wait for page to settle
            await asyncio.sleep(2)

            # Trigger video playback
            player = VideoPlayer(self.config, self.log)
            self.log("  Waiting for video element...")
            await player.wait_for_video_ready(
                video_page,
                timeout_ms=self.config.get("timeout_video_play", 5000)
            )

            self.log("  Triggering video playback...")
            play_success = await player.trigger_play(video_page, video_url)

            if not play_success:
                self.log("  WARNING: Could not confirm video is playing")
                # Continue anyway - IDM might still detect it

            # Wait a moment for IDM to detect the video stream
            await asyncio.sleep(2)

            # Try IDM panel interaction (primary method)
            interactor = IDMInteractor(self.config, self.log)
            self.log("  Looking for IDM download panel...")
            idm_success = await interactor.find_and_download(video_page)

            if idm_success:
                network.stop_monitoring(video_page)
                # Wait for download to initiate before closing
                await asyncio.sleep(2)
                return True

            # Fallback: Use captured network URLs with IDM CLI
            self.log("  IDM panel method failed, trying network capture fallback...")
            network.stop_monitoring(video_page)

            best_video = network.get_best_video_url()
            if best_video:
                self.log(f"  Using network capture fallback: {best_video['url'][:60]}...")
                filename = self._generate_filename(video_url, best_video)
                cli_success = network.download_with_idm_cli(best_video, filename)
                return cli_success
            else:
                self.log("  No video URLs captured from network either")
                return False

        except Exception as e:
            self.log(f"  ERROR processing video: {e}")
            return False
        finally:
            # Close the video tab
            if video_page:
                try:
                    await video_page.close()
                except Exception:
                    pass

    def _generate_filename(self, page_url: str, video_info: dict) -> str:
        """Generate a filename for the downloaded video."""
        from urllib.parse import urlparse, parse_qs
        import hashlib

        parsed = urlparse(page_url)
        path_parts = [p for p in parsed.path.split("/") if p]

        # Try to get a meaningful name from URL
        if path_parts:
            name = path_parts[-1]
            # Remove common suffixes
            for suffix in [".html", ".htm", ".php", ".asp"]:
                name = name.replace(suffix, "")
        else:
            # Use hash of URL as filename
            name = hashlib.md5(page_url.encode()).hexdigest()[:12]

        # Determine extension from content type
        content_type = video_info.get("content_type", "")
        if "mp4" in content_type:
            ext = ".mp4"
        elif "webm" in content_type:
            ext = ".webm"
        else:
            ext = ".mp4"  # Default

        # Add resolution if known
        resolution = video_info.get("resolution", "")
        if resolution:
            name = f"{name}_{resolution}"

        return f"{name}{ext}"
