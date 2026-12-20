"""Offline regression tests for optional dedicated per-site sign-in.

The application owner (GLM) owns the code under test; these tests pin its
public behavior.  Unit tests here launch no browser; the two integration tests
(``-m integration``) use headless Chromium against a loopback server in
``tmp_path`` only: seed a persistent HttpOnly cookie in a first Playwright
context, close it fully, then reopen the dedicated profile through the real
headless ``EngineSession``.
"""

import asyncio
import http.server
import threading
from pathlib import Path
from urllib.parse import urlunsplit

import pytest

import bootstrap
import config as cfg

sp = pytest.importorskip("engine.site_profile")
signin = pytest.importorskip("engine.signin")


# --------------------------------------------------------------------------- #
# Config: the enabled-origins list
# --------------------------------------------------------------------------- #

def test_signin_origins_defaults_to_empty_list():
    assert cfg.DEFAULT_CONFIG.get("signin_origins") == []


def test_saved_config_roundtrips_the_enabled_origins():
    cfg.save_config({"signin_origins": ["https://example.com"], "url_history": []})
    loaded = cfg.load_config()
    assert loaded["signin_origins"] == ["https://example.com"]


# --------------------------------------------------------------------------- #
# origin_key: canonicalization and rejection
# --------------------------------------------------------------------------- #

def test_origin_key_drops_path_query_and_fragment():
    assert sp.origin_key("https://example.com/a/b?c=1#frag") == "https://example.com"
    assert sp.origin_key("https://example.com") == "https://example.com"


def test_origin_key_lowercases_host_and_scheme():
    assert sp.origin_key("HTTPS://Example.COM/path") == "https://example.com"


def test_origin_key_normalizes_default_ports():
    assert sp.origin_key("https://example.com:443/x") == "https://example.com"
    assert sp.origin_key("http://example.com:80/x") == "http://example.com"


def test_origin_key_keeps_explicit_nondefault_port():
    assert sp.origin_key("http://example.com:8080/x") == "http://example.com:8080"
    assert sp.origin_key("https://example.com:444/x") == "https://example.com:444"


def test_origin_key_keeps_scheme_distinct():
    assert sp.origin_key("http://example.com/x") == "http://example.com"
    assert sp.origin_key("https://example.com/x") == "https://example.com"
    assert sp.origin_key("http://example.com/x") != sp.origin_key("https://example.com/x")


def test_origin_key_encodes_idna_host():
    assert sp.origin_key("https://B\u00dcCHER.example/x") == "https://xn--bcher-kva.example"


@pytest.mark.parametrize("bad", [
    "",
    "   ",
    "not-a-url",
    "ftp://example.com/x",
    "file:///etc/passwd",
    "https://",
    "https:///no-host",
    "https://user:pass@example.com/x",
    "https://user@example.com/x",
])
def test_origin_key_rejects_malformed_input(bad):
    with pytest.raises(ValueError):
        sp.origin_key(bad)


# --------------------------------------------------------------------------- #
# profile_dir: private, deterministic, traversal-safe
# --------------------------------------------------------------------------- #

def test_profile_dir_is_deterministic_for_the_same_origin():
    assert sp.profile_dir("https://example.com/a") == sp.profile_dir("https://example.com/b?x=1#f")


def test_profile_dir_is_under_the_app_profiles_root():
    directory = sp.profile_dir("https://example.com/x")
    assert directory.parent == bootstrap.app_data_dir() / "profiles"


def test_profile_dir_uses_a_single_safe_child_name():
    name = sp.profile_dir("https://example.com/x").name
    assert "/" not in name and "\\" not in name
    assert name not in ("", ".", "..")
    assert not Path(name).is_absolute()


def test_profile_dir_is_different_for_different_origins():
    a = sp.profile_dir("https://example.com/x")
    b = sp.profile_dir("https://other.example.com/x")
    c = sp.profile_dir("http://example.com/x")
    d = sp.profile_dir("https://example.com:8443/x")
    assert len({a, b, c, d}) == 4


