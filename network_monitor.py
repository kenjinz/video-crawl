"""Network monitor - intercepts video stream URLs as fallback for IDM CLI."""

import os
import re
import subprocess
from typing import List, Dict, Optional
from playwright.async_api import Page, Response


class NetworkMonitor:
    """Monitors network requests to capture video stream URLs.
    
    This serves as a fallback when IDM's browser panel doesn't appear.
    Captured URLs are passed to IDM's command-line interface.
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
                try:
                    headers = await response.all_headers()
                    cl = headers.get("content-length", "0")
                    content_length = int(cl) if cl else 0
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
                }

                # Avoid duplicates
                if not any(v["url"] == url for v in self._captured_videos):
                    self._captured_videos.append(video_info)
                    self.log(f"  Captured video URL: {url[:80]}... "
                            f"({video_info['size_mb']}MB, {resolution or 'unknown res'})")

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

    def download_with_idm_cli(self, video_info: Dict, filename: str = "") -> bool:
        """Use IDM command line to download a captured video URL.
        
        This is the fallback method when IDM's browser panel doesn't work.
        Note: IDM CLI doesn't support custom headers/cookies, so this only works
        for simple direct URLs.
        
        Returns True if IDM was invoked successfully.
        """
        idm_path = self.config.get("idm_path", "")
        download_dir = self.config.get("download_dir", "")
        url = video_info.get("url", "")

        if not url:
            self.log("  ERROR: No URL to download")
            return False

        if not os.path.exists(idm_path):
            self.log(f"  ERROR: IDM not found at: {idm_path}")
            return False

        # Build IDM command
        cmd = [idm_path, "/n", "/d", url]

        if download_dir:
            os.makedirs(download_dir, exist_ok=True)
            cmd.extend(["/p", download_dir])

        if filename:
            cmd.extend(["/f", filename])

        self.log(f"  Invoking IDM CLI: {' '.join(cmd[:4])}...")

        try:
            subprocess.Popen(cmd, shell=False)
            self.log("  IDM CLI invoked successfully")
            return True
        except Exception as e:
            self.log(f"  ERROR invoking IDM CLI: {e}")
            return False

    def clear(self) -> None:
        """Clear captured video URLs."""
        self._captured_videos = []
