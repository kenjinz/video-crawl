"""Understand listing and video pages from their own structure.

Pure functions over :class:`analyzer.crawl.PageResult`: no browser, no network.
Site analysis reuses ``analyzer.derive``; a specific site profile in the config
overrides what is derived.
"""

import copy
import json
import re
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlsplit, urlunsplit

import soupsieve
from bs4 import BeautifulSoup

from analyzer.crawl import PageResult
from analyzer.derive import analyze
from auto_profiler import analysis_is_confident, is_default_profile
from config import get_site_profile
from engine.naming import clean_title
from engine.site_profile import origin_key


@dataclass
class Card:
    """One video on a listing page."""

    detail_url: str
    text: str             # the card's text as shown on the listing page
    position: int         # 1-based, page order
    page: int
    watched: bool = False  # the listing marks this video as already watched


@dataclass
class SiteModel:
    """How to read one site, decided from its first listing page."""

    confident: bool
    link_patterns: List[str] = field(default_factory=list)
    card_selector: str = ""
    text_source: str = "auto"      # "auto" | "img_alt"
    pagination: str = "none"       # "template" | "click" | "none"
    template: str = ""
    query_video_ids: bool = False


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
_MODEL_VIDEOS_PATH_RE = re.compile(r"/model/[^/]+/videos/?$", re.IGNORECASE)
_MODEL_VIDEO_LINKS = (
    "#mostRecentVideosSection .videoBox a[href*='view_video.php?'][href*='viewkey=']"
)

# Watch status can be supplied by a badge inside its card or by an explicit
# data attribute on the selected link or card wrapper.
_WATCHED_BADGE_SELECT = ".watchedVideoText, .watchedVideo"
_BADGE_CARD_CLASSES = ("pcVideoListItem", "videoBox")
_WATCHED_ATTRS = ("data-watched", "data-is-watched")
_WATCHED_TRUE = ("true", "1")
_WATCHED_FALSE = ("false", "0")
# A video card never sits directly inside a page-level container: the walk
# from a link to its card stops at one of these.
_BROAD_CONTAINERS = ("[document]", "html", "body", "main", "section",
                     "header", "footer", "nav", "aside", "form")
# Explicit generic card structure/class; an arbitrary wrapper is not a card.
_CARD_TAGS = ("li", "article")
_CARD_CLASSES = frozenset({
    "card", "tile", "video-item-card", "video-card", "video-item",
    "videoBox", "pcVideoListItem",
})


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


def is_model_video_listing(url: str) -> bool:
    """Whether the URL has the path of a creator's video listing."""
    return bool(_MODEL_VIDEOS_PATH_RE.fullmatch(urlsplit(url).path))


def has_model_video_grid(listing: PageResult) -> bool:
    """Whether a creator listing contains the grid with query-based video IDs."""
    return (is_model_video_listing(listing.url)
            and _soup(listing).select_one(_MODEL_VIDEO_LINKS) is not None)


def analyze_site(listing: PageResult, config: dict) -> SiteModel:
    """Decide how to read this site's listing pages (spec: SiteReader)."""
    if has_model_video_grid(listing):
        # The video ID is in the query. Path-only inference can choose creator
        # navigation links instead, which yt-dlp recognizes as playlists.
        return SiteModel(
            confident=True,
            card_selector=_MODEL_VIDEO_LINKS,
            pagination="template",
            template="{base}?page={n}",
            query_video_ids=True,
        )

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


def _is_model_detail_link(url: str, origin: str) -> bool:
    """A same-origin detail link with a nonempty video key."""
    try:
        if origin_key(url) != origin:
            return False
    except ValueError:
        return False
    parsed = urlparse(url)
    if parsed.path != "/view_video.php":
        return False
    return any(key == "viewkey" and value.strip()
               for key, value in parse_qsl(parsed.query, keep_blank_values=True))


def _is_badge(tag, badge_select: str) -> bool:
    return bool(badge_select) and bool(soupsieve.match(badge_select, tag))


def _text_without_badges(tag, badge_select: str) -> str:
    """The tag's text, with watched badges removed when asked.

    The tree is never modified: a Watched overlay must not beat or alter a
    title, and a real title containing that word stays whole.
    """
    text = tag.get_text(" ", strip=True)
    if not badge_select:
        return text
    if _is_badge(tag, badge_select):
        return ""
    if not tag.select(badge_select):
        return text
    clone = copy.deepcopy(tag)
    for badge in clone.select(badge_select):
        badge.decompose()
    return clone.get_text(" ", strip=True)


def _text_candidates(anchor, url: str, soup_links: Dict[int, str],
                     badge_select: str = "") -> List[str]:
    out: List[str] = []
    if not _is_badge(anchor, badge_select):
        # A badge-styled anchor contributes none of its own text, title or alt.
        out.append(_text_without_badges(anchor, badge_select))
        out.append(anchor.get("title", "").strip())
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
            out.append(_text_without_badges(heading, badge_select))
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


def _explicit_watched(value) -> Optional[bool]:
    """True/False for an explicit watched attribute value; None when unreadable."""
    text = str(value).strip().lower() if value is not None else ""
    if text in _WATCHED_TRUE:
        return True
    if text in _WATCHED_FALSE:
        return False
    return None