def test_profile_dir_ignores_path_query_fragment():
    assert (sp.profile_dir("https://example.com/video/a/")
            == sp.profile_dir("https://example.com/"))


def test_profile_dir_rejects_invalid_origin():
    with pytest.raises(ValueError):
        sp.profile_dir("not-a-url")


# --------------------------------------------------------------------------- #
# The enabled-origins list (opt-in metadata only)
# --------------------------------------------------------------------------- #

def test_is_enabled_false_without_the_key():
    assert sp.is_enabled({}, "https://example.com/x") is False
    assert sp.is_enabled({"signin_origins": []}, "https://example.com/x") is False


def test_is_enabled_true_for_the_enabled_origin_only():
    config = {"signin_origins": ["https://example.com"]}
    assert sp.is_enabled(config, "https://example.com/video/a/") is True
    assert sp.is_enabled(config, "https://other.example.com/x") is False
    assert sp.is_enabled(config, "http://example.com/x") is False


def test_is_enabled_ignores_path_when_matching():
    config = {"signin_origins": ["https://example.com"]}
    assert sp.is_enabled(config, "https://example.com/anything/deep/") is True


def test_set_origin_enabled_toggles_and_normalizes():
    config = {"signin_origins": []}
    assert sp.set_origin_enabled(config, "https://example.com/video/a/", True) is True
    assert config["signin_origins"] == ["https://example.com"]
    # Idempotent: enabling again is a no-op.
    assert sp.set_origin_enabled(config, "https://example.com/x", True) is False
    # Disabling removes it but keeps the local profile (nothing here deletes).
    assert sp.set_origin_enabled(config, "https://example.com/x", False) is True
    assert config["signin_origins"] == []


def test_enabled_origins_drops_malformed_entries():
    config = {"signin_origins": ["https://example.com", "not a url", 42,
                                 "https://example.com"]}
    assert sp.enabled_origins(config) == ["https://example.com"]


def test_cookies_bound_to_origin_drops_foreign_hosts():
    cookies = [
        {"name": "sid", "value": "1", "domain": "example.com", "path": "/"},
        {"name": "sso", "value": "2", "domain": "login-provider.net", "path": "/"},
        {"name": "sub", "value": "3", "domain": "sub.example.com", "path": "/"},
    ]
    kept = sp.cookies_bound_to_origin(cookies, "https://example.com")
    assert [c["name"] for c in kept] == ["sid", "sub"]


def test_cookies_bound_to_origin_keeps_parent_domain_cookie():
    # A leading-dot Domain cookie applies to its whole subtree, so it stays
    # when the signed origin host is the domain itself or any descendant of
    # it (www.example.test is a descendant of example.test).
    cookies = [{"name": "sid", "value": "1", "domain": ".example.test", "path": "/"}]
    assert [c["name"] for c in sp.cookies_bound_to_origin(
        cookies, "https://www.example.test")] == ["sid"]
    assert [c["name"] for c in sp.cookies_bound_to_origin(
        cookies, "https://example.test")] == ["sid"]
    assert sp.cookies_bound_to_origin(cookies, "https://other.test") == []


def test_log_safe_url_returns_origin_only():
    # Signed-job logging redacts a URL to its canonical origin: no path,
    # query, fragment, credentials or tokens ride along.
    assert sp.log_safe_url(
        "https://www.example.test/video/abc123?token=secret#frag") == \
        "https://www.example.test"
    assert sp.log_safe_url("https://example.test/") == "https://example.test"
    assert sp.log_safe_url("not a url") == "<not a valid URL>"


# --------------------------------------------------------------------------- #
# profile_lock: exclusive, nonblocking, independent per directory
# --------------------------------------------------------------------------- #

