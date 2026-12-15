"""Downloader - wraps yt-dlp for all video downloading."""

import asyncio
import os
import tempfile
from typing import Optional, Dict, List

import yt_dlp


class YtDlpDownloader:
    """Downloads videos using yt-dlp with progress reporting.

    Primary path: call download() directly with the video page URL when yt-dlp
    has a native extractor (YouTube, Vimeo, etc.).

    Fallback path: the engine's resolver reads the video page headlessly, finds
    or sniffs the direct stream URL, then calls download() with that URL plus
    captured headers/cookies.
    """

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print
        self._last_logged_pct = -1
        # Final path of the last downloaded file (after merging), or "".
        self.last_filepath = ""

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------

    def is_likely_supported(self, url: str) -> bool:
        """Check URL against yt-dlp's extractor registry without making any
        network requests.

        Returns True only when a *non-generic* extractor matches, meaning
        yt-dlp has dedicated support for this site.  Sites like example-site.com
        (not in yt-dlp's database) return False and are handled by the browser
        fallback in the orchestrator.
        """
        try:
            with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
                for ie in ydl._ies.values():
                    name = getattr(ie, "IE_NAME", "")
                    if ie.suitable(url) and name.lower() not in ("generic", ""):
                        return True
            return False
        except Exception:
            return False

    async def download(
        self,
        url: str,
        *,
        extra_headers: Optional[Dict] = None,
        cookies: Optional[List[dict]] = None,
    ) -> bool:
        """Download a video URL using yt-dlp.

        Args:
            url: The video page URL or a direct stream/file URL.
            extra_headers: Optional HTTP headers to attach (used by fallback
                path when headers were captured from the browser session).
            cookies: Optional list of Playwright cookie dicts (used by fallback
                path when the page is behind a soft auth wall).

        Returns:
            True on success, False on failure.
        """
        self.log(f"  yt-dlp: {url[:80]}...")
        self.last_filepath = ""

        cookie_file: Optional[str] = None
        if cookies:
            cookie_file = self._write_cookie_file(cookies)

        opts = self._build_opts(extra_headers=extra_headers, cookie_file=cookie_file)

        def _run() -> int:
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.download([url])

        try:
            ret = await asyncio.to_thread(_run)
            if ret == 0:
                self.log("  yt-dlp: download complete")
                return True
            else:
                self.log("  yt-dlp: download failed (check log above for details)")
                return False
        except Exception as e:
            self.log(f"  yt-dlp unexpected error: {e}")
            return False
        finally:
            if cookie_file:
                try:
                    os.unlink(cookie_file)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _post_hook(self, filepath: str) -> None:
        self.last_filepath = filepath or ""

    def _progress_hook(self, d: dict) -> None:
        """yt-dlp progress hook — logs at 10 % intervals."""
        status = d.get("status", "")
        if status == "downloading":
            pct_str = d.get("_percent_str", "?%").strip()
            speed = d.get("_speed_str", "?").strip()
            try:
                pct = float(pct_str.rstrip("%"))
                bucket = int(pct // 10) * 10
                if bucket > self._last_logged_pct:
                    self._last_logged_pct = bucket
                    self.log(f"    {pct_str} at {speed}")
            except Exception:
                pass
        elif status == "finished":
            filename = os.path.basename(d.get("filename", "?"))
            self.log(f"    Finished: {filename}")
            self._last_logged_pct = -1
        elif status == "error":
            self.log("    yt-dlp reported an error during download")
            self._last_logged_pct = -1

    def _build_opts(
        self,
        extra_headers: Optional[Dict] = None,
        cookie_file: Optional[str] = None,
    ) -> dict:
        download_dir = self.config.get("download_dir", "")
        fmt = self.config.get("yt_dlp_format", "bv*+ba/b")
        merge_fmt = self.config.get("yt_dlp_merge_format", "mp4")
        self._last_logged_pct = -1

        # A caller may pre-set an explicit output template/path (e.g. the
        # marker-range downloader names files "Author - Title.mp4"). Otherwise
        # fall back to yt-dlp's page title.
        outtmpl = self.config.get("outtmpl") or (
            os.path.join(download_dir, "%(title)s.%(ext)s")
            if download_dir
            else "%(title)s.%(ext)s"
        )

        opts: dict = {
            "format": fmt,
            "merge_output_format": merge_fmt,
            "outtmpl": outtmpl,
            "progress_hooks": [self._progress_hook],
            # Called with the final path once a file is complete (also when
            # it already existed), so callers can record the real name.
            "post_hooks": [self._post_hook],
            "quiet": True,
            "no_warnings": False,
            # 2 minutes of silence = stall; trigger a retry rather than hanging
            # forever. Generous enough to survive network jitter/slowdowns.
            "socket_timeout": 120,
            # Retry on network errors and stalls.
            "retries": 20,
            "fragment_retries": 50,
            "file_access_retries": 5,
            # Larger chunk size reduces round-trips on high-latency connections.
            "http_chunk_size": 10485760,  # 10 MB
            "concurrent_fragment_downloads": 4,
            # Skip files that already exist (resume support across runs)
            "nooverwrites": True,
            "continuedl": True,
        }

        if extra_headers:
            opts["http_headers"] = extra_headers

        if cookie_file:
            opts["cookiefile"] = cookie_file

        # Point yt-dlp at the bundled ffmpeg (imageio-ffmpeg) so merging works
        # without a system ffmpeg install. Guarded: only set when it resolves.
        try:
            import bootstrap
            ff = bootstrap.ffmpeg_path()
            if ff and os.path.exists(ff):
                opts["ffmpeg_location"] = ff
        except Exception:
            # No bundled ffmpeg available (e.g. dev without imageio-ffmpeg):
            # fall back to yt-dlp's own PATH lookup.
            pass

        return opts

    @staticmethod
    def _write_cookie_file(cookies: List[dict]) -> str:
        """Write Playwright cookie dicts to a Netscape-format temp file for yt-dlp."""
        f = tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8"
        )
        f.write("# Netscape HTTP Cookie File\n")
        for c in cookies:
            domain = c.get("domain", "")
            include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
            path = c.get("path", "/")
            secure = "TRUE" if c.get("secure", False) else "FALSE"
            expires = str(int(c.get("expires", 0))) if c.get("expires") else "0"
            name = c.get("name", "")
            value = c.get("value", "")
            f.write(
                f"{domain}\t{include_subdomains}\t{path}\t{secure}"
                f"\t{expires}\t{name}\t{value}\n"
            )
        f.close()
        return f.name
