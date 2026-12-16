# One Headless Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Do **not** use Orca (owner's instruction).

**Goal:** Both download modes run on one always-headless crawl4ai engine that understands any site's listing and video pages, names files after the video's own title, and never shows a browser window.

**Architecture:** A new `engine/` package: `session.py` (one headless crawl4ai crawler per run), `reader.py` (pure page understanding over `PageResult`), `media.py` + `naming.py` (pure helpers), `resolver.py` (yt-dlp → page link → playback capture), `page_range.py` (Page range run). `marker_range.MarkerRangeDownloader` keeps its public API and summary shape but runs on the engine. The Playwright browser path (`browser.py`, `orchestrator.py`, `discoverer.py`, `player.py`, `network_monitor.py`, `paginator.py`) and AdGuard are removed.

**Tech Stack:** Python 3.14, crawl4ai 0.9.2, yt-dlp, BeautifulSoup, PySide6, pytest (+ pytest-asyncio auto mode, pytest-qt).

**Spec:** `docs/ai/design/2026-12-15-feature-headless-engine.md` (approved, commit 447e5ed). Read it before any task.

## Global Constraints

- Branch: `kenjinz/feature/headless-page-range`. Never commit to `master`.
- Never open a visible window: every crawl4ai `BrowserConfig` has `headless=True`. No Playwright `launch*` call remains outside crawl4ai.
- User agent: a normal desktop Chrome UA constant; it must not contain `HeadlessChrome`.
- No page content leaves the PC: no AI extraction, no outside services.
- Privacy: the real site's name, URLs, titles and content never appear in code, tests, fixtures, docs, commit messages, PRs or chat. Use `example-site` and invented titles. The existing guard test in `tests/test_release_hygiene.py` must keep passing.
- No live crawls of real sites and no real downloads in tests. Fixtures are served from `127.0.0.1`.
- Fail closed (spec G8): if the site isn't understood confidently, page `From` can't be reached, or the title isn't found, download nothing and log why.
- Keep the existing log lines the UI parses: `"\n--- Video {i}/{n} ---"` (Page range, before every video) and `"Marker matched: '{text}'. Downloading {n} video(s)."` (title mode). See `ui/logic.py:20-27`.
- Run checks silently (offscreen Qt: `QT_QPA_PLATFORM=offscreen`). Headless browser tests are fine; nothing may take focus.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **One card, several links** (thumbnail link with a "HD"/"12:34" badge plus a title link, same URL): one card, and its text is the real title, not the badge. → Task 4, `test_duplicate_links_merge_into_one_card_with_best_text`.
2. **Video page with other videos' previews** (sidebar `<video>` hover previews inside links): the main video is picked, not a preview. → Task 4, `test_video_page_ignores_preview_videos_inside_links`.
3. **A wrong page template that returns page 1 again for page 2**: the run notices the repeated cards and stops instead of downloading duplicates or scanning to the cap. → Task 7 `test_repeated_page_stops_range`, Task 8 `test_scan_stops_when_page_repeats`.
4. **Long or illegal-character titles** (`a/b:c?`, 300 characters, only symbols): valid Windows file name, at most 150 characters, never empty. → Task 2, `test_filename_is_safe_and_bounded`.
5. **Stop pressed mid-scan or mid-pagination**: nothing more downloads, summary says stopped, checkpoint not advanced. → Task 8, `test_stop_during_scan_downloads_nothing`.

---

## File map

