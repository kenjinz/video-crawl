"""Network monitor - intercepts video stream URLs as fallback for yt-dlp."""

import re
from typing import List, Dict, Optional
from playwright.async_api import Page, Response, BrowserContext


class NetworkMonitor:
    """Monitors network requests to capture video stream URLs.

    Used as a fallback when yt-dlp has no native extractor for a site.
    Captured URLs (with request headers) are passed to YtDlpDownloader.
    """

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print
        self._captured_videos: List[Dict] = []
        self._monitoring = False

    def start_monitoring(self, page: Page) -> None:
        """Start monitoring network responses for video content."""
        self._captured_videos = []
        self._monitoring = True
        page.on("response", self._on_response)
        self.log("  Network monitor started")

    def stop_monitoring(self, page: Page) -> None:
        """Stop monitoring network responses."""
        self._monitoring = False
        try:
            page.remove_listener("response", self._on_response)
        except Exception:
            pass
        self.log(f"  Network monitor stopped. Captured {len(self._captured_videos)} video URLs")

    async def _on_response(self, response: Response) -> None:
        """Handle each network response, looking for video content."""
        if not self._monitoring:
            return

        try:
            url = response.url
            content_type = ""
            try:
                headers = await response.all_headers()
                content_type = headers.get("content-type", "")
            except Exception:
                return

            # Check if this is a video response
            is_video = (
                "video/" in content_type or
                "application/octet-stream" in content_type or
                self._is_video_url(url)
            )

            if is_video and response.status == 200:
                # Extract content-length for size estimation
                content_length = 0
                req_headers: Dict = {}
                try:
                    resp_headers = await response.all_headers()
                    cl = resp_headers.get("content-length", "0")
                    content_length = int(cl) if cl else 0
                    req_headers = await response.request.all_headers()
                except Exception:
                    pass

                # Try to determine resolution from URL
                resolution = self._extract_resolution_from_url(url)

                video_info = {
                    "url": url,
                    "content_type": content_type,
                    "content_length": content_length,
                    "resolution": resolution,
                    "size_mb": round(content_length / (1024 * 1024), 2) if content_length else 0,
                    "request_headers": req_headers,
                }

                # Avoid duplicates
                if not any(v["url"] == url for v in self._captured_videos):
                    self._captured_videos.append(video_info)
                    self.log(
                        f"  Captured video URL: {url[:80]}... "
                        f"({video_info['size_mb']}MB, {resolution or 'unknown res'})"
                    )

        except Exception:
            pass

    def _is_video_url(self, url: str) -> bool:
        """Check if URL looks like a video stream."""
        video_extensions = [".mp4", ".webm", ".mkv", ".avi", ".flv", ".m3u8", ".ts"]
        video_patterns = [
            r"videoplayback", r"video/mp4", r"mime=video",
            r"itag=\d+", r"quality=", r"stream",
        ]

        url_lower = url.lower()
        if any(ext in url_lower for ext in video_extensions):
            return True
        if any(re.search(pattern, url_lower) for pattern in video_patterns):
            return True
        return False

    def _extract_resolution_from_url(self, url: str) -> Optional[str]:
        """Try to extract resolution info from URL parameters."""
        patterns = [
            r'(\d{3,4})p',
            r'quality[=_](\d{3,4})',
            r'res[=_](\d{3,4})',
            r'height[=_](\d{3,4})',
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return f"{match.group(1)}p"
        return None

    def get_best_video_url(self) -> Optional[Dict]:
        """Get the highest quality video URL from captured streams."""
        if not self._captured_videos:
            return None

        # Sort by resolution (highest first), then by file size (largest first)
        def sort_key(v):
            res = 0
            if v.get("resolution"):
                match = re.search(r'(\d+)', v["resolution"])
                if match:
                    res = int(match.group(1))
            return (res, v.get("content_length", 0))

        sorted_videos = sorted(self._captured_videos, key=sort_key, reverse=True)
        return sorted_videos[0]

    def get_all_captured(self) -> List[Dict]:
        """Get all captured video URLs."""
        return self._captured_videos.copy()

    async def export_cookies(
        self, context: BrowserContext, page_url: str
    ) -> List[dict]:
        """Export cookies for the domain of page_url from the Playwright context.

        Returns a list of Playwright cookie dicts suitable for passing to
        YtDlpDownloader.download().  Returns an empty list on any error.
        """
        try:
            from urllib.parse import urlparse
            parsed = urlparse(page_url)
            origin = f"{parsed.scheme}://{parsed.netloc}"
            return await context.cookies(urls=[origin])
        except Exception:
            return []

    def clear(self) -> None:
        """Clear captured video URLs."""
        self._captured_videos = []
