"""One headless crawl4ai crawler for a whole run.

Every browser a RUN starts comes from here, and it is always headless: the
pages being crawled never appear on screen (spec G1). The user agent is a
normal desktop Chrome one, never ``HeadlessChrome``. The one visible
browser in the app is the user-initiated sign-in window, which lives in
engine/signin.py; when a run reuses a signed-in profile, the directory is
exclusively locked here before Chromium opens and held through closure.
"""

import dataclasses
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig

from analyzer.crawl import PageResult, to_page_result
from engine import site_profile
from engine.reader import has_model_video_grid, is_model_video_listing, next_page_js
from engine.signin import SIGN_IN_WALL_MESSAGE, SignInWallError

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


def build_browser_config(config: dict, url: str = "") -> BrowserConfig:
    """Headless Chromium with a desktop UA; one profile dir for the run.

    A signed run (the URL's origin is in the enabled ``signin_origins``
    list, via the explicit ``url`` or the private runtime origin on the
    snapshot) always uses the origin's dedicated app profile and overrides
    the legacy shared dir for that run only. Public runs keep today's
    defaults: the legacy ``chrome_user_data_dir`` when one is configured,
    else a throwaway profile. Headless stays unconditional (spec G1).
    """
    kwargs = dict(headless=True, user_agent=DESKTOP_UA, verbose=False)
    dedicated = site_profile.signed_origin(config, url)
    if dedicated:
        kwargs.update(
            use_persistent_context=True,
            user_data_dir=str(site_profile.profile_dir(dedicated)))
        return BrowserConfig(**kwargs)
    profile_dir = (config.get("chrome_user_data_dir") or "").strip()
    if profile_dir:
        kwargs.update(use_persistent_context=True, user_data_dir=profile_dir)
    return BrowserConfig(**kwargs)


def _login_wall_evidence(result, requested_url: str) -> PageResult:
    """The raw crawl result's own wall evidence, before normalization.

    Normalization keeps a failed render's status but drops its HTML and
    can fall back to the requested URL, so a login redirect that rendered
    "small" would lose both its form and its final URL. This view carries
    the redirected URL (or the result's own final URL), the raw status and
    the raw HTML into the shared detector instead.
    """
    final_url = (getattr(result, "redirected_url", None)
                 or getattr(result, "url", None) or requested_url)
    html = getattr(result, "html", "") or ""
    return PageResult(url=final_url, success=bool(getattr(result, "success", False)),
                      status_code=getattr(result, "status_code", None),
                      html=html, raw_html=html, markdown="")


def _reject_error_status(page: PageResult) -> PageResult:
    """An HTTP error page (404, 500...) is a failed load, not a listing."""
    status = page.status_code or 0
    if page.success and status >= 400:
        return dataclasses.replace(page, success=False, error=f"HTTP {status}")
    return page


