"""Paginator - handles navigating between pages.

Supports two modes depending on the site profile:
  1. URL-template mode: constructs the page URL from a template string
     (``pagination_url_template`` in the site profile).  Fast and reliable.
     e.g. "{base}page/{n}/" for example-site.com.
  2. Link-click mode (legacy): finds a page-number link in the DOM and clicks it.
"""

import asyncio
import re
from typing import Optional, List, Dict
from urllib.parse import urlparse, urljoin
from playwright.async_api import Page

from config import get_site_profile


class Paginator:
    """Navigates between pages by clicking page number links.
    
    Supports:
    - Clicking specific page number links (1, 2, 3...)
    - Detecting current active page
    - Waiting for page content to update after navigation
    """

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print
        self._pagination_config = config.get("pagination", {})

    def get_page_range(self) -> tuple:
        """Get configured start and end page numbers."""
        start = self._pagination_config.get("start_page", 1)
        end = self._pagination_config.get("end_page", 1)
        return (start, end)

    def is_enabled(self) -> bool:
        """Check if pagination is enabled and range > 1 page."""
        if not self._pagination_config.get("enabled", False):
            return False
        start, end = self.get_page_range()
        return end > start

    async def get_current_page(self, page: Page, page_url: str) -> Optional[int]:
        """Detect the current active page number from the pagination component."""
        selector = self._get_selector(page_url)

        current = await page.evaluate("""
            (selector) => {
                // Strategy 1: Look for active/current class on page links
                const allLinks = document.querySelectorAll(selector);
                for (const link of allLinks) {
                    const cls = (link.className || '').toLowerCase();
                    const parentCls = (link.parentElement?.className || '').toLowerCase();
                    
                    const isActive = cls.includes('active') || cls.includes('current') ||
                                    cls.includes('selected') || cls.includes('disabled') ||
                                    parentCls.includes('active') || parentCls.includes('current') ||
                                    parentCls.includes('selected');
                    
                    if (isActive) {
                        const text = (link.textContent || '').trim();
                        const num = parseInt(text);
                        if (!isNaN(num)) return num;
                    }
                }
                
                // Strategy 2: Look for aria-current
                for (const link of allLinks) {
                    if (link.getAttribute('aria-current') === 'page') {
                        const text = (link.textContent || '').trim();
                        const num = parseInt(text);
                        if (!isNaN(num)) return num;
                    }
                }
                
                // Strategy 3: Look for non-link (span/strong) page number in pagination
                const paginationContainers = document.querySelectorAll(
                    '.pagination, .pager, [class*="page"], nav[aria-label*="page" i]'
                );
                for (const container of paginationContainers) {
                    const spans = container.querySelectorAll('span, strong, em, b');
                    for (const span of spans) {
                        const text = (span.textContent || '').trim();
                        const num = parseInt(text);
                        if (!isNaN(num) && num > 0 && num < 10000) {
                            return num;
                        }
                    }
                }
                
                return null;
            }
        """, selector)

        return current

    async def navigate_to_page(self, page: Page, page_url: str, target_page: int) -> bool:
        """Navigate to a specific page number.

        Uses URL-template navigation when the site profile provides
        ``pagination_url_template``; otherwise falls back to clicking the
        page-number link in the DOM.

        Returns True if navigation was successful.
        """
        template = self._get_url_template(page_url)
        if template:
            return await self._navigate_via_url(page, page_url, target_page, template)

        # Legacy: click-based navigation
        return await self._navigate_via_click(page, page_url, target_page)

    async def _navigate_via_url(
        self, page: Page, page_url: str, target_page: int, template: str
    ) -> bool:
        """Navigate by constructing the target URL from a template."""
        base = self._strip_page_suffix(page_url)
        url = template.replace("{base}", base).replace("{n}", str(target_page))
        self.log(f"  Navigating to {url}")
        try:
            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self._pagination_config.get("delay_between_pages", 3000) + 10000,
            )
            await asyncio.sleep(1)
            return True
        except Exception as e:
            self.log(f"  ERROR navigating to page {target_page}: {e}")
            return False

    async def _navigate_via_click(self, page: Page, page_url: str, target_page: int) -> bool:
        """Legacy link-click navigation (original implementation)."""
        selector = self._get_selector(page_url)
        delay = self._pagination_config.get("delay_between_pages", 3000)
        self.log(f"  Navigating to page {target_page}...")

        # Take content fingerprint before clicking to detect change
        content_before = await self._get_content_fingerprint(page)

        # Find and click the page number link
        clicked = await self._click_page_number(page, selector, target_page)

        if not clicked:
            self.log(f"  ERROR: Could not find page {target_page} link")
            return False

        # Wait for page to update
        await asyncio.sleep(delay / 1000)

        # Verify page actually changed
        content_after = await self._get_content_fingerprint(page)

        if content_before == content_after:
            # Page didn't change — try waiting longer
            self.log(f"  Page content unchanged, waiting longer...")
            await asyncio.sleep(2)
            content_after = await self._get_content_fingerprint(page)

            if content_before == content_after:
                self.log(f"  WARNING: Page content still unchanged after clicking page {target_page}")
                # Don't fail — the page might have updated in a way we didn't detect
                return True

        self.log(f"  Successfully navigated to page {target_page}")
        return True

    async def navigate_to_start_page(self, page: Page, page_url: str) -> bool:
        """Navigate from page 1 to the configured start page.

        For URL-template sites this is a single goto(); for click-based sites
        it tries a direct click first, then navigates sequentially.

        Returns True if start page was reached.
        """
        start_page = self._pagination_config.get("start_page", 1)

        if start_page <= 1:
            return True

        self.log(f"Navigating to start page {start_page}...")

        template = self._get_url_template(page_url)
        if template:
            return await self._navigate_via_url(page, page_url, start_page, template)

        # Legacy click-based: try direct click, then sequential
        selector = self._get_selector(page_url)
        clicked = await self._click_page_number(page, selector, start_page)

        if clicked:
            delay = self._pagination_config.get("delay_between_pages", 3000)
            await asyncio.sleep(delay / 1000)
            self.log(f"  Jumped directly to page {start_page}")
            return True

        # If direct click failed, navigate sequentially
        self.log(f"  Direct jump failed, navigating sequentially...")
        for p in range(2, start_page + 1):
            success = await self.navigate_to_page(page, page_url, p)
            if not success:
                self.log(f"  ERROR: Could not reach page {p} while navigating to start")
                return False

        return True

    async def get_available_pages(self, page: Page, page_url: str) -> List[int]:
        """Get all available page numbers from the pagination component."""
        selector = self._get_selector(page_url)

        pages = await page.evaluate("""
            (selector) => {
                const pageNums = [];
                const allLinks = document.querySelectorAll(selector);
                for (const link of allLinks) {
                    const text = (link.textContent || '').trim();
                    const num = parseInt(text);
                    if (!isNaN(num) && num > 0 && num < 10000) {
                        pageNums.push(num);
                    }
                }
                return [...new Set(pageNums)].sort((a, b) => a - b);
            }
        """, selector)

        return pages

    async def _click_page_number(self, page: Page, selector: str, target: int) -> bool:
        """Find and click a specific page number link."""
        clicked = await page.evaluate("""
            (args) => {
                const [selector, targetPage] = args;
                const allLinks = document.querySelectorAll(selector);
                
                for (const link of allLinks) {
                    const text = (link.textContent || '').trim();
                    const num = parseInt(text);
                    
                    if (num === targetPage) {
                        // Make sure it's clickable (not already active/disabled)
                        const cls = (link.className || '').toLowerCase();
                        const isDisabled = cls.includes('disabled') || 
                                          link.getAttribute('disabled') !== null ||
                                          link.getAttribute('aria-disabled') === 'true';
                        
                        if (!isDisabled) {
                            link.click();
                            return true;
                        }
                    }
                }
                
                // Also check parent elements (some pagination wraps link in <li>)
                const containers = document.querySelectorAll(
                    '.pagination li, .pager li, [class*="page"] li'
                );
                for (const container of containers) {
                    const text = (container.textContent || '').trim();
                    const num = parseInt(text);
                    if (num === targetPage) {
                        const clickable = container.querySelector('a, button') || container;
                        clickable.click();
                        return true;
                    }
                }
                
                return false;
            }
        """, [selector, target])

        return clicked

    async def _get_content_fingerprint(self, page: Page) -> str:
        """Get a fingerprint of page content to detect changes."""
        fingerprint = await page.evaluate("""
            () => {
                // Use a combination of signals to detect page change
                const links = document.querySelectorAll('a[href]');
                const hrefs = Array.from(links).slice(0, 20).map(a => a.href);
                const title = document.title;
                const bodyText = (document.body?.textContent || '').substring(0, 500);
                return title + '|' + hrefs.join(',') + '|' + bodyText.length;
            }
        """)
        return fingerprint

    def _get_url_template(self, page_url: str) -> str:
        """Return the pagination URL template from the site profile, or empty string."""
        profile = get_site_profile(self.config, page_url)
        return profile.get("pagination_url_template", "")

    @staticmethod
    def _strip_page_suffix(url: str) -> str:
        """Remove an existing /page/N/ suffix so the base URL can be reused."""
        url = url.rstrip("/") + "/"
        url = re.sub(r"page/\d+/", "", url)
        return url

    def _get_selector(self, page_url: str) -> str:
        """Get the pagination selector for the current site."""
        # Check site profile first
        profile = get_site_profile(self.config, page_url)
        profile_selector = profile.get("page_number_selector", "")
        if profile_selector:
            return profile_selector

        # Use global pagination selector
        return self._pagination_config.get(
            "page_number_selector",
            ".pagination a, .page-link, .pager a, a[href*='page'], "
            "[class*='pagination'] a, nav[aria-label*='page' i] a"
        )
