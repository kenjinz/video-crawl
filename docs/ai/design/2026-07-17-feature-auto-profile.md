---
phase: design
title: System Design & Architecture
description: Define the technical architecture, components, and data models
---

# System Design & Architecture

> Feature: **auto-profile** · Branch: `feature-auto-profile`
> Requirements: `docs/ai/requirements/2026-07-17-feature-auto-profile.md`

## Architecture Overview
**What is the high-level system structure?**

Auto-profile adds a thin **derivation step** in front of the existing
`DownloadOrchestrator` flow. When the pasted URL is **not** recognized by any
specific site profile, the orchestrator renders the listing once with crawl4ai,
runs the existing deterministic heuristics in `analyzer/derive.py`, and — if the
result is confident — **injects the derived profile into the in-memory
`config["site_profiles"]`** under the URL's domain key. Every existing consumer
of `get_site_profile()` (discoverer, paginator, player, orchestrator) then reads
that profile transparently, with **no changes to those call sites**. If the URL
already matches a specific profile (example-site `/video-category/`), the whole
derivation step is skipped and behavior is byte-for-byte identical to today.

```mermaid
graph TD
    U[User: paste URL + Start Download All] --> ORC[DownloadOrchestrator.run]
    ORC --> GATE{"get_site_profile(url)<br/>is the generic default?"}
    GATE -- "No: specific profile<br/>(e.g. example-site)" --> DISC[VideoDiscoverer + Paginator<br/>UNCHANGED PATH]
    GATE -- "Yes: unrecognized site" --> AP[AutoProfiler.ensure_profile]
    AP --> R[analyzer.crawl.render_page<br/>one headless fetch]
    R --> D[analyzer.derive:<br/>patterns + selector + pagination]
    D --> CONF{Confident?}
    CONF -- No --> FC[Fail closed:<br/>log + download nothing]
    CONF -- "Yes" --> INJ[Inject profile into<br/>in-memory config site_profiles domain key]
    INJ --> DISC
    DISC --> DL[Existing per-video download<br/>yt-dlp + browser fallback]
    FC --> END[Return empty summary]
    DL --> END

    classDef unchanged fill:#e6f5e6,stroke:#2a2;
    class DISC,DL unchanged;
```

**Technology stack (all existing):** Python 3.13, crawl4ai (`analyzer/crawl.py`),
BeautifulSoup heuristics (`analyzer/derive.py`), Playwright download browser,
yt-dlp. No new dependencies. No LLM.

## Data Models
**What data do we need to manage?**

- **Derived profile (dict)** — the same shape `config["site_profiles"][*]` already
  uses, so downstream code needs no new schema:
  ```python
  {
      "video_link_selector": str,      # from derive_video_selector()
      "video_link_patterns": [str],    # from derive_video_patterns()
      "thumbnail_selector": "a:has(img)",  # generic fallback default
      "exclude_patterns": [],
      "page_number_selector": str,     # from derive_pagination() click mode
      "pagination_url_template": str,  # from derive_pagination() url-template mode
      # direct_link_selector intentionally omitted (lazy — see D4)
  }
  ```
- **`SiteAnalysis`** (existing, `analyzer/derive.py`) — the intermediate the
  heuristics already produce; we map its fields into the profile dict above.
- **No persisted state.** The profile is written only into the live `config`
  object for the current run. `config.json`, `docs/sites/*`, and disk are never
  touched by this feature (stateless requirement).

## API Design
**How do components communicate?**

New module **`auto_profiler.py`** with one primary async entry point:

```python
class AutoProfiler:
    def __init__(self, config: dict, log_callback=None): ...

    async def ensure_profile(self, page_url: str) -> bool:
        """If page_url is unrecognized (resolves to the generic 'default'
        profile), render it once, derive a profile, and inject it into
        config['site_profiles'] under the URL's domain key.

        Returns:
            True  -> a specific profile now applies (either it already existed,
                     or derivation succeeded and was injected) => proceed.
            False -> derivation was attempted but NOT confident => caller must
                     fail closed (download nothing).
        """
```

Pure helpers in the same module (unit-testable, no I/O):

- `is_default_profile(config, url) -> bool` — identity check: does
  `get_site_profile()` return the object that is `config["site_profiles"]["default"]`?
- `analysis_is_confident(analysis: SiteAnalysis) -> bool` — the fail-closed rule
  (see Design Decisions D3).
- `analysis_to_profile(analysis) -> dict` — map `SiteAnalysis` → profile dict.
- `_domain_key(url) -> str` — hostname used as the injected profile key.

**Integration seam (minimal):** in `DownloadOrchestrator.run()`, immediately
after the page is loaded/scrolled and **before** discovery, call:

```python
profiler = AutoProfiler(self.config, self.log)
if not await profiler.ensure_profile(page_url):
    self.log("Could not derive a profile for this site — downloading nothing.")
    return results  # fail closed, empty summary
```

This is the **only** edit to existing runtime code. All five `get_site_profile()`
call sites remain untouched because they read from the now-updated
`config["site_profiles"]`.

