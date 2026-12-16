"""Shared fakes for engine run tests: fixture pages, session and resolver."""

from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from analyzer.crawl import PageResult
from engine.resolver import Outcome

SITES = Path(__file__).parent / "fixtures" / "sites"


def fixture_page(rel: str, url: str) -> PageResult:
    """A PageResult for a fixture file, as if crawl4ai rendered it at ``url``."""
    html = (SITES / rel).read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    links = [{"href": urljoin(url, a["href"]), "text": a.get_text(strip=True)}
             for a in soup.find_all("a", href=True)]
    return PageResult(url=url, success=True, status_code=200, html=html,
                      raw_html=html, markdown="", internal_links=links)


def failed_page(url: str) -> PageResult:
    return PageResult(url=url, success=False, status_code=None, html="",
                      raw_html="", markdown="", error="net::ERR_FAILED")


class FakeSession:
    """Serves listing pages from ``pages`` (url -> PageResult); clicks from ``clicks``."""

    pages: dict = {}
    clicks: dict = {}
    rendered: list = []
    on_render = None          # optional callback(url), e.g. to press Stop
    on_click = None           # optional callback(n)

    def __init__(self, config, log=None):
        self.user_agent = "UA-test"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        FakeSession.closed = True

    async def render(self, url):
        FakeSession.rendered.append(url)
        if FakeSession.on_render:
            FakeSession.on_render(url)
        return FakeSession.pages.get(url) or failed_page(url)

    async def click_next(self, n, previous_first_url):
        if FakeSession.on_click:
            FakeSession.on_click(n)
        return FakeSession.clicks.get(n)

    @classmethod
    def reset(cls, pages, clicks=None):
        cls.pages, cls.clicks, cls.rendered = pages, clicks or {}, []
        cls.on_render, cls.on_click, cls.closed = None, None, False


class FakeResolver:
    """Succeeds for every card unless its URL is in ``fail``."""

    fail: set = set()
    fetched: list = []
    on_fetch = None

    def __init__(self, session, config, log, names, downloader_cls=None, **kwargs):
        pass

    async def fetch(self, card):
        FakeResolver.fetched.append(card)
        if FakeResolver.on_fetch:
            FakeResolver.on_fetch(card)
        if card.detail_url in FakeResolver.fail:
            return Outcome(False, "", "Download failed")
        return Outcome(True, f"{card.text}.mp4", "")

    @classmethod
    def reset(cls, fail=()):
        cls.fail, cls.fetched, cls.on_fetch = set(fail), [], None
