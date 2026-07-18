"""Auto-profile: derive a site profile at run time for unrecognized listing URLs.

When the pasted URL is not covered by any specific site profile (it resolves to
the generic ``default`` profile), the downloader renders the listing once with
crawl4ai, runs the existing deterministic heuristics in ``analyzer/derive.py``,
and — if the result is confident — injects the derived profile into the
in-memory ``config["site_profiles"]`` under the URL's domain key. Every existing
consumer of ``config.get_site_profile()`` then reads that profile transparently.

Design: ``docs/ai/design/2026-07-17-feature-auto-profile.md``.

Key properties:
  * No LLM — pure heuristics over one rendered page.
  * Stateless — the profile lives only in the in-memory config; nothing is
    written to ``config.json`` or disk.
  * No-regression by construction — auto-derive runs ONLY when the URL falls
    back to the generic ``default`` profile, so any URL matching a specific
    profile (e.g. example-site ``/video-category/``) is never touched.
  * Fail-closed — if derivation is not confident (or the render fails), the
    caller downloads nothing.
"""

from urllib.parse import urlparse

from config import get_site_profile
from analyzer.derive import SiteAnalysis


# --------------------------------------------------------------------------- #
# Pure helpers (no I/O)
# --------------------------------------------------------------------------- #

def _domain_key(url: str) -> str:
    """Return the lowercase hostname of ``url`` — the key a derived profile is
    injected under."""
    return urlparse(url).netloc.lower()


def is_default_profile(config: dict, url: str) -> bool:
    """True when ``url`` resolves to the generic ``default`` profile.

    Uses object identity, not equality: only the actual
    ``config["site_profiles"]["default"]`` object counts as "unrecognized".
    This is the D2 no-regression gate — auto-derive runs only when this is True.
    """
    profiles = config.get("site_profiles", {})
    default = profiles.get("default")
    if default is None:
        return True
    return get_site_profile(config, url) is default


def analysis_is_confident(analysis: SiteAnalysis) -> bool:
    """The D3 fail-closed rule.

    Confident when there is at least one video-link pattern AND either a derived
    CSS selector or two or more sample detail URLs. Otherwise the caller must
    download nothing.
    """
    if not analysis.video_link_patterns:
        return False
    if analysis.video_link_selector:
        return True
    return len(analysis.sample_video_urls) >= 2


def analysis_to_profile(analysis: SiteAnalysis) -> dict:
    """Map a :class:`SiteAnalysis` to a ``site_profiles`` dict entry.

    Produces the same shape the rest of the code already expects from
    ``config["site_profiles"][*]``. ``direct_link_selector`` is intentionally
    omitted (D4 lazy): the orchestrator's existing per-video fallback resolves
    each ``.mp4``/stream URL.
    """
    profile: dict = {
        "video_link_selector": analysis.video_link_selector or "",
        "video_link_patterns": list(analysis.video_link_patterns),
        # Generic defaults so downstream discovery behaves like other profiles.
        "thumbnail_selector": "a:has(img)",
        "exclude_patterns": [],
        "play_button_selectors": [],
    }
    if analysis.pagination_url_template:
        profile["pagination_url_template"] = analysis.pagination_url_template
    if analysis.page_number_selector:
        profile["page_number_selector"] = analysis.page_number_selector
    return profile


# --------------------------------------------------------------------------- #
# Orchestration (async, one page render)
# --------------------------------------------------------------------------- #

# Imported at module level so tests can patch ``auto_profiler.render_page``
# (same convention as marker_range.py).
from analyzer.crawl import render_page  # noqa: E402
from analyzer.derive import analyze  # noqa: E402


class AutoProfiler:
    """Derive and inject a site profile for an unrecognized listing URL."""

    def __init__(self, config: dict, log_callback=None):
        self.config = config
        self.log = log_callback or print

    async def ensure_profile(self, page_url: str) -> bool:
        """Ensure a specific site profile applies to ``page_url``.

        Returns True when a specific profile already applies OR derivation
        succeeded and was injected. Returns False (fail-closed) when the URL is
        unrecognized and derivation is not confident or the render fails.
        """
        # A specific profile already applies — do nothing (no render). This is
        # the example-site path: untouched, guaranteeing no regression.
        if not is_default_profile(self.config, page_url):
            return True

        self.log(f"Auto-profile: unrecognized site, analyzing {page_url} ...")
        listing = await render_page(page_url)
        if not listing.success:
            self.log(f"Auto-profile: render failed ({listing.error}) — "
                     f"downloading nothing.")
            return False

        analysis = analyze(listing, None)
        if not analysis_is_confident(analysis):
            self.log("Auto-profile: could not derive a profile for this site — "
                     "downloading nothing.")
            return False

        profile = analysis_to_profile(analysis)
        key = _domain_key(page_url)
        self.config.setdefault("site_profiles", {})[key] = profile
        self.log(f"Auto-profile: derived profile for '{key}' "
                 f"(patterns={profile['video_link_patterns']}, "
                 f"selector='{profile['video_link_selector']}').")
        return True