| File | Status | Responsibility |
|---|---|---|
| `engine/__init__.py` | create | package marker, no logic |
| `engine/naming.py` | create | title cleanup, safe file names, per-run clash numbering |
| `engine/media.py` | create | is a URL/response a media stream; pick the best captured one |
| `engine/reader.py` | create | site analysis, cards, page URLs, video-page title/media, next-page JS |
| `engine/session.py` | create | headless crawl4ai lifetime, render/click/capture, cookies |
| `engine/resolver.py` | create | resolve + download one card, three paths |
| `engine/page_range.py` | create | Page range run |
| `marker_range.py` | modify | title run on the engine; keeps `loose_key`, `label_matches`, `normalize`, `marker_run_is_complete` |
| `config.py` | modify | drop AdGuard/`show_browser`, ViewTube profile `card_text_source`, download records |
| `downloader.py` | modify | report the final file name |
| `ui/worker_bridge.py`, `app.py`, `ui/logic.py`, `ui/settings_page.py` | modify | wiring, records, remove AdGuard |
| `browser.py`, `orchestrator.py`, `discoverer.py`, `player.py`, `network_monitor.py`, `paginator.py` | delete | replaced |
| `auto_profiler.py` | modify | keep `analysis_is_confident`, `analysis_to_profile`, `is_default_profile`; delete `AutoProfiler` class |
| `tests/fixtures/sites/<name>/*.html` | create | invented site fixtures |
| `tests/conftest.py` | modify | `site_server` fixture (local `http.server`) |

---

### Task 1: Private look at the real site, then drop the superseded change

**Files:**
- Modify (revert): `browser.py`, `config.py` (only the uncommitted `show_browser` hunk)
- Delete: `tests/test_browser_headless.py`
- Create (outside the repo): `<session scratchpad>/site-structure.md`

**Interfaces:**
- Produces: a structure note (not committed) that Task 4's fixture 1 copies, with invented names and text.

- [ ] **Step 1: Drop the uncommitted headless-Playwright work**

Run: `git checkout -- browser.py config.py && rm tests/test_browser_headless.py && git status --short`
Expected: neither file listed as modified; the test file gone.

- [ ] **Step 2: Read one listing page and one video page headlessly, privately**

Pick the most recent `/video-category/` URL from `url_history` in the git-ignored `config.json` **without printing it**. Using `analyzer.crawl.render_page`, save both pages' `raw_html` into the session scratchpad. Write `site-structure.md` there describing **structure only**: tags, classes, and attributes for card wrappers, links per card (thumbnail/title), where the card text lives, pager markup, where the video page's title and media live, and any preview `<video>` elements. No names, paths, titles or text from the site.

- [ ] **Step 3: Delete the raw HTML**

Run: `rm <scratchpad>/*.html && ls <scratchpad>`
Expected: only `site-structure.md` (and unrelated scratch files) remain. Tell the owner only what kind of structure was found, never content.

---

### Task 2: Naming helpers

**Files:**
- Create: `engine/__init__.py`, `engine/naming.py`
- Test: `tests/test_engine_naming.py`

**Interfaces:**
- Produces:
  - `clean_title(title: str, site_name: str = "") -> str`: trims whitespace; strips a trailing ` – Site`, ` - Site`, ` | Site` when `Site` equals `site_name` (case-insensitive).
  - `title_to_filename(title: str, ext: str = "mp4") -> str`: removes `\/:*?"<>|` and control characters, collapses spaces, truncates the stem to 150 characters, falls back to `"video"` when empty.
  - `class NameAllocator`: `allocate(stem: str) -> str` returns `stem`, then `stem (2)`, `stem (3)`… for repeats **within this object's lifetime** (one run).

- [ ] **Step 1: Write the failing tests**

```python
from engine.naming import clean_title, title_to_filename, NameAllocator

def test_clean_title_strips_matching_site_suffix():
    assert clean_title("Rainy Harbor – Example Site", "example site") == "Rainy Harbor"
    assert clean_title("Rainy Harbor | Example Site", "Example Site") == "Rainy Harbor"

def test_clean_title_keeps_suffix_that_is_not_site_name():
    assert clean_title("Rainy Harbor - Part 2", "Example Site") == "Rainy Harbor - Part 2"

def test_filename_is_safe_and_bounded():
    assert title_to_filename('a/b:c?') == "abc.mp4"
    assert len(title_to_filename("x" * 300)) == 150 + len(".mp4")
    assert title_to_filename("???") == "video.mp4"

def test_allocator_numbers_repeats_within_a_run():
    names = NameAllocator()
    assert [names.allocate("Part 1") for _ in range(3)] == ["Part 1", "Part 1 (2)", "Part 1 (3)"]
    assert NameAllocator().allocate("Part 1") == "Part 1"
```

