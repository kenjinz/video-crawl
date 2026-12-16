"""engine.session: one headless crawl4ai crawler per run.

Unit tests check the browser configuration. Integration tests (run with
``-m integration``) launch real headless Chromium against local fixture pages
only: no window, no outside site.
"""

import pytest

from analyzer.crawl import PageResult
from engine.session import DESKTOP_UA, EngineSession, build_browser_config


def test_browser_config_is_headless_with_desktop_ua():
    bc = build_browser_config({})
    assert bc.headless is True
    assert bc.user_agent == DESKTOP_UA
    assert "HeadlessChrome" not in DESKTOP_UA
    assert bc.use_persistent_context is False


def test_browser_config_uses_profile_dir(tmp_path):
    bc = build_browser_config({"chrome_user_data_dir": str(tmp_path)})
    assert bc.headless is True
    assert bc.use_persistent_context is True
    assert bc.user_data_dir == str(tmp_path)


def test_browser_config_is_headless_for_every_download_configuration(tmp_path):
    # Spec G1 / plan item 4: even a signed run that reuses a persistent
    # profile must stay headless. The visible window exists only in signin.py.
    sp = pytest.importorskip("engine.site_profile")
    signed = {"signin_origins": ["https://example.com"],
              sp.RUNTIME_ORIGIN_KEY: "https://example.com",
              "chrome_user_data_dir": str(tmp_path)}
    for config in ({}, {"chrome_user_data_dir": str(tmp_path)}, signed):
        assert build_browser_config(config).headless is True


def test_browser_config_signed_origin_uses_dedicated_profile_dir():
    sp = pytest.importorskip("engine.site_profile")
    origin = "https://example.com"
    bc = build_browser_config({"signin_origins": [origin]}, url=origin + "/video/a/")
    assert bc.headless is True
    assert bc.use_persistent_context is True
    assert bc.user_data_dir == str(sp.profile_dir(origin))


def test_browser_config_signed_via_runtime_origin():
    # The engine resolves the dedicated profile from the private runtime
    # origin on the run's snapshot (no url argument), as the app's flows do.
    sp = pytest.importorskip("engine.site_profile")
    origin = "https://example.com"
    bc = build_browser_config(
        {"signin_origins": [origin], sp.RUNTIME_ORIGIN_KEY: origin})
    assert bc.use_persistent_context is True
    assert bc.user_data_dir == str(sp.profile_dir(origin))


def test_browser_config_opt_in_overrides_legacy_profile(tmp_path):
    sp = pytest.importorskip("engine.site_profile")
    origin = "https://example.com"
    bc = build_browser_config(
        {"signin_origins": [origin], sp.RUNTIME_ORIGIN_KEY: origin,
         "chrome_user_data_dir": str(tmp_path)})
    assert bc.user_data_dir == str(sp.profile_dir(origin))
    assert bc.user_data_dir != str(tmp_path)


def test_browser_config_public_keeps_legacy_profile(tmp_path):
    # A public run (no opt-in) keeps any explicitly configured legacy override.
    bc = build_browser_config({"chrome_user_data_dir": str(tmp_path)})
    assert bc.use_persistent_context is True
    assert bc.user_data_dir == str(tmp_path)


def test_browser_config_no_persistent_directory_by_default():
    # No opt-in, no legacy override -> the temp (non-persistent) profile.
    bc = build_browser_config({})
    assert bc.use_persistent_context is False


