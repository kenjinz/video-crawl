"""Understand listing and video pages from their own structure.

Pure functions over :class:`analyzer.crawl.PageResult`: no browser, no network.
Site analysis reuses ``analyzer.derive``; a specific site profile in the config
overrides what is derived.
"""

import json
import re
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from analyzer.crawl import PageResult
from analyzer.derive import analyze
from auto_profiler import analysis_is_confident, is_default_profile
from config import get_site_profile
from engine.naming import clean_title


@dataclass
class Card:
    """One video on a listing page."""

    detail_url: str
    text: str             # the card's text as shown on the listing page
    position: int         # 1-based, page order
    page: int


@dataclass
class SiteModel:
    """How to read one site, decided from its first listing page."""

    confident: bool
    link_patterns: List[str] = field(default_factory=list)
    card_selector: str = ""
    text_source: str = "auto"      # "auto" | "img_alt"
    pagination: str = "none"       # "template" | "click" | "none"
    template: str = ""


@dataclass
class VideoPage:
    """What a video's own page says about it."""

    title: str
    media_url: str


_BADGE_RE = re.compile(r"^([\d:\s]+|HD|4K|NEW|VIP)$", re.IGNORECASE)
# Badge-like words inside a link: durations, resolutions, quality and view counts.
_BADGE_TOKEN_RE = re.compile(
    r"\b(\d{1,2}:\d{2}(:\d{2})?|\d{3,4}p|[FU]?HD|SD|[48]K|NEW|VIP|"
    r"[\d.,]+\s*[KMB]?\s*views?)\b", re.IGNORECASE)
_HEADING_RE = re.compile(r"^h[1-4]$")
_MEDIA_HREF_RE = re.compile(r"\.(mp4|webm|m3u8|mkv|mov)(\?|$)", re.IGNORECASE)
_PAGE_SUFFIX_RE = re.compile(r"page/\d+/?$", re.IGNORECASE)


def _html(result: PageResult) -> str:
    # raw_html is the rendered DOM with every attribute; cleaned html may drop some.
    return result.raw_html or result.html or ""


def _soup(result: PageResult) -> BeautifulSoup:
    """Parsed page without markup a browser never shows (templates, noscript)."""
    soup = BeautifulSoup(_html(result), "html.parser")
    for hidden in soup.find_all(["template", "noscript"]):
        hidden.decompose()
    return soup


def _strip_fragment(url: str) -> str:
    return urlunsplit(urlsplit(url)._replace(fragment=""))


def analyze_site(listing: PageResult, config: dict) -> SiteModel:
    """Decide how to read this site's listing pages (spec: SiteReader)."""
    self_url = _strip_fragment(listing.url)
    # Links back to the listing itself ("#" pagers) are not videos.
    links = [l for l in listing.internal_links
             if _strip_fragment(urljoin(listing.url, l.get("href", ""))) != self_url]
    analysis = analyze(replace(listing, html=_html(listing), internal_links=links), None)

    model = SiteModel(
        confident=analysis_is_confident(analysis),
        link_patterns=list(analysis.video_link_patterns),
        card_selector=analysis.video_link_selector,
        pagination={"url-template": "template", "click": "click"}.get(
            analysis.pagination_mode, "none"),
        template=analysis.pagination_url_template,
    )

    if not is_default_profile(config, listing.url):
        profile = get_site_profile(config, listing.url)
        if profile.get("video_link_selector"):
            model.card_selector = profile["video_link_selector"]
        if profile.get("video_link_patterns"):
            model.link_patterns = list(profile["video_link_patterns"])
        if profile.get("pagination_url_template"):
            model.pagination = "template"
            model.template = profile["pagination_url_template"]
        if profile.get("card_text_source"):
            model.text_source = profile["card_text_source"]
        if model.card_selector or model.link_patterns:
            model.confident = True
    return model


def _is_video_link(url: str, base_domain: str, patterns: List[str]) -> bool:
    parsed = urlparse(url)
    if parsed.netloc.lower() != base_domain:
        return False
    path = parsed.path.lower()
    if not patterns:
        return True
    # The pattern must be followed by something (a slug): "/video/" alone is
    # the index page, not a video.
    for pattern in patterns:
        at = path.find(pattern.lower())
        if at >= 0 and path[at + len(pattern):].strip("/"):
            return True
    return False


def _text_candidates(anchor, url: str, soup_links: Dict[int, str]) -> List[str]:
    out = [anchor.get_text(" ", strip=True), anchor.get("title", "").strip()]
    img = anchor.find("img")
    if img is not None:
        out.append((img.get("alt") or "").strip())
    # Nearest heading inside a wrapper that holds only this video's links.
    node = anchor
    for _ in range(3):
        node = node.parent
        if node is None or node.name in ("[document]", "html", "body"):
            break
        hrefs = {soup_links.get(id(a)) for a in node.find_all("a", href=True)}
        if hrefs - {url, None}:
            break
        heading = node.find(_HEADING_RE)
        if heading is not None:
            out.append(heading.get_text(" ", strip=True))
            break
    return [t for t in out if t]


def _best_text(candidates: List[str], alts: List[str], source: str) -> str:
    if source == "img_alt":
        for alt in alts:
            if alt:
                return alt
    real = [t for t in candidates if not _BADGE_RE.match(t) and _without_badges(t)]
    # Rank by what is left without badge words, so "HD 12:34" never beats "Fog";
    # the chosen text itself is kept whole ("4K Nature Walk" stays as written).
    return max(real, key=lambda t: len(_without_badges(t))) if real else ""


