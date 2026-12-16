"""engine.resolver: one card -> one downloaded file, three paths (spec G6/G7).

The session and downloader are fakes: no browser, no network, no download.
"""

import os

import pytest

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


async def test_downloader_does_not_expand_a_collection(monkeypatch):
    from yt_dlp.extractor.common import InfoExtractor

    from downloader import _SingleVideoYoutubeDL

    class CollectionIE(InfoExtractor):
        _VALID_URL = r"test:collection"

        def _real_extract(self, url):
            def entries():
                pytest.fail("The downloader tried to expand a collection")
                yield

            return self.playlist_result(entries(), "collection")

    monkeypatch.setattr(_SingleVideoYoutubeDL, "add_default_info_extractors",
                        lambda ydl: ydl.add_info_extractor(CollectionIE()))
    logs = []
    dl = YtDlpDownloader({}, logs.append)
    assert not await dl.download("test:collection")
    assert any("resolved to a collection" in line for line in logs)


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


# ---------------------------------------------------------------------------
# Dedicated site sign-in: cookie scoping at the resolver
# ---------------------------------------------------------------------------

ORIGIN = "https://example-site.com"


def _signed_resolver(session, native=True, ok=True):
    """A resolver for a signed run (the job's private runtime origin)."""
    from engine import site_profile
    FakeDownloader.native, FakeDownloader.ok, FakeDownloader.calls = native, ok, []
    FakeDownloader.fail_urls = set()
    config = {"download_dir": "D:/dl",
              site_profile.RUNTIME_ORIGIN_KEY: ORIGIN}
    return VideoResolver(session, config, lambda _m: None, NameAllocator(),
                         downloader_cls=FakeDownloader)


async def test_native_signed_run_passes_scoped_cookies():
    # The most important correctness gap from research: path 1 (native
    # extractor) must pass the session's origin-scoped cookies for a signed run.
    session = FakeSession()
    outcome = await _signed_resolver(session, native=True).fetch(card())
    assert outcome == Outcome(ok=True, filename="Yt Title.mp4", reason="")
    call = FakeDownloader.calls[0]
    assert call["url"] == DETAIL
    assert [c["name"] for c in call["cookies"]] == ["sid"]
    assert all(c["domain"] == "example-site.com" for c in call["cookies"])


async def test_native_public_run_passes_no_cookies():
    # Public native calls are unchanged: no cookie file is written.
    session = FakeSession()
    outcome = await _resolver(session, native=True).fetch(card())
    assert outcome.ok
    assert FakeDownloader.calls[0]["cookies"] is None


async def test_public_run_with_enabled_origin_is_not_promoted():
    # A card whose origin sits in the enabled-origins list is NOT promoted to a
    # signed job: only the private runtime snapshot origin (which
    # MainWindow.start_run derives on the deep copy) makes a job signed.
    from engine import site_profile
    session = FakeSession()
    FakeDownloader.native, FakeDownloader.ok, FakeDownloader.calls = True, True, []
    FakeDownloader.fail_urls = set()
    config = {"download_dir": "D:/dl",
              site_profile.CONFIG_ORIGIN_LIST_KEY: [ORIGIN]}
    resolver = VideoResolver(session, config, lambda _m: None, NameAllocator(),
                             downloader_cls=FakeDownloader)
    outcome = await resolver.fetch(card())
    assert outcome.ok
    # Public path: the native call gets no cookie export.
    assert FakeDownloader.calls[0]["cookies"] is None


def _auth_rejecting_native_downloader():
    """A downloader whose native attempt rejects auth, but whose fallback
    direct-media download (config carries an outtmpl) succeeds."""
    from engine import site_profile

    class _AuthRejectingDownloader:
        calls = []

        def __init__(self, config, log=None):
            self.config = config
            self.auth_required = False
            self.last_filepath = ""

        def is_likely_supported(self, url):
            return True

        async def download(self, url, *, extra_headers=None, cookies=None):
            _AuthRejectingDownloader.calls.append({
                "url": url, "cookies": cookies,
                "outtmpl": self.config.get("outtmpl")})
            if not self.config.get("outtmpl"):
                # The native probe: yt-dlp refuses without sign-in evidence.
                self.auth_required = True
                return False
            # The signed browser fallback's direct-media download succeeds.
            self.last_filepath = self.config["outtmpl"].replace("%(ext)s", "mp4")
            return True

    _AuthRejectingDownloader.calls = []
    return _AuthRejectingDownloader


