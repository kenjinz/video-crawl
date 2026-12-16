"""Infer downloader config from crawled pages.

Given a rendered listing page (and optionally one sample detail page), derive
the fields the Video Auto-Downloader needs:

  * ``video_link_patterns``   — URL substrings that identify detail pages
  * ``video_link_selector``   — CSS selector for the card link
  * ``pagination``            — URL-template vs. click, and the page selector
  * ``direct_link_selector``  — the ``.mp4`` link on a detail page
  * title / thumbnail sources — where to read them per page

Everything here is pure (no network), operating on the :class:`PageResult`
objects produced by ``crawl.py`` plus BeautifulSoup parsing of their HTML.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse, urljoin

from bs4 import BeautifulSoup

from .crawl import PageResult


# Path segments that are navigation/taxonomy, never a single video detail page.
_NON_DETAIL_SEGMENTS = {
    "category", "categories", "tag", "tags", "author", "authors", "user", "users",
    "page", "search", "login", "signup", "register", "about", "contact",
    "privacy", "terms", "help", "faq", "cart", "checkout", "account",
    "video-category", "channel", "playlist", "genre",
}

# Common substrings that mark a per-video detail URL.
_DETAIL_HINTS = ["/video/", "/watch", "/v/", "/embed", "/play", "/videos/"]


@dataclass
class SiteAnalysis:
    """Everything derived about a site, ready to render into a doc + profile."""

    domain: str
    listing_url: str
    detail_url: Optional[str] = None

    video_link_patterns: List[str] = field(default_factory=list)
    video_link_selector: str = ""
    thumbnail_selector: str = ""
    direct_link_selector: str = ""

    pagination_mode: str = "none"              # "url-template" | "click" | "none"
    pagination_url_template: str = ""
    page_number_selector: str = ""

    # Detail-page field sources, for the human-readable doc.
    title_source: str = ""
    thumbnail_source: str = ""
    direct_mp4_example: str = ""
    detail_fields: Dict[str, str] = field(default_factory=dict)

    # Diagnostics surfaced in the doc so a human can sanity-check the guesses.
    sample_video_urls: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# URL-pattern clustering
# --------------------------------------------------------------------------- #

def _first_segment(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    return parts[0].lower() if parts else ""


def _looks_like_detail(href: str, base_domain: str) -> bool:
    """Heuristic: does this internal href point to a single video page?"""
    parsed = urlparse(href)
    if parsed.netloc and parsed.netloc.lower() != base_domain:
        return False
    path = parsed.path
    if not path or path == "/":
        return False
    seg = _first_segment(path)
    if seg in _NON_DETAIL_SEGMENTS:
        return False
    # Must have a slug: at least one path segment after the first.
    depth = len([p for p in path.split("/") if p])
    if depth < 2 and not any(h in path.lower() for h in _DETAIL_HINTS):
        return False
    return True


def derive_video_patterns(listing: PageResult) -> Tuple[List[str], List[str]]:
    """Return (patterns, sample_urls) for the video detail pages.

    Clusters the listing's internal links by their first path segment and picks
    the dominant cluster that looks like video detail pages.
    """
    base_domain = urlparse(listing.url).netloc.lower()
    candidates: List[str] = []
    for link in listing.internal_links:
        href = link.get("href", "")
        if not href:
            continue
        absolute = urljoin(listing.url, href)
        if _looks_like_detail(absolute, base_domain):
            candidates.append(absolute)

    if not candidates:
        return [], []

    # Cluster by first path segment; the biggest cluster is the video pattern.
    seg_counter: Counter = Counter(_first_segment(urlparse(u).path) for u in candidates)
    top_seg, _ = seg_counter.most_common(1)[0]

    sample_urls = sorted({u for u in candidates
                          if _first_segment(urlparse(u).path) == top_seg})

    # Prefer a known hint substring if the cluster matches one; else use /seg/.
    patterns: List[str] = []
    for hint in _DETAIL_HINTS:
        if all(hint in u.lower() for u in sample_urls):
            patterns.append(hint)
            break
    if not patterns:
        patterns.append(f"/{top_seg}/")

    return patterns, sample_urls[:10]


# --------------------------------------------------------------------------- #
# CSS-selector derivation
# --------------------------------------------------------------------------- #

def _css_path_for(anchor) -> str:
    """Build a compact, reusable CSS selector for an anchor's card wrapper.

    Walks up to the nearest ancestor carrying a class and returns
    ``.that-class a`` — the pattern the discoverer expects.
    """
    node = anchor
    for _ in range(4):  # don't climb the whole tree
        parent = node.parent
        if parent is None or parent.name in (None, "[document]", "html", "body"):
            break
        classes = parent.get("class") or []
        useful = [c for c in classes if _is_useful_class(c)]
        if useful:
            return f".{useful[0]} a"
        node = parent
    # Fall back to the anchor's own class, else a generic anchor.
    own = [c for c in (anchor.get("class") or []) if _is_useful_class(c)]
    return f"a.{own[0]}" if own else "a[href]"


def _is_useful_class(cls: str) -> bool:
    """Skip utility/state classes that don't identify a card."""
    cls_l = cls.lower()
    if len(cls_l) <= 1:
        return False
    bad = ("active", "hidden", "hover", "col-", "row", "clearfix", "wp-", "d-",
           "mx-", "my-", "px-", "py-", "text-", "flex")
    return not any(b in cls_l for b in bad)


