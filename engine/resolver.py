"""Resolve one card to a video and download it (spec G6, G7).

Order: yt-dlp on the page URL when it has a dedicated extractor; else a direct
media link on the video page; else play the video headlessly and take the best
stream from the captured traffic. Files from the last two paths are named after
the video's own title.
"""

import json
import os
from dataclasses import dataclass

from config import get_site_profile
from downloader import YtDlpDownloader
from engine.media import pick_best_media
from engine.naming import NameAllocator, title_to_stem
from engine.reader import Card, read_video_page

NO_VIDEO = "Could not resolve a video URL"
DOWNLOAD_FAILED = "Download failed"

_GENERIC_PLAY = [".vjs-big-play-button", ".plyr__control--overlaid",
                 "[aria-label*='Play' i]", ".play-button"]


def play_js(selectors: list) -> str:
    """JS that presses play: site selectors, then generic ones, then <video>.play()."""
    ordered = json.dumps(list(selectors or []) + _GENERIC_PLAY)
    return f"""(() => {{
  for (const sel of {ordered}) {{
    try {{
      const el = document.querySelector(sel);
      if (el && el.tagName !== 'VIDEO') {{ el.click(); break; }}
    }} catch (e) {{}}
  }}
  document.querySelectorAll('video').forEach(v => {{
    try {{ v.muted = true; const p = v.play(); if (p) p.catch(() => {{}}); }} catch (e) {{}}
  }});
}})()"""


PLAY_JS = play_js([])


@dataclass
class Outcome:
    ok: bool
    filename: str
    reason: str


class VideoResolver:
    """Resolve and download cards for one run (one name allocator per run)."""

    def __init__(self, session, config: dict, log, names: NameAllocator,
                 downloader_cls=YtDlpDownloader):
        self.session = session
        self.config = config
        self.log = log
        self.names = names
        self.downloader_cls = downloader_cls

    async def fetch(self, card: Card) -> Outcome:
        probe = self.downloader_cls(self.config, self.log)
        if probe.is_likely_supported(card.detail_url):
            self.log("  yt-dlp: native extractor available — downloading directly...")
            if await probe.download(card.detail_url):
                return Outcome(True, os.path.basename(probe.last_filepath), "")
            return Outcome(False, "", DOWNLOAD_FAILED)

        page, _ = await self.session.render_detail(card.detail_url)
        if not page.success:
            self.log(f"  Could not load the video page: {page.error}")
            return Outcome(False, "", NO_VIDEO)
        video = read_video_page(page)
        stem = self.names.allocate(title_to_stem(video.title or card.text))

        if video.media_url:
            filename = await self._download(card, stem, video.media_url, {})
            if filename:
                return Outcome(True, filename, "")
            self.log("  Direct link failed — playing the video to capture its stream...")
        else:
            self.log("  No direct link — playing the video to capture its stream...")

        selectors = get_site_profile(self.config, card.detail_url).get(
            "play_button_selectors", [])
        _, events = await self.session.render_detail(card.detail_url, play_js(selectors))
        best = pick_best_media(events)
        if best is None or best["url"] == video.media_url:
            if video.media_url:
                return Outcome(False, "", DOWNLOAD_FAILED)
            self.log("  No video URL found via any method")
            return Outcome(False, "", NO_VIDEO)
        filename = await self._download(card, stem, best["url"], dict(best["request_headers"]))
        if filename:
            return Outcome(True, filename, "")
        return Outcome(False, "", DOWNLOAD_FAILED)

    async def _download(self, card: Card, stem: str, media_url: str, headers: dict) -> str:
        """Download ``media_url`` as ``stem``; the saved file name, or "" on failure."""
        headers.update({"Referer": card.detail_url, "User-Agent": self.session.user_agent})
        # Escape "%" so yt-dlp takes the title literally, not as a template field.
        escaped = stem.replace("%", "%%")
        outtmpl = os.path.join(self.config.get("download_dir", ""), f"{escaped}.%(ext)s")
        downloader = self.downloader_cls(dict(self.config, outtmpl=outtmpl), self.log)
        cookies = await self.session.cookies(card.detail_url)
        if not await downloader.download(media_url, extra_headers=headers, cookies=cookies):
            return ""
        return os.path.basename(downloader.last_filepath) or f"{stem}.mp4"
