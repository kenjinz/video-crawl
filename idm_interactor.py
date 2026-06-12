"""IDM panel interaction - detects IDM's injected download panel and selects highest resolution."""

import asyncio
import re
from typing import Optional, Dict, List, Tuple
from playwright.async_api import Page, Frame

import idm_detect


class IDMInteractor:
    """Interacts with IDM's injected download panel to select highest resolution and download."""

    RESOLUTION_PATTERN = re.compile(r'(\d{3,4})p', re.IGNORECASE)
    FILESIZE_PATTERN = re.compile(r'(\d+(?:\.\d+)?)\s*(KB|MB|GB)', re.IGNORECASE)

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print
        self._selectors = config.get("idm_selectors", {})
        self._panel_frame: Optional[Frame] = None
        self._panel_markers: List[Dict] = []

    async def find_and_download(self, page: Page) -> bool:
        """Find IDM panel on page and trigger download at highest resolution.

        Returns True if download was triggered, False otherwise.
        """
        timeout_ms = self.config.get("timeout_idm_panel", 8000)

        # Wait for IDM panel to appear (scans all frames)
        panel_found = await self._wait_for_idm_panel(page, timeout_ms)
        if not panel_found:
            self.log("  IDM panel not detected")
            return False

        # Try to find resolution options and select highest
        selected = await self._select_highest_resolution(page)
        if selected:
            self.log(f"  Selected highest resolution: {selected}")
            return True

        # If no resolution selection needed, just click download button
        clicked = await self._click_download_button(page)
        if clicked:
            self.log("  Clicked IDM download button (no resolution selection)")
            return True

        self.log("  Could not interact with IDM panel")
        return False

    async def _wait_for_idm_panel(self, page: Page, timeout_ms: int) -> bool:
        """Wait for IDM panel to appear in any frame (main page or extension iframe)."""
        # Lock scrolling FIRST - IDM hides the panel on any scroll event.
        await idm_detect.freeze_scroll(page, log=self.log)
        # Continuous watchdog: re-lock every 500 ms to cover late-spawned iframes
        # and any reassignment of scroll APIs by player JS while we wait.
        watchdog = asyncio.create_task(idm_detect.lock_scroll_continuously(page))
        try:
            # Give the detector at least 8s regardless of configured idm_panel timeout,
            # because IDM injects only after the video stream starts flowing.
            effective = max(timeout_ms, 8000)
            result = await idm_detect.wait_for_panel(
                page, timeout_ms=effective, poll_interval_ms=500, log=self.log
            )
            if not result:
                return False
            self._panel_frame, self._panel_markers = result
            self.log(f"  IDM panel found in frame: {self._panel_frame.url[:80]}")
            return True
        finally:
            watchdog.cancel()
            try:
                await watchdog
            except (asyncio.CancelledError, Exception):
                pass

    async def _dynamic_detect_panel(self, page: Page, timeout_ms: int) -> bool:
        """Legacy main-frame poller, kept as a last-resort fallback."""
        poll_interval = 500
        elapsed = 0
        while elapsed < timeout_ms:
            found = await page.evaluate("""
                () => {
                    const allElements = document.querySelectorAll('*');
                    for (const el of allElements) {
                        const cls = (el.className || '').toString().toLowerCase();
                        const id = (el.id || '').toLowerCase();
                        const rect = el.getBoundingClientRect();
                        if (rect.width === 0 || rect.height === 0) continue;
                        if (cls.includes('idm') || id.includes('idm')) return true;
                    }
                    return false;
                }
            """)
            if found:
                return True
            await asyncio.sleep(poll_interval / 1000)
            elapsed += poll_interval
        return False

    async def _select_highest_resolution(self, page: Page) -> Optional[str]:
        """Find resolution options inside the panel frame and click the highest one."""
        frame = self._panel_frame or page.main_frame
        try:
            resolution_elements = await frame.evaluate(r"""
                () => {
                    const results = [];
                    const els = document.querySelectorAll('*');
                    for (const el of els) {
                        const text = (el.textContent || '').trim();
                        const rect = el.getBoundingClientRect();
                        if (rect.width === 0 || rect.height === 0) continue;
                        if (text.length > 200) continue;
                        const m = text.match(/(\d{3,4})p/i);
                        if (!m) continue;
                        if (el.children.length > 5) continue;
                        results.push({
                            resolution: parseInt(m[1]),
                            resolutionText: m[0],
                            text: text.substring(0, 100),
                            tag: el.tagName.toLowerCase(),
                            id: el.id || '',
                            className: (el.className && el.className.toString) ? el.className.toString() : '',
                        });
                    }
                    return results;
                }
            """)
        except Exception:
            resolution_elements = []

        if not resolution_elements:
            self.log("  No resolution options visible (panel may be single-quality)")
            return None

        resolution_elements.sort(key=lambda x: x["resolution"], reverse=True)
        self.log(f"  Found {len(resolution_elements)} resolution options:")
        for item in resolution_elements[:5]:
            self.log(f"    {item['resolutionText']} - {item['text']}")

        highest = resolution_elements[0]
        self.log(f"  Clicking highest: {highest['resolutionText']}")
        selector = self._selector_for(highest)
        try:
            await frame.locator(selector).first.click(timeout=3000)
            await asyncio.sleep(1)
            return highest["resolutionText"]
        except Exception as e:
            self.log(f"  Error clicking resolution via selector ({selector}): {e}")
            return None

    async def _click_download_button(self, page: Page) -> bool:
        """Click the 'Download this video' button inside the panel frame."""
        frame = self._panel_frame or page.main_frame

        # 1. Try the marker we already found
        if self._panel_markers:
            button_marker = idm_detect.best_panel_button(self._panel_markers)
            if button_marker:
                selector = self._selector_for(button_marker)
                try:
                    await frame.locator(selector).first.click(timeout=3000)
                    return True
                except Exception as e:
                    self.log(f"  Click via marker selector failed ({selector}): {e}")

        # 2. Try calibrated download_button selector
        btn_selector = self._selectors.get("download_button", "")
        if btn_selector and self._selectors.get("calibrated", False):
            try:
                locator = frame.locator(btn_selector).first
                if await locator.is_visible(timeout=2000):
                    await locator.click()
                    return True
            except Exception:
                pass

        # 3. Generic text-based click inside the frame
        try:
            clicked = await frame.evaluate(r"""
                () => {
                    const phrases = ['download this video', 'tải video này'];
                    const els = document.querySelectorAll('*');
                    for (const el of els) {
                        const txt = (el.textContent || '').toLowerCase().trim();
                        if (txt.length === 0 || txt.length > 80) continue;
                        if (!phrases.some(p => txt.includes(p))) continue;
                        const rect = el.getBoundingClientRect();
                        if (rect.width === 0 || rect.height === 0) continue;
                        el.click();
                        return true;
                    }
                    return false;
                }
            """)
            if clicked:
                return True
        except Exception:
            pass

        return False

    def _selector_for(self, marker: Dict) -> str:
        """Build a CSS selector from a marker descriptor (mirrors idm_detect.build_selector)."""
        return idm_detect.build_selector(marker)

    async def is_panel_visible(self, page: Page) -> bool:
        """Check if IDM panel is currently visible on the page."""
        panel_selector = self._selectors.get("panel_container", "")
        if panel_selector:
            try:
                locator = page.locator(panel_selector).first
                return await locator.is_visible(timeout=1000)
            except Exception:
                pass

        # Quick check for IDM-like elements
        return await page.evaluate("""
            () => {
                const allElements = document.querySelectorAll('*');
                for (const el of allElements) {
                    const cls = (el.className || '').toString().toLowerCase();
                    const id = (el.id || '').toLowerCase();
                    if (cls.includes('idm') || id.includes('idm')) {
                        const rect = el.getBoundingClientRect();
                        if (rect.width > 0 && rect.height > 0) return true;
                    }
                }
                return false;
            }
        """)
