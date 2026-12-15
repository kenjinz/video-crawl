"""Site-profile helpers used by the engine's site reader.

``engine.reader.analyze_site`` derives how to read every site from its first
listing page; these pure helpers decide whether a URL has a specific profile
(which then overrides the derived values) and whether a derivation is
confident enough to act on (fail-closed otherwise). No LLM, no I/O.

History: ``docs/ai/design/2026-07-17-feature-auto-profile.md``;
now ``docs/ai/design/2026-12-15-feature-headless-engine.md``.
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
