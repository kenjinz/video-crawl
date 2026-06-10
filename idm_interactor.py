"""IDM panel interaction - detects IDM's injected download panel and selects highest resolution."""

import asyncio
import re
from typing import Optional, Dict, List, Tuple
from playwright.async_api import Page


class IDMInteractor:
    """Interacts with IDM's injected download panel to select highest resolution and download."""

    RESOLUTION_PATTERN = re.compile(r'(\d{3,4})p', re.IGNORECASE)
    FILESIZE_PATTERN = re.compile(r'(\d+(?:\.\d+)?)\s*(KB|MB|GB)', re.IGNORECASE)

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print
        self._selectors = config.get("idm_selectors", {})

    async def find_and_download(self, page: Page) -> bool:
        """Find IDM panel on page and trigger download at highest resolution.
        
        Returns True if download was triggered, False otherwise.
        """
        timeout_ms = self.config.get("timeout_idm_panel", 8000)

        # Wait for IDM panel to appear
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
        """Wait for IDM panel to appear in the DOM."""
        # If we have calibrated selectors, use them
        panel_selector = self._selectors.get("panel_container", "")
        if panel_selector and self._selectors.get("calibrated", False):
            try:
                await page.wait_for_selector(panel_selector, timeout=timeout_ms, state="visible")
                self.log("  IDM panel found via calibrated selector")
                return True
            except Exception:
                self.log("  Calibrated selector timed out, trying dynamic detection...")

        # Dynamic detection: look for newly appearing elements with IDM characteristics
        return await self._dynamic_detect_panel(page, timeout_ms)

    async def _dynamic_detect_panel(self, page: Page, timeout_ms: int) -> bool:
        """Dynamically detect IDM panel by polling for characteristic elements."""
        poll_interval = 500  # ms
        elapsed = 0

        while elapsed < timeout_ms:
            found = await page.evaluate("""
                () => {
                    // Look for elements that match IDM panel characteristics
                    const allElements = document.querySelectorAll('*');
                    for (const el of allElements) {
                        const text = (el.textContent || '').toLowerCase();
                        const cls = (el.className || '').toString().toLowerCase();
                        const id = (el.id || '').toLowerCase();
                        const rect = el.getBoundingClientRect();
                        
                        // Must be visible
                        if (rect.width === 0 || rect.height === 0) continue;
                        
                        // Check for IDM-like characteristics
                        const hasIdmKeyword = cls.includes('idm') || id.includes('idm') ||
                                             cls.includes('download') || id.includes('download');
                        const hasResolution = /\d{3,4}p/i.test(el.textContent || '');
                        const hasFileSize = /\d+(\.\d+)?\s*(MB|GB|KB)/i.test(el.textContent || '');
                        
                        // IDM panel typically has resolution text and/or download button
                        if (hasIdmKeyword || (hasResolution && hasFileSize)) {
                            return true;
                        }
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
        """Find resolution options and click the highest one.
        
        Returns the resolution string if successful (e.g., "1080p"), None otherwise.
        """
        # Use calibrated selector if available
        res_selector = self._selectors.get("resolution_items", "")

        # Find all elements containing resolution text
        resolution_elements = await page.evaluate("""
            (calibratedSelector) => {
                const results = [];
                
                // Strategy 1: Use calibrated selector
                let elements = [];
                if (calibratedSelector) {
                    try {
                        elements = Array.from(document.querySelectorAll(calibratedSelector));
                    } catch(e) {}
                }
                
                // Strategy 2: Find all elements with resolution text
                if (elements.length === 0) {
                    const allElements = document.querySelectorAll('*');
                    for (const el of allElements) {
                        const text = (el.textContent || '').trim();
                        const rect = el.getBoundingClientRect();
                        
                        if (rect.width === 0 || rect.height === 0) continue;
                        if (text.length > 200) continue;  // Skip containers with too much text
                        
                        // Match resolution pattern
                        const resMatch = text.match(/(\d{3,4})p/i);
                        if (resMatch) {
                            // Must be a leaf-ish element (not a huge container)
                            const childCount = el.children.length;
                            if (childCount <= 5) {
                                elements.push(el);
                            }
                        }
                    }
                }
                
                // Extract resolution info from each element
                for (const el of elements) {
                    const text = (el.textContent || '').trim();
                    const resMatch = text.match(/(\d{3,4})p/i);
                    if (resMatch) {
                        const rect = el.getBoundingClientRect();
                        results.push({
                            resolution: parseInt(resMatch[1]),
                            resolutionText: resMatch[0],
                            text: text.substring(0, 100),
                            // Store position for clicking
                            x: rect.x + rect.width / 2,
                            y: rect.y + rect.height / 2,
                            tag: el.tagName.toLowerCase(),
                            className: el.className || '',
                            id: el.id || ''
                        });
                    }
                }
                
                return results;
            }
        """, res_selector)

        if not resolution_elements:
            self.log("  No resolution options found")
            return None

        # Sort by resolution (highest first)
        resolution_elements.sort(key=lambda x: x["resolution"], reverse=True)

        self.log(f"  Found {len(resolution_elements)} resolution options:")
        for item in resolution_elements[:5]:
            self.log(f"    {item['resolutionText']} - {item['text']}")

        # Click the highest resolution
        highest = resolution_elements[0]
        self.log(f"  Clicking highest: {highest['resolutionText']}")

        try:
            await page.mouse.click(highest["x"], highest["y"])
            await asyncio.sleep(1)  # Wait for download to initiate
            return highest["resolutionText"]
        except Exception as e:
            self.log(f"  Error clicking resolution: {e}")
            return None

    async def _click_download_button(self, page: Page) -> bool:
        """Click IDM download button when no resolution selection is needed."""
        # Use calibrated selector
        btn_selector = self._selectors.get("download_button", "")
        if btn_selector and self._selectors.get("calibrated", False):
            try:
                locator = page.locator(btn_selector).first
                if await locator.is_visible(timeout=2000):
                    await locator.click()
                    return True
            except Exception:
                pass

        # Dynamic: find clickable elements with "download" text near video
        clicked = await page.evaluate("""
            () => {
                const candidates = document.querySelectorAll(
                    'a, button, [role="button"], [onclick]'
                );
                for (const el of candidates) {
                    const text = (el.textContent || '').toLowerCase().trim();
                    const cls = (el.className || '').toString().toLowerCase();
                    const id = (el.id || '').toLowerCase();
                    const rect = el.getBoundingClientRect();
                    
                    if (rect.width === 0 || rect.height === 0) continue;
                    
                    // Look for download-related clickable elements
                    const isDownloadish = text.includes('download') || 
                                         cls.includes('idm') || id.includes('idm') ||
                                         cls.includes('download') || id.includes('download');
                    
                    if (isDownloadish && text.length < 50) {
                        el.click();
                        return true;
                    }
                }
                return false;
            }
        """)
        return clicked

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