async def test_signed_session_rejects_other_origin_before_jar_call():
    # A signed run serves exactly one origin: a target outside it is rejected
    # before the browser jar is queried, so an unrelated host can never pull
    # the signed session's cookies (and the jar is not even touched).
    sp = pytest.importorskip("engine.site_profile")
    origin = "https://example.com"
    config = {sp.CONFIG_ORIGIN_LIST_KEY: [origin],
              sp.RUNTIME_ORIGIN_KEY: origin}

    calls = []

    class _FakeContext:
        async def cookies(self, urls):
            calls.append(urls)
            return [{"name": "sid", "value": "1", "domain": "example.com",
                     "path": "/"}]

    session = EngineSession(config, lambda _m: None)
    session._context = _FakeContext()

    # Different origins — a subdomain (a Domain cookie must not leak to it),
    # another host, a changed port, another scheme, and an invalid URL — all
    # return [] without touching the jar.
    assert await session.cookies("https://child.example.com/video/one/") == []
    assert await session.cookies("https://other.com/video/one/") == []
    assert await session.cookies("https://example.com:8080/video/one/") == []
    assert await session.cookies("http://example.com/video/one/") == []
    assert await session.cookies("not-a-url") == []
    assert calls == []

    # The signed origin itself still queries the jar and returns its cookies.
    assert await session.cookies("https://example.com/video/one/") != []
    assert calls == [["https://example.com/video/one/"]]


def _log(_msg):
    pass


@pytest.mark.parametrize(("html", "expected_scans"), [
    ('<ul id="mostRecentVideosSection"><li class="videoBox">'
     '<a href="/view_video.php?viewkey=abc">Example</a></li></ul>', [False]),
    ('<ul><li><a href="/watch/example">Example</a></li></ul>', [False, True]),
])
async def test_creator_listing_scans_only_when_layout_needs_it(monkeypatch, html, expected_scans):
    session = EngineSession({}, _log)
    url = "https://video.example.test/model/test-creator/videos"
    scans = []

    async def render_listing(requested_url, *, scan_full_page):
        scans.append(scan_full_page)
        return PageResult(requested_url, True, 200, html, html, "")

    monkeypatch.setattr(session, "_render_listing", render_listing)

    assert (await session.render(url)).success
    assert scans == expected_scans


@pytest.mark.integration
async def test_render_reads_fixture_listing(site_server):
    async with EngineSession({}, _log) as s:
        result = await s.render(f"{site_server}/grid/list.html")
    assert result.success
    assert "Blue Hour: A Walk" in result.raw_html


@pytest.mark.integration
async def test_user_agent_not_headless(site_server):
    async with EngineSession({}, _log) as s:
        result = await s.render(f"{site_server}/ua.html")
    assert "UA=" in result.raw_html
    assert "HeadlessChrome" not in result.raw_html
    assert s.user_agent == DESKTOP_UA


@pytest.mark.integration
async def test_click_next_moves_to_page_2(site_server):
    first = f"{site_server}/clip/amber-field/"
    async with EngineSession({}, _log) as s:
        await s.render(f"{site_server}/clickpager/list.html")
        moved = await s.click_next(2, first)
    assert moved is not None and moved.success
    assert "Iron Bridge" in moved.raw_html
    assert 'href="/clip/amber-field/"' not in moved.raw_html.split('<template')[0]


@pytest.mark.integration
async def test_click_next_returns_none_when_nothing_to_click(site_server):
    async with EngineSession({}, _log) as s:
        await s.render(f"{site_server}/clickpager/list.html")
        assert await s.click_next(9, f"{site_server}/clip/amber-field/") is None


@pytest.mark.integration
async def test_render_detail_captures_media_after_play(site_server):
    url = f"{site_server}/playonly/video.html"
    async with EngineSession({}, _log) as s:
        page, events = await s.render_detail(url, "document.getElementById('play').click();")
        cookies = await s.cookies(url)
    assert page.success
    assert any(e.get("url", "").endswith("/playonly/night-bus_720p.mp4") for e in events)
    assert isinstance(cookies, list)


def test_error_status_page_is_a_failed_render():
    from analyzer.crawl import PageResult
    from engine.session import _reject_error_status
    page = PageResult(url="http://127.0.0.1:8000/latest?page=99", success=True,
                      status_code=404, html="<a href='/watch/x'>x</a>", raw_html="", markdown="")
    failed = _reject_error_status(page)
    assert failed.success is False and "404" in failed.error
    ok = PageResult(url="u", success=True, status_code=200, html="", raw_html="", markdown="")
    assert _reject_error_status(ok) is ok
