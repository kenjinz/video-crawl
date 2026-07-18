---
phase: testing
title: Testing Strategy
description: Define testing approach, test cases, and quality assurance
---

# Testing Strategy

> Feature: **auto-profile** · Branch: `feature-auto-profile`
> Requirements: `docs/ai/requirements/2026-07-17-feature-auto-profile.md`
> Design: `docs/ai/design/2026-07-17-feature-auto-profile.md`

## Test Coverage Goals
**What level of testing do we aim for?**

- 100% of new code in `auto_profiler.py` (pure helpers + the `ensure_profile`
  branches) covered by unit tests.
- Integration coverage of the one orchestrator edit (the `ensure_profile` gate)
  via a mocked-render test — no live network, no Tkinter, no real browser.
- **Regression protection is a first-class goal:** explicit tests that the
  example-site specific profile path is unaffected, plus the entire existing suite
  (`tests/test_marker_range.py`, `tests/test_url_history.py`) staying green.
- Conventions: pytest with `asyncio_mode=auto` (see `pytest.ini`); mock the
  network by patching `render_page` in the module under test, exactly as
  `tests/test_marker_range.py` does; build `analyzer.crawl.PageResult` fixtures.

## Unit Tests
**What individual components need testing?**

### `auto_profiler.is_default_profile` (D2 no-regression gate)
- [x] Returns **False** for an example-site `/video-category/` URL — it resolves to
      the specific profile, so auto-derive must NOT run. (covers no-regression by
      construction)
- [x] Returns **True** for an unrecognized URL (e.g. `https://newsite.example/list/`)
      that falls back to the generic `default` profile. (covers trigger branch)
- [x] Identity semantics: True only when the returned profile *is* the
      `config["site_profiles"]["default"]` object, not merely equal. (covers D2
      implementation detail)

### `auto_profiler.analysis_is_confident` (D3 fail-closed rule)
- [x] Confident when `video_link_patterns` non-empty AND `video_link_selector`
      non-empty. (covers confident branch)
- [x] Confident when `video_link_patterns` non-empty AND
      `len(sample_video_urls) >= 2` even if selector empty. (covers alt signal)
- [x] NOT confident when `video_link_patterns` is empty. (covers fail-closed)
- [x] NOT confident when patterns present but selector empty AND < 2 sample URLs.
      (covers boundary of D3)

### `auto_profiler.analysis_to_profile` (data mapping)
- [x] Maps a `SiteAnalysis` (url-template pagination) to a profile dict with
      `video_link_selector`, `video_link_patterns`, `pagination_url_template`,
      and generic `thumbnail_selector`/`exclude_patterns` defaults.
- [x] Maps a `SiteAnalysis` (click pagination) to a profile with
      `page_number_selector` set and empty `pagination_url_template`.
- [x] Does **not** set `direct_link_selector` (lazy — D4).

### `auto_profiler._domain_key`
- [x] Extracts lowercase hostname from a URL (used as the injected profile key).

### `auto_profiler.AutoProfiler.ensure_profile` (mocked `render_page`)
- [x] Known-profile URL (example-site) → returns **True immediately**, does NOT call
      `render_page`, and leaves `config["site_profiles"]` unchanged.
      (regression + no-op)
- [x] Unrecognized URL + confident derivation → returns **True**, injects a
      domain-keyed profile into `config["site_profiles"]`, and a subsequent
      `get_site_profile(url)` returns the injected profile (not default).
- [x] Unrecognized URL + NOT confident → returns **False** and injects nothing
      (fail-closed). (covers the download-nothing trigger)
- [x] Render failure (`PageResult.success == False`) → treated as not confident
      → returns **False**, injects nothing. (fail-closed on render error)
- [x] Statelessness: after a successful inject, the on-disk `config.json` is not
      written by `ensure_profile` (only the in-memory dict changes).

## Integration Tests
**How do we test component interactions?**