- [ ] **Step 2: Run, expect failure**

Run: `python -m pytest tests/test_engine_naming.py -q`
Expected: FAIL, `ModuleNotFoundError: engine`

- [ ] **Step 3: Implement `engine/naming.py`**

- [ ] **Step 4: Run, expect pass**

Run: `python -m pytest tests/test_engine_naming.py -q` → 4 passed.

- [ ] **Step 5: Commit** `git add engine tests/test_engine_naming.py && git commit -m "Add engine naming helpers"`

---

### Task 3: Media detection and ranking

**Files:**
- Create: `engine/media.py`
- Test: `tests/test_engine_media.py`

**Interfaces:**
- Produces:
  - `is_media(url: str, content_type: str = "") -> bool`: same rules as today's `NetworkMonitor._on_response` / `_is_video_url` (`video/` or `application/octet-stream` content type, or a URL with `.mp4 .webm .mkv .avi .flv .m3u8 .ts` or the `videoplayback|mime=video|itag=\d+|quality=|stream` patterns).
  - `pick_best_media(events: list[dict]) -> dict | None`: `events` are crawl4ai `network_requests` entries. Considers only `event_type == "response"` with `status == 200` and `is_media(...)`. Ranks by resolution parsed from the URL (`(\d{3,4})p`, `quality[=_]`, `res[=_]`, `height[=_]`), then by `content-length`. Returns `{"url": str, "request_headers": dict}`, taking the request headers from the matching `event_type == "request"` entry with the same URL (or `{}`).

- [ ] **Step 1: Write the failing tests**: `test_is_media_by_extension_and_content_type` (`.m3u8` True, `text/html` page False, `video/mp4` content type True); `test_pick_best_prefers_higher_resolution` (`/v_480p.mp4` vs `/v_1080p.mp4` → 1080p); `test_pick_best_breaks_ties_by_size`; `test_pick_best_ignores_non_200_and_requests_only`; `test_pick_best_none_when_empty`. Each builds `events` dicts with keys `event_type, url, status, headers` (response headers include `content-type`, `content-length`).
- [ ] **Step 2: Run, expect failure** (`python -m pytest tests/test_engine_media.py -q`)
- [ ] **Step 3: Implement `engine/media.py`** by porting the logic from `network_monitor.py:37-140` into the two pure functions.
- [ ] **Step 4: Run, expect pass** (5 passed)
- [ ] **Step 5: Commit** `"Add engine media detection and ranking"`

---

### Task 4: Reader: understanding listing and video pages

**Files:**
- Create: `engine/reader.py`
- Create fixtures: `tests/fixtures/sites/viewtube/{list1,list2,video}.html` (modelled on `site-structure.md`, invented names), `tests/fixtures/sites/grid/{list,list_p2,video}.html` (titles in `<h3>` inside the card, `?page=N` pager, `<video><source>` on video page, sidebar preview `<a><video>`), `tests/fixtures/sites/clickpager/list.html` (pager `<a href="#">2</a>` with no usable href), `tests/fixtures/sites/unknown/list.html` (a blog page with no video cluster)
- Modify: `config.py` (ViewTube profile gets `"card_text_source": "img_alt"`)
- Test: `tests/test_engine_reader.py` (builds `PageResult` from fixture files directly; no browser)