def test_profile_lock_is_exclusive_and_releases(tmp_path):
    lock = sp.profile_lock(tmp_path / "profile")
    assert lock.try_lock() is True
    contender = sp.profile_lock(tmp_path / "profile")
    assert contender.try_lock() is False        # nonblocking, no steal
    lock.unlock()
    assert contender.try_lock() is True         # retry succeeds after release
    contender.unlock()


def test_profile_locks_are_independent_between_directories(tmp_path):
    a = sp.profile_lock(tmp_path / "profile-a")
    b = sp.profile_lock(tmp_path / "profile-b")
    assert a.try_lock() is True
    assert b.try_lock() is True                 # unrelated profiles don't contend
    a.unlock()
    b.unlock()


def test_profile_lock_supports_context_manager(tmp_path):
    with sp.profile_lock(tmp_path / "profile") as held:
        other = sp.profile_lock(tmp_path / "profile")
        assert other.try_lock() is False
    assert other.try_lock() is True             # released on __exit__
    other.unlock()


# --------------------------------------------------------------------------- #
# Sign-in wall detection (pure helper)
# --------------------------------------------------------------------------- #

def _page(url="https://example.com/listing", status=200, success=True,
          html="", raw_html=""):
    from analyzer.crawl import PageResult
    return PageResult(url=url, success=success, status_code=status, html=html,
                      raw_html=raw_html or html, markdown="")


_LOGIN_FORM = ('<html><body><form action="/login">'
               '<input type="password" name="p"></form></body></html>')
_HIDDEN_FORM = ('<html><body><form style="display:none">'
                '<input type="password" name="p"></form>'
                '<a href="/video/x">video</a></body></html>')


def test_signin_wall_detects_http_401():
    assert sp.is_sign_in_wall(_page(status=401, success=False, html="")) is True


def test_signin_wall_detects_login_redirect_with_form():
    assert sp.is_sign_in_wall(_page(url="https://example.com/login", html=_LOGIN_FORM)) is True


def test_signin_wall_detects_dominant_password_form():
    assert sp.is_sign_in_wall(_page(url="https://example.com/listing", html=_LOGIN_FORM)) is True


def test_signin_wall_ignores_bare_403():
    assert sp.is_sign_in_wall(_page(status=403, success=False, html="")) is False


def test_signin_wall_ignores_hidden_forms():
    assert sp.is_sign_in_wall(_page(html=_HIDDEN_FORM)) is False


def test_signin_wall_ignores_css_hidden_form_with_video():
    # A password form hidden via a CSS class alongside playable media is not a
    # login wall: the video is the expected content, whatever hidden login
    # markup the page also carries.
    html = ('<html><head><style>.hidden{display:none}</style></head><body>'
            '<form class="hidden" action="/login">'
            '<input type="password" name="p"></form>'
            '<video controls muted></video></body></html>')
    assert sp.is_sign_in_wall(_page(html=html)) is False


def test_signin_wall_ignores_incidental_login_link():
    html = ('<html><body><a href="/login">Sign in</a>'
            '<a href="/video/a">video</a></body></html>')
    assert sp.is_sign_in_wall(_page(html=html)) is False


def test_signin_wall_ignores_empty_listing():
    assert sp.is_sign_in_wall(_page(html="<html><body></body></html>")) is False


def test_signin_wall_ignores_generic_extraction_error():
    assert sp.is_sign_in_wall(_page(success=False, status=None, html="")) is False


# --------------------------------------------------------------------------- #
# The visible sign-in browser (fake launch)
# --------------------------------------------------------------------------- #