- [x] `DownloadOrchestrator.run()` on an unrecognized site with confident
      derivation (patched `render_page` + patched `_process_current_page`)
      proceeds to discovery using the injected profile and returns a normal
      summary.
- [x] `DownloadOrchestrator.run()` on an unrecognized site with non-confident
      derivation returns the empty/fail-closed summary and does **not** invoke
      `_process_current_page`. (covers fail-closed end to end)
- [x] `DownloadOrchestrator.run()` on an example-site URL behaves identically:
      profile used = the specific one, no derivation render triggered, profiles
      unchanged. (regression)
- [x] Pagination: an injected `pagination_url_template` drives
      `Paginator._get_url_template` with no code change. (T2.2)

## End-to-End Tests
**What user flows need validation?**

- [ ] Manual: paste a real unrecognized listing URL in the GUI → current-page
      videos download; if pagination present, subsequent pages download.
      (primary user story)
- [ ] Manual: paste the example-site category URL → normal discovery download AND
      "Download up to title" both behave exactly as before. (regression of
      adjacent marker-range feature)
- [ ] Manual: paste a site the heuristics cannot parse → tool downloads nothing
      and logs "could not derive a profile for this site." (fail-closed UX)

## Test Data
**What data do we use for testing?**

- `PageResult` fixtures with hand-authored `internal_links` + `html` for:
  a ViewTube-like listing (matches existing profile), a generic listing with
  `/video/`-style links + `/page/N/` pagination (confident derive), and a
  link-less/ambiguous page (non-confident).
- A `config` dict built from `DEFAULT_CONFIG` so the `default` and
  `/video-category/` profiles are present for the gate tests.
- Mock `render_page` (async) returning fixtures by URL; stub `YtDlpDownloader`
  for any integration test that reaches download, per existing convention.

## Test Reporting & Coverage
**How do we verify and communicate test results?**

- Run: **`./venv/Scripts/python.exe -m pytest -q`** (system Python lacks
  `yt_dlp`/`pytest-asyncio`; use the venv interpreter).
- Coverage (optional): `./venv/Scripts/python.exe -m pytest --cov=auto_profiler --cov-report=term-missing`.
- Target: 100% of `auto_profiler.py`; existing suites must remain green.

### Verified results (this session)
- `./venv/Scripts/python.exe -m pytest -q` → **81 passed, exit 0**
  (59 pre-existing + 22 new auto-profile tests).
- **Coverage: `auto_profiler.py` = 100%** (48/48 statements) via
  `--cov=auto_profiler --cov-report=term-missing`. The orchestrator gate lines
  (the new branch in `run()`) are exercised by the 3 integration tests; the rest
  of `orchestrator.py` is pre-existing untested code, out of scope for this
  feature.
- Pre-existing suites in isolation
  (`tests/test_marker_range.py tests/test_url_history.py`) → **59 passed**,
  unchanged from baseline → **no regression**.
- Regression-verification (verify skill): breaking the D2 gate made
  `test_ensure_profile_known_site_returns_true_without_render` and
  `test_orchestrator_known_site_skips_derivation_and_proceeds` **fail**;
  restoring it made them pass → the no-regression guards are genuine.
- Statelessness: `git status` shows `config.json` untouched after test runs;
  `save_config` asserted not called by `ensure_profile`.

## Manual Testing
**What requires human validation?**

- GUI smoke: unrecognized site (happy path), example-site (regression), unparseable
  site (fail-closed message). Confirm no new files appear (`git status` clean of
  derivation artifacts; `config.json` unchanged) — statelessness check.

## Performance Testing
**How do we validate performance?**

- Confirm derivation adds only ~one crawl4ai render (~2–5s) and only for
  unrecognized sites; example-site path shows no added latency. No LLM call in any
  path. Not load-tested (single-user local tool).

## Bug Tracking
**How do we manage issues?**

- Failures triaged against the design decision they violate (D1–D7). Any
  regression in the existing suite is a release blocker for this branch.
