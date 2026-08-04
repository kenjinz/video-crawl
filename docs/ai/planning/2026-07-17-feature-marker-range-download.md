---
phase: planning
title: Project Planning & Task Breakdown
description: Break down work into actionable tasks and estimate timeline
---

# Project Planning & Task Breakdown

> Feature: **marker-range-download**
> Requirements / Design / Testing docs dated 2026-07-17.
> Approach: TDD — write failing unit tests, then implement to green.

> **Status (2026-08-04):** COMPLETE. M1–M6 done. The title marker is an
> exclusive sentinel; 46 feature tests and 118 repository tests pass.

## Milestones
**What are the major checkpoints?**

- [x] **M1 — Pure logic green:** helpers (`cover_to_mp4`, `split_label`,
      `label_matches`, `normalize`, `safe_filename`) + `extract_cards` implemented
      and unit-tested.
- [x] **M2 — Scan/stop loop green:** `MarkerRangeDownloader.scan()` passes all
      loop-branch tests with mocked `render_page`.
- [x] **M3 — Download + integration:** `download()`/`run()` wired to
      `YtDlpDownloader`; integration tests green (incl. fail-closed).
- [x] **M4 — Surfaces:** CLI (`series_downloader.py`) + GUI control in `app.py`.
- [x] **M5 — Verify & review:** 59 tests green; code review (3 findings fixed:
      transient-render truncation, `%`-in-title, dead code); manual GUI test
      passed against example-site.
- [x] **M6 — Exclusive marker regression fix:** tests prove the matched title is
      not queued or downloaded; implementation, user-facing copy, lifecycle
      docs, and the full regression suite agree.

## Task Breakdown
**What specific work needs to be done?**

### Phase 1: Foundation (pure logic, TDD)
- [x] **T1.1** Dev-test deps added; `tests/test_marker_range.py` + `pytest.ini`
      (asyncio auto). _Done._
- [x] **T1.2** `marker_range.py` helpers `normalize`, `split_label`,
      `label_matches`, `safe_filename`. _11 tests green._
- [x] **T1.3** `cover_to_mp4()` (strip `-WxH`, `_cover.<ext>`→`.mp4`, collapse
      `..mp4`, guard). _8 tests green (incl. parametrized ext)._
- [x] **T1.4** `VideoCard` + `extract_cards(listing, page)` in
      `analyzer/derive.py`. _5 tests green. Note: label read from image `alt`._

### Phase 2: Core scan/stop loop (TDD)
- [x] **T2.1** `MarkerScanResult` + `MarkerRangeDownloader.scan()`. _7 branch
      tests green (page1 / first-card / page3 / cap / empty / newest / stop)._
- [x] **T2.2** Shared `build_page_url()` used by `paginator.py` + `marker_range`.
      _4 tests green; paginator refactored (behavior preserved)._

### Phase 3: Download + integration
- [x] **T3.1** `download()` — `Author - Title.mp4` outtmpl, yt-dlp, detail
      fallback, failure accounting, `request_stop`. _Integration tests green.
      (`downloader.py` `_build_opts` now honors a pre-set `outtmpl`.)_
- [x] **T3.2** `run()` = scan → download only if matched; summary dict.
      _Fail-closed test green (no match → 0 downloads)._
- [x] **T3.3** `marker_scan_max_pages: 50` in `config.py`. _2 tests green._

### Phase 4: Surfaces
- [x] **T4.1** `series_downloader.py` CLI (`--title/--max-pages/--dry-run`,
      UTF-8 guard). _Offline `--dry-run` verified end-to-end._
- [x] **T4.2** `app.py` GUI: "Stop at title" field + "⏬ Download up to title"
      button on a worker thread; Stop wired to `request_stop()`; both start
      buttons disabled during any run. _Headless build smoke passed; fixed-range
      path untouched._

### Phase 5: Verify & review
- [x] **T5.1** Full suite green (59 passed); `marker_range.py` 91% coverage
      (misses are live-I/O branches).
- [x] **T5.2** Manual GUI test on example-site — **passed** (user confirmed the
      "Download up to title" flow works end-to-end).
- [x] **T5.3** `dev-implementation` check → `dev-testing` → `dev-review` done;
      3 review findings fixed, 1 limitation documented.

