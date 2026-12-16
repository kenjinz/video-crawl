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
from engine import site_profile
from engine.media import pick_best_media
from engine.naming import NameAllocator, title_to_stem
from engine.reader import Card, read_video_page
from engine.signin import SIGN_IN_WALL_MESSAGE, SignInWallError
from engine.site_profile import is_sign_in_wall

NO_VIDEO = "Could not resolve a video URL"
DOWNLOAD_FAILED = "Download failed"

# Replayed capture headers never carry raw credentials; the clean Referer
# (the card URL) and the session UA are set in _download instead.
_STRIP_CAPTURE_HEADERS = {"cookie", "authorization", "proxy-authorization", "referer"}

_GENERIC_PLAY = [".vjs-big-play-button", ".plyr__control--overlaid",
                 "[aria-label*='Play' i]", ".play-button"]


def safe_capture_headers(raw: dict) -> dict:
    """Headers safe to replay to yt-dlp from captured traffic.

    Drops raw Cookie, Authorization and Proxy-Authorization (any case)
    and the captured Referer, which may carry tokens; cookies travel
    through the scoped cookie file instead, never as a header.
    """
    safe = {}
    for name, value in (raw or {}).items():
        try:
            key = name.lower()
        except AttributeError:
            continue
        if key in _STRIP_CAPTURE_HEADERS:
            continue
        safe[name] = value
    return safe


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
                 downloader_cls=YtDlpDownloader, on_percent=None):
        self.session = session
        self.config = config
        self.log = log
        self.names = names
        self.downloader_cls = downloader_cls
        self.on_percent = on_percent
        # One origin for the whole signed job, snapshotted once from the
        # run's private runtime key. A public run stays public — a linked
        # card whose origin happens to sit in the enabled-origins list
        # never promotes it — and a card outside the job's origin keeps
        # the public paths.
        self.sign_in_origin = site_profile.runtime_origin(config)

    def _signed(self, card: Card) -> bool:
        """This card belongs to the job's signed origin; everything else
        keeps the public paths."""
        if not self.sign_in_origin:
            return False
        try:
            return site_profile.origin_key(card.detail_url) == self.sign_in_origin
        except ValueError:
            return False

    def _signed_referer(self, card: Card) -> str:
        """The referer a signed job sends: the origin only.

        The card URL can carry session tokens a media CDN has no business
        seeing, so a signed playback never replays it.
        """
        if self.sign_in_origin:
            return self.sign_in_origin
        try:
            return site_profile.origin_key(card.detail_url)
        except ValueError:
            return card.detail_url

    def _make_downloader(self, config: dict):
        # Only pass on_percent when set, so downloader fakes that take
        # (config, log) keep working.
        if self.on_percent is None:
            return self.downloader_cls(config, self.log)
        return self.downloader_cls(config, self.log, on_percent=self.on_percent)

    async def fetch(self, card: Card) -> Outcome:
        probe = self._make_downloader(self.config)
        if probe.is_likely_supported(card.detail_url):
            self.log("  yt-dlp: native extractor available — downloading directly...")
            if self._signed(card):
                # The listing navigation has already populated the signed
                # session; the export travels on the private exact-origin
                # transport. A native extractor can still refuse: some
                # inspect the public jar for auth markers, which a signed
                # job leaves empty on purpose. A failed native attempt
                # therefore falls through to the signed browser paths —
                # a login wall confirmed THERE carries the re-sign
                # guidance, and if neither safe route can retrieve the
                # media, the fallback's own concise outcome ends the card.
                cookies = await self.session.cookies(card.detail_url)
                if await probe.download(card.detail_url, cookies=cookies):
                    return Outcome(True, os.path.basename(probe.last_filepath), "")
                if getattr(probe, "auth_required", False):
                    self.log("  yt-dlp: native extraction wants sign-in "
                             "evidence the safe transport does not show — "
                             "trying the signed browser paths...")
                else:
                    self.log("  yt-dlp: native download failed — trying the "
                             "signed browser paths...")
            elif await probe.download(card.detail_url):
                return Outcome(True, os.path.basename(probe.last_filepath), "")
            else:
                # A public native failure ends the card exactly as before.
                return Outcome(False, "", DOWNLOAD_FAILED)

        page, _ = await self.session.render_detail(card.detail_url)
        if not page.success:
            if self._signed(card):
                # Render error text can embed the tokenized page URL.
                self.log("  Could not load the video page: details withheld")
            else:
                self.log(f"  Could not load the video page: {page.error}")
            return Outcome(False, "", NO_VIDEO)
        if self._signed(card) and is_sign_in_wall(page):
            # The signed detail page is a login screen: no parsing, no
            # playback — stop the whole run with the guidance instead.
            raise SignInWallError(SIGN_IN_WALL_MESSAGE)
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
        filename = await self._download(card, stem, best["url"],
                                        safe_capture_headers(best["request_headers"]))
        if filename:
            return Outcome(True, filename, "")
        return Outcome(False, "", DOWNLOAD_FAILED)

    async def _download(self, card: Card, stem: str, media_url: str, headers: dict) -> str:
        """Download ``media_url`` as ``stem``; the saved file name, or "" on failure."""
        if self._signed(card):
            headers.update({"Referer": self._signed_referer(card),
                            "User-Agent": self.session.user_agent})
        else:
            headers.update({"Referer": card.detail_url,
                            "User-Agent": self.session.user_agent})
        # Escape "%" so yt-dlp takes the title literally, not as a template field.
        escaped = stem.replace("%", "%%")
        outtmpl = os.path.join(self.config.get("download_dir", ""), f"{escaped}.%(ext)s")
        downloader = self._make_downloader(dict(self.config, outtmpl=outtmpl))
        if self._signed(card):
            # The actual target URL (path included): the jar's rules decide
            # what the browser would have sent, then the session bounds the
            # export to the signed origin.
            cookies = await self.session.cookies(media_url)
        else:
            # Public jobs keep the existing fallback semantics untouched.
            cookies = await self.session.cookies(card.detail_url)
        if not await downloader.download(media_url, extra_headers=headers, cookies=cookies):
            return ""
        return os.path.basename(downloader.last_filepath) or f"{stem}.mp4"
