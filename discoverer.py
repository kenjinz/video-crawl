"""Video link discovery on a page using heuristics and site profiles."""

import re
import fnmatch
from urllib.parse import urlparse, urljoin
from typing import List
from playwright.async_api import Page

from config import get_site_profile


class VideoDiscoverer:
    """Discovers video links on a page using site-specific profiles and heuristics."""

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print

    async def discover_video_links(self, page: Page, page_url: str) -> List[str]:
        """Find all video links on the current page.
        
        Returns a list of absolute URLs that likely point to video pages.
        """
        profile = get_site_profile(self.config, page_url)
        self.log(f"Using site profile for: {urlparse(page_url).netloc}")

        # Collect links from multiple strategies

        # Strategy 1: CSS selector — explicitly configured, results are trusted as-is
        selector_links = await self._find_by_selector(page, profile, page_url)
        self.log(f"  Selector strategy found: {len(selector_links)} links")

        # Strategy 2: URL pattern matching — hrefs already contain a video pattern
        pattern_links = await self._find_by_url_patterns(page, profile, page_url)
        self.log(f"  Pattern strategy found: {len(pattern_links)} links")

        # Strategy 3: Thumbnail proximity — noisiest; filter by video_link_patterns
        thumbnail_links_raw = await self._find_by_thumbnails(page, profile, page_url)
        self.log(f"  Thumbnail strategy found (raw): {len(thumbnail_links_raw)} links")
        video_patterns = profile.get("video_link_patterns", [])
        if video_patterns and thumbnail_links_raw:
            thumbnail_links = [
                url for url in thumbnail_links_raw
                if any(p.lower() in url.lower() for p in video_patterns)
            ]
            if len(thumbnail_links) != len(thumbnail_links_raw):
                self.log(
                    f"  Thumbnail strategy after pattern filter: {len(thumbnail_links)} links "
                    f"(dropped {len(thumbnail_links_raw) - len(thumbnail_links)})"
                )
        else:
            thumbnail_links = thumbnail_links_raw

        all_links = set(selector_links) | set(pattern_links) | set(thumbnail_links)

        # Filter out excluded patterns
        filtered = self._filter_excluded(list(all_links), profile)
        self.log(f"  After filtering exclusions: {len(filtered)} links")

        # Hard gate: only keep URLs that match at least one video_link_pattern.
        # This is enforced on ALL strategies so no stray category/author/nav
        # links can slip through to the orchestrator.
        video_patterns = profile.get("video_link_patterns", [])
        if video_patterns:
            before = len(filtered)
            filtered = [
                url for url in filtered
                if any(p.lower() in url.lower() for p in video_patterns)
            ]
            # Also drop bare index pages — URLs that end with exactly the
            # pattern and have no slug after it (e.g. /video/ with no slug).
            # After rstrip('/'), a detail page ends with the slug, not the pattern.
            filtered = [
                url for url in filtered
                if not any(
                    url.rstrip("/").endswith(p.rstrip("/"))
                    for p in video_patterns
                )
            ]
            self.log(
                f"  Pattern gate: {len(filtered)} kept"
                + (f" ({before - len(filtered)} removed)" if before != len(filtered) else "")
            )

        # Deduplicate and sort
        unique_links = list(set(filtered))
        unique_links.sort()

        self.log(f"Total unique video links found: {len(unique_links)}")
        if unique_links:
            for url in unique_links[:5]:
                self.log(f"  -> {url}")
            if len(unique_links) > 5:
                self.log(f"  ... and {len(unique_links) - 5} more")
        return unique_links

    async def _find_by_selector(self, page: Page, profile: dict, base_url: str) -> List[str]:
        """Find links using the site profile's video_link_selector."""
        selector = profile.get("video_link_selector", "")
        if not selector:
            return []

        links = []
        try:
            elements = await page.query_selector_all(selector)
            for el in elements:
                href = await el.get_attribute("href")
                if href:
                    absolute_url = urljoin(base_url, href)
                    links.append(absolute_url)
        except Exception as e:
            self.log(f"  Selector strategy error: {e}")

        return links

    async def _find_by_url_patterns(self, page: Page, profile: dict, base_url: str) -> List[str]:
        """Find links whose href matches known video URL patterns."""
        patterns = profile.get("video_link_patterns", [])
        if not patterns:
            return []

        links = []
        try:
            all_anchors = await page.query_selector_all("a[href]")
            for anchor in all_anchors:
                href = await anchor.get_attribute("href")
                if not href:
                    continue
                # Check if href contains any video pattern
                for pattern in patterns:
                    if pattern.lower() in href.lower():
                        absolute_url = urljoin(base_url, href)
                        links.append(absolute_url)
                        break
        except Exception as e:
            self.log(f"  Pattern strategy error: {e}")

        return links

    async def _find_by_thumbnails(self, page: Page, profile: dict, base_url: str) -> List[str]:
        """Find links that contain thumbnail images (likely video items)."""
        selector = profile.get("thumbnail_selector", "a:has(img)")
        if not selector:
            return []

        links = []
        try:
            elements = await page.query_selector_all(selector)
            for el in elements:
                href = await el.get_attribute("href")
                if not href:
                    continue

                # Skip if it's clearly not a video link
                absolute_url = urljoin(base_url, href)
                parsed = urlparse(absolute_url)

                # Must be same domain or known video domain
                base_domain = urlparse(base_url).netloc
                link_domain = parsed.netloc

                # Skip external links (likely ads)
                if link_domain and link_domain != base_domain:
                    # Allow known video hosting domains
                    if not self._is_known_video_domain(link_domain):
                        continue

                # Skip links that are clearly not video pages
                if self._is_likely_non_video(absolute_url):
                    continue

                links.append(absolute_url)
        except Exception as e:
            self.log(f"  Thumbnail strategy error: {e}")

        return links

    def _filter_excluded(self, links: List[str], profile: dict) -> List[str]:
        """Filter out links matching exclusion patterns."""
        exclude_patterns = profile.get("exclude_patterns", [])
        if not exclude_patterns:
            return links

        filtered = []
        for link in links:
            excluded = False
            for pattern in exclude_patterns:
                # Use fnmatch for wildcard matching on the full URL
                if fnmatch.fnmatch(link.lower(), f"*{pattern.lower()}*"):
                    excluded = True
                    break
                # Also check if pattern appears as substring
                clean_pattern = pattern.replace("*", "")
                if clean_pattern and clean_pattern.lower() in link.lower():
                    excluded = True
                    break
            if not excluded:
                filtered.append(link)

        return filtered

    def _is_known_video_domain(self, domain: str) -> bool:
        """Check if domain is a known video hosting service."""
        video_domains = [
            "youtube.com", "youtu.be", "vimeo.com", "dailymotion.com",
            "streamtape.com", "vidoza.net", "mixdrop.co", "doodstream.com",
            "mp4upload.com", "streamsb.net", "fembed.com",
        ]
        return any(vd in domain.lower() for vd in video_domains)

    def _is_likely_non_video(self, url: str) -> bool:
        """Heuristic to detect non-video URLs."""
        non_video_indicators = [
            "/login", "/signup", "/register", "/cart", "/checkout",
            "/about", "/contact", "/privacy", "/terms", "/help",
            ".css", ".js", ".png", ".jpg", ".gif", ".svg",
            "javascript:", "mailto:", "#",
        ]
        url_lower = url.lower()
        return any(indicator in url_lower for indicator in non_video_indicators)