**Interfaces:**
- Consumes: `analyzer.derive.analyze`, `analyzer.derive.derive_pagination`, `auto_profiler.analysis_is_confident`, `config.get_site_profile`, `config.DEFAULT_CONFIG`, `analyzer.crawl.PageResult`.
- Produces:
  - `@dataclass Card: detail_url: str; text: str; position: int; page: int`
  - `@dataclass SiteModel: confident: bool; link_patterns: list[str]; card_selector: str; text_source: str  # "auto" | "img_alt"; pagination: str  # "template" | "click" | "none"; template: str`
  - `analyze_site(listing: PageResult, config: dict) -> SiteModel`: derived from `analyze(listing, None)`; a non-default site profile overrides `card_selector` (`video_link_selector`), `link_patterns` (`video_link_patterns`), `template` (`pagination_url_template`) and `text_source` (`card_text_source`). `confident` follows `analysis_is_confident`, and is also True when a non-default profile supplies a selector or patterns.
  - `read_cards(listing: PageResult, model: SiteModel, page: int) -> list[Card]`: page order; links matching `link_patterns` (or inside `card_selector`); one card per detail URL. Text candidates per URL, over all its links: link text, `img alt`, `title` attribute, the nearest `h1`–`h4` within 3 ancestors. `text_source="img_alt"` uses the `alt` first. Otherwise take the longest candidate that is not a badge (`^[\d:\s]+$` or `^(HD|4K|NEW|VIP)$`, case-insensitive).
  - `page_url(base_url: str, n: int, template: str) -> str`: page 1 = base with an existing `/page/N/` removed; `{base}`/`{n}` templates as today's `marker_range.build_page_url`; a template containing `?page=` sets or replaces only the `page` query parameter, keeping the others.
  - `@dataclass VideoPage: title: str; media_url: str`
  - `read_video_page(detail: PageResult) -> VideoPage`: title from `og:title`, then `<h1>`, then `<title>`, through `clean_title(..., og:site_name)`. Media from `og:video`, then an `<a href>` to a video file, then the first `<video src>`/`<source src>` **not inside an `<a>`**; `""` if none.
  - `next_page_js(n: int) -> str`: JS that clicks the pager link whose trimmed text is `str(n)`, else a `rel=next` link or one whose text is `next`/`›`/`»` (case-insensitive); returns `true` if it clicked.

- [ ] **Step 1: Write the failing tests**
  - `test_viewtube_cards_use_img_alt_text`: the cards' text equals the fixture's `alt` values, in page order, and the count matches the fixture.
  - `test_grid_cards_take_heading_text`
  - `test_duplicate_links_merge_into_one_card_with_best_text`: the grid fixture has a thumbnail link with a `12:34` badge plus a title link per card; the cards are deduplicated and the text is the heading.
  - `test_unknown_site_is_not_confident`: `analyze_site(...).confident is False`.
  - `test_profile_overrides_template_and_text_source`
  - `test_page_url_templates`: `/page/N/`; `?page=N` with `?cat=3&page=1` → `?cat=3&page=2`; page 1 strips `/page/4/`.
  - `test_read_video_page_title_order_and_suffix`
  - `test_video_page_ignores_preview_videos_inside_links`: the grid video page's `media_url` is the main `<source>`, not the sidebar preview.
  - `test_clickpager_detected_as_click`: `analyze_site(...).pagination == "click"`.
  - `test_next_page_js_mentions_number`: `"'3'" in next_page_js(3)` or the equivalent exact string check.
- [ ] **Step 2: Run, expect failure** (`python -m pytest tests/test_engine_reader.py -q`)
- [ ] **Step 3: Implement `engine/reader.py`** and add `card_text_source` to the `/video-category/` profile in `config.py`.
- [ ] **Step 4: Run, expect pass**, then run `python -m pytest tests/test_release_hygiene.py -q` (no real site name in the fixtures).
- [ ] **Step 5: Commit** `"Add engine reader with offline site fixtures"`

---

### Task 5: Session: one headless crawl4ai crawler per run

**Files:**
- Create: `engine/session.py`
- Modify: `tests/conftest.py` (add `site_server` fixture), `pytest.ini` (register marker `integration: launches headless Chromium against local fixtures`)
- Create fixtures: `tests/fixtures/sites/playonly/video.html` (sets `<video>.src` only after `#play` is clicked), `tests/fixtures/sites/ua.html` (writes `navigator.userAgent` into `<body>`); add a small script to `clickpager/list.html` that swaps in page-2 cards when "2" is clicked
- Test: `tests/test_engine_session.py`