async def test_signed_native_auth_reject_falls_back_to_browser_direct_media():
    # A signed matching-origin card whose native extractor rejects auth (even
    # though the browser is signed in) falls through to the signed browser
    # paths: the direct media link is resolved and the outcome succeeds.
    from engine import site_profile

    cls = _auth_rejecting_native_downloader()
    session = FakeSession(html=DIRECT)
    config = {"download_dir": "D:/dl",
              site_profile.RUNTIME_ORIGIN_KEY: ORIGIN}
    resolver = VideoResolver(session, config, lambda _m: None, NameAllocator(),
                             downloader_cls=cls)
    outcome = await resolver.fetch(card())

    assert outcome.ok and outcome.filename == "Rainy Harbor.mp4"
    # The native detail attempt ran first, then the signed browser direct media.
    assert [c["url"] for c in cls.calls] == [
        DETAIL, "https://example-site.com/media/rh.mp4"]
    assert all(c["cookies"] for c in cls.calls)


async def test_signed_native_auth_reject_login_wall_still_stops_run():
    # A signed card whose native extractor rejects auth AND whose browser page
    # is a confirmed login wall still stops the run with the re-sign guidance:
    # the wall is confirmed by browser evidence, not the native flag alone.
    from engine import site_profile
    from engine.signin import SignInWallError

    cls = _auth_rejecting_native_downloader()
    login_form = ('<html><body><form action="/login">'
                  '<input type="password" name="p"></form></body></html>')
    session = FakeSession(html=login_form)
    config = {"download_dir": "D:/dl",
              site_profile.RUNTIME_ORIGIN_KEY: ORIGIN}
    resolver = VideoResolver(session, config, lambda _m: None, NameAllocator(),
                             downloader_cls=cls)
    with pytest.raises(SignInWallError):
        await resolver.fetch(card())


async def test_public_native_failure_does_not_fall_back():
    # A public native download failure ends the card as before: no signed
    # browser fallback, no cookie export.
    session = FakeSession()
    FakeDownloader.native, FakeDownloader.ok, FakeDownloader.calls = True, False, []
    FakeDownloader.fail_urls = set()
    resolver = VideoResolver(session, {"download_dir": "D:/dl"},
                             lambda _m: None, NameAllocator(),
                             downloader_cls=FakeDownloader)
    outcome = await resolver.fetch(card())
    assert outcome == Outcome(ok=False, filename="", reason="Download failed")
    assert session.detail_calls == []      # the browser path was never tried


def test_safe_capture_headers_strips_sensitive_headers():
    from engine.resolver import safe_capture_headers
    raw = {"Cookie": "sid=1", "Authorization": "Bearer secret",
           "Proxy-Authorization": "Basic y", "Referer": "https://evil/x?token=1",
           "x-token": "keep-me"}
    assert safe_capture_headers(raw) == {"x-token": "keep-me"}


async def test_fallback_strips_sensitive_headers_and_tokenized_referer():
    events = [
        {"event_type": "request", "url": "https://cdn.example-site.com/nb_720p.mp4",
         "headers": {"Cookie": "sid=1; pref=2", "Authorization": "Bearer secret",
                     "Proxy-Authorization": "Basic y", "x-token": "keep-me",
                     "Referer": "https://evil.example/x?token=leakme"}},
        {"event_type": "response", "url": "https://cdn.example-site.com/nb_720p.mp4",
         "status": 200, "headers": {"content-type": "video/mp4"}},
    ]
    session = FakeSession(html=NO_MEDIA, events=events)
    await _resolver(session).fetch(card(text="night bus card"))
    headers = FakeDownloader.calls[0]["headers"]
    assert headers.get("x-token") == "keep-me"
    lowered = {k.lower() for k in headers}
    assert not lowered & {"cookie", "authorization", "proxy-authorization"}
    assert headers["Referer"] == DETAIL          # clean referer, no token
    assert headers["User-Agent"] == "UA-test"


