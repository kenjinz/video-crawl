"""Video playback trigger - multi-strategy approach to make video play."""

import asyncio
from typing import Optional
from playwright.async_api import Page

from config import get_site_profile


class VideoPlayer:
    """Triggers video playback using multiple strategies to activate IDM detection."""

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print

    async def trigger_play(self, page: Page, page_url: str) -> bool:
        """Try multiple strategies to start video playback.
        
        Returns True if video appears to be playing, False otherwise.
        """
        profile = get_site_profile(self.config, page_url)
        play_selectors = profile.get("play_button_selectors", [])

        # Add default selectors as fallback
        default_selectors = [
            "video",
            "[aria-label*='Play' i]",
            ".ytp-play-button",
            ".vjs-big-play-button",
            ".play-button",
            ".btn-play",
            "button[title*='Play' i]",
            ".plyr__control--overlaid",
        ]

        # Merge: site-specific first, then defaults
        all_selectors = list(play_selectors)
        for s in default_selectors:
            if s not in all_selectors:
                all_selectors.append(s)

        # Strategy 1: Direct JS play() call on video element
        if await self._try_js_play(page):
            self.log("  Video started via JS play()")
            return True

        # Strategy 2: Click using site-specific and common selectors
        for selector in all_selectors:
            if await self._try_click_selector(page, selector):
                self.log(f"  Video started via click: {selector}")
                # Wait a moment for video to actually start
                await asyncio.sleep(1)
                return True

        # Strategy 3: Click center of video container
        if await self._try_click_video_center(page):
            self.log("  Video started via center click")
            return True

        # Strategy 4: Click any large overlay button
        if await self._try_click_overlay_button(page):
            self.log("  Video started via overlay button click")
            return True

        self.log("  WARNING: Could not trigger video playback with any strategy")
        return False

    async def _try_js_play(self, page: Page) -> bool:
        """Try to play video via JavaScript."""
        try:
            result = await page.evaluate("""
                () => {
                    const video = document.querySelector('video');
                    if (video) {
                        video.muted = true;  // Mute to avoid autoplay restrictions
                        const playPromise = video.play();
                        if (playPromise) {
                            playPromise.catch(() => {});
                        }
                        return true;
                    }
                    return false;
                }
            """)
            if result:
                await asyncio.sleep(1)
                # Verify video is actually playing
                is_playing = await page.evaluate("""
                    () => {
                        const video = document.querySelector('video');
                        return video && !video.paused && video.readyState >= 2;
                    }
                """)
                return is_playing
        except Exception:
            pass
        return False

    async def _try_click_selector(self, page: Page, selector: str) -> bool:
        """Try to click an element matching the selector."""
        try:
            locator = page.locator(selector).first
            if await locator.is_visible(timeout=2000):
                await locator.click(timeout=3000)
                return True
        except Exception:
            pass
        return False

    async def _try_click_video_center(self, page: Page) -> bool:
        """Click the center of the video element or its container."""
        try:
            # Try clicking the video element itself
            video = page.locator("video").first
            if await video.is_visible(timeout=2000):
                box = await video.bounding_box()
                if box:
                    center_x = box["x"] + box["width"] / 2
                    center_y = box["y"] + box["height"] / 2
                    await page.mouse.click(center_x, center_y)
                    await asyncio.sleep(1)
                    return True
        except Exception:
            pass

        # Try common video container selectors
        containers = [
            ".video-container", ".player-container", ".video-wrapper",
            "#player", ".video-player", "[class*='player']",
        ]
        for container_sel in containers:
            try:
                container = page.locator(container_sel).first
                if await container.is_visible(timeout=1000):
                    box = await container.bounding_box()
                    if box:
                        center_x = box["x"] + box["width"] / 2
                        center_y = box["y"] + box["height"] / 2
                        await page.mouse.click(center_x, center_y)
                        await asyncio.sleep(1)
                        return True
            except Exception:
                continue

        return False

    async def _try_click_overlay_button(self, page: Page) -> bool:
        """Find and click any large centered button that looks like a play overlay."""
        try:
            result = await page.evaluate("""
                () => {
                    // Look for large centered buttons/elements that might be play buttons
                    const candidates = document.querySelectorAll(
                        'button, [role="button"], .play, [class*="play"], svg'
                    );
                    for (const el of candidates) {
                        const rect = el.getBoundingClientRect();
                        // Must be visible and reasonably sized (play buttons are usually >30px)
                        if (rect.width > 30 && rect.height > 30 &&
                            rect.top > 0 && rect.left > 0 &&
                            window.getComputedStyle(el).display !== 'none' &&
                            window.getComputedStyle(el).visibility !== 'hidden') {
                            // Check if it's positioned over a video or dark area
                            const video = document.querySelector('video');
                            if (video) {
                                const videoRect = video.getBoundingClientRect();
                                // Is this element roughly centered over the video?
                                if (rect.left >= videoRect.left && rect.right <= videoRect.right &&
                                    rect.top >= videoRect.top && rect.bottom <= videoRect.bottom) {
                                    el.click();
                                    return true;
                                }
                            }
                        }
                    }
                    return false;
                }
            """)
            if result:
                await asyncio.sleep(1)
                return True
        except Exception:
            pass
        return False

    async def wait_for_video_ready(self, page: Page, timeout_ms: int = 5000) -> bool:
        """Wait until a video element is present and has loaded some data."""
        try:
            await page.wait_for_selector("video", timeout=timeout_ms)
            # Wait for video to have metadata loaded
            await page.evaluate("""
                (timeout) => {
                    return new Promise((resolve) => {
                        const video = document.querySelector('video');
                        if (!video) { resolve(false); return; }
                        if (video.readyState >= 1) { resolve(true); return; }
                        const timer = setTimeout(() => resolve(false), timeout);
                        video.addEventListener('loadedmetadata', () => {
                            clearTimeout(timer);
                            resolve(true);
                        }, { once: true });
                    });
                }
            """, timeout_ms)
            return True
        except Exception:
            return False