def _fake_playwright(records, *, cancel=None, goto_started=None):
    class _Page:
        async def goto(self, url):
            records.append(("goto", url))
            if goto_started is not None:
                goto_started.set()
            if cancel is not None:
                # Hold the navigation open until a shutdown request lands, so
                # a cancel can be observed mid-goto rather than after it.
                while not cancel.is_set():
                    await asyncio.sleep(0.01)

    class _Context:
        def __init__(self):
            self._page = _Page()
            self.closed = False

        async def new_page(self):
            return self._page

        async def wait_for_event(self, event):
            return object()          # the "close" event fired (user closed it)

        async def close(self):
            self.closed = True
            records.append(("close",))

    class _Chromium:
        def __init__(self, ctx):
            self._ctx = ctx

        async def launch_persistent_context(self, *args, **kwargs):
            records.append(("launch", args, kwargs))
            return self._ctx

    class _Playwright:
        def __init__(self):
            self.context = _Context()
            self.chromium = _Chromium(self.context)
            self.stopped = False

    class _AsyncPW:
        def __init__(self):
            self._pw = _Playwright()

        async def __aenter__(self):
            return self._pw

        async def __aexit__(self, *exc):
            self._pw.stopped = True

    return _AsyncPW()


async def test_run_sign_in_launches_visible_persistent_context(monkeypatch, tmp_path):
    records = []
    fake = _fake_playwright(records)

    # async_playwright() is a plain function that returns an async context
    # manager (the real one returns AsyncPlaywrightContextManager), so the
    # fake must match: a callable, not a coroutine.
    def factory():
        return fake

    monkeypatch.setattr("playwright.async_api.async_playwright", factory)

    directory = tmp_path / "profile"
    result = await signin.run_sign_in(
        "https://example.com", directory, log=lambda _m: None)

    assert result is True                            # normal user close
    launch = next(r for r in records if r[0] == "launch")
    assert launch[1] == (str(directory),)
    assert launch[2]["headless"] is False            # visible *only* here
    assert launch[2]["user_agent"]                   # desktop UA
    assert any(r[0] == "goto" and r[1] == "https://example.com" for r in records)


async def test_run_sign_in_rejects_invalid_url(monkeypatch):
    notes = []
    result = await signin.run_sign_in("not-a-url", "C:/x", log=notes.append)
    assert result is False
    assert any("not a valid site address" in n for n in notes)


async def test_run_sign_in_cancel_during_goto_closes_context(monkeypatch, tmp_path):
    # A shutdown request that lands while the first navigation is in flight
    # must still close the context and settle with False, never leave the
    # window (or its profile lock) open.
    cancel = threading.Event()
    goto_started = asyncio.Event()
    records = []
    fake = _fake_playwright(records, cancel=cancel, goto_started=goto_started)

    def factory():
        return fake

    monkeypatch.setattr("playwright.async_api.async_playwright", factory)

    directory = tmp_path / "profile"
    task = asyncio.ensure_future(signin.run_sign_in(
        "https://example.com", directory, log=lambda _m: None, cancel=cancel))

    await goto_started.wait()      # the navigation is now in flight
    cancel.set()                   # a shutdown request arrives mid-goto
    result = await task

    assert result is False
    assert any(r[0] == "close" for r in records)   # context was closed exactly once


# --------------------------------------------------------------------------- #
# Integration: closed then reopened dedicated headless context (loopback only)
# --------------------------------------------------------------------------- #

# A persistent cookie (Max-Age) so it survives the profile being fully closed
# and reopened: Chromium does not restore session cookies across launches.
_COOKIE_HEADER = "sid=secret-session-token; HttpOnly; Path=/; SameSite=Lax; Max-Age=3600"