### Phase 6: Exclusive marker regression fix (TDD)
- [x] **T6.1 — Red:** update `tests/test_marker_range.py` scan expectations so
      a page-1 position-3 match queues `['Alpha', 'Bravo']`, a first-card match
      queues `[]`, and a page-3 match queues only cards before `Echo`. Run the
      three scan tests and confirm they fail against the inclusive loop.
      _Done: 3 failed with the marker as the sole extra queue item._
- [x] **T6.2 — Green:** in `MarkerRangeDownloader.scan()`, call
      `label_matches(card.label, query)` before `to_download.append(card)`.
      Return `matched=True` with the marker card and the already-queued newer
      cards; set `progress['queued']` to that exclusive queue length. Re-run the
      scan tests and the complete marker-range test module. _Done: the three
      boundary tests pass; the module identifies five planned consumer-fixture
      updates for T6.3._
- [x] **T6.3 — Consumer regression coverage:** update download, fallback,
      failure, run, and CLI dry-run fixtures so each has at least one card newer
      than its marker; assert the marker URL/title is absent while newer cards
      remain in order. Update module/CLI/GUI wording and lifecycle docs from
      inclusive to exclusive. _Done: 46 feature tests pass; Python compilation,
      CLI help, and stale-inclusive text audit pass._
- [x] **T6.4 — Verification and review:** run feature lint, the complete pytest
      suite, targeted coverage, syntax compilation, and final diff review.
      _Done: 118 tests pass; 46 feature tests pass; `marker_range.py` is at 91%
      coverage; lint/compile/diff checks pass; regression and queued-progress
      mutations fail before restoration and pass afterward; independent review
      found no critical or important code issue after follow-up fixes._

## Dependencies
**What needs to happen in what order?**

- T1.1 → all other tasks (test harness first).
- T1.2–T1.4 (Phase 1) → T2.1 (scan needs helpers + cards).
- T2.2 refactor can land with/just before T2.1 (scan consumes the helper).
- T2.1 → T3.1 → T3.2 (download needs scan result; run needs download).
- T3.3 independent (config) — do before T4 so CLI/GUI read the cap.
- T3.* → T4.* (surfaces call `run()`).
- All code → T5 (verify/review).
- External: crawl4ai + yt-dlp already installed; no new external services.

## Timeline & Estimates
**When will things be done?**

- Phase 1: ~M (helpers are small, tests straightforward).
- Phase 2: ~M (loop logic is the core risk).
- Phase 3: ~M (mostly wiring to existing downloader).
- Phase 4: ~S–M (CLI small; GUI wiring is the fiddly bit).
- Phase 5: ~S. Single developer; no external date pressure.

## Risks & Mitigation
**What could go wrong?**

- **R1 — cover pairing on real DOM** (nearest-cover heuristic mis-pairs a card
  with the wrong image). _Mitigation:_ test against the real scraped listing
  structure; detail fallback covers derivation misses.
- **R2 — lazy-loaded covers absent in headless render.** _Mitigation:_
  crawl4ai `wait_until=networkidle` + delay already used by `render_page`;
  fallback to detail page.
- **R3 — fail-open on no match** (worst case: mass download). _Mitigation:_
  explicit fail-closed test is a release gate; cap bounds scanning.
- **R4 — GUI threading regressions.** _Mitigation:_ reuse existing worker-thread
  pattern; keep `DownloadOrchestrator` untouched (additive).
- **R5 — site order not newest-first for some category.** _Mitigation:_
  documented assumption; dry-run before real runs.

## Resources Needed
**What do we need to succeed?**

- Existing stack: Python 3.13 venv, crawl4ai, yt-dlp, Playwright.
- Add dev deps: `pytest`, `pytest-asyncio`, `pytest-cov`.
- Reference fixtures from `docs/sites/example-site.com/` (git-ignored scrape).
- Memory entries: architecture + cover→mp4 rule + this design (already stored).

## Test Scenario → Task Coverage
Every testing-doc scenario maps to a task:
- cover_to_mp4 (5) → T1.3 · split_label (3) → T1.2 · label_matches/normalize (4)
  → T1.2 · safe_filename (3) → T1.2 · extract_cards (5) → T1.4 · scan (7) → T2.1 ·
  integration (order/naming, fallback, failure, no-match) → T3.1/T3.2 ·
  manual E2E + regression → T4.1/T4.2/T5.2.
