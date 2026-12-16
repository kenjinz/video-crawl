"""crawl4ai wrapper: render a page and return a normalized result.

This isolates every crawl4ai import/API detail in one place so the rest of the
analyzer only deals with plain dicts. If crawl4ai's API shifts, this is the only
file that needs to change.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class PageResult:
    """Normalized result of rendering a single page."""

    url: str                                   # final URL (after redirects)
    success: bool
    status_code: Optional[int]
    html: str                                  # rendered, cleaned HTML
    raw_html: str                              # original unmodified HTML
    markdown: str                              # clean markdown (fit if available)
    internal_links: List[Dict] = field(default_factory=list)  # [{href,text,...}]
    external_links: List[Dict] = field(default_factory=list)
    images: List[Dict] = field(default_factory=list)          # [{src,alt,score}]
    videos: List[Dict] = field(default_factory=list)
    metadata: Dict = field(default_factory=dict)              # {title,description,...}
    error: str = ""


async def render_page(url: str, *, wait_ms: int = 2000, verbose: bool = False) -> PageResult:
    """Render ``url`` with crawl4ai and return a :class:`PageResult`.

    Uses a pruning content filter so ``markdown`` is the noise-stripped "fit"
    version when available, which reads better in the generated doc.
    """
    # Imported lazily so `import analyzer` doesn't hard-require crawl4ai to be
    # installed (e.g. when only rendering docs from a cached crawl).
    from crawl4ai import (
        AsyncWebCrawler,
        BrowserConfig,
        CrawlerRunConfig,
        CacheMode,
    )
    from crawl4ai.content_filter_strategy import PruningContentFilter
    from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

    browser_config = BrowserConfig(headless=True, verbose=verbose)
    run_config = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,          # always fetch fresh while analyzing
        wait_until="networkidle",             # let lazy content settle
        delay_before_return_html=wait_ms / 1000.0,
        markdown_generator=DefaultMarkdownGenerator(
            content_filter=PruningContentFilter(threshold=0.48, threshold_type="fixed"),
        ),
    )

    async with AsyncWebCrawler(config=browser_config) as crawler:
        result = await crawler.arun(url=url, config=run_config)

    return to_page_result(result, url)


def to_page_result(result, url: str = "") -> PageResult:
    """Normalize a crawl4ai ``CrawlResult`` into a :class:`PageResult`."""
    url = url or getattr(result, "url", "")
    if not result.success:
        return PageResult(
            url=url, success=False, status_code=getattr(result, "status_code", None),
            html="", raw_html="", markdown="",
            error=getattr(result, "error_message", "crawl failed"),
        )

    # markdown may be a str or a MarkdownGenerationResult; prefer fit_markdown.
    md_obj = result.markdown
    markdown = ""
    if md_obj is not None:
        markdown = (
            getattr(md_obj, "fit_markdown", None)
            or getattr(md_obj, "raw_markdown", None)
            or (md_obj if isinstance(md_obj, str) else "")
        )

    links = result.links or {}
    media = result.media or {}

    return PageResult(
        url=result.url,
        success=True,
        status_code=getattr(result, "status_code", None),
        html=result.cleaned_html or result.html or "",
        raw_html=result.html or "",
        markdown=markdown or "",
        internal_links=links.get("internal", []) or [],
        external_links=links.get("external", []) or [],
        images=media.get("images", []) or [],
        videos=media.get("videos", []) or [],
        metadata=result.metadata or {},
    )