**Interfaces:**
- Consumes: `analyzer.crawl.PageResult` (build it from a crawl4ai result the same way `analyzer/crawl.py:75-92` does; extract that conversion into `analyzer.crawl.to_page_result(result) -> PageResult` and reuse it).
- Produces:
  - `DESKTOP_UA: str`: a Windows desktop Chrome UA without `HeadlessChrome`.
  - `build_browser_config(config: dict) -> BrowserConfig`: `headless=True`, `user_agent=DESKTOP_UA`, `verbose=False`; when `config["chrome_user_data_dir"]` is set, `use_persistent_context=True, user_data_dir=<it>`.
  - `class EngineSession` (async context manager, `async with EngineSession(config, log) as s:`):
    - `async render(url: str) -> PageResult`: `session_id="listing"`, `wait_until="networkidle"`, `scan_full_page=True`, `cache_mode=BYPASS`.
    - `async click_next(n: int, previous_first_url: str) -> PageResult | None`: in session `"listing"`, `js_code=next_page_js(n)`, `js_only=True`, `wait_for` a JS condition true once the first video link's href differs from `previous_first_url`. Returns None when no click happened or on timeout.
    - `async render_detail(url: str, play_js: str = "") -> tuple[PageResult, list[dict]]`: session `"detail"`, `capture_network_requests=True`; `play_js` is run after load when given. Returns the page and `network_requests`.
    - `async cookies(url: str) -> list[dict]`: Playwright-style cookies for the URL's origin, captured through a crawler-strategy `after_goto` hook that stores `context.cookies()`.
    - `user_agent: str` property.
  - `site_server` fixture: serves `tests/fixtures/sites` on `127.0.0.1:<free port>`; yields the base URL.

- [ ] **Step 1: Write the failing tests**
  - `test_browser_config_is_headless_with_desktop_ua` (unit): `build_browser_config({}).headless is True`, and `"HeadlessChrome" not in` its user agent.
  - `test_browser_config_uses_profile_dir` (unit).
  - `@pytest.mark.integration test_render_reads_fixture_listing(site_server)`: `render(f"{site_server}/grid/list.html")` succeeds and its html contains a fixture title.
  - `@pytest.mark.integration test_user_agent_not_headless(site_server)`: render a fixture page whose inline script writes `navigator.userAgent` into `<body>`; assert no `HeadlessChrome`.
  - `@pytest.mark.integration test_click_next_moves_to_page_2(site_server)`: the clickpager fixture's JS swaps in page-2 cards when "2" is clicked; `click_next(2, first)` returns a page whose first video link differs.
  - `@pytest.mark.integration test_render_detail_captures_media_after_play(site_server)`: a fixture video page that sets `<video>.src` only on clicking `#play`; `render_detail(url, play_js)` returns events containing that media URL.
- [ ] **Step 2: Run, expect failure**: `python -m pytest tests/test_engine_session.py -q -m "integration or not integration"`
- [ ] **Step 3: Implement `engine/session.py`** and `to_page_result`.
- [ ] **Step 4: Run, expect pass** (same command). No window appears.
- [ ] **Step 5: Commit** `"Add headless engine session over crawl4ai"`

---

### Task 6: Resolver: one card to one downloaded file

**Files:**
- Create: `engine/resolver.py`
- Modify: `downloader.py` (add `last_filepath: str`, set from a yt-dlp `post_hooks` callback with the final path; reset at the start of each `download`)
- Test: `tests/test_engine_resolver.py` (fake session + fake downloader; no browser, no network)

