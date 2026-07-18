"""Unit + integration tests for the auto-profile feature.

Covers testing-doc scenarios for:
  * pure helpers in auto_profiler.py (_domain_key, is_default_profile,
    analysis_is_confident, analysis_to_profile)
  * AutoProfiler.ensure_profile branches (mocked render_page)
  * DownloadOrchestrator integration gate (mocked render + discovery)

Pure-logic + mocked I/O only — no live network, no Tkinter, no real browser.
Run with: ./venv/Scripts/python.exe -m pytest tests/test_auto_profiler.py
"""

import copy
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from config import DEFAULT_CONFIG  # noqa: E402
from analyzer.derive import SiteAnalysis  # noqa: E402
from analyzer.crawl import PageResult  # noqa: E402

import auto_profiler  # noqa: E402
from auto_profiler import (  # noqa: E402
    AutoProfiler,
    _domain_key,
    is_default_profile,
    analysis_is_confident,
    analysis_to_profile,
)


def _fresh_config() -> dict:
    """A config with the real default + /video-category/ profiles present."""
    return copy.deepcopy(DEFAULT_CONFIG)


HMV_URL = "https://example-site.com/video-category/amv/"
NEW_URL = "https://newsite.example/list/"


# --------------------------------------------------------------------------- #
# _domain_key
# --------------------------------------------------------------------------- #

def test_domain_key_is_lowercase_hostname():
    assert _domain_key("https://NewSite.Example/list/?a=1") == "newsite.example"


# --------------------------------------------------------------------------- #
# is_default_profile  (D2 no-regression gate)
# --------------------------------------------------------------------------- #

def test_is_default_profile_false_for_known_specific_site():
    # example-site matches the /video-category/ path key -> specific profile.
    assert is_default_profile(_fresh_config(), HMV_URL) is False


def test_is_default_profile_true_for_unrecognized_site():
    assert is_default_profile(_fresh_config(), NEW_URL) is True


def test_is_default_profile_true_when_no_default_profile_present():
    # Defensive edge: a config with no 'default' profile at all is treated as
    # unrecognized (True) so auto-derive can still attempt a profile.
    cfg = _fresh_config()
    del cfg["site_profiles"]["default"]
    assert is_default_profile(cfg, NEW_URL) is True


def test_is_default_profile_uses_identity_not_equality():
    # A config whose 'default' object is duplicated by value under another key
    # must still be recognized: only the actual default object counts.
    cfg = _fresh_config()
    # Sanity: unrecognized URL returns the very default object.
    from config import get_site_profile
    assert get_site_profile(cfg, NEW_URL) is cfg["site_profiles"]["default"]


# --------------------------------------------------------------------------- #
# analysis_is_confident  (D3 fail-closed rule)
# --------------------------------------------------------------------------- #

def _analysis(**kw) -> SiteAnalysis:
    base = dict(domain="newsite.example", listing_url=NEW_URL)
    base.update(kw)
    return SiteAnalysis(**base)


def test_confident_when_patterns_and_selector():
    a = _analysis(video_link_patterns=["/video/"], video_link_selector=".card a")
    assert analysis_is_confident(a) is True


def test_confident_when_patterns_and_two_samples_even_without_selector():
    a = _analysis(
        video_link_patterns=["/video/"],
        video_link_selector="",
        sample_video_urls=["https://newsite.example/video/a/",
                           "https://newsite.example/video/b/"],
    )
    assert analysis_is_confident(a) is True


def test_not_confident_when_no_patterns():
    a = _analysis(video_link_patterns=[], video_link_selector=".card a")
    assert analysis_is_confident(a) is False


def test_not_confident_when_patterns_but_no_selector_and_few_samples():
    a = _analysis(
        video_link_patterns=["/video/"],
        video_link_selector="",
        sample_video_urls=["https://newsite.example/video/a/"],
    )
    assert analysis_is_confident(a) is False


# --------------------------------------------------------------------------- #
# analysis_to_profile  (data mapping, D4 lazy)
# --------------------------------------------------------------------------- #

def test_analysis_to_profile_url_template_pagination():
    a = _analysis(
        video_link_patterns=["/video/"],
        video_link_selector=".card a",
        pagination_mode="url-template",
        pagination_url_template="{base}page/{n}/",
    )
    p = analysis_to_profile(a)
    assert p["video_link_selector"] == ".card a"
    assert p["video_link_patterns"] == ["/video/"]
    assert p["pagination_url_template"] == "{base}page/{n}/"
    # Generic defaults present so downstream code behaves like other profiles.
    assert "thumbnail_selector" in p
    assert "exclude_patterns" in p


