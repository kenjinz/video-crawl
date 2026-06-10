"""Calibration mode - discovers IDM extension's DOM selectors via DOM diff."""

import asyncio
import re
import json
from typing import Optional, Dict, List
from playwright.async_api import Page

from config import save_config


class IDMCalibrator:
    """Discovers IDM extension's injected DOM elements using DOM diff approach.
    
    How it works:
    1. Navigate to a page with a video
    2. Take a DOM snapshot BEFORE video plays
    3. Trigger video playback (which causes IDM to inject its download panel)
    4. Take a DOM snapshot AFTER
    5. Diff the two snapshots to find newly injected elements
    6. Apply heuristics to identify IDM panel, resolution list, and download button
    7. Store discovered selectors in config
    """

    # Patterns that indicate IDM-related elements
    RESOLUTION_PATTERN = re.compile(r'\d{3,4}p', re.IGNORECASE)
    FILESIZE_PATTERN = re.compile(r'\d+(\.\d+)?\s*(MB|GB|KB)', re.IGNORECASE)
    DOWNLOAD_KEYWORDS = ["download", "save", "get"]

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print

    async def calibrate(self, page: Page, test_video_url: str = "") -> Dict[str, str]:
        """Run calibration to discover IDM selectors.
        
        Args:
            page: A Playwright page with IDM extension loaded
            test_video_url: URL of a page with a video to use for calibration.
                           If empty, uses a simple test page.
        
        Returns:
            Dict with discovered selectors, or empty dict if calibration failed.
        """
        if not test_video_url:
            test_video_url = "https://www.w3schools.com/html/html5_video.asp"

        self.log(f"Starting IDM calibration with: {test_video_url}")
        self.log("Step 1: Navigating to test video page...")

        try:
            await page.goto(test_video_url, wait_until="domcontentloaded",
                          timeout=self.config.get("timeout_page_load", 30000))
        except Exception as e:
            self.log(f"ERROR: Failed to load test page: {e}")
            return {}

        # Wait for page to settle
        await asyncio.sleep(3)

        # Step 2: Take DOM snapshot BEFORE video plays
        self.log("Step 2: Taking DOM snapshot BEFORE video plays...")
        dom_before = await self._take_dom_snapshot(page)
        self.log(f"  Captured {len(dom_before)} elements")

        # Step 3: Trigger video playback
        self.log("Step 3: Triggering video playback...")
        await self._trigger_play_for_calibration(page)

        # Step 4: Wait for IDM to inject its panel
        self.log("Step 4: Waiting for IDM panel injection...")
        timeout_ms = self.config.get("timeout_idm_panel", 8000)
        await asyncio.sleep(timeout_ms / 1000)

        # Step 5: Take DOM snapshot AFTER
        self.log("Step 5: Taking DOM snapshot AFTER video plays...")
        dom_after = await self._take_dom_snapshot(page)
        self.log(f"  Captured {len(dom_after)} elements")

        # Step 6: Diff to find new elements
        self.log("Step 6: Computing DOM diff...")
        new_elements = self._compute_diff(dom_before, dom_after)
        self.log(f"  Found {len(new_elements)} NEW elements after video play")

        if not new_elements:
            self.log("WARNING: No new DOM elements detected after video play.")
            self.log("  This could mean:")
            self.log("  - IDM extension is not loaded/active")
            self.log("  - The video didn't trigger IDM detection")
            self.log("  - IDM uses shadow DOM or iframes")
            
            # Try checking iframes
            iframe_elements = await self._check_iframes(page, dom_before)
            if iframe_elements:
                new_elements = iframe_elements
                self.log(f"  Found {len(new_elements)} elements in iframes!")

        if not new_elements:
            # Last resort: dump full page for manual inspection
            await self._dump_page_for_inspection(page)
            return {}

        # Step 7: Apply heuristics to identify IDM components
        self.log("Step 7: Analyzing new elements with heuristics...")
        selectors = self._identify_idm_components(new_elements)

        if selectors:
            self.log("Calibration SUCCESSFUL!")
            self.log(f"  Panel container: {selectors.get('panel_container', 'NOT FOUND')}")
            self.log(f"  Resolution items: {selectors.get('resolution_items', 'NOT FOUND')}")
            self.log(f"  Download button: {selectors.get('download_button', 'NOT FOUND')}")

            # Save to config
            self.config["idm_selectors"] = {
                **selectors,
                "calibrated": True,
            }
            save_config(self.config)
            self.log("Selectors saved to config.json")
        else:
            self.log("Calibration PARTIAL - could not auto-identify all IDM components")
            self.log("Dumping new elements for manual review...")
            self._log_new_elements(new_elements)
            await self._dump_page_for_inspection(page)

        return selectors

    async def _take_dom_snapshot(self, page: Page) -> List[Dict]:
        """Capture a snapshot of all DOM elements with their attributes."""
        try:
            elements = await page.evaluate("""
                () => {
                    const snapshot = [];
                    const allElements = document.querySelectorAll('*');
                    for (const el of allElements) {
                        const rect = el.getBoundingClientRect();
                        snapshot.push({
                            tag: el.tagName.toLowerCase(),
                            id: el.id || '',
                            className: el.className || '',
                            text: (el.textContent || '').substring(0, 200).trim(),
                            attributes: Object.fromEntries(
                                Array.from(el.attributes || []).map(a => [a.name, a.value])
                            ),
                            visible: rect.width > 0 && rect.height > 0,
                            position: {
                                top: Math.round(rect.top),
                                left: Math.round(rect.left),
                                width: Math.round(rect.width),
                                height: Math.round(rect.height)
                            },
                            // Create a unique identifier
                            path: getElementPath(el)
                        });
                    }
                    
                    function getElementPath(el) {
                        const parts = [];
                        while (el && el.nodeType === 1) {
                            let selector = el.tagName.toLowerCase();
                            if (el.id) {
                                selector += '#' + el.id;
                                parts.unshift(selector);
                                break;
                            }
                            if (el.className && typeof el.className === 'string') {
                                selector += '.' + el.className.split(' ').filter(c => c).join('.');
                            }
                            parts.unshift(selector);
                            el = el.parentElement;
                        }
                        return parts.join(' > ');
                    }
                    
                    return snapshot;
                }
            """)
            return elements
        except Exception as e:
            self.log(f"  Error taking DOM snapshot: {e}")
            return []

    def _compute_diff(self, before: List[Dict], after: List[Dict]) -> List[Dict]:
        """Find elements in 'after' that weren't in 'before'."""
        before_paths = set(el.get("path", "") for el in before)
        new_elements = [
            el for el in after
            if el.get("path", "") not in before_paths and el.get("visible", False)
        ]
        return new_elements

    async def _check_iframes(self, page: Page, dom_before: List[Dict]) -> List[Dict]:
        """Check if IDM injected elements inside an iframe."""
        try:
            frames = page.frames
            new_elements = []
            for frame in frames:
                if frame == page.main_frame:
                    continue
                try:
                    elements = await frame.evaluate("""
                        () => {
                            const snapshot = [];
                            const allElements = document.querySelectorAll('*');
                            for (const el of allElements) {
                                const rect = el.getBoundingClientRect();
                                if (rect.width > 0 && rect.height > 0) {
                                    snapshot.push({
                                        tag: el.tagName.toLowerCase(),
                                        id: el.id || '',
                                        className: el.className || '',
                                        text: (el.textContent || '').substring(0, 200).trim(),
                                        attributes: Object.fromEntries(
                                            Array.from(el.attributes || []).map(a => [a.name, a.value])
                                        ),
                                        visible: true,
                                        position: {
                                            top: Math.round(rect.top),
                                            left: Math.round(rect.left),
                                            width: Math.round(rect.width),
                                            height: Math.round(rect.height)
                                        },
                                        path: 'iframe > ' + el.tagName.toLowerCase() + 
                                              (el.id ? '#' + el.id : '') +
                                              (el.className ? '.' + el.className.split(' ')[0] : ''),
                                        inIframe: true,
                                        frameUrl: window.location.href
                                    });
                                }
                            }
                            return snapshot;
                        }
                    """)
                    new_elements.extend(elements)
                except Exception:
                    continue
            return new_elements
        except Exception:
            return []

    def _identify_idm_components(self, elements: List[Dict]) -> Dict[str, str]:
        """Use heuristics to identify IDM panel, resolution list, and download button."""
        selectors = {}

        # Find panel container: the outermost new element that contains resolution text
        panel_candidates = []
        resolution_candidates = []
        download_button_candidates = []

        for el in elements:
            text = el.get("text", "").lower()
            class_name = str(el.get("className", "")).lower()
            el_id = el.get("id", "").lower()
            tag = el.get("tag", "")

            # Check for resolution patterns
            if self.RESOLUTION_PATTERN.search(el.get("text", "")):
                resolution_candidates.append(el)

            # Check for file size patterns
            if self.FILESIZE_PATTERN.search(el.get("text", "")):
                resolution_candidates.append(el)

            # Check for download keywords
            if any(kw in text for kw in self.DOWNLOAD_KEYWORDS):
                if tag in ("a", "button", "div", "span"):
                    download_button_candidates.append(el)

            # Check for IDM-specific keywords in class/id
            if "idm" in class_name or "idm" in el_id:
                panel_candidates.append(el)

            # Check for download-panel-like characteristics
            if "download" in class_name or "download" in el_id:
                panel_candidates.append(el)

        # Build selectors from candidates
        if panel_candidates:
            best = panel_candidates[0]
            selectors["panel_container"] = self._build_selector(best)
        elif resolution_candidates:
            # Use parent-like selector of resolution items
            best = resolution_candidates[0]
            selectors["panel_container"] = self._build_selector(best)

        if resolution_candidates:
            # All resolution items likely share a pattern
            first = resolution_candidates[0]
            selectors["resolution_items"] = self._build_selector(first)

        if download_button_candidates:
            best = download_button_candidates[0]
            selectors["download_button"] = self._build_selector(best)

        return selectors

    def _build_selector(self, element: Dict) -> str:
        """Build a CSS selector from element info."""
        tag = element.get("tag", "div")
        el_id = element.get("id", "")
        class_name = str(element.get("className", ""))

        if el_id:
            return f"#{el_id}"
        elif class_name:
            # Use first meaningful class
            classes = [c for c in class_name.split() if c and len(c) > 2]
            if classes:
                return f"{tag}.{classes[0]}"
        
        # Fallback to attribute-based selector
        attrs = element.get("attributes", {})
        for attr, value in attrs.items():
            if attr not in ("class", "id", "style") and value:
                return f'{tag}[{attr}="{value}"]'

        return tag

    async def _trigger_play_for_calibration(self, page: Page) -> None:
        """Simple play trigger for calibration purposes."""
        try:
            await page.evaluate("""
                () => {
                    const video = document.querySelector('video');
                    if (video) {
                        video.muted = true;
                        video.play().catch(() => {});
                    }
                }
            """)
        except Exception:
            pass

        # Also try clicking video element
        try:
            video = page.locator("video").first
            if await video.is_visible(timeout=2000):
                await video.click()
        except Exception:
            pass

    async def _dump_page_for_inspection(self, page: Page) -> None:
        """Dump the current page HTML for manual inspection."""
        import os
        try:
            html = await page.content()
            dump_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "idm_dom_dump.html"
            )
            with open(dump_path, "w", encoding="utf-8") as f:
                f.write(html)
            self.log(f"  Page HTML dumped to: {dump_path}")
        except Exception as e:
            self.log(f"  Error dumping page: {e}")

    def _log_new_elements(self, elements: List[Dict]) -> None:
        """Log newly discovered elements for manual review."""
        self.log("--- NEW ELEMENTS (for manual review) ---")
        for i, el in enumerate(elements[:30]):  # Limit to 30
            tag = el.get("tag", "?")
            el_id = el.get("id", "")
            cls = str(el.get("className", ""))[:60]
            text = el.get("text", "")[:80]
            self.log(f"  [{i}] <{tag}> id='{el_id}' class='{cls}' text='{text}'")
        if len(elements) > 30:
            self.log(f"  ... and {len(elements) - 30} more elements")
        self.log("--- END OF NEW ELEMENTS ---")
