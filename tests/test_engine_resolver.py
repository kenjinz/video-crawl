"""engine.resolver: one card -> one downloaded file, three paths (spec G6/G7).

The session and downloader are fakes: no browser, no network, no download.
"""

import os

from analyzer.crawl import PageResult
from downloader import YtDlpDownloader
from engine.naming import NameAllocator
from engine.reader import Card
from engine.resolver import Outcome, VideoResolver

DETAIL = "https://example-site.com/video/rainy-harbor/"


def _page(html: str, url: str = DETAIL, ok: bool = True) -> PageResult:
    return PageResult(url=url, success=ok, status_code=200 if ok else None,
                      html=html, raw_html=html, markdown="")


DIRECT = ('<html><head><meta property="og:title" content="Rainy Harbor - Example Site">'
          '<meta property="og:site_name" content="Example Site"></head><body>'
          '<a download href="/media/rh.mp4">DL</a></body></html>')
NO_MEDIA = '<html><head><title>Night Bus</title></head><body><h1>Night Bus</h1></body></html>'
UNTITLED_DIRECT = '<html><body><a href="/media/x.mp4">DL</a></body></html>'


class FakeSession:
    user_agent = "UA-test"

    def __init__(self, html=DIRECT, events=None, ok=True):
        self.html, self.events, self.ok = html, events or [], ok
        self.detail_calls = []

    async def render_detail(self, url, play_js=""):
        self.detail_calls.append((url, play_js))
        return _page(self.html, url, self.ok), (self.events if play_js else [])

    async def cookies(self, url):
        return [{"name": "sid", "value": "1", "domain": "example-site.com", "path": "/"}]


class FakeDownloader:
    native = False
    ok = True
    fail_urls = set()
    calls = []

    def __init__(self, config, log=None):
        self.config = config
        self.last_filepath = ""

    def is_likely_supported(self, url):
        return self.native

    async def download(self, url, *, extra_headers=None, cookies=None):
        FakeDownloader.calls.append({"url": url, "headers": extra_headers,
                                     "cookies": cookies, "outtmpl": self.config.get("outtmpl")})
        if self.config.get("outtmpl"):
            self.last_filepath = self.config["outtmpl"].replace("%(ext)s", "mp4")
        else:
            self.last_filepath = os.path.join("D:/dl", "Yt Title.mp4")
        return self.ok and url not in FakeDownloader.fail_urls


def _resolver(session, native=False, ok=True, names=None):
    FakeDownloader.native, FakeDownloader.ok, FakeDownloader.calls = native, ok, []
    FakeDownloader.fail_urls = set()
    config = {"download_dir": "D:/dl"}
    return VideoResolver(session, config, lambda _m: None, names or NameAllocator(),
                         downloader_cls=FakeDownloader)


def card(text="[Mira Sol] Rainy Harbor", url=DETAIL):
    return Card(detail_url=url, text=text, position=1, page=1)


async def test_native_site_uses_ytdlp_on_page_url():
    session = FakeSession()
    outcome = await _resolver(session, native=True).fetch(card())
    assert outcome == Outcome(ok=True, filename="Yt Title.mp4", reason="")
    assert FakeDownloader.calls[0]["url"] == DETAIL
    assert FakeDownloader.calls[0]["outtmpl"] is None
    assert session.detail_calls == []


async def test_direct_link_names_file_from_video_title():
    outcome = await _resolver(FakeSession()).fetch(card())
    call = FakeDownloader.calls[0]
    assert call["url"] == "https://example-site.com/media/rh.mp4"
    assert call["outtmpl"] == os.path.join("D:/dl", "Rainy Harbor.%(ext)s")
    assert call["headers"] == {"Referer": DETAIL, "User-Agent": "UA-test"}
    assert call["cookies"][0]["name"] == "sid"
    assert outcome == Outcome(ok=True, filename="Rainy Harbor.mp4", reason="")


async def test_falls_back_to_playback_capture():
    events = [
        {"event_type": "request", "url": "https://cdn.example-site.com/nb_720p.mp4",
         "headers": {"x-token": "t"}},
        {"event_type": "response", "url": "https://cdn.example-site.com/nb_720p.mp4",
         "status": 206, "headers": {"content-type": "video/mp4"}},
    ]
    session = FakeSession(html=NO_MEDIA, events=events)
    outcome = await _resolver(session).fetch(card(text="night bus card"))
    assert outcome.ok and outcome.filename == "Night Bus.mp4"
    assert session.detail_calls[1][1]  # second render pressed play
    call = FakeDownloader.calls[0]
    assert call["url"] == "https://cdn.example-site.com/nb_720p.mp4"
    assert call["headers"]["x-token"] == "t"
    assert call["headers"]["Referer"] == DETAIL


async def test_title_falls_back_to_card_text():
    outcome = await _resolver(FakeSession(html=UNTITLED_DIRECT)).fetch(card(text="Card Text"))
    assert outcome.filename == "Card Text.mp4"


async def test_same_title_twice_in_run_gets_numbered():
    names = NameAllocator()
    first = await _resolver(FakeSession(), names=names).fetch(card())
    second = await _resolver(FakeSession(), names=names).fetch(
        card(url="https://example-site.com/video/rainy-harbor-2/"))
    assert (first.filename, second.filename) == ("Rainy Harbor.mp4", "Rainy Harbor (2).mp4")


async def test_unresolvable_returns_reason():
    outcome = await _resolver(FakeSession(html=NO_MEDIA)).fetch(card())
    assert outcome == Outcome(ok=False, filename="", reason="Could not resolve a video URL")
    failed_page = await _resolver(FakeSession(ok=False)).fetch(card())
    assert failed_page.reason == "Could not resolve a video URL"


async def test_download_failure_reason():
    outcome = await _resolver(FakeSession(), ok=False).fetch(card())
    assert outcome == Outcome(ok=False, filename="", reason="Download failed")


def test_downloader_reports_final_path():
    dl = YtDlpDownloader({"download_dir": "D:/dl"}, lambda _m: None)
    opts = dl._build_opts()
    assert opts["post_hooks"]
    opts["post_hooks"][0]("D:/dl/Final Name.mp4")
    assert dl.last_filepath == "D:/dl/Final Name.mp4"


async def test_percent_in_title_is_escaped_for_ytdlp():
    html = DIRECT.replace("Rainy Harbor - Example Site", "100% Pure")
    await _resolver(FakeSession(html=html)).fetch(card())
    assert FakeDownloader.calls[0]["outtmpl"] == os.path.join("D:/dl", "100%% Pure.%(ext)s")


async def test_failed_direct_link_falls_back_to_playback_capture():
    events = [
        {"event_type": "request", "url": "https://cdn.example-site.com/rh_720p.mp4", "headers": {}},
        {"event_type": "response", "url": "https://cdn.example-site.com/rh_720p.mp4",
         "status": 200, "headers": {"content-type": "video/mp4"}},
    ]
    session = FakeSession(events=events)
    resolver = _resolver(session)
    FakeDownloader.fail_urls = {"https://example-site.com/media/rh.mp4"}
    outcome = await resolver.fetch(card())
    assert [c["url"] for c in FakeDownloader.calls] == [
        "https://example-site.com/media/rh.mp4", "https://cdn.example-site.com/rh_720p.mp4"]
    assert outcome == Outcome(ok=True, filename="Rainy Harbor.mp4", reason="")
