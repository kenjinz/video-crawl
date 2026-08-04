---
phase: design
title: System Design & Architecture
description: Define the technical architecture, components, and data models
---

# System Design & Architecture

> Feature: **marker-range-download**
> Requirements: `docs/ai/requirements/2026-07-17-feature-marker-range-download.md`
> Branch: `feature-marker-range-download`

## Architecture Overview
**What is the high-level system structure?**

The feature adds a **marker-range download mode**: scan a category's listing
pages newest-first, and download every video from page 1 up to but excluding the
first card whose `[Author] Title` label contains a user-supplied substring.

Key design choice: the scan sits entirely on the **crawl4ai / `analyzer` stack**
(headless), decoupled from the existing Playwright `DownloadOrchestrator`. mp4
URLs are derived from listing **cover images** (no detail-page visit); a detail
page is rendered via crawl4ai only as a fallback. Downloads reuse the existing
`YtDlpDownloader` unchanged.

```mermaid
graph TD
    subgraph UI
      GUI["app.py: 'Download up to title' field + mode"]
      CLI["series_downloader.py (CLI)"]
    end

    GUI --> MRD
    CLI --> MRD

    subgraph Feature["marker_range/ (new)"]
      MRD["MarkerRangeDownloader<br/>scan/stop loop"]
      MATCH["title matcher<br/>(case-insensitive substring)"]
      COVER["cover -> mp4 deriver"]
      MRD --> MATCH
      MRD --> COVER
    end

    MRD -->|render listing p1..pN| CRAWL["analyzer/crawl.py<br/>(crawl4ai headless)"]
    MRD -->|cover can't derive| DERIVE["analyzer/derive.py<br/>detail-page fields"]
    DERIVE --> CRAWL
    MRD -->|Author - Title.mp4| DL["downloader.py<br/>YtDlpDownloader (reused)"]
    CRAWL -->|PageResult: links+images| MRD
    MRD -->|marker not found| STOP["abort, 0 downloads, report"]

    CFG["config.py<br/>marker_scan_max_pages, site profile"] --> MRD
    CFG --> CRAWL
```

**Component responsibilities**