class EngineSession:
    """``async with EngineSession(config, log) as s:`` one crawler per run.

    ``url`` is the run's starting page; with the config's enabled origins
    it decides whether this run reuses a saved sign-in profile. The app's
    flows pass it as the private runtime origin on the run's snapshot, so
    constructing without it stays valid.
    """

    def __init__(self, config: dict, log=None, url: str = ""):
        self.config = config
        self.log = log or (lambda _m: None)
        self.url = url
        self._crawler: Optional[AsyncWebCrawler] = None
        self._context = None
        self._listing_url = ""
        self._timeout = int(config.get("timeout_page_load", _PAGE_TIMEOUT_MS))
        # One origin for the whole signed run, decided before the crawler
        # starts; redirects and card links never reselect the profile.
        self._sign_in_origin = site_profile.signed_origin(config, url)
        self._profile_lock = None

    @property
    def user_agent(self) -> str:
        return DESKTOP_UA

    async def __aenter__(self) -> "EngineSession":
        self._profile_lock = self._acquire_profile_lock()
        try:
            self._crawler = AsyncWebCrawler(
                config=build_browser_config(self.config, self.url))
            await self._crawler.start()
            self._crawler.crawler_strategy.set_hook("after_goto", self._after_goto)
        except BaseException:
            # Startup failed or was cancelled: a partially started crawler
            # is closed first (a half-open browser would keep the profile
            # locked at the OS level), and only then is our lock released.
            crawler, self._crawler = self._crawler, None
            if crawler is not None:
                try:
                    await crawler.close()
                except Exception:  # noqa: BLE001 - cleanup must not mask the error
                    pass
            self._release_profile_lock()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        crawler, self._crawler = self._crawler, None
        try:
            if crawler is not None:
                await crawler.close()
        finally:
            # Held through actual closure — the other launcher (the sign-in
            # window) can only take the profile once Chromium is gone.
            self._release_profile_lock()

    def _acquire_profile_lock(self):
        """The signed profile's exclusive lock, taken before Chromium opens.

        Never falls back to another directory and never attaches to an
        already-running profile: contention is an error with close-and-retry
        guidance instead.
        """
        if not self._sign_in_origin:
            return None
        lock = site_profile.profile_lock(
            site_profile.profile_dir(self._sign_in_origin))
        try:
            if not lock.try_lock():
                raise site_profile.ProfileError(site_profile.PROFILE_IN_USE_MESSAGE)
        except OSError as exc:
            raise site_profile.ProfileError(
                site_profile.PROFILE_DIR_FAILED_MESSAGE) from exc
        return lock

    def _release_profile_lock(self) -> None:
        lock, self._profile_lock = self._profile_lock, None
        if lock is not None:
            lock.unlock()

    def _raise_if_login_wall(self, result, requested_url: str) -> None:
        """Signed runs only, and only for the signed origin's own pages:
        wall evidence straight from the raw crawl result — its status,
        HTML and redirected URL — before normalization or a click-status
        check can drop any of it.

        A page of another origin keeps the public failure paths even in a
        signed run; the run's sign-in never applied to it.
        """
        if not self._sign_in_origin:
            return
        try:
            if site_profile.origin_key(requested_url) != self._sign_in_origin:
                return
        except ValueError:
            return
        if site_profile.is_sign_in_wall(_login_wall_evidence(result, requested_url)):
            raise SignInWallError(SIGN_IN_WALL_MESSAGE)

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
        """Load a listing page and scroll layouts that need lazy loading."""
        model_path = is_model_video_listing(url)
        page = await self._render_listing(url, scan_full_page=not model_path)
        if model_path and page.success and not has_model_video_grid(page):
            # The same route can serve a different layout that needs scrolling.
            page = await self._render_listing(url, scan_full_page=True)
        if page.success:
            self._listing_url = page.url or url
        return page

    async def _render_listing(self, url: str, *, scan_full_page: bool) -> PageResult:
        result = await self._crawler.arun(url=url, config=self._run_config(
            session_id=_LISTING, wait_until="networkidle",
            scan_full_page=scan_full_page,
            delay_before_return_html=1.0))
        self._raise_if_login_wall(result, url)
        return _reject_error_status(to_page_result(_accept_small_pages(result), url))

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
        # Before the non-success drop: a login wall behind a click is a
        # wall, not an unreachable page.
        self._raise_if_login_wall(result, self._listing_url)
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
        self._raise_if_login_wall(result, url)
        return (_reject_error_status(to_page_result(_accept_small_pages(result), url)),
                list(result.network_requests or []))

    async def cookies(self, url: str) -> List[dict]:
        """Cookies for ``url`` from the session, or [].

        A signed run serves exactly one origin: a target outside it is
        rejected before the browser jar is even queried — a login
        provider's or a CDN sibling's page can never pull the signed
        session's cookies. Within the origin, the query uses the actual
        target URL (path included) so the jar applies its own
        domain/path/secure rules, and the export is bounded to the origin
        host. A public run keeps the existing origin-only query.
        """
        if self._context is None:
            return []
        if self._sign_in_origin:
            try:
                if site_profile.origin_key(url) != self._sign_in_origin:
                    return []
            except ValueError:
                return []
            try:
                raw = await self._context.cookies([url])
            except Exception:  # noqa: BLE001 - cookies are a best-effort extra
                return []
            return site_profile.cookies_bound_to_origin(raw, self._sign_in_origin)
        parts = urlsplit(url)
        try:
            return await self._context.cookies([f"{parts.scheme}://{parts.netloc}"])
        except Exception:  # noqa: BLE001 - cookies are a best-effort extra
            return []