class _AuthHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass

    def _send(self, code, body, headers=()):
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        return "sid=secret-session-token" in (self.headers.get("Cookie") or "")

    # The authed pages carry enough text and links that crawl4ai does not
    # flag them "near-empty" (its anti-bot guard rejects a bare 84-byte body
    # even on HTTP 200), while still exposing the marker each test asserts.
    _LISTING_AUTHED = (
        b"<!DOCTYPE html><html><head><title>Protected Listing</title></head><body>"
        b"<header><a href='/'>Home</a><a href='/about'>About</a></header>"
        b"<h1>protected-listing</h1><section class='grid'>"
        b"<div class='tile'><h3><a href='/detail'>Video One</a></h3></div>"
        b"<div class='tile'><h3><a href='/detail'>Video Two</a></h3></div>"
        b"<div class='tile'><h3><a href='/detail'>Video Three</a></h3></div>"
        b"<div class='tile'><h3><a href='/detail'>Video Four</a></h3></div>"
        b"<div class='tile'><h3><a href='/detail'>Video Five</a></h3></div>"
        b"</section><footer><a href='/about'>About this site</a></footer>"
        b"</body></html>"
    )

    _DETAIL_AUTHED = (
        b"<!DOCTYPE html><html><head><title>Protected Detail</title></head><body>"
        b"<h1>protected-detail</h1><p>A protected video page behind the "
        b"saved sign-in. The download link is only reachable when the cookie "
        b"is present.</p><a download href='/media/video.mp4'>Download</a>"
        b"<video controls muted></video></body></html>"
    )

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/seed":
            self._send(200, b"<html><body>seeded</body></html>",
                       [("Set-Cookie", _COOKIE_HEADER)])
        elif path == "/listing":
            if self._authed():
                self._send(200, self._LISTING_AUTHED)
            else:
                self._send(401, b"<html><body><form>"
                                b"<input type='password'></form>login required"
                                b"</body></html>")
        elif path == "/detail":
            if self._authed():
                self._send(200, self._DETAIL_AUTHED)
            else:
                self._send(401, b"<html><body>login required</body></html>")
        else:
            self._send(404, b"not found")


@pytest.fixture(scope="module")
def auth_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _AuthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def app_data_root(tmp_path, monkeypatch):
    """Redirect the app-data dir into tmp_path so no real profile is touched."""
    root = tmp_path / "appdata"
    monkeypatch.setattr(bootstrap, "app_data_dir", lambda: root)
    return root


def _signed_config(origin):
    return dict(cfg.DEFAULT_CONFIG,
                **{sp.CONFIG_ORIGIN_LIST_KEY: [origin],
                   sp.RUNTIME_ORIGIN_KEY: origin})


@pytest.mark.integration
async def test_closed_then_reopened_dedicated_context_sees_cookie(
        auth_server, app_data_root):
    from playwright.async_api import async_playwright

    from engine.session import EngineSession

    origin = auth_server                      # e.g. http://127.0.0.1:PORT
    directory = sp.profile_dir(origin + "/listing")
    assert directory.parent == app_data_root / "profiles"

    # 1. Seed a persistent HttpOnly cookie from FULL Chromium (channel="chromium"),
    #    the same binary the visible sign-in launcher opens, then close it fully
    #    so the cookie is flushed to the profile on disk. The default headless
    #    (headless shell) would not prove the launcher's profile reuse.
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            str(directory), headless=True, channel="chromium")
        page = await context.new_page()
        await page.goto(origin + "/seed")
        await context.close()

    # 2. Reopen the same dedicated profile through the real headless engine for
    #    the signed origin; listing and detail must see the cookie.
    async with EngineSession(_signed_config(origin), lambda _m: None) as session:
        listing = await session.render(origin + "/listing")
        assert listing.success
        assert "protected-listing" in listing.raw_html
        detail, _ = await session.render_detail(origin + "/detail")
        assert detail.success
        assert "protected-detail" in detail.raw_html

        # The signed session's cookie must also reach a native yt-dlp download
        # through the resolver: the same scoped export the real run uses.
        from engine.naming import NameAllocator
        from engine.reader import Card
        from engine.resolver import VideoResolver

        calls = []

        class FakeNativeDownloader:
            def __init__(self, config, log=None):
                self.last_filepath = ""

            def is_likely_supported(self, url):
                return True

            async def download(self, url, *, extra_headers=None, cookies=None):
                calls.append({"url": url, "cookies": cookies})
                self.last_filepath = "protected.mp4"
                return True

        resolver = VideoResolver(
            session, _signed_config(origin), lambda _m: None, NameAllocator(),
            downloader_cls=FakeNativeDownloader)
        outcome = await resolver.fetch(Card(
            detail_url=origin + "/detail", text="Video", position=1, page=1))
        assert outcome.ok is True
        assert calls, "the native downloader was never called"
        sent = calls[0]["cookies"] or []
        assert any(c.get("name") == "sid"
                   and c.get("value") == "secret-session-token" for c in sent)

    # 3. A fresh public run (temp profile) must not see the cookie.
    async with EngineSession(dict(cfg.DEFAULT_CONFIG), lambda _m: None) as session:
        listing = await session.render(origin + "/listing")
        assert not listing.success            # 401 -> failed render