def _badge_card(node):
    """The closest list card that can own a watched badge."""
    while node is not None:
        if node.name == "li" and (node.has_attr("data-video-vkey")
                                   or any(c in _BADGE_CARD_CLASSES
                                          for c in (node.get("class") or []))):
            return node
        node = node.parent
    return None


def _is_card_wrapper(node) -> bool:
    """True for explicit card structure/classes, never an arbitrary wrapper."""
    if node.name in _CARD_TAGS:
        return True
    return any(c in _CARD_CLASSES for c in (node.get("class") or []))


def _nearest_card(anchor):
    """The nearest explicit card wrapper above a link, within this card's DOM."""
    node = anchor.parent
    while node is not None and node.name not in _BROAD_CONTAINERS:
        if _is_card_wrapper(node):
            return node
        node = node.parent
    return None


def _shown(badge) -> bool:
    """False for hidden badges a browser never displays."""
    node = badge
    while node is not None:
        if node.has_attr("hidden"):
            return False
        aria = node.get("aria-hidden")
        if aria is not None and str(aria).strip().lower() not in ("false", "0"):
            return False
        style = re.sub(r"\s+", "", (node.get("style") or "")).lower()
        if "display:none" in style or "visibility:hidden" in style:
            return False
        node = node.parent
    return True


def _watched_status(anchors, url: str, ownership: Dict[int, str],
                    links_inside: Dict[int, set]) -> bool:
    """True when the listing itself marks this video as watched.

    Only structural evidence counts, gathered once from the anchors the model
    selected and the wrappers whose recognized detail links identify exactly
    this video: a visible badge inside its own card, or explicit
    watched attributes on the link or its nearest explicit card. Anything
    hidden, absent, negative, ambiguous or conflicting leaves it eligible.
    """
    values = set()

    def single_video(node) -> bool:
        """The node's recognized detail links identify exactly this video."""
        urls = links_inside.get(id(node))
        if urls is None:
            urls = set()
            if node.name == "a" and node.has_attr("href"):
                found = ownership.get(id(node))
                if found:
                    urls.add(found)
            for a in node.find_all("a", href=True):
                found = ownership.get(id(a))
                if found:
                    urls.add(found)
            links_inside[id(node)] = urls
        return urls == {url}

    def add_attrs(node) -> None:
        for attr in _WATCHED_ATTRS:
            if node.has_attr(attr):
                # None is an unreadable value: it keeps the set from being
                # exactly {True}, so ambiguity stays eligible.
                values.add(_explicit_watched(node.get(attr)))

    for anchor in anchors:
        if ownership.get(id(anchor)) != url:
            continue
        card = _badge_card(anchor)
        if card is not None and single_video(card):
            for badge in card.select(_WATCHED_BADGE_SELECT):
                if _badge_card(badge) is card and _shown(badge):
                    values.add(True)
                    break
        add_attrs(anchor)
        card = _nearest_card(anchor)
        if card is not None and single_video(card):
            add_attrs(card)
    return values == {True}


def read_cards(listing: PageResult, model: SiteModel, page: int) -> List[Card]:
    """The page's videos in page order, one per detail URL."""
    soup = _soup(listing)
    base_domain = urlparse(listing.url).netloc.lower()
    self_url = _strip_fragment(listing.url)
    model_listing = model.query_video_ids
    model_origin = ""
    if model_listing:
        try:
            model_origin = origin_key(listing.url)
        except ValueError:
            model_listing = False

    absolute: Dict[int, str] = {}
    model_ownership: Dict[int, str] = {}
    for a in soup.find_all("a", href=True):
        url = _strip_fragment(urljoin(listing.url, a["href"]))
        if url == self_url:
            continue
        if _is_video_link(url, base_domain, model.link_patterns):
            absolute[id(a)] = url
        if model_listing and _is_model_detail_link(url, model_origin):
            model_ownership[id(a)] = url
    # Keep the historical title map unchanged; model listings use the narrow
    # ownership map for selected cards and watched evidence.
    ownership = model_ownership if model_listing else absolute

    if model.card_selector:
        # A known card layout that matches nothing (an error page, a widget-only
        # page) has no cards; falling back to every link would read widgets.
        chosen = [a for a in soup.select(model.card_selector) if id(a) in ownership]
    else:
        chosen = [a for a in soup.find_all("a", href=True) if id(a) in ownership]

    order: List[str] = []
    selected: Dict[str, list] = {}
    for a in chosen:
        url = ownership[id(a)]
        if url not in selected:
            selected[url] = []
            order.append(url)
        selected[url].append(a)

    by_url: Dict[str, list] = {u: [] for u in order}
    for a in soup.find_all("a", href=True):
        url = ownership.get(id(a))
        if url in by_url:
            by_url[url].append(a)

    # Recognized links per wrapper, computed once however many cards share it.
    links_inside: Dict[int, set] = {}

    cards = []
    for position, url in enumerate(order, start=1):
        anchors = by_url[url]
        candidates = [t for a in anchors for t in _text_candidates(
            a, url, absolute, _WATCHED_BADGE_SELECT if _badge_card(a) else "")]
        alts = [(a.find("img").get("alt") or "").strip()
                for a in anchors
                if a.find("img") is not None
                and not (_badge_card(a) and _is_badge(a, _WATCHED_BADGE_SELECT))]
        cards.append(Card(detail_url=url, text=_best_text(candidates, alts, model.text_source),
                          position=position, page=page,
                          watched=_watched_status(selected[url], url, ownership, links_inside)))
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
