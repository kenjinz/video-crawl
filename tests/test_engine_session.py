"""engine.session: one headless crawl4ai crawler per run.

Unit tests check the browser configuration. Integration tests (run with
``-m integration``) launch real headless Chromium against local fixture pages
only: no window, no outside site.
"""

import pytest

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


def _log(_msg):
    pass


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
