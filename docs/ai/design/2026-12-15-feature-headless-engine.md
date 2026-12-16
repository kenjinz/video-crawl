---
phase: design
title: One headless engine for both download modes
description: Replace the visible Playwright browser and the site-specific title scan with one crawl4ai engine that works on any site
---

# One headless engine for both download modes

> Feature: **headless-engine** · Branch: `kenjinz/feature/headless-page-range`
> Status: design, awaiting owner approval

## Intent and the why

The owner downloads from sites whose content is sensitive. Today, a **Page
range** run opens a visible, maximised Chrome window showing the listing page,
so anyone near the screen can see it. **Download up to title** never shows a
window, but it only works on sites built with the WordPress "ViewTube" theme:
it assumes `/video/<slug>/` links, `/page/N/` paging, `[Author] Title` card
labels and `_cover.jpg` images from which it guesses the `.mp4` link. On any
other site it finds nothing.

The owner wants three things:

1. **No browser window, ever.** Starting a download in either mode opens
   nothing on screen, not even briefly, and nothing appears in the taskbar.
2. **Any site, any link.** Both modes work from the page's own structure,
   which crawl4ai reads, and not from a hard-coded layout.
3. **Titles come from the video, not from a format.** Card text can be
   anything. Files are named after the video's own title.

## Goals

- G1. Both modes run on **one shared engine** built on crawl4ai, which is
  always headless.
- G2. The engine works out from the page itself which links on a listing page
  are videos, and how to get to the next page.
- G3. **Page range** downloads every video on pages *From* to *To*.
- G4. **Download up to title** scans pages from page 1, newest first. It
  downloads every video **before** the first card whose listing text matches
  the typed title, and does not download the matched video.
- G5. Matching uses the card's text **as shown on the listing page**; the owner
  copies titles from there. The existing *Exact title* checkbox keeps its
  meaning: when checked, a case- and space-insensitive "contains" match; when
  unchecked, the looser [`loose_key`](../../../marker_range.py) match.
- G6. Each video is resolved and downloaded in this order:
  1. **yt-dlp directly** on the video page URL, when yt-dlp has a dedicated
     extractor for the site.
  2. **Read the video page** headlessly and take a direct media link: an
     `<a href>` to a video file, a `<video>`/`<source>` `src`, or an
     `og:video` meta tag.
  3. **Play the video headlessly** and take the best media URL from the
     captured network traffic, as `network_monitor.py` ranks it today.
- G7. The file name is the **video's own title**: yt-dlp's title for path 1;
  for paths 2–3 the video page's `og:title`, then `<h1>`, then `<title>`. The
  card's listing text is only the last fallback.
- G7a. **A pasted file name still works as the title.** The owner sometimes
  pastes a downloaded file's name instead of the card text. Every successful
  download is recorded locally as *file name → card listing text*, per
  listing URL. Before matching, a typed title that equals (by `loose_key`) a
  recorded file name is translated to its card text. A title with no record
  is matched as typed.
- G8. **Fail closed** wherever the engine is unsure, as both modes do today:
  if the site can't be understood confidently, or the title isn't found, it
  downloads nothing and says why.

## Privacy: nothing leaks

The pages are sensitive. These rules bind the builder, tests and any agent:

- The real site's name, URLs, titles and page content never appear in the
  repo (code, tests, fixtures, docs, commit messages), in a pull request, or
  in chat. Use `example-site` and made-up titles.
- The download record (G7a) lives in the git-ignored `config.json`, next to
  `marker_checkpoints`, and is never logged in full.
- **One-time look at the real site** (the owner approved it): one listing page
  and one video page, read headlessly on this PC, before the fixtures are
  built. The raw HTML stays in the session's temporary folder and is deleted
  afterwards. Only the **structure** found (which tags and attributes hold
  links, titles, pagination and media) is carried into the fixtures, with
  invented names, paths and text. No page content is shown in chat; findings
  are described structurally only.

## Non-goals

- Sites that need the owner to log in interactively during a run. (An existing
  logged-in profile still works; see Constraints.)
- Infinite-scroll listings that have no pages. The engine scrolls each page
  so lazy-loaded cards appear, but "page N" only exists where the site has
  pages.
- Reading a video's title from its own page while **scanning** in title mode.
  The owner chose listing-page matching to keep scans fast.

## Anti-goals (failure even if it "works")

- Any visible window, taskbar entry or focus change during a run.
- Sending page content to an outside service, such as an AI model. The pages
  are sensitive. All page understanding stays on this PC, with rules.
