---
phase: planning
title: Project Planning & Task Breakdown
description: Break down work into actionable tasks and estimate timeline
---

# Project Planning & Task Breakdown

> Feature: **auto-profile** · Branch: `feature-auto-profile`
> Requirements / Design / Testing docs dated 2026-07-17.
> Runtime change surface is deliberately tiny: **1 new module
> (`auto_profiler.py`) + a ~4-line gate in `orchestrator.py`**. No changes to
> `config.py`, `discoverer.py`, `paginator.py`, `player.py`, `marker_range.py`.

## Milestones
**What are the major checkpoints?**

- [x] **M1 — Derivation core**: `auto_profiler.py` pure helpers + `ensure_profile`
      pass unit tests (mocked render). — DONE (16 tests green).
- [x] **M2 — Orchestrator integration**: the `ensure_profile` gate is wired into
      `DownloadOrchestrator.run()`; fail-closed and happy paths work end to end
      (mocked). — DONE (3 integration tests green).
- [~] **M3 — Regression + verification**: full existing suite green (80 passed),
      example-site no-regression tests pass (and proven to fail when the gate is
      broken), statelessness verified. **Manual GUI smoke (T3.3) is the only
      remaining item — requires the user to run the desktop app.**

## Status checklist (Phase 6 reconciliation)

- [x] T1.1 pure helpers — done, tests green
- [x] T1.2 `ensure_profile` — done, tests green
- [x] T2.1 orchestrator gate — done (only edit to existing runtime code)
- [x] T2.2 pagination uses injected profile — done, verified via Paginator test
- [x] T3.1 `tests/test_auto_profiler.py` — done (21 tests)
- [x] T3.2 no-regression + statelessness — done, verify-gated
- [ ] T3.3 manual GUI smoke — **pending user** (README updated; app run outstanding)

### Summary
Core feature is implemented and fully verified in automation: `./venv/Scripts/python.exe -m pytest`
→ **80 passed, exit 0**; pre-existing suites unchanged (59) → no regression; the
D2 no-regression guard was proven genuine (fails when the gate is disabled,
passes when restored). Change surface is exactly as designed: **one new module
(`auto_profiler.py`) + a ~10-line gate in `orchestrator.py`**; `config.py`,
`discoverer.py`, `paginator.py`, `player.py`, `marker_range.py` untouched.
README documents the new auto-derivation behavior. Remaining risk is limited to
real-world derivation accuracy on live unknown sites — exercisable only through
the manual GUI smoke (T3.3), which is the user's to run.

## Task Breakdown
**What specific work needs to be done?**

### Phase 1: Foundation (derivation core → M1)
- [ ] **T1.1 — Create `auto_profiler.py` skeleton + pure helpers.**
      Implement `_domain_key(url)`, `is_default_profile(config, url)` (identity
      check vs `config["site_profiles"]["default"]`), `analysis_is_confident(analysis)`
      (D3 rule), `analysis_to_profile(analysis)` (D4: no `direct_link_selector`).
      *Outcome:* importable module, pure functions, no I/O.
      *Depends on:* design doc. *Validates:* unit tests for `is_default_profile`,
      `analysis_is_confident`, `analysis_to_profile`, `_domain_key`.
- [ ] **T1.2 — Implement `AutoProfiler.ensure_profile` (async).**
      Flow: if not `is_default_profile` → return True (no render). Else
      `render_page(url)`; if `not success` → return False. Run
      `analyze(listing, None)`; if `analysis_is_confident` → inject
      `analysis_to_profile` into `config["site_profiles"][domain_key]`, return
      True; else log + return False. Reuse `analyzer.crawl.render_page` and
      `analyzer.derive.analyze` (D5).
      *Outcome:* stateless in-memory injection.
      *Depends on:* T1.1. *Validates:* `ensure_profile` mocked-render unit tests
      (known-profile no-op, confident inject, non-confident fail, render-failure
      fail, statelessness).