# ---------------------------------------------------------------------------
# Dedicated site sign-in: downloader cookie hygiene
# ---------------------------------------------------------------------------

def test_cookie_file_normalizes_session_expiry_to_zero():
    # Playwright marks session cookies with expires == -1; Netscape means 0.
    from downloader import YtDlpDownloader
    from pathlib import Path as _Path
    cookies = [{"name": "sid", "value": "1", "domain": "example.com",
                "path": "/", "expires": -1, "secure": True}]
    path = YtDlpDownloader._write_cookie_file(cookies)
    try:
        lines = _Path(path).read_text(encoding="utf-8").splitlines()
        record = [line for line in lines if line.startswith("example.com")][0]
        fields = record.split("\t")
        assert fields[4] == "0"            # expires column -> 0, never -1
        assert fields[3] == "TRUE"         # secure
    finally:
        os.unlink(path)


async def test_download_cleans_cookie_file_on_options_failure(tmp_path, monkeypatch):
    from downloader import YtDlpDownloader
    written = tmp_path / "cookies.txt"
    written.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    dl = YtDlpDownloader({}, lambda _m: None)
    monkeypatch.setattr(dl, "_write_cookie_file", lambda cookies: str(written))

    def boom(*_args, **_kwargs):
        raise RuntimeError("options boom")

    monkeypatch.setattr(dl, "_build_opts", boom)
    try:
        await dl.download("https://example.com/video",
                          cookies=[{"name": "a", "value": "b", "domain": "x",
                                    "path": "/"}])
    except RuntimeError:
        pass
    assert not written.exists()            # the private temp file never leaks


async def test_download_does_not_log_cookie_values(monkeypatch):
    from downloader import YtDlpDownloader

    async def _fake_to_thread(_fn):
        return 0

    monkeypatch.setattr("downloader.asyncio.to_thread", _fake_to_thread)
    logs = []
    dl = YtDlpDownloader({}, logs.append)
    ok = await dl.download("https://example.com/video",
                           cookies=[{"name": "sid", "value": "supersecret-token",
                                     "domain": "example.com", "path": "/"}])
    assert ok is True
    assert not any("supersecret-token" in line for line in logs)


def test_signed_cookie_jar_keeps_host_only_cookie_on_its_exact_host():
    # The wrapper's jar policy must stop a host-only session cookie from being
    # replayed to a sibling subdomain: http.cookiejar's default policy sends
    # example.test to child.example.test (verified against YoutubeDLCookieJar).
    import time

    from downloader import _apply_exact_host_cookie_policy
    from yt_dlp.cookies import YoutubeDLCookieJar

    expires = int(time.time()) + 3600
    cookies = [{"name": "sid", "value": "secret-token", "domain": "example.test",
                "path": "/", "expires": expires, "secure": False}]
    path = YtDlpDownloader._write_cookie_file(cookies)
    try:
        jar = YoutubeDLCookieJar()
        jar.load(path)
        _apply_exact_host_cookie_policy(jar)

        owner = [c.name for c in jar.get_cookies_for_url(
            "https://example.test/video/one/")]
        assert owner == ["sid"]

        child = [c.name for c in jar.get_cookies_for_url(
            "https://child.example.test/video/one/")]
        assert child == []

        unrelated = [c.name for c in jar.get_cookies_for_url(
            "https://other.test/video/one/")]
        assert unrelated == []
    finally:
        os.unlink(path)


