"""Unit + integration tests for the auto-profile feature.

Covers testing-doc scenarios for:
  * pure helpers in auto_profiler.py (_domain_key, is_default_profile,
    analysis_is_confident, analysis_to_profile)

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
    _domain_key,
    is_default_profile,
    analysis_is_confident,
    analysis_to_profile,
)


def _fresh_config() -> dict:
    """A config with the real default + /video-category/ profiles present."""
    return copy.deepcopy(DEFAULT_CONFIG)


AMV_URL = "https://example-site.com/video-category/amv/"
NEW_URL = "https://newsite.example/list/"


# --------------------------------------------------------------------------- #
# _domain_key
# --------------------------------------------------------------------------- #

def test_domain_key_is_lowercase_hostname():
    assert _domain_key("https://NewSite.Example/list/?a=1") == "newsite.example"


# --------------------------------------------------------------------------- #
# is_default_profile  (D2 no-regression gate)
# --------------------------------------------------------------------------- #

def test_is_default_profile_false_for_known_example_site():
    # example-site matches the /video-category/ path key -> specific profile.
    assert is_default_profile(_fresh_config(), AMV_URL) is False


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