def derive_video_selector(listing: PageResult, patterns: List[str]) -> str:
    """Find the CSS selector that best isolates the video-card links."""
    if not patterns:
        return ""
    soup = BeautifulSoup(listing.html or listing.raw_html, "html.parser")
    selector_counter: Counter = Counter()
    for a in soup.find_all("a", href=True):
        href = a["href"].lower()
        if any(p.lower() in href for p in patterns):
            selector_counter[_css_path_for(a)] += 1
    if not selector_counter:
        return ""
    # The most common wrapper selector across matching links wins.
    return selector_counter.most_common(1)[0][0]


# --------------------------------------------------------------------------- #
# Pagination
# --------------------------------------------------------------------------- #

_PAGE_TEMPLATES = [
    (re.compile(r"^(?P<base>.*/)page/\d+/?$"), "{base}page/{n}/"),
    (re.compile(r"^(?P<base>.*?)([?&]page=)\d+.*$"), "{base}?page={n}"),
    (re.compile(r"^(?P<base>.*/)\d+/?$"), "{base}{n}/"),
]


def derive_pagination(listing: PageResult) -> Tuple[str, str, str]:
    """Return (mode, url_template, page_number_selector).

    Detects a ``/page/N/`` style template from the pagination links; falls back
    to a click-based selector when only DOM page links exist.
    """
    soup = BeautifulSoup(listing.html or listing.raw_html, "html.parser")

    # Look for numeric pagination anchors.
    page_hrefs: List[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        text = (a.get_text() or "").strip()
        if re.search(r"/page/\d+", href) or re.search(r"[?&]page=\d+", href) \
                or (text.isdigit() and "page" in href.lower()):
            page_hrefs.append(urljoin(listing.url, href))

    for href in page_hrefs:
        for rx, template in _PAGE_TEMPLATES:
            m = rx.match(href)
            if m:
                base = m.group("base")
                # Normalize the base back to the listing URL where possible.
                return "url-template", template, ""

    # No template detected — offer a click selector if any pager markup exists.
    pager = soup.select_one(
        ".pagination, .page-numbers, .pager, [class*='pagination'], nav[role='navigation']"
    )
    if pager:
        return "click", "", (
            ".pagination a, .page-numbers a, .page-link, .pager a, "
            "a[href*='page'], [class*='pagination'] a"
        )

    return "none", "", ""


# --------------------------------------------------------------------------- #
# Detail-page analysis
# --------------------------------------------------------------------------- #

_MP4_HREF_RX = re.compile(r"\.mp4(\?|$)", re.IGNORECASE)


def derive_detail_fields(detail: PageResult) -> Dict:
    """Analyze a single video detail page for the download link + metadata."""
    out: Dict = {
        "direct_link_selector": "",
        "direct_mp4_example": "",
        "title_source": "",
        "thumbnail_source": "",
        "thumbnail_selector": "",
        "fields": {},
        "notes": [],
    }
    soup = BeautifulSoup(detail.html or detail.raw_html, "html.parser")

    # 1. Direct .mp4 link.
    mp4_anchor = None
    for a in soup.find_all("a", href=True):
        if _MP4_HREF_RX.search(a["href"]):
            mp4_anchor = a
            break
    if mp4_anchor:
        out["direct_mp4_example"] = urljoin(detail.url, mp4_anchor["href"])
        classes = [c for c in (mp4_anchor.get("class") or []) if _is_useful_class(c)]
        label = (mp4_anchor.get_text() or "").strip()[:20]
        sel = "a[href$='.mp4']"
        if classes:
            sel = f"a.{classes[0]}, a[href$='.mp4']"
        out["direct_link_selector"] = sel
        if label:
            out["fields"]["Download link label"] = label
    else:
        # Maybe a <video>/<source> tag instead of an anchor.
        source = soup.find("source", src=True) or soup.find("video", src=True)
        if source:
            out["direct_mp4_example"] = urljoin(detail.url, source.get("src", ""))
            out["notes"].append(
                "No <a> .mp4 link found; video is served via a <video>/<source> "
                "tag. The fallback network-capture path will be needed."
            )
        else:
            out["notes"].append(
                "No direct .mp4 link or <video> tag found on the detail page. "
                "This site likely streams (HLS/DASH) — rely on the network-capture "
                "fallback path."
            )

    # 2. Title source.
    meta = detail.metadata or {}
    if soup.find("h1"):
        out["title_source"] = "<h1> tag"
    if meta.get("title"):
        out["fields"]["Title (meta)"] = meta["title"][:80]
        if not out["title_source"]:
            out["title_source"] = "og:title / <title> meta"

    # 3. Thumbnail source (og:image is the reliable one).
    og_image = soup.find("meta", property="og:image")
    if og_image and og_image.get("content"):
        out["thumbnail_source"] = "og:image meta tag"
        out["fields"]["Thumbnail (og:image)"] = og_image["content"]
    elif soup.find("img", src=True):
        out["thumbnail_source"] = "first <img> on page"

    return out


# --------------------------------------------------------------------------- #
# Top-level orchestration
# --------------------------------------------------------------------------- #

def analyze(listing: PageResult, detail: Optional[PageResult]) -> SiteAnalysis:
    """Combine listing + detail analysis into a single :class:`SiteAnalysis`."""
    domain = urlparse(listing.url).netloc
    patterns, samples = derive_video_patterns(listing)
    selector = derive_video_selector(listing, patterns)
    mode, template, page_sel = derive_pagination(listing)

    analysis = SiteAnalysis(
        domain=domain,
        listing_url=listing.url,
        video_link_patterns=patterns,
        video_link_selector=selector,
        pagination_mode=mode,
        pagination_url_template=template,
        page_number_selector=page_sel,
        sample_video_urls=samples,
    )

    if not patterns:
        analysis.notes.append(
            "Could not confidently identify video detail links on the listing "
            "page. Check the URL, or the site may render cards only after user "
            "interaction (infinite scroll)."
        )
    if not selector:
        analysis.notes.append(
            "No stable CSS selector derived for the video cards; the downloader "
            "will fall back to URL-pattern matching, which usually still works."
        )

    if detail is not None and detail.success:
        analysis.detail_url = detail.url
        d = derive_detail_fields(detail)
        analysis.direct_link_selector = d["direct_link_selector"]
        analysis.direct_mp4_example = d["direct_mp4_example"]
        analysis.title_source = d["title_source"]
        analysis.thumbnail_source = d["thumbnail_source"]
        analysis.detail_fields = d["fields"]
        analysis.notes.extend(d["notes"])

    return analysis