- **`MarkerRangeDownloader`** — orchestrates the scan/stop loop, holds progress,
  supports stop-requests (mirrors `DownloadOrchestrator`'s cancel contract).
- **title matcher** — normalizes and substring-matches the full card label.
- **cover→mp4 deriver** — pure function implementing the verified rule.
- **`analyzer/crawl.py`** — already renders a page to a `PageResult`
  (links + images + metadata). Reused as-is.
- **`analyzer/derive.py`** — already extracts listing video links and detail
  fields; extended with a listing **card extractor** (title+cover+url together).
- **`YtDlpDownloader`** — reused; called with a per-video output filename.

## Data Models
**What data do we need to manage?**

### `VideoCard` (new dataclass — one listing card)
```python
@dataclass
class VideoCard:
    detail_url: str        # https://.../video/<slug>/
    label: str             # full card text, e.g. "[Crimson Rhythm] Porcelain Smile"
    author: str            # parsed from "[...]" prefix ("" if absent)
    title: str             # label minus the "[author]" prefix
    cover_url: str         # listing cover image src ("" if none found)
    mp4_url: str           # derived from cover ("" if not derivable)
    position: int          # 1-based index within its page (DOM order)
    page: int              # listing page number this card came from
```

### `MarkerScanResult` (new dataclass — outcome of the scan)
```python
@dataclass
class MarkerScanResult:
    matched: bool
    marker: Optional[VideoCard]        # the stop card (None if not found)
    to_download: List[VideoCard]       # pages 1..N-1 fully + page N before marker
    pages_scanned: int
    reason: str                        # "matched" | "not_found" | "empty_page" | "cap_reached"
```

### Data flow
1. For page `n` in `1..max_pages`: build the page URL from the site profile's
   `pagination_url_template` (reusing `Paginator._strip_page_suffix` logic), then
   `analyzer.crawl.render_page(url)` → `PageResult`.
2. Extract ordered `VideoCard`s from the `PageResult` (links + images).
3. For each card in DOM order: test the matcher first. On the first match, set
   `marker` and stop without appending it. Append only nonmatching cards to
   `to_download`, so the marker is an exclusive sentinel. No match on page →
   next page.
4. Terminate on: match, empty page (no cards), or `max_pages` reached.
5. If `matched`, hand each card's `mp4_url` (or fallback URL) to
   `YtDlpDownloader` with `outtmpl` = sanitized `Author - Title.mp4`.

### Config additions (`config.py` DEFAULT_CONFIG)
```python
"marker_scan_max_pages": 50   # safety cap; also overridable via CLI --max-pages
```
No `site_profiles` change required — the `/video-category/` profile already
carries `video_link_selector`, `video_link_patterns`, `direct_link_selector`,
and `pagination_url_template`.

## API Design
**How do components communicate?**

All interfaces are internal Python (no network/external API of our own). New
module `marker_range/` (or a single `marker_range.py` — see Design Decisions).

### Pure helpers (unit-testable, no I/O)
```python
def normalize(text: str) -> str:
    """lowercase + collapse whitespace for matching."""

def label_matches(card_label: str, query: str) -> bool:
    """case-insensitive substring of query within the full card label."""

def split_label(label: str) -> tuple[str, str]:
    """'[Author] Title' -> ('Author', 'Title'); ('', label) if no bracket."""

def cover_to_mp4(cover_url: str) -> str:
    """strip '-WxH' thumb suffix; '_cover.<ext>' -> '.mp4'; collapse '..mp4'.
    Returns '' if the input is not a derivable cover URL."""

def safe_filename(author: str, title: str, ext: str = "mp4") -> str:
    """'Author - Title.mp4' with Windows-illegal chars stripped."""
```

### Card extraction (in `analyzer/derive.py`, extends existing code)
```python
def extract_cards(listing: PageResult, page: int) -> list[VideoCard]:
    """Ordered VideoCards from a rendered listing page. Pairs each
    video_link_patterns-matching anchor with its nearest cover <img> and
    derives mp4_url via cover_to_mp4()."""
```

### Orchestrator
```python
class MarkerRangeDownloader:
    def __init__(self, config: dict, log_callback=None): ...
    def request_stop(self) -> None: ...          # cooperative cancel
    @property
    def progress(self) -> dict: ...              # {scanned, queued, completed, failed}

    async def scan(self, category_url: str, query: str,
                   max_pages: int) -> MarkerScanResult: ...
    async def download(self, result: MarkerScanResult) -> dict: ...
    async def run(self, category_url: str, query: str,
                  max_pages: int | None = None) -> dict:
        """scan() then, only if matched, download(). Returns a summary dict
        shaped like DownloadOrchestrator.run() for GUI reuse."""
```

### CLI (`series_downloader.py`)
```
python series_downloader.py <category_url> --title "<partial>" [--max-pages N] [--dry-run]
```
`--dry-run` runs `scan()` only and prints the resolved download list (no
downloads) — used for fast manual verification and tests.

### GUI (`app.py`)
- New input: **"Download up to title"** text field.
- New action button/mode that calls `MarkerRangeDownloader.run(url, title)` on
  the existing background worker thread, streaming to the existing log view.
- Reuses the existing Stop button via `request_stop()`.

## Component Breakdown
**What are the major building blocks?**

### New files
| File | Responsibility |
|---|---|
| `marker_range.py` | `MarkerRangeDownloader` + the pure helpers (`normalize`, `label_matches`, `split_label`, `cover_to_mp4`, `safe_filename`). Single module — see Design Decisions. |
| `series_downloader.py` | Thin CLI wrapper (`argparse`) over `MarkerRangeDownloader`, with `--title`, `--max-pages`, `--dry-run`. |
| `tests/test_marker_range.py` | Unit tests for helpers + scan loop (crawl mocked). |

### Modified files (minimal diffs)
| File | Change |
|---|---|
| `analyzer/derive.py` | Add `VideoCard` dataclass + `extract_cards(listing, page)`. Existing `derive_video_patterns` / `derive_detail_fields` untouched. |
| `config.py` | Add `marker_scan_max_pages: 50` to `DEFAULT_CONFIG`. |
| `app.py` | Add the title field + "Download up to title" action wired to the worker thread and log view. |

### Reused as-is (no change)
- `analyzer/crawl.py` — `render_page()` → `PageResult`.
- `downloader.py` — `YtDlpDownloader.download(url)` with a per-video `outtmpl`.
- `config.py` `get_site_profile()` — pattern/selector/template lookup.
- `paginator.py` `_strip_page_suffix()` logic — page-URL construction (extract to
  a shared helper or replicate the 2-line regex; see Design Decisions).

### Storage layer
None. Stateless per run; downloads land in `download_dir` with resume via the
existing `nooverwrites` / `continuedl` yt-dlp options.

### Third-party integrations
crawl4ai (already a dependency) for headless render; yt-dlp (existing) for
download. No new dependencies.

## Design Decisions
**Why did we choose this approach?**

### D1. Scan engine — crawl4ai headless (not the Playwright download browser)
- **Chosen:** render listing/detail pages with `analyzer/crawl.py` (crawl4ai).
- **Why:** crawl4ai already extracts `links` + `images` (covers) cleanly, which
  is exactly what card extraction needs; the analyzer stack was built and
  verified against this site. Keeps the feature decoupled from the heavier
  headed-Chrome `DownloadOrchestrator`.
- **Trade-off:** a second browser stack on the runtime path, and no shared
  cookies with the headed session. Acceptable — the target mp4/listing are
  public (no auth), per requirements.
- **Alternative rejected:** reuse `BrowserManager` + `page.evaluate` (shares the
  detail fallback and profile, but re-implements the clean cover/link
  extraction crawl4ai gives for free).

### D2. File naming — `Author - Title.mp4` from the card label
- **Chosen:** derive the output filename from the parsed card label.
- **Why:** readable, matches what the user sees on the listing; the raw mp4
  basename carries an `av1_720p_` encoding prefix and slug form.
- **Trade-off:** must pass a per-video `outtmpl` to yt-dlp and sanitize
  Windows-illegal characters. Minor.
- **Alternative rejected:** yt-dlp default basename (zero code, ugly names).

### D3. Page cap — `config.marker_scan_max_pages` (default 50) + `--max-pages`
- **Chosen:** config key + CLI flag; no Settings-UI field this iteration.
- **Why:** bounds a runaway scan when the marker is mistyped/absent (requirements
  chose "abort on no match"); the cap is the termination mechanism. Requirements
  deferred a Settings-UI control.
- **Alternative rejected:** CLI-only (less discoverable) / full Settings UI
  (more GUI work, explicitly deferred).

### D4. Single module `marker_range.py` (not a package)
- **Chosen:** one file for the orchestrator + pure helpers.
- **Why:** matches the repo's flat module layout (`discoverer.py`,
  `paginator.py`, …); the helpers are small and cohesive.
