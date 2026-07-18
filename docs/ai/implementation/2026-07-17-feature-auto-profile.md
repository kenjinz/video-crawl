---
phase: implementation
title: Implementation Guide
description: Technical implementation notes, patterns, and code guidelines
---

# Implementation Guide

> Feature: **auto-profile** · Branch: `feature-auto-profile`
> Status: core implementation complete (T1.1–T3.1), verified via
> `./venv/Scripts/python.exe -m pytest` → **80 passed**.

## Development Setup
**How do we get started?**

- Use the repo virtualenv for everything: **`./venv/Scripts/python.exe`**. The
  system Python lacks `yt_dlp` and `pytest-asyncio`, so `python -m pytest` from
  the bare interpreter fails at collection. Always run
  `./venv/Scripts/python.exe -m pytest`.
- crawl4ai must be installed (`crawl4ai-setup` already required by the repo). No
  new dependencies were added for this feature.

## Code Structure
**How is the code organized?**

- **`auto_profiler.py` (new)** — the whole feature:
  - Pure helpers: `_domain_key`, `is_default_profile`, `analysis_is_confident`,
    `analysis_to_profile`.
  - `AutoProfiler.ensure_profile(page_url)` — async; renders once, derives,
    gates on confidence, injects.
- **`orchestrator.py` (modified)** — a single gate added in
  `DownloadOrchestrator.run()` after `_scroll_to_bottom`, before pagination/
  discovery. Import: `from auto_profiler import AutoProfiler`.
- **`tests/test_auto_profiler.py` (new)** — 21 tests: pure helpers, `ensure_profile`
  branches, orchestrator integration, pagination-uses-injected-profile.
- **Unchanged (relied upon as-is):** `config.py`, `discoverer.py`, `paginator.py`,
  `player.py`, `marker_range.py`, `analyzer/crawl.py`, `analyzer/derive.py`.

## Implementation Notes
**Key technical details to remember:**

### Core Features
- **Auto-derive + inject (D1):** the derived profile is put into
  `config["site_profiles"][<domain>]` in memory. Because all five
  `get_site_profile()` callers read from that dict, discovery, pagination, and
  the player transparently use it — no caller changes.
- **No-regression gate (D2):** `is_default_profile()` uses **object identity**
  (`get_site_profile(...) is config["site_profiles"]["default"]`). Auto-derive
  runs only when True, so any specific-profile URL (example-site `/video-category/`)
  is untouched and no render is issued for it.
- **Confidence rule (D3):** `analysis_is_confident` = `video_link_patterns`
  non-empty AND (`video_link_selector` non-empty OR `len(sample_video_urls) >= 2`).
- **Lazy detail (D4):** `analysis_to_profile` omits `direct_link_selector`; the
  orchestrator's existing per-video `_extract_direct_video_link` → network
  capture resolves each stream.
- **Separate render (D5):** `ensure_profile` calls `analyzer.crawl.render_page`
  (module-level import so tests patch `auto_profiler.render_page`), matching the
  marker-range convention.

### Patterns & Best Practices
- TDD throughout: each behavior got a failing test before code (see git history
  of `tests/test_auto_profiler.py`).
- Tests mock at the network boundary only (`render_page`), use real
  `SiteAnalysis`/`PageResult`/`config` objects, and never touch Tkinter or a
  live browser. `AsyncMock` fakes the browser page in orchestrator tests.

## Integration Points
**How do pieces connect?**

- `DownloadOrchestrator.run()` → `AutoProfiler.ensure_profile(page_url)`:
  - returns **True** → proceed to existing discovery/pagination/download.
  - returns **False** → log "downloading nothing", close page, set status
    "done", return the empty `results` summary (fail-closed).
- Injected profile keys consumed downstream: `video_link_selector`,
  `video_link_patterns` (discoverer); `pagination_url_template`,
  `page_number_selector` (paginator).

## Error Handling
**How do we handle failures?**

- Render failure (`PageResult.success is False`) → treated as not confident →
  return False (fail-closed). No exception escapes `ensure_profile`.
- Low-confidence derivation → return False, inject nothing.
- Known-profile URLs never enter the derive path, so a derivation bug can never
  affect example-site.

## Performance Considerations
**How do we keep it fast?**

- One extra crawl4ai render (~2–5s) only for unrecognized sites. example-site and
  other known-profile URLs incur **zero** added cost (identity check short-
  circuits before any I/O). No LLM.

## Security Notes
**What security measures are in place?**

- Stateless: nothing written to disk; `config.json` untouched (verified — only
  the in-memory dict changes; `save_config` asserted not called).
- No new external calls beyond the existing crawl4ai render of the user-supplied
  URL. Injected profile key is the parsed hostname (no injection of arbitrary
  keys from page content).

## Deviations from design
- None. All seven design decisions (D1–D7) implemented as specified. The only
  runtime edit outside the new module is the orchestrator gate (as planned).