**Interfaces:**
- Consumes: `EngineSession.render_detail`, `EngineSession.cookies`, `EngineSession.user_agent` (Task 5); `read_video_page`, `Card` (Task 4); `pick_best_media` (Task 3); `title_to_filename`, `NameAllocator` (Task 2); `YtDlpDownloader(config, log)` with `.is_likely_supported(url)`, `.download(url, extra_headers=, cookies=) -> bool`, `.last_filepath`.
- Produces:
  - `@dataclass Outcome: ok: bool; filename: str; reason: str`
  - `class VideoResolver(session, config: dict, log, names: NameAllocator, downloader_cls=YtDlpDownloader)`
    - `async fetch(card: Card) -> Outcome`:
      1. **Path 1:** if `is_likely_supported(card.detail_url)`, download the page URL with yt-dlp's default `%(title)s` template; `filename = basename(last_filepath)`.
      2. **Path 2:** `render_detail(card.detail_url)`; if `read_video_page(...).media_url`, use it.
      3. **Path 3:** `render_detail(card.detail_url, PLAY_JS)` and use `pick_best_media(events)`; merge its `request_headers`.
      - Paths 2–3 name the file `names.allocate(stem)` from `title_to_filename(video.title or card.text)` and set `outtmpl` to `download_dir/<name>.%(ext)s`. They pass headers `{"Referer": card.detail_url, "User-Agent": session.user_agent}` plus `await session.cookies(card.detail_url)`.
      - Failure reasons are exactly `"Could not resolve a video URL"` and `"Download failed"`.
  - `PLAY_JS: str`: clicks the first match of the profile's `play_button_selectors`, then generic selectors (`.vjs-big-play-button`, `.plyr__control--overlaid`, `[aria-label*='Play' i]`, `.play-button`), then calls `video.play()`.

- [ ] **Step 1: Write the failing tests**
  - `test_native_site_uses_ytdlp_on_page_url`
  - `test_direct_link_names_file_from_video_title`: the downloader receives `media_url`, `outtmpl` ends with `Rainy Harbor.%(ext)s`, and the headers include `Referer`.
  - `test_falls_back_to_playback_capture`
  - `test_title_falls_back_to_card_text`
  - `test_same_title_twice_in_run_gets_numbered`
  - `test_unresolvable_returns_reason`
- [ ] **Step 2: Run, expect failure**
- [ ] **Step 3: Implement** `engine/resolver.py` and `last_filepath` in `downloader.py`.
- [ ] **Step 4: Run, expect pass**
- [ ] **Step 5: Commit** `"Add engine video resolver"`

---

### Task 7: Page range run

**Files:**
- Create: `engine/page_range.py`
- Test: `tests/test_engine_page_range.py` (fake session returning fixture `PageResult`s; fake resolver)

**Interfaces:**
- Consumes: Tasks 4–6. `config["pagination"]` → `start_page`, `end_page`, `delay_between_pages`; `config["timeout_between_videos"]`.
- Produces: `class PageRangeRun(config: dict, log, session_cls=EngineSession, resolver_cls=VideoResolver)`
  - `request_stop() -> None`
  - `async run(page_url: str) -> dict` returns the same keys as today's `DownloadOrchestrator.run` (`page_url, videos_found, downloaded, failed, skipped, pages_processed`, lists of detail URLs) plus `downloads: list[{"filename": str, "card_text": str}]`.
  - Behaviour:
    - Render page 1 and run `analyze_site`. If not confident, log `"Could not understand this site — downloading nothing."` and return with `pages_processed == 0`.
    - Reach `From` by `page_url(...)` (template) or repeated `click_next` (click). If `From` > 1 and pagination is `"none"`, or reaching `From` fails, log `"ERROR: Could not reach page {From} — downloading nothing."` and return with `pages_processed == 0`.
    - For each page: read the cards. Log `"\n--- Video {i}/{n} ---"` before each card and `"  ✓ Download triggered successfully"` or `"  ✗ Failed to download"` after. Wait `timeout_between_videos` between videos.
    - If a later page can't be reached, or its first card URL equals the previous page's (a repeated page), log the reason and stop.
    - Stop marks the remaining cards on the current page as skipped.
  - Always closes the session (`async with`).