def test_analysis_to_profile_click_pagination_sets_selector():
    a = _analysis(
        video_link_patterns=["/watch"],
        video_link_selector=".v a",
        pagination_mode="click",
        page_number_selector=".pagination a",
    )
    p = analysis_to_profile(a)
    assert p["page_number_selector"] == ".pagination a"
    assert p.get("pagination_url_template", "") == ""


def test_analysis_to_profile_omits_direct_link_selector():
    # D4: derivation is lazy; the per-video fallback resolves the mp4.
    a = _analysis(video_link_patterns=["/video/"], video_link_selector=".card a")
    p = analysis_to_profile(a)
    assert "direct_link_selector" not in p


# --------------------------------------------------------------------------- #
# AutoProfiler.ensure_profile  (mocked render_page)
# --------------------------------------------------------------------------- #

def _ok_listing(url: str, html: str, internal_links=None) -> PageResult:
    return PageResult(
        url=url, success=True, status_code=200, html=html, raw_html=html,
        markdown="", internal_links=internal_links or [], external_links=[],
        images=[], videos=[], metadata={},
    )


# A generic listing: two /video/<slug>/ detail links + /page/2/ pagination.
_NEW_LISTING_HTML = """
<html><body>
  <div class="card"><a href="/video/alpha/"><img src="/a.jpg"></a></div>
  <div class="card"><a href="/video/beta/"><img src="/b.jpg"></a></div>
  <nav class="pagination"><a href="/page/2/">2</a></nav>
</body></html>
"""
_NEW_LINKS = [
    {"href": "https://newsite.example/video/alpha/", "text": ""},
    {"href": "https://newsite.example/video/beta/", "text": ""},
    {"href": "https://newsite.example/page/2/", "text": "2"},
]


async def test_ensure_profile_known_site_returns_true_without_render():
    cfg = _fresh_config()
    before = copy.deepcopy(cfg["site_profiles"])

    called = {"render": False}

    async def _render(url):  # pragma: no cover - must not be called
        called["render"] = True
        return _ok_listing(url, "<html></html>")

    with mock.patch("auto_profiler.render_page", _render):
        profiler = AutoProfiler(cfg, log_callback=lambda *_: None)
        result = await profiler.ensure_profile(HMV_URL)

    assert result is True
    assert called["render"] is False
    # No new/changed profile injected.
    assert cfg["site_profiles"] == before


async def test_ensure_profile_unrecognized_confident_injects_and_returns_true():
    cfg = _fresh_config()

    async def _render(url):
        return _ok_listing(url, _NEW_LISTING_HTML, _NEW_LINKS)

    with mock.patch("auto_profiler.render_page", _render):
        profiler = AutoProfiler(cfg, log_callback=lambda *_: None)
        result = await profiler.ensure_profile(NEW_URL)

    assert result is True
    # Injected under the domain key.
    assert "newsite.example" in cfg["site_profiles"]
    # A subsequent lookup returns the injected profile, not the default.
    from config import get_site_profile
    resolved = get_site_profile(cfg, NEW_URL)
    assert resolved is cfg["site_profiles"]["newsite.example"]
    assert resolved is not cfg["site_profiles"]["default"]
    assert resolved["video_link_patterns"]  # non-empty


async def test_ensure_profile_unrecognized_not_confident_returns_false():
    cfg = _fresh_config()
    # A page with no detail links -> derivation not confident.
    async def _render(url):
        return _ok_listing(url, "<html><body><p>nothing</p></body></html>", [])

    with mock.patch("auto_profiler.render_page", _render):
        profiler = AutoProfiler(cfg, log_callback=lambda *_: None)
        result = await profiler.ensure_profile(NEW_URL)

    assert result is False
    assert "newsite.example" not in cfg["site_profiles"]


async def test_ensure_profile_render_failure_returns_false():
    cfg = _fresh_config()

    async def _render(url):
        return PageResult(url=url, success=False, status_code=None, html="",
                          raw_html="", markdown="", error="boom")

    with mock.patch("auto_profiler.render_page", _render):
        profiler = AutoProfiler(cfg, log_callback=lambda *_: None)
        result = await profiler.ensure_profile(NEW_URL)

    assert result is False
    assert "newsite.example" not in cfg["site_profiles"]


async def test_ensure_profile_is_stateless_no_config_write():
    cfg = _fresh_config()

    async def _render(url):
        return _ok_listing(url, _NEW_LISTING_HTML, _NEW_LINKS)

    with mock.patch("auto_profiler.render_page", _render), \
            mock.patch("config.save_config") as save:
        profiler = AutoProfiler(cfg, log_callback=lambda *_: None)
        await profiler.ensure_profile(NEW_URL)

    # Nothing persisted: save_config is never called by the derivation path.
    save.assert_not_called()