@pytest.mark.integration
async def test_different_origin_run_does_not_see_dedicated_cookie(
        auth_server, app_data_root):
    from playwright.async_api import async_playwright

    from engine.session import EngineSession

    origin = auth_server
    directory = sp.profile_dir(origin + "/listing")

    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            str(directory), headless=True)
        page = await context.new_page()
        await page.goto(origin + "/seed")
        await context.close()

    # A signed run for a *different* origin must not reuse this profile.
    other = _signed_config("https://not-the-loopback.invalid")
    async with EngineSession(other, lambda _m: None) as session:
        listing = await session.render(origin + "/listing")
        assert not listing.success


@pytest.fixture
def probe_navigation_server(auth_server):
    """Serve only synthetic HTTP and script navigations on loopback."""
    visits = []
    listing = _AuthHandler._LISTING_AUTHED.replace(
        b"</body>", b"<a href='/logout'>Log out</a></body>")
    collapsed_listing = _AuthHandler._LISTING_AUTHED.replace(
        b"</body>",
        b"<button type='button' aria-expanded='false' aria-controls='account-panel'>"
        b"My account</button><div id='account-panel' hidden>"
        b"<a href='/logout'>Log out</a></div></body>")

    class Handler(_AuthHandler):
        def do_GET(self):
            visits.append(self.path)
            if self.path == "/probe-delayed":
                origin_body = listing.replace(
                    b"</head>",
                    b"<script>setTimeout(() => location.replace('/probe-forbidden'),"
                    b" 700);</script></head>")
                self._send(200, origin_body)
            elif self.path == "/probe-forbidden":
                self._send(403, listing)
            elif self.path == "/probe-redirect-login":
                self._send(302, b"", [("Location", "/probe-unauthorized")])
            elif self.path == "/probe-unauthorized":
                self._send(401, b"<html><body>Sign in required</body></html>")
            elif self.path == "/probe-redirect-listing":
                self._send(302, b"", [("Location", "/probe-valid-listing")])
            elif self.path == "/probe-valid-listing":
                self._send(200, listing)
            elif self.path == "/probe-new-listing":
                self._send(200, listing.replace(b"protected-listing", b"replacement-listing"))
            elif self.path == "/probe-collapsed-listing":
                self._send(200, collapsed_listing)
            elif self.path == "/probe-fresh-signin":
                if visits.count(self.path) == 1:
                    self._send(401, b"<html><body><form><input type='password'>"
                                    b"</form>Sign in required</body></html>")
                else:
                    self._send(200, collapsed_listing)
            elif self.path == "/probe-reload-collapsed":
                body = collapsed_listing
                if visits.count(self.path) > 1:
                    body = body.replace(b"protected-listing", b"replacement-listing")
                self._send(200, body)
            elif self.path == "/probe-foreign-401":
                self._send(302, b"", [("Location", auth_server + "/detail")])
            else:
                self._send(404, b"Not found")

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield urlunsplit(("http", f"127.0.0.1:{server.server_port}", "", "", "")), visits
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.integration
@pytest.mark.parametrize(("start_path", "final_path", "expected"), [
    ("/probe-delayed", "/probe-forbidden", "unverified"),
    ("/probe-redirect-login", "/probe-unauthorized", "signed_out"),
    ("/probe-redirect-listing", "/probe-valid-listing", "signed_in"),
    ("/probe-collapsed-listing", "/probe-collapsed-listing", "signed_in"),
], ids=["delayed-js-403", "redirect-401", "redirect-valid-listing", "collapsed-account"])
async def test_probe_classifies_final_document_response(
        probe_navigation_server, app_data_root, start_path, final_path, expected):
    from engine.session import EngineSession

    origin, visits = probe_navigation_server
    url = origin + start_path
    async with EngineSession(_signed_config(origin), url=url) as engine:
        result = await engine.probe_signin(url)

    assert start_path in visits
    assert final_path in visits
    assert "/logout" not in visits
    assert result.status == expected
    if expected == sp.SIGNED_IN:
        assert result.page.url == origin + final_path
        assert result.page.status_code == 200
        assert "protected-listing" in result.page.raw_html
    else:
        assert result.page is None