- **Revisit** only if it grows past ~300 lines.

### D5. Exclusive stop, first (newest) match
- Restated from requirements: download **up to but excluding** the first match
  encountered scanning newest-first. The matching card is the sentinel; only
  cards newer than it are queued. A match on the first card therefore succeeds
  with an empty queue.

### D6. Page-URL construction shared with Paginator
- **Chosen:** factor the `/page/{n}/` construction (`_strip_page_suffix` +
  `pagination_url_template`) into a small shared helper reused by both
  `Paginator` and `MarkerRangeDownloader`, to avoid divergent pagination logic.
- **Trade-off:** a tiny refactor of `paginator.py`. Kept minimal (extract the
  existing 2-line regex + template fill; behavior unchanged).

## Non-Functional Requirements
**How should the system perform?**

### Performance
- Cover-derivation avoids one detail-page render per video: a marker on page N
  costs **N listing renders**, not `N×10` detail renders. Detail render happens
  only for cards whose cover can't be derived.
- Politeness: a short delay between page renders (reuse
  `pagination.delay_between_pages`) to avoid hammering the site.

### Scalability
- Bounded by `marker_scan_max_pages` (default 50 → ≤500 candidate videos). Not
  designed for full-site crawls; that is an explicit non-goal.

### Security / safety
- **Fail-closed on no match:** zero downloads if the marker isn't found within
  the cap — a mistyped title cannot trigger a mass download.
- Filenames sanitized against path-traversal / Windows-illegal characters.
- Only same-domain `/video/` detail URLs are followed; external/ad links are
  excluded by the existing `video_link_patterns` + `exclude_patterns` gate.
- Generated site data (scrapes) remain git-ignored (existing `.gitignore` rule).

### Reliability / availability
- Cooperative `request_stop()` — stop after the current video, like
  `DownloadOrchestrator`.
- Per-video download failures are recorded and skipped (run continues); the
  summary reports `completed` / `failed`, mirroring the existing orchestrator.
- Resume across runs via yt-dlp `nooverwrites` + `continuedl`.
- Deterministic, network-free unit tests: scan loop tested with a mocked
  `render_page` returning canned `PageResult`s (marker on page 1 / later page /
  first card / not found / empty page), plus pure-helper tests for
  `cover_to_mp4` (incl. `..mp4` and `-WxH` cases) and `label_matches`.

## Requirements Coverage
| Requirement | Design coverage |
|---|---|
| Enter partial title, download cards newer than marker | `scan()` loop + exclusive stop (D5) |
| Auto-discover stop point, no page number from user | `scan()` iterates pages until match |
| Stop mid-page before marker | match before append; break on first match |
| No match → abort, 0 downloads, report | `MarkerScanResult.matched=False`; `run()` skips `download()` (fail-closed) |
| Derive mp4 from cover, detail fallback | `cover_to_mp4()` + `derive_detail_fields()` fallback |
| Reuse yt-dlp engine | `YtDlpDownloader.download()` with per-video `outtmpl` |
| Whole `[Author] Title`, case-insensitive | `label_matches()` on full label |
| Multi-match → newest | first-encountered break (D5) |
| GUI + CLI | `app.py` field + `series_downloader.py` |
| Page cap | `marker_scan_max_pages` + `--max-pages` (D3) |
| `Author - Title.mp4` naming | `safe_filename()` (D2) |

## Open Questions
None blocking. Deferred (per requirements non-goals): marker-to-end ranges,
resolution selection, Settings-UI page-cap field.