- Downloading videos the owner didn't ask for, for example by guessing
  through an uncertain site analysis.

## Constraints

- crawl4ai 0.9.2 (installed). Needed features are present: `session_id` (keep
  one tab across steps), `js_code` + `js_only` (click inside that tab),
  `wait_for`, `scan_full_page` (scroll), `capture_network_requests`,
  and `BrowserConfig(headless, user_agent, use_persistent_context,
  user_data_dir)`.
- crawl4ai launches Chromium with `--disable-extensions`, so **AdGuard is
  dropped**. Headless page reading does not need an ad blocker.
- The engine must not identify itself as `HeadlessChrome`. crawl4ai's default
  user agent already avoids that, and the current title mode works on the
  owner's site with it. Keep a normal desktop Chrome user agent.
- A user-set `chrome_user_data_dir` (a logged-in profile) keeps working through
  crawl4ai's persistent context.
- Chromium comes from the app's first-run setup (`bootstrap.py`,
  `PLAYWRIGHT_BROWSERS_PATH`). Nothing new to download.
- No live crawls of real sites in tests or by agents without the owner's
  explicit OK. Tests use local HTML fixtures served from `127.0.0.1`.
- Never write the real site's name in the repo. Use `example-site`, as the
  existing guard test enforces.

## Approaches

| # | Approach | Trade-off |
|---|---|---|
| **1** | **One shared headless engine, reading pages with rules** (chosen) | Biggest rewrite; unusual sites may need a rule tweak. Both modes behave the same everywhere, and nothing leaves the PC. |
| 2 | The same engine, with crawl4ai's AI extraction reading pages | Copes better with odd layouts, but needs an API key, costs money per page, is slower, and **sends the sensitive pages to an outside AI service**. Rejected as an anti-goal. |
| 3 | Keep two engines, each made headless | Least rewriting, but two different ways of reading sites to maintain, and the modes could disagree on the same site. |

The owner picked **1**.

## Design

### Shape

```mermaid
graph TD
    UI[Download page: Page range / Download up to title] --> W[worker_bridge]
    W --> PR[PageRangeRun: pages From..To]
    W --> TR[TitleRun: scan until match]
    PR --> E[Engine]
    TR --> E
    E --> S[Session: one headless crawl4ai crawler for the run]
    E --> R[SiteReader: cards + pagination from a rendered listing]
    E --> V[VideoResolver: yt-dlp / page link / playback capture]
    V --> D[YtDlpDownloader]
```

### Session

- One crawl4ai `AsyncWebCrawler` per **run**, opened at the start and closed
  at the end, including on error or Stop. This replaces both the per-page
  crawler in `analyzer/crawl.py` and the Playwright `BrowserManager`.
- The listing is read in one named session (`session_id`), so that
  click-based paging can move through the same tab.
- Rendering a listing page waits for the network to go quiet and scrolls the
  whole page (`scan_full_page`), so lazy-loaded cards are present, as the
  current Page range does by scrolling to the bottom.

### SiteReader: understanding a listing page

Runs on the **first** listing page of every run, for every site. Today it only
runs for unknown sites.

- **Video links.** Generalise `analyzer/derive.py`'s heuristics: cluster
  same-site links by path, take the dominant cluster that looks like single
  video pages, and derive a card selector. The `/video/<slug>/`-only rule in
  `extract_cards` goes away.
- **Confidence.** Keep the `analysis_is_confident` rule: if it isn't confident,
  download nothing.
- **Cards.** For each video link, in page order with duplicates removed, a
  `Card(detail_url, text, position, page)`. `text` is the first non-empty of:
  the link's own text, its image's `alt`, its `title` attribute, or the text
  of the nearest heading inside the same card wrapper. No `[Author] Title`
  split. *(Builder-check call)* A site profile may pin the card-text source;
  the existing ViewTube `/video-category/` profile pins it to the image `alt`,
  which is what `extract_cards` reads today. That keeps the owner's saved
  checkpoints matching even if the generic order would pick other text there.
- **Pagination**, decided once per run:
  - *URL template*: `derive_pagination`'s templates (`/page/N/`, `?page=N`,
    `/N/`). Page N is fetched directly.
  - *Click*: no template, but pager markup exists. Go page by page inside the
    session: click the link whose text is the next page number (or a
    "next"/"›" link), then wait until the card list changes.
  - *None*: only page 1 exists. Title mode treats it as the end of the
    catalogue. For Page range see "Unreachable pages" below.