@pytest.mark.integration
async def test_probe_rechecks_same_listing_after_fresh_signin(
        probe_navigation_server, app_data_root):
    from engine.session import EngineSession

    origin, visits = probe_navigation_server
    path = "/probe-fresh-signin"
    url = origin + path
    async with EngineSession(_signed_config(origin), url=url) as engine:
        before = await engine.probe_signin(url)
        assert before.status == sp.SIGNED_OUT
        assert before.page is None

        after = await engine.probe_signin(url)

    assert visits.count(path) == 2
    assert "/logout" not in visits
    assert after.status == sp.SIGNED_IN
    assert after.page.url == url
    assert after.page.status_code == 200
    assert "protected-listing" in after.page.raw_html
    assert "account-panel" in after.page.raw_html


@pytest.mark.integration
@pytest.mark.parametrize(("initial_path", "replacement_path"), [
    ("/probe-valid-listing", "/probe-new-listing"),
    ("/probe-reload-collapsed", "/probe-reload-collapsed"),
], ids=["different-url", "same-url-collapsed-account"])
async def test_probe_does_not_borrow_html_captured_before_late_navigation(
        probe_navigation_server, app_data_root, monkeypatch, initial_path, replacement_path):
    from engine.session import EngineSession

    origin, visits = probe_navigation_server
    initial_url = origin + initial_path
    replacement_url = origin + replacement_path
    captured = []
    async with EngineSession(_signed_config(origin), url=initial_url) as engine:
        arun = engine._crawler.arun

        async def navigate_after_capture(*args, **kwargs):
            result = await arun(*args, **kwargs)
            captured.append(result.html)
            # Commit the replacement after crawl4ai captured the old document,
            # before EngineSession evaluates the live document.
            response = await engine._probe_page.goto(replacement_url)
            captured.append(response.status)
            return result

        monkeypatch.setattr(engine._crawler, "arun", navigate_after_capture)
        result = await engine.probe_signin(initial_url)

    assert len(captured) == 2
    assert "protected-listing" in captured[0]
    assert "replacement-listing" not in captured[0]
    assert captured[1] == 200
    assert replacement_path in visits
    if initial_path == replacement_path:
        assert visits.count(replacement_path) == 2
    assert "/logout" not in visits
    assert result.status in (sp.UNVERIFIED, sp.SIGNED_IN)
    if result.status == sp.SIGNED_IN:
        assert result.page.url == replacement_url
        assert "replacement-listing" in result.page.raw_html
        assert "protected-listing" not in result.page.raw_html
    else:
        assert result.page is None


@pytest.mark.integration
async def test_probe_treats_other_loopback_origin_401_as_unverified(
        probe_navigation_server, app_data_root):
    from engine.session import EngineSession

    origin, visits = probe_navigation_server
    url = origin + "/probe-foreign-401"
    async with EngineSession(_signed_config(origin), url=url) as engine:
        result = await engine.probe_signin(url)

    assert "/probe-foreign-401" in visits
    assert result.status == sp.UNVERIFIED
    assert result.page is None
