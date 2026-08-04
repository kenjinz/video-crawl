---
phase: testing
title: Testing Strategy
description: Define testing approach, test cases, and quality assurance
---

# Testing Strategy

> Feature: **marker-range-download**
> Design: `docs/ai/design/2026-07-17-feature-marker-range-download.md`

> **Status (2026-08-04):** 46 feature tests and 118 repository tests green.
> `marker_range.py` has 91% line coverage (remaining misses are live-I/O
> branches). Exclusive-marker scan, progress, download, run, fallback, filename,
> and CLI dry-run scenarios are covered; manual live checks remain optional.

## Test Coverage Goals
**What level of testing do we aim for?**

- **100% of new pure logic** in `marker_range.py` (helpers) and
  `analyzer/derive.py::extract_cards` — these are deterministic and network-free.
- **Scan/stop loop** covered by unit tests with a **mocked `render_page`** (no
  live crawl) exercising every branch: match on page 1, match on later page,
  match on first card, no-match-within-cap, empty page.
- Integration: one test wiring `scan()` → `download()` with a stubbed
  `YtDlpDownloader` to assert the correct URL list + filenames are passed.
- Live end-to-end against example-site.com is **manual** (needs network + a live
  third-party site; not in automated CI). Recorded in Manual Testing.
- Framework: `pytest` + `pytest-asyncio` (async loop), `unittest.mock`.

## Unit Tests
**What individual components need testing?**

### `cover_to_mp4()` — cover→mp4 derivation
- [x] Basic: `av1_720p_Foo_cover.jpg` → `av1_720p_Foo.mp4` (covers happy path)
- [x] Thumbnail size suffix: `..._cover-210x120.jpg` → `...mp4` (strips `-WxH`)
- [x] Title ends with dot: `..._Foo._cover.jpg` → `...Foo.mp4` (collapse `..mp4`)
- [x] Other extensions: `_cover.png` / `.jpeg` / `.webp` → `.mp4`
- [x] Non-derivable input (no `_cover`) → returns `""` (edge/guard)

### `split_label()` — `[Author] Title` parsing
- [x] `"[Crimson Rhythm] Porcelain Smile"` → `("Crimson Rhythm", "Porcelain Smile")`
- [x] No bracket: `"Just A Title"` → `("", "Just A Title")` (edge case)
- [x] Nested/extra brackets handled without crashing

### `label_matches()` / `normalize()` — matching
- [x] Case-insensitive substring hit (covers primary match path)
- [x] Match on author portion of the label (whole-label match requirement)
- [x] Whitespace-insensitive (collapsed) match
- [x] Non-match returns False (edge case)

### `safe_filename()` — output naming
- [x] `("Crimson Rhythm","Porcelain Smile")` → `"Crimson Rhythm - Porcelain Smile.mp4"`
- [x] Strips Windows-illegal chars `\ / : * ? " < > |` (error/edge handling)
- [x] Empty author → `"Title.mp4"` (no leading " - ")

### `analyzer/derive.py::extract_cards()`
- [x] Extracts ordered `VideoCard`s from a canned listing `PageResult`
- [x] Pairs each `/video/` anchor with its nearest cover image
- [x] Sets `position` (1-based, DOM order) and `page` correctly
- [x] Derives `mp4_url` from cover; empty when cover missing (fallback path)
- [x] Ignores non-video/category/author/ad anchors (reuses pattern gate)

### `MarkerRangeDownloader.scan()` — loop/stop logic (mocked render_page)
- [x] Marker on page 1, position 3 → `to_download` = first 2 cards; marker excluded
- [x] Marker is the very first card → matched with an empty download queue
- [x] Marker on page 3 → pages 1–2 + page-3 cards before marker; marker excluded
- [x] No match within `max_pages` → `matched=False`, `to_download=[]`, `reason="cap_reached"`
- [x] Empty page before match → stop, `matched=False`, `reason="empty_page"`
- [x] First (newest) of multiple matches is the stop point
- [x] `request_stop()` mid-scan halts cleanly

## Integration Tests
**How do we test component interactions?**

- [x] `run()` with a mocked `render_page` (canned pages) + stubbed
      `YtDlpDownloader.download`: asserts download called once per queued card,
      in order, with the derived mp4 URL and `Author - Title.mp4` outtmpl; the
      matched marker URL is absent.
- [x] No-match `run()` → `download()` never called (fail-closed integration).
- [x] Cover-not-derivable card → detail fallback path invoked
      (`_resolve_detail_mp4` mocked to return an mp4) and still downloaded.
- [x] Per-video download failure → run continues; summary counts `failed`.
- [x] CLI `--dry-run` prints resolved list, downloads nothing (matched + not-found).

## End-to-End Tests
**What user flows need validation?**

- [ ] (Manual) CLI `--dry-run` against a real category prints the correct
      resolved list of videos strictly newer than a known marker.
- [ ] (Manual) GUI: enter title, run, observe pages 1..N-1 + partial page N
      download only through the card before the marker, then stop.
- [ ] Regression: existing fixed-range pagination download still works
      (feature is additive; `DownloadOrchestrator` untouched).

## Test Data
**What data do we use for testing?**

- **Fixtures:** canned `PageResult` objects built in-test from small HTML/link
  lists mirroring the real example-site listing structure (`.video-thumbnail a`
  links + `_cover.jpg` images). Real scraped JSON under
  `docs/sites/example-site.com/` (git-ignored) is a reference, not a committed
  fixture.
- **Mocks:** `analyzer.crawl.render_page` (async) returns queued fixtures;
  `YtDlpDownloader.download` stubbed to record calls and return success/failure.
- No DB / seed data (stateless feature).

## Test Reporting & Coverage
**How do we verify and communicate test results?**

- Command: `venv/Scripts/python.exe -m pytest tests/test_marker_range.py -v`
- Coverage: `... -m pytest --cov=marker_range --cov=analyzer.derive -v`
- Threshold: 100% of new pure helpers + `extract_cards`; scan-loop branches all
  hit. Any gap documented here with rationale.
- Add `pytest`, `pytest-asyncio`, `pytest-cov` to a dev-requirements entry.

## Manual Testing
**What requires human validation?**

- [ ] Live `--dry-run` on example-site category → list matches manual expectation.
- [ ] One real download run stops before the marker and names queued files
      `Author - Title.mp4`.
- [ ] Mistyped title → 0 downloads + "marker not found" message (fail-closed).
- [ ] GUI Stop button interrupts a scan/download cleanly.

## Performance Testing
**How do we validate performance?**

- Assert (unit) that a page-1 match triggers exactly **1** `render_page` call
  (no wasted page loads) and that detail-render is called **only** for
  non-derivable covers.
- No load/stress testing (single-user desktop tool).

## Bug Tracking
**How do we manage issues?**

- Failures found during implementation are logged as new tasks in the planning
  doc (Phase 6 reconciliation). Severity: blocker (wrong videos downloaded /
  fail-open on no match) vs. minor (filename cosmetics).
- Regression guard: keep the scan-loop unit tests green before any review.
