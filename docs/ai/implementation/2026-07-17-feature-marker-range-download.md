---
phase: implementation
title: Implementation Guide
description: Technical implementation notes, patterns, and code guidelines
---

# Implementation Guide

> **Regression update (2026-08-04):** exclusive-marker fix complete.
> Root cause confirmed: `scan()` appended a card before checking
> `label_matches()`, so the matched sentinel was always queued. The red
> regression tests fail with exactly that one extra card.
> The scan loop now checks the label before appending, preserving
> `matched=True` and the marker metadata while keeping the marker out of
> `to_download`. The three focused boundary tests pass.
> Download/run/CLI fixtures now place a newer card before the marker and assert
> that the marker is absent from the download list. GUI, CLI, and module copy
> explicitly describe the matching video as excluded.
> Final evidence: 46 feature tests and 118 repository tests pass;
> `marker_range.py` coverage is 91%; lifecycle lint, Python compilation, diff
> checks, and independent code review pass.

> Feature: **marker-range-download** · Status: complete (TDD, 46 feature tests;
> 118 repository tests green).

## Development Setup
**How do we get started?**

- Prereqs: existing venv, `pip install -r requirements.txt` (adds `pytest`,
  `pytest-asyncio`, `pytest-cov`), `crawl4ai-setup` for the headless browser.
- Run tests: `venv/Scripts/python.exe -m pytest -q`
- Try the CLI offline-safe: `python series_downloader.py <url> --title "x" --dry-run`

## Code Structure
**How is the code organized?**

- `marker_range.py` — pure helpers (`normalize`, `split_label`, `label_matches`,
  `safe_filename`, `cover_to_mp4`, `build_page_url`) + `MarkerScanResult` +
  `MarkerRangeDownloader` (`scan` / `download` / `run` / `_resolve_detail_mp4`).
- `analyzer/derive.py` — added `VideoCard` dataclass + `extract_cards(listing, page)`.
- `series_downloader.py` — argparse CLI (`--title` / `--max-pages` / `--dry-run`).
- `config.py` — added `marker_scan_max_pages: 50`.
- `downloader.py` — `_build_opts` now honors a pre-set `config["outtmpl"]`.
- `paginator.py` — `_navigate_via_url` now uses shared `build_page_url`.
- `tests/test_marker_range.py` — 42 feature tests; `pytest.ini` (asyncio auto).

## Implementation Notes
**Key technical details to remember:**

### Core Features
- **Card extraction:** the `[Author] Title` label lives in the cover image's
  `alt` (crawl4ai extracts empty anchor text on this theme), so `extract_cards`
  reads the label from the nearest `<img>`, not the link text. Bare `/video/`
  index and category/author links are filtered by `_is_detail_link`.
- **Scan/stop:** `scan()` renders pages 1..cap via `render_page`, checks each
  label before appending, and returns at the first match. The marker is an
  exclusive sentinel; only newer cards are queued. Terminates on match / empty
  page / cap / stop-request.
- **Download:** names files `Author - Title.mp4` by passing a per-video config
  copy with `outtmpl` into the reused `YtDlpDownloader`. Cover-less cards fall
  back to `_resolve_detail_mp4` (crawl4ai render + `derive_detail_fields`).
- **run():** scan → download only if matched (fail-closed).

### Patterns & Best Practices
- TDD throughout (red→green per behavior).
- Circular-import avoidance: `extract_cards` and `derive_detail_fields` are
  imported lazily inside `marker_range` methods; `extract_cards` lazily imports
  the pure helpers from `marker_range`.
- Reuse over rewrite: `YtDlpDownloader`, `get_site_profile`, `render_page`,
  and the pagination URL construction are all shared, not duplicated.

## Integration Points
**How do pieces connect?**

- `MarkerRangeDownloader.run()` returns a summary dict shaped like
  `DownloadOrchestrator.run()` (`matched`/`completed`/`failed`/`skipped`/…) so
  the GUI worker thread can consume it uniformly.
- crawl4ai (`analyzer/crawl.render_page`) renders; yt-dlp downloads. No new deps.

## Error Handling
**How do we handle failures?**

- **Fail-closed** on no match: `run()` downloads nothing and reports pages
  scanned. Bounded by `marker_scan_max_pages`.
- **Transient render failure** during scan is retried once; a second failure
  aborts with `reason="render_failed"` (fail-closed) rather than being mistaken
  for the end of the catalog (which would silently truncate the range).
- Per-video download failure is counted (`failed`) and skipped; the run
  continues (verified by test).
- Unresolvable URL (no cover + no detail link) → counted as failed, skipped.
- `request_stop()` halts scan and download at the next safe point.
- Output filenames escape `%` → `%%` so titles like "100% Pure" aren't parsed
  as a yt-dlp output-template field.

### Known limitation (from code review, F8)
The detail-page fallback (`_resolve_detail_mp4`) hands yt-dlp a bare URL without
forwarding page cookies/headers — unlike `DownloadOrchestrator`'s fallback,
which forwards them for soft-auth streams. Acceptable for the current target
(example-site mp4s are public GETs, verified), and the fallback is rarely hit
(covers are almost always derivable). If a future target gates direct links
behind a session, extend `_resolve_detail_mp4` to also return cookies/headers
and thread them into `YtDlpDownloader.download(..., cookies=, extra_headers=)`.

## Performance Considerations
**How do we keep it fast?**

- Cover-derivation means a page-N marker costs N listing renders, not N×10
  detail renders. Detail render only for non-derivable covers.
- Resume across runs via yt-dlp `nooverwrites` + `continuedl` (unchanged).

## Security Notes
**What security measures are in place?**

- Filenames sanitized against Windows-illegal characters (`safe_filename`),
  preventing path issues.
- Only same-domain `/video/<slug>/` links become cards; nav/ad/external links
  excluded.
- Generated site scrapes remain git-ignored (existing `.gitignore`).
- No auth/secrets involved — target mp4s are public GETs.

## Deviations from Design
- None material. Refinement discovered during implementation: the card **label
  source is the image `alt`**, not anchor text (design assumed the label was on
  the card generally; this pins it precisely). `extract_cards` handles both.