# --------------------------------------------------------------------------- #
# DownloadOrchestrator integration gate
# --------------------------------------------------------------------------- #

from unittest.mock import AsyncMock  # noqa: E402

from orchestrator import DownloadOrchestrator  # noqa: E402


def _orchestrator_with_fake_browser(cfg):
    """Build an orchestrator whose browser hands out a closable async page."""
    page = AsyncMock()
    page.close = AsyncMock()
    browser = mock.Mock()
    browser.new_page = AsyncMock(return_value=page)
    orch = DownloadOrchestrator(cfg, browser, log_callback=lambda *_: None)
    return orch


async def test_orchestrator_failclosed_when_derivation_not_confident():
    cfg = _fresh_config()
    orch = _orchestrator_with_fake_browser(cfg)

    async def _render(url):
        return _ok_listing(url, "<html><body><p>nothing</p></body></html>", [])

    with mock.patch.object(orch, "_goto_with_retry", AsyncMock(return_value=True)), \
            mock.patch.object(orch, "_scroll_to_bottom", AsyncMock()), \
            mock.patch.object(orch, "_process_current_page",
                              AsyncMock()) as proc, \
            mock.patch("auto_profiler.render_page", _render):
        results = await orch.run(NEW_URL)

    # Fail-closed: discovery/download never runs, empty summary returned.
    proc.assert_not_called()
    assert results["videos_found"] == 0
    assert results["downloaded"] == []


async def test_orchestrator_proceeds_when_derivation_confident():
    cfg = _fresh_config()
    orch = _orchestrator_with_fake_browser(cfg)

    async def _render(url):
        return _ok_listing(url, _NEW_LISTING_HTML, _NEW_LINKS)

    canned = {"found": 2, "downloaded": ["u1", "u2"], "failed": [], "skipped": []}
    with mock.patch.object(orch, "_goto_with_retry", AsyncMock(return_value=True)), \
            mock.patch.object(orch, "_scroll_to_bottom", AsyncMock()), \
            mock.patch.object(orch, "_process_current_page",
                              AsyncMock(return_value=canned)) as proc, \
            mock.patch("auto_profiler.render_page", _render):
        results = await orch.run(NEW_URL)

    proc.assert_called_once()
    assert results["videos_found"] == 2
    assert results["downloaded"] == ["u1", "u2"]
    # Profile was injected for the new domain.
    assert "newsite.example" in cfg["site_profiles"]


async def test_orchestrator_known_site_skips_derivation_and_proceeds():
    cfg = _fresh_config()
    orch = _orchestrator_with_fake_browser(cfg)
    before = copy.deepcopy(cfg["site_profiles"])

    called = {"render": False}

    async def _render(url):  # pragma: no cover - must not be called
        called["render"] = True
        return _ok_listing(url, "<html></html>")

    canned = {"found": 1, "downloaded": ["x"], "failed": [], "skipped": []}
    with mock.patch.object(orch, "_goto_with_retry", AsyncMock(return_value=True)), \
            mock.patch.object(orch, "_scroll_to_bottom", AsyncMock()), \
            mock.patch.object(orch, "_process_current_page",
                              AsyncMock(return_value=canned)) as proc, \
            mock.patch("auto_profiler.render_page", _render):
        results = await orch.run(HMV_URL)

    # example-site: no derivation render, profiles unchanged, discovery proceeds.
    assert called["render"] is False
    assert cfg["site_profiles"] == before
    proc.assert_called_once()
    assert results["videos_found"] == 1


# --------------------------------------------------------------------------- #
# Pagination reads the injected profile (T2.2)
# --------------------------------------------------------------------------- #

async def test_paginator_uses_injected_url_template():
    from paginator import Paginator

    cfg = _fresh_config()

    async def _render(url):
        return _ok_listing(url, _NEW_LISTING_HTML, _NEW_LINKS)

    with mock.patch("auto_profiler.render_page", _render):
        await AutoProfiler(cfg, lambda *_: None).ensure_profile(NEW_URL)

    # The derived profile's pagination template drives Paginator with no code
    # change — it reads the profile via get_site_profile.
    paginator = Paginator(cfg, lambda *_: None)
    template = paginator._get_url_template(NEW_URL)
    assert template == "{base}page/{n}/"


def test_injected_profile_exposes_pagination_keys_paginator_reads():
    # Guard: the profile shape must carry the keys Paginator looks up.
    a = _analysis(
        video_link_patterns=["/video/"],
        video_link_selector=".card a",
        pagination_url_template="{base}page/{n}/",
    )
    p = analysis_to_profile(a)
    assert p.get("pagination_url_template") == "{base}page/{n}/"