## Component Breakdown
**What are the major building blocks?**

- **`auto_profiler.py` (new)** — orchestrates: default-check → render → derive →
  confidence gate → inject. Holds the pure helpers.
- **`analyzer/crawl.py` (reused, unchanged)** — `render_page(url)` → `PageResult`.
  Render source is a **separate crawl4ai headless fetch** (D5), matching how
  `marker_range.py` already works; isolated from the Playwright download browser.
- **`analyzer/derive.py` (reused, unchanged)** — `derive_video_patterns`,
  `derive_video_selector`, `derive_pagination`, `analyze()`. No detail-page
  sampling (D4).
- **`config.py` (reused, unchanged)** — `get_site_profile()` semantics are relied
  upon exactly as-is; the profile-discarding load logic is **not** modified
  (nothing is persisted).
- **`orchestrator.py` (one small edit)** — the `ensure_profile` gate above.
- **GUI/CLI** — no new controls; the existing "Start Download All" button and the
  existing download path gain auto-profile transparently.

## Design Decisions
**Why did we choose this approach?**

- **D1 — Inject into `config["site_profiles"]` instead of threading a profile
  through call signatures.** `get_site_profile()` is called in 5 modules
  (`discoverer`, `paginator`, `player`, `orchestrator`, `marker_range`). Injecting
  a domain-keyed entry into the in-memory config means **zero changes** to those
  callers and no risk of missing one. Alternative (pass `profile=` everywhere)
  was rejected: larger diff, more regression surface.
- **D2 — No-regression by construction via a "default-only" gate.** Auto-derive
  runs **only** when `get_site_profile(url)` returns the generic `default`
  profile. Any URL matching a specific profile (example-site path key) skips
  derivation entirely. This is stronger than "try not to override" — the example-site
  code path is provably unreachable by the new code. Implemented as an identity
  check (`returned is config["site_profiles"]["default"]`).
- **D3 — Confidence rule (fail-closed trigger).** Derivation is "confident" when
  `analysis.video_link_patterns` is non-empty **AND** at least one of
  (`video_link_selector` non-empty, `len(sample_video_urls) >= 2`) holds. This
  reuses signals `analyze()` already computes. Not confident → return False →
  orchestrator downloads nothing and logs a clear message. Chosen over a numeric
  scoring model for simplicity and determinism.
- **D4 — Lazy detail/`.mp4` derivation (skip detail sampling).** Derive only
  listing-level fields. The orchestrator's existing per-video path
  (`_extract_direct_video_link` → generic `.mp4` scan → network capture) already
  resolves the stream per video, so `direct_link_selector` is unnecessary up
  front. Saves one render and one failure point. Eager sampling deferred to a
  future iteration if a site needs it.
- **D5 — Separate crawl4ai render for derivation.** Reuse `render_page()` (as
  marker-range does) rather than reshaping the live Playwright DOM. Keeps
  derivation decoupled and reuses proven clean link/image extraction. Cost is one
  extra headless fetch, incurred **only for unrecognized sites**.
- **D6 — Stateless (no persistence).** The derived profile lives only in the live
  `config` dict; never written to `config.json` or `docs/sites/`. Satisfies the
  user's "don't pollute storage" constraint and keeps `config.py` load semantics
  unchanged.
- **D7 — Title-stop unchanged and out of the auto-derive path.** Marker-range
  (`MarkerRangeDownloader`) is reused as-is and remains ViewTube-scoped; the
  auto-profile gate lives in `DownloadOrchestrator.run()` only, so the marker
  button/CLI are unaffected.

## Non-Functional Requirements
**How should the system perform?**

- **Performance:** derivation adds one crawl4ai render (~2–5s) for unrecognized
  sites only; recognized sites (example-site) incur **zero** added cost. Target: well
  under 1 minute, no LLM latency. (Requirement: seconds, not minutes.)
- **Safety/reliability:** fail-closed on low confidence and on render failure
  (a failed/empty render is treated as "not confident" → download nothing),
  mirroring marker-range's fail-closed precedent. Never mass-downloads guessed
  links.
- **No-regression:** guaranteed by D2; verified by (a) full existing test suite
  green, (b) a new test asserting an example-site URL resolves to its specific
  profile and that `ensure_profile` does not alter it, (c) a documented example-site
  run behaving identically.
- **Statelessness:** verified by asserting `config.json` and tracked files are
  unchanged after an auto-derive run (the injected key exists only in memory).
- **Maintainability:** one new module + one ~4-line orchestrator edit; all
  heuristics/render logic reused, not duplicated.

## Open Items → resolved in this design

- Render source → **separate crawl4ai render** (D5). ✅
- Detail/`.mp4` derivation → **lazy, skip detail sampling** (D4). ✅
- Confidence definition → **D3** rule. ✅
- Injection point & no-regression mechanism → **D1 + D2** (inject into
  `site_profiles`, default-only gate). ✅

No material design questions remain open.