### Phase 2: Core integration (→ M2)
- [ ] **T2.1 — Wire the gate into `DownloadOrchestrator.run()`.**
      After page load + `_scroll_to_bottom`, before discovery, call
      `AutoProfiler(self.config, self.log).ensure_profile(page_url)`; on False,
      log "could not derive a profile for this site — downloading nothing" and
      return the empty `results` summary. (Only edit to existing runtime code.)
      *Outcome:* unknown sites auto-derive; unparseable sites fail closed.
      *Depends on:* T1.2. *Validates:* integration tests (confident → discovery
      proceeds; non-confident → fail-closed summary; example-site → unaffected).
- [ ] **T2.2 — Confirm pagination uses the injected profile.**
      Verify `Paginator._get_url_template` / `_get_selector` read the injected
      `pagination_url_template` / `page_number_selector` via `get_site_profile`
      with no code change (they already do). Add an assertion-level test if a
      gap is found.
      *Outcome:* current-page + pagination both driven by the derived profile.
      *Depends on:* T2.1. *Validates:* integration/pagination assertion.

### Phase 3: Regression, tests & polish (→ M3)
- [ ] **T3.1 — Author `tests/test_auto_profiler.py`.**
      Implement every checkbox in the testing doc (unit + integration), following
      the `mock.patch("auto_profiler.render_page", ...)` + `PageResult` fixture
      convention from `test_marker_range.py`.
      *Depends on:* T2.1. *Validates:* `python -m pytest -q` green.
- [ ] **T3.2 — No-regression verification.**
      Run the full suite; add/confirm the example-site-resolves-to-specific-profile
      test; confirm `config.json` and tracked files unchanged after an
      auto-derive run (statelessness).
      *Depends on:* T3.1. *Validates:* full suite green + regression assertions.
- [ ] **T3.3 — Manual smoke + docs touch-up.**
      Manual GUI runs (unknown happy path, example-site regression, unparseable
      fail-closed). Note outcomes in the testing doc. Update `README.md` only if
      user-facing behavior needs a line (auto-fallback for unknown sites).
      *Depends on:* T3.2. *Validates:* recorded manual outcomes (verify skill).

## Dependencies
**What needs to happen in what order?**

- T1.1 → T1.2 → T2.1 → (T2.2, T3.1) → T3.2 → T3.3.
- External: crawl4ai must be installed/`crawl4ai-setup` done (already required by
  the repo). No new packages.

## Timeline & Estimates
**When will things be done?**

- M1 (T1.1–T1.2): small — pure logic + one async method.
- M2 (T2.1–T2.2): small — ~4-line orchestrator edit + verification.
- M3 (T3.1–T3.3): moderate — test authoring is the bulk of the effort.
- Single-developer local tool; no external deadlines.

## Risks & Mitigation
**What could go wrong?**

- **R1 — Injection accidentally shadows/breaks the example-site profile.**
  *Mitigation:* D2 default-only gate + explicit regression test (T3.2); domain
  key never collides with the `/video-category/` path key.
- **R2 — Heuristics mis-derive on a genuinely different site and grab wrong
  links.** *Mitigation:* D3 confidence rule + fail-closed; only same-domain
  detail-style links pass `derive.py` filters.
- **R3 — `analyze()` needs a detail page for some fields.** *Mitigation:* D4
  lazy path — the orchestrator's existing per-video `.mp4`/network fallback
  resolves streams; derivation stays listing-only.
- **R4 — Extra render latency annoys the user.** *Mitigation:* incurred only for
  unrecognized sites; ~seconds; logged so it's legible.

## Resources Needed
**What do we need to succeed?**

- Existing stack only (crawl4ai, BeautifulSoup, yt-dlp, pytest). No new infra.
- Reference: `test_marker_range.py` for mocking/fixture conventions;
  `analyzer/derive.py` `SiteAnalysis` for the mapping in T1.1.

## Test-scenario coverage check

Every testing-doc scenario maps to a task:
- `is_default_profile` / `analysis_is_confident` / `analysis_to_profile` /
  `_domain_key` unit tests → **T1.1** (impl) + **T3.1** (tests).
- `ensure_profile` branch tests → **T1.2** + **T3.1**.
- Orchestrator integration + fail-closed + example-site regression → **T2.1**,
  **T3.1**, **T3.2**.
- Pagination via injected profile → **T2.2**.
- Manual/E2E + statelessness → **T3.3** (+ **T3.2** stateless assertion).
No test scenario is left without an implementing task.