- **Existing site profiles** (for example the ViewTube `/video-category/`
  profile) stay as **overrides**: if a profile names a selector or a template,
  it wins over the derived one. This protects the owner's current site.

### Modes

- **Page range** (`From`, `To`): go to page `From`, then for each page up to
  `To`, read its cards and resolve and download each video. This keeps
  today's Stop, delay-between-videos and summary behaviour.
- **Unreachable pages** *(builder-check call, following G8)*: if page `From`
  can't be reached (no pagination and `From` > 1, or click paging fails on
  the way), download **nothing** and say so, as the orchestrator does today.
  If a later page can't be reached, keep what was already downloaded, stop,
  and report "Processed N of M pages".
- **Download up to title**: scan pages 1..`marker_scan_max_pages`. Collect
  cards until the first one whose `text` matches; then download the collected
  cards in the same order as today, newest first. Keep
  today's fail-closed reasons (`render_failed`, `empty_page`, `cap_reached`,
  `stopped`), the 5 attempts per video, and the checkpoint: the checkpoint
  stays the **listing text** of the newest downloaded card. Saved checkpoints
  are plain listing text, so existing ones keep matching.

### VideoResolver and naming

- Path 1: `YtDlpDownloader.is_likely_supported(url)` → download the page URL.
  yt-dlp names the file `%(title)s`.
- Path 2: render the video page in the session. Look for a direct media link
  (G6.2). Read the title (G7).
- Path 3: in the same tab, click play (the profile's `play_button_selectors`,
  then generic ones, then the `<video>` element) with network capture on.
  Pick the best media URL with `network_monitor.py`'s ranking logic, moved
  into the engine.
- Paths 2–3 pass the page as `Referer`, plus the session's user agent and
  cookies, to yt-dlp, so protected links still download.
- The file name is the title with characters Windows forbids removed, as
  `safe_filename` does now, without the `Author - ` part.
- *(Builder-check call)* A trailing site-name suffix (`Title – Site`,
  `Title | Site`) is stripped when it equals the page's `og:site_name`.
- *(Builder-check call)* Name clashes: if a **different** video in the same
  run would get a name already used in that run, add ` (2)`, ` (3)`… A file
  that already existed before the run is treated as already downloaded (as
  `nooverwrites` does today), so re-running a range resumes instead of
  duplicating.
- The **cover-image shortcut** (`cover_to_mp4`) is removed. It is specific to
  one theme, and the video page has to be read anyway to get the title.

### What is removed or changed

- Retired: `browser.py`, `orchestrator.py`, `discoverer.py`, `player.py`,
  `network_monitor.py` (ranking logic moves into the engine), the
  Playwright-specific parts of `paginator.py`, and `cover_to_mp4` /
  `split_label` / `extract_cards`' theme rules in `marker_range.py` /
  `analyzer/derive.py`.
- Settings: the *AdGuard extension path* field and the AdGuard auto-detection
  go away. `adguard_extension_path` and `show_browser` are dropped silently on
  load, the way `_IDM_REMOVED_KEYS` drops old keys. *Chrome user data
  directory* stays.
- UI: same two modes and fields. The "Opening browser…" stage text becomes
  "Reading the page…".
- The uncommitted headless-Playwright change on this branch
  (`browser.py`, `show_browser`, `tests/test_browser_headless.py`) is
  superseded and is dropped when the engine lands.

### Testing

- Offline fixtures served from a local `http.server`, covering at least:
  1. a ViewTube-style site (`/video/<slug>/`, `/page/N/`, labels in `img alt`,
     a direct `.mp4` link on the detail page);
  2. a generic grid with titles in headings, `?page=N` paging, `<video><source>`
     on the detail page;
  3. a site with click-only pagination (pager links with no usable href);
  4. a detail page where the media URL appears only after pressing play;
  5. a page the reader can't understand, to check that nothing is
     downloaded.
- yt-dlp's real download is replaced by a fake that records URL, headers and
  output name. No real downloads or live sites in tests.
- A check that no run launches a non-headless browser.
- The existing marker, checkpoint and UI tests keep passing, adjusted only
  where they assert the removed `[Author] Title` naming.

## Left to the builder

- Module layout and names for the engine (`engine/` package or a few
  top-level modules).
- The exact card-text and "next page" heuristics, within the rules above.
- How the derived site analysis is cached within a run.
- Log wording, as long as the stage regexes in `ui/logic.py` still match or
  are updated with their tests.
