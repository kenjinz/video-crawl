"""One headless crawl4ai crawler for a whole run.

Every browser this app starts comes from here, and it is always headless: the
pages being crawled never appear on screen (spec G1). The user agent is a
normal desktop Chrome one, never ``HeadlessChrome``.
"""

import dataclasses
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig

from analyzer.crawl import PageResult, to_page_result
from engine.reader import next_page_js

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

_LISTING = "listing"
_DETAIL = "detail"
_PAGE_TIMEOUT_MS = 60000
_CLICK_WAIT_MS = 15000


_STRUCTURAL_BLOCK = "Blocked by anti-bot protection: Structural"


def _accept_small_pages(result):
    """Undo crawl4ai's "too little text" block verdict on a page that loaded.

    crawl4ai marks any small page (few words, no <article>) as blocked, which
    would fail player-only video pages and short listings. Real blocks (a 4xx
    status, a challenge page) keep failing.
    """
    status = getattr(result, "status_code", None) or 0
    if (not result.success and result.html and 200 <= status < 300
            and (result.error_message or "").startswith(_STRUCTURAL_BLOCK)):
        result.success = True
        result.error_message = ""
    return result


def _links_to(page: PageResult, url: str) -> bool:
    """True when the rendered page still has a link to ``url``."""
    soup = BeautifulSoup(page.raw_html or page.html or "", "html.parser")
    for hidden in soup.find_all(["template", "noscript"]):
        hidden.decompose()
    return any(urljoin(page.url, a["href"]) == url for a in soup.find_all("a", href=True))


def build_browser_config(config: dict) -> BrowserConfig:
    """Headless Chromium with a desktop UA; a set profile dir is reused."""
    profile_dir = (config.get("chrome_user_data_dir") or "").strip()
    kwargs = dict(headless=True, user_agent=DESKTOP_UA, verbose=False)
    if profile_dir:
        kwargs.update(use_persistent_context=True, user_data_dir=profile_dir)
    return BrowserConfig(**kwargs)


def _reject_error_status(page: PageResult) -> PageResult:
    """An HTTP error page (404, 500...) is a failed load, not a listing."""
    status = page.status_code or 0
    if page.success and status >= 400:
        return dataclasses.replace(page, success=False, error=f"HTTP {status}")
    return page


class EngineSession:
    """``async with EngineSession(config, log) as s:`` one crawler per run."""

    def __init__(self, config: dict, log=None):
        self.config = config
        self.log = log or (lambda _m: None)
        self._crawler: Optional[AsyncWebCrawler] = None
        self._context = None
        self._listing_url = ""
        self._timeout = int(config.get("timeout_page_load", _PAGE_TIMEOUT_MS))

    @property
    def user_agent(self) -> str:
        return DESKTOP_UA

    async def __aenter__(self) -> "EngineSession":
        self._crawler = AsyncWebCrawler(config=build_browser_config(self.config))
        await self._crawler.start()
        self._crawler.crawler_strategy.set_hook("after_goto", self._after_goto)
        return self

    async def __aexit__(self, *exc) -> None:
        crawler, self._crawler = self._crawler, None
        if crawler is not None:
            await crawler.close()

    async def _after_goto(self, page, context=None, **_kwargs):
        # Kept so cookies can be handed to yt-dlp for protected media links.
        self._context = context
        return page

    def _run_config(self, **kwargs) -> CrawlerRunConfig:
        base = dict(cache_mode=CacheMode.BYPASS, page_timeout=self._timeout,
                    verbose=False)
        base.update(kwargs)
        return CrawlerRunConfig(**base)

    async def render(self, url: str) -> PageResult:
        """Load a listing page, let it settle and scroll it fully."""
        result = await self._crawler.arun(url=url, config=self._run_config(
            session_id=_LISTING, wait_until="networkidle", scan_full_page=True,
            delay_before_return_html=1.0))
        page = _reject_error_status(to_page_result(_accept_small_pages(result), url))
        if page.success:
            self._listing_url = page.url or url
        return page

    async def click_next(self, n: int, previous_first_url: str) -> Optional[PageResult]:
        """Click to page ``n`` in the listing tab; None if nothing changed."""
        prev = previous_first_url.replace("\\", "\\\\").replace("'", "\\'")
        wait = ("js:() => ![...document.querySelectorAll('a[href]')]"
                f".some(a => a.href === '{prev}')")
        try:
            result = await self._crawler.arun(url=self._listing_url, config=self._run_config(
                session_id=_LISTING, js_code=next_page_js(n), js_only=True,
                wait_for=wait, wait_for_timeout=_CLICK_WAIT_MS,
                delay_before_return_html=1.0))
        except Exception as exc:  # noqa: BLE001 - a failed click is "no page"
            self.log(f"  Could not click to page {n}: {exc}")
            return None
        if not _accept_small_pages(result).success:
            return None
        page = to_page_result(result, self._listing_url)
        if _links_to(page, previous_first_url):
            return None  # nothing was clicked, or the cards did not change
        self._listing_url = page.url or self._listing_url
        return page

    async def render_detail(self, url: str, play_js: str = "") -> Tuple[PageResult, List[dict]]:
        """Load a video page (optionally pressing play) and capture its traffic."""
        kwargs = dict(session_id=_DETAIL, wait_until="networkidle",
                      capture_network_requests=True, delay_before_return_html=1.0)
        if play_js:
            kwargs.update(js_code=play_js, delay_before_return_html=4.0)
        result = await self._crawler.arun(url=url, config=self._run_config(**kwargs))
        return (_reject_error_status(to_page_result(_accept_small_pages(result), url)),
                list(result.network_requests or []))

    async def cookies(self, url: str) -> List[dict]:
        """Cookies for ``url``'s origin from the session, or []."""
        if self._context is None:
            return []
        parts = urlsplit(url)
        try:
            return await self._context.cookies([f"{parts.scheme}://{parts.netloc}"])
        except Exception:  # noqa: BLE001 - cookies are a best-effort extra
            return []