def _without_badges(text: str) -> str:
    return re.sub(r"\s+", " ", _BADGE_TOKEN_RE.sub(" ", text)).strip(" -|·•")


def read_cards(listing: PageResult, model: SiteModel, page: int) -> List[Card]:
    """The page's videos in page order, one per detail URL."""
    soup = _soup(listing)
    base_domain = urlparse(listing.url).netloc.lower()
    self_url = _strip_fragment(listing.url)

    absolute: Dict[int, str] = {}
    for a in soup.find_all("a", href=True):
        url = _strip_fragment(urljoin(listing.url, a["href"]))
        if url != self_url and _is_video_link(url, base_domain, model.link_patterns):
            absolute[id(a)] = url

    if model.card_selector:
        # A known card layout that matches nothing (an error page, a widget-only
        # page) has no cards; falling back to every link would read widgets.
        chosen = [a for a in soup.select(model.card_selector) if id(a) in absolute]
    else:
        chosen = [a for a in soup.find_all("a", href=True) if id(a) in absolute]

    order: List[str] = []
    for a in chosen:
        if absolute[id(a)] not in order:
            order.append(absolute[id(a)])

    by_url: Dict[str, list] = {u: [] for u in order}
    for a in soup.find_all("a", href=True):
        url = absolute.get(id(a))
        if url in by_url:
            by_url[url].append(a)

    cards = []
    for position, url in enumerate(order, start=1):
        anchors = by_url[url]
        candidates = [t for a in anchors for t in _text_candidates(a, url, absolute)]
        alts = [(a.find("img").get("alt") or "").strip()
                for a in anchors if a.find("img") is not None]
        cards.append(Card(detail_url=url, text=_best_text(candidates, alts, model.text_source),
                          position=position, page=page))
    return cards


def page_url(base_url: str, n: int, template: str) -> str:
    """The listing URL of page ``n`` (page 1 is the base without a page part)."""
    parts = urlsplit(base_url)
    if "page={n}" in template and "?" in template:
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
        if n <= 1:
            query = [(k, v) for k, v in query if k != "page"]
        elif any(k == "page" for k, _ in query):
            query = [(k, str(n) if k == "page" else v) for k, v in query]
        else:
            query.append(("page", str(n)))
        return urlunsplit(parts._replace(query=urlencode(query), fragment=""))

    path = _PAGE_SUFFIX_RE.sub("", parts.path).rstrip("/") + "/"
    base = urlunsplit(parts._replace(path=path, query="", fragment=""))
    if n <= 1:
        url = base
    else:
        url = (template or "{base}page/{n}/").replace("{base}", base).replace("{n}", str(n))
    return f"{url}?{parts.query}" if parts.query else url


def _meta(soup, prop: str) -> str:
    tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
    return (tag.get("content") or "").strip() if tag else ""


def read_video_page(detail: PageResult) -> VideoPage:
    """The video's own title and, if the page shows one, its direct media URL."""
    soup = _soup(detail)
    site = _meta(soup, "og:site_name")

    title = _meta(soup, "og:title")
    if not title and soup.find("h1"):
        title = soup.find("h1").get_text(" ", strip=True)
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)

    media = ""
    og = _meta(soup, "og:video") or _meta(soup, "og:video:url")
    # og:video often points at an HTML embed player; only a media file counts.
    if _usable(og) and (_MEDIA_HREF_RE.search(og)
                        or _meta(soup, "og:video:type").lower().startswith("video/")):
        media = og
    if not media:
        links = [a for a in soup.find_all("a", href=True) if _MEDIA_HREF_RE.search(a["href"])]
        links.sort(key=lambda a: not a.has_attr("download"))
        if links:
            media = links[0]["href"]
    if not media:
        tags = [t for t in soup.find_all(["video", "source"], src=True)
                if t.find_parent("a") is None and _usable(t["src"])]
        tags.sort(key=lambda t: not _in_player(t))  # the main player before previews
        if tags:
            media = tags[0]["src"]
    return VideoPage(title=clean_title(title, site),
                     media_url=urljoin(detail.url, media) if media else "")


def _usable(url: str) -> bool:
    """A URL another program can fetch (blob:/data: live only inside the page)."""
    return bool(url) and not url.lower().startswith(("blob:", "data:"))


def _is_player_box(tag) -> bool:
    if tag.name in ("main", "article"):
        return True
    names = [tag.get("id") or ""] + list(tag.get("class") or [])
    return any("player" in name.lower() for name in names)


def _in_player(tag) -> bool:
    return tag.find_parent(_is_player_box) is not None


def next_page_js(n: int) -> str:
    """JS that clicks the link to page ``n`` (or a "next" link); returns true if clicked."""
    want = json.dumps(str(n)).replace('"', "'")
    return f"""(() => {{
  const want = {want};
  const pagers = document.querySelectorAll(
    '.pagination, .page-numbers, .pager, nav, [class*="pagination"], [class*="pager"]');
  const scopes = [...pagers, document];
  let el = null;
  for (const scope of scopes) {{
    el = [...scope.querySelectorAll('a, button')].find(a => a.textContent.trim() === want);
    if (el) break;
  }}
  if (!el) el = document.querySelector('a[rel~="next"]');
  if (!el) el = [...document.querySelectorAll('a, button')].find(
    a => ['next', '›', '»', 'next ›', 'next »'].includes(a.textContent.trim().toLowerCase()));
  if (!el) return false;
  el.click();
  return true;
}})()"""