- [ ] **Step 1: Write the failing tests**
  - `test_range_downloads_pages_from_to_with_template`
  - `test_unknown_site_downloads_nothing`
  - `test_unreachable_from_page_downloads_nothing`: pagination `"none"`, `From` = 2.
  - `test_repeated_page_stops_range`
  - `test_stop_marks_rest_skipped`
  - `test_logs_video_started_lines`: `ui.logic.VIDEO_STARTED.fullmatch` matches each logged line.
  - `test_results_include_downloads_pairs`
- [ ] **Step 2: Run, expect failure** → **Step 3: Implement** → **Step 4: Run, expect pass**
- [ ] **Step 5: Commit** `"Add Page range run on the engine"`

---

### Task 8: Title run on the engine, with download records

**Files:**
- Modify: `marker_range.py`. Rewrite `MarkerRangeDownloader.scan/download/run` on the engine. Delete `cover_to_mp4`, `split_label`, `safe_filename` and `build_page_url` (replaced by `engine.reader.page_url`; update `series_downloader.py` if it uses any). Keep `normalize`, `loose_key`, `label_matches`, `marker_run_is_complete`, `MarkerScanResult`.
- Modify: `config.py`. Add `record_downloads(config: dict, url: str, pairs: list[tuple[str, str]]) -> None`, which stores `{file_key: card_text}` under `config["download_records"][normalize_marker_checkpoint_url(url)]` and keeps the newest 5000 per URL. Add `recorded_card_text(config: dict, url: str, file_key: str) -> str`.
- Modify: `analyzer/derive.py`. Delete `VideoCard` and `extract_cards`.
- Test: rewrite `tests/test_marker_range.py`: drop the cover/split/extract tests and keep the matching and gate tests. Patch `marker_range.EngineSession` and `marker_range.VideoResolver` with fakes fed by the Task 4 fixtures. Extend `tests/test_marker_checkpoints.py` for the records.

**Interfaces:**
- Consumes: Tasks 4–6; `config.record_downloads`, `config.recorded_card_text`.
- Produces: `MarkerRangeDownloader(config, log)`, unchanged API (`run(category_url, query, max_pages=None, exact=True) -> dict`, `request_stop()`, `progress`).
  - The summary keeps every current key (`matched, completed, failed, failures, skipped, total, checkpoint_candidate, pages_scanned, reason, exact_match`) and adds `downloads: list[{"filename","card_text"}]`.
  - `checkpoint_candidate` and `failures[].title` use `card.text`.
  - Before scanning: `query = recorded_card_text(config, url, loose_key(query)) or query`.
  - The scan reuses one `EngineSession`. Page n is reached by template or `click_next`; pagination `"none"` ends after page 1 with reason `"empty_page"`. If page n's first card URL equals page n−1's, the scan ends with reason `"empty_page"` and logs `"[scan] page {n} repeats page {n-1} — stopping."`.
  - It keeps logging `"[scan] page {n}: {url}"`, the `"failed to render twice"` line and `"Marker matched: '{card.text}'. Downloading {n} video(s)."`.
  - Downloads use `VideoResolver.fetch` with 5 attempts, newest first.

- [ ] **Step 1: Write the failing tests**
  - `test_scan_matches_card_text_on_generic_site` (grid fixture)
  - `test_scan_matches_viewtube_alt_text_and_existing_checkpoint`: a checkpoint string equal to an `alt` value matches.
  - `test_pasted_filename_translates_to_card_text`
  - `test_unknown_site_downloads_nothing`
  - `test_scan_stops_when_page_repeats`
  - `test_stop_during_scan_downloads_nothing`: `reason == "stopped"`, `marker_run_is_complete(summary) is False`.
  - `test_summary_has_downloads_pairs`
  - `test_record_downloads_caps_and_lookup`
- [ ] **Step 2: Run, expect failure** (`python -m pytest tests/test_marker_range.py tests/test_marker_checkpoints.py -q`)
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run, expect pass**
- [ ] **Step 5: Commit** `"Run Download up to title on the engine; record downloads"`

---