def test_cookie_jar_exports_domain_cookie_scoped_to_its_domain():
    # A Domain cookie (.example.test) is exported with include_subdomains=TRUE
    # and reaches the owner and its own subdomains, but never an unrelated
    # host; a host-only cookie in the same export stays on the exact host only.
    import time

    from downloader import _apply_exact_host_cookie_policy
    from yt_dlp.cookies import YoutubeDLCookieJar

    expires = int(time.time()) + 3600
    cookies = [
        {"name": "host", "value": "h", "domain": "example.test",
         "path": "/", "expires": expires, "secure": False},
        {"name": "domain", "value": "d", "domain": ".example.test",
         "path": "/", "expires": expires, "secure": False},
    ]
    path = YtDlpDownloader._write_cookie_file(cookies)
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
        host_line = next(l for l in lines if l.startswith("example.test\t"))
        domain_line = next(l for l in lines if l.startswith(".example.test\t"))
        assert host_line.split("\t")[1] == "FALSE"       # host-only, exact host
        assert domain_line.split("\t")[1] == "TRUE"      # Domain cookie

        jar = YoutubeDLCookieJar()
        jar.load(path)
        _apply_exact_host_cookie_policy(jar)

        def names(u):
            return sorted(c.name for c in jar.get_cookies_for_url(u))

        # The owner reads both; a child subdomain reads only the Domain cookie;
        # an unrelated host reads neither.
        assert names("https://example.test/video/one/") == ["domain", "host"]
        assert names("https://child.example.test/video/one/") == ["domain"]
        assert names("https://other.test/video/one/") == []
    finally:
        os.unlink(path)


@pytest.mark.integration
def test_signed_transport_scopes_cookie_to_exact_origin_only():
    # The signed download's private transport must send the browser cookie to
    # the job's exact origin and strip it on a redirect to a different origin
    # (here a second loopback port), while the public ydl.cookiejar — the one
    # FFmpeg reads for -cookies — stays empty.
    import http.server
    import threading
    import time

    from downloader import _SingleVideoYoutubeDL, _wire_signed_transport
    from yt_dlp.networking import Request

    origin_seen = []
    landing_seen = []

    class _Landing(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            landing_seen.append(self.headers.get("Cookie") or "")
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    landing = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Landing)
    threading.Thread(target=landing.serve_forever, daemon=True).start()

    class _Origin(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            origin_seen.append(self.headers.get("Cookie") or "")
            self.send_response(302)
            self.send_header("Location",
                             f"http://127.0.0.1:{landing.server_port}/land")
            self.end_headers()

    origin = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Origin)
    threading.Thread(target=origin.serve_forever, daemon=True).start()

    origin_url = f"http://127.0.0.1:{origin.server_port}"
    cookie = {"name": "sid", "value": "token", "domain": "127.0.0.1",
              "path": "/", "expires": int(time.time()) + 3600, "secure": False}
    cookie_file = YtDlpDownloader._write_cookie_file([cookie])
    try:
        with _SingleVideoYoutubeDL({"quiet": True}) as ydl:
            assert list(ydl.cookiejar) == []        # signed: public jar empty
            assert _wire_signed_transport(ydl, cookie_file, origin_url)
            assert list(ydl.cookiejar) == []        # still empty after wiring
            ydl.urlopen(Request(origin_url + "/go")).read()

        assert any("sid=token" in c for c in origin_seen)
        # The redirect was followed (the landing server saw the request) but
        # without the cookie: the second loopback origin got nothing.
        assert landing_seen and not any("sid=token" in c for c in landing_seen)
    finally:
        os.unlink(cookie_file)
        origin.shutdown()
        origin.server_close()
        landing.shutdown()
        landing.server_close()


async def test_on_percent_reaches_the_downloader():
    seen = {}

    class Sub(FakeDownloader):
        def __init__(self, config, log=None, on_percent=None):
            super().__init__(config, log)
            seen["cb"] = on_percent

    def cb(_pct):
        pass

    FakeDownloader.native, FakeDownloader.ok, FakeDownloader.calls = False, True, []
    FakeDownloader.fail_urls = set()
    resolver = VideoResolver(FakeSession(), {"download_dir": "D:/dl"}, lambda _m: None,
                             NameAllocator(), downloader_cls=Sub, on_percent=cb)
    outcome = await resolver.fetch(card())
    assert outcome.ok
    assert seen["cb"] is cb


async def test_no_on_percent_keeps_two_arg_construction():
    outcome = await _resolver(FakeSession()).fetch(card())
    assert outcome.ok