### Task 9: UI wiring, AdGuard removal, retire the Playwright path

**Files:**
- Modify: `ui/worker_bridge.py`. `_async_page_range` builds a `PageRangeRun(config, self._log)`, stored under the lock as the Stop target in place of `_orchestrator`, and emits `STAGE_WORKING_ON_PAGE`. No `BrowserManager`. Errors are logged as `"ERROR: {e}"` plus `RESTART_HINT`.
- Modify: `ui/logic.py`. `STAGE_OPENING_BROWSER = "Reading the page..."`; remove the `adguard_extension_path` parameter from `merge_settings`; drop the `"ERROR launching browser: "` problem prefix if nothing logs it any more.
- Modify: `ui/settings_page.py`. Remove the AdGuard field and button.
- Modify: `app.py`. Remove AdGuard detection in `_check_first_run`. In `_on_download_result` and `_on_marker_result`, call `cfg.record_downloads(self.config, url, [(loose_key(d["filename"]), d["card_text"]) for d in ...downloads])` and `cfg.save_config(self.config)`; save errors are logged, not raised. The URL is `results["page_url"]` or the marker's `url`.
- Modify: `config.py`. Remove `adguard_extension_path` and `auto_detect_adguard_extension_path`; drop the keys `adguard_extension_path` and `show_browser` on load, like `_IDM_REMOVED_KEYS`.
- Modify: `auto_profiler.py`. Delete the `AutoProfiler` class and its `render_page` import.
- Delete: `browser.py`, `orchestrator.py`, `discoverer.py`, `player.py`, `network_monitor.py`, `paginator.py`.
- Modify tests: `tests/test_worker_bridge.py` (fake `PageRangeRun`), `tests/test_app_ui.py` (remove the AC29 AdGuard tests; add `test_results_record_downloads`), `tests/test_settings_page.py`, `tests/test_ui_logic.py`, `tests/conftest.py`, `tests/test_auto_profiler.py` (drop the class tests).
- Create: `tests/test_no_visible_browser.py`

**Interfaces:**
- Consumes: `PageRangeRun` (Task 7), `MarkerRangeDownloader` (Task 8), `config.record_downloads` (Task 8), `marker_range.loose_key`.

- [ ] **Step 1: Write the failing tests**
  - `test_no_visible_browser.py::test_no_headed_launch_in_app_code`: scans the repo's `*.py` outside `venv/`, `dist/`, `build/` and `tests/`; asserts there is no `headless=False`, no `launch_persistent_context` and no `chromium.launch(`.
  - `test_no_visible_browser.py::test_retired_modules_are_gone`: `browser.py`, `orchestrator.py` and the other retired modules don't exist.
  - `test_app_ui.py::test_results_record_downloads`
  - `test_settings_page.py::test_no_adguard_field`
  - `test_config...::test_load_drops_adguard_and_show_browser`
- [ ] **Step 2: Run, expect failure**
- [ ] **Step 3: Implement the wiring and deletions**
- [ ] **Step 4: Full suite**: `QT_QPA_PLATFORM=offscreen python -m pytest -q` → all pass. Then `QT_QPA_PLATFORM=offscreen python -m pytest -q -m integration` → all pass, no window.
- [ ] **Step 5: Hygiene and packaging check**: `python -m pytest tests/test_release_hygiene.py tests/test_redesign_hygiene.py -q` passes. `git grep -n -i "adguard"` shows only docs and the removed-keys set. `python app.py --selftest` exits 0.
- [ ] **Step 6: Commit** `"Wire UI to the headless engine; remove Playwright browser and AdGuard"`

---

### Task 10: Owner acceptance run (needs the owner's go-ahead)

- [ ] **Step 1:** Ask the owner to run one short Page range (1 page) and one Download up to title on their site from the app. Confirm that no window or taskbar entry appears, the files are named after the video titles, and the checkpoint advances.
- [ ] **Step 2:** On problems, the owner shares only problem lines with URLs removed. Fix under the privacy rules.
