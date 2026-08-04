---
phase: requirements
title: Requirements & Problem Understanding
description: Clarify the problem space, gather requirements, and define success criteria
---

# Requirements & Problem Understanding

> Feature: **auto-profile**
> Branch: `feature-auto-profile`
> Related: reuses `marker-range-download` (shipped in `bed8a03`) as-is for the
> title-stop behavior; reuses `analyzer/derive.py` + `analyzer/crawl.py` for
> derivation.

## Problem Statement
**What problem are we solving?**

- Today the downloader only "understands" a new site if that site happens to
  match the generic `default` site profile (`config.py` → `DEFAULT_CONFIG`),
  whose selectors/patterns are hardcoded (`a[href*='video']`, `/watch`,
  `/video/`, a fixed pagination selector list). Only two profiles exist:
  `default` and the specific `/video-category/` (ViewTube/example-site) one.
- When the user pastes a link to a site with **different CSS selectors,
  different pagination component names, or different URL patterns**, discovery's
  hard "pattern gate" (`discoverer.py`) drops every link → "No video links
  found" → nothing downloads. The stream/yt-dlp download path is fine; it is
  *discovery* that fails on unrecognized structure.
- Current workaround: a human runs `site_analyzer.py` and hand-pastes a derived
  profile into `config.py`, or hand-writes selectors. That is a code/config edit
  per new site.
- Affected user: the single desktop user, who wants to paste an arbitrary
  listing URL and have it "just work" without editing code.

## Goals & Objectives
**What do we want to achieve?**

### Primary goals
- Given a pasted **listing/category URL**, **automatically derive** a site
  profile (video-link selector, URL patterns, pagination template/selector,
  direct `.mp4` selector) at run time by reusing the existing deterministic
  heuristics in `analyzer/derive.py`, and hand it to the existing
  `DownloadOrchestrator` / `VideoDiscoverer` path so it can discover and
  download **all videos on the current page**.
- **Fresh derivation every run, fully stateless** — the derived profile lives in
  memory for that run only. **Nothing is persisted**: no new files, no writes to
  `config.json`, no `docs/sites/*` output. (Explicit user constraint: must not
  pollute storage.)
- If **pagination** is detected, download the current page and continue across
  pages (reuse existing `paginator.py` / fixed-range behavior).
- **Trigger = auto-fallback, never override a known profile (resolved).** The
  existing "Start Download All" flow is unchanged. In it, after
  `get_site_profile()` runs: if the URL matches a **specific** profile (e.g.
  example-site `/video-category/`), that profile is used **exactly as today**.
  Auto-derive activates **only** when `get_site_profile()` falls back to the
  generic `"default"` profile. This guarantees the example-site path never changes,
  by construction — auto-derive can only touch sites that are currently
  unrecognized. No new checkbox; the user does nothing extra.
- **Title-marker stop is scoped to ViewTube/known sites this iteration
  (resolved).** The existing `marker-range-download` feature
  (`MarkerRangeDownloader`) is reused **as-is**; its card/cover extraction is
  ViewTube-specific, so "stop at title" continues to work for example-site-style
  sites only. On a newly auto-derived (non-ViewTube) site, the supported
  capability this iteration is **current-page + pagination download only** — the
  title-stop control is not extended to those sites here (see Non-goals).

### Secondary goals
- Keep derivation fast: it must add only the cost of one crawl4ai page render
  (a few seconds, comparable to what the tool already does), **not** a
  20–30-minute analysis. No LLM/model is involved — derivation is pure Python
  heuristics over rendered HTML/markdown.
- Surface the derivation outcome to the user (which selector/patterns were
  derived, and whether it was confident) in the log so a failure is legible.

### Non-goals
- **No LLM / AI model** in the derivation path (explicitly excluded by the user).
- **No persisted/saved profiles**, no auto-writing to `config.json`, no profile
  editor UI, and therefore **no change to `config.py`'s current behavior of
  discarding disk-loaded `site_profiles`**. (Stateless requirement makes this
  unnecessary.)
- Not generalizing the marker-range **card/cover extraction** beyond its current
  ViewTube-specific logic in this iteration — marker-range is reused *as-is*, so
  the title-stop behavior is only guaranteed for ViewTube-style sites (see
  Constraints). Broader title-stop is a future iteration.
- **Not extending the "Stop at title" control to newly auto-derived sites** this
  iteration. Auto-derive powers current-page + pagination download on new sites;
  title-stop on arbitrary new sites is explicitly deferred (resolved in Phase 2).
- **Not adding any new GUI opt-in control** for auto-derive. It is an automatic
  fallback inside the existing "Start Download All" flow, not a new mode/button.
- Not handling login walls, DRM, or JS-encrypted streams beyond what the
  existing browser + network-capture fallback already does.
- Not changing the existing fixed-range pagination download mode or the
  example-site flow — this is additive.

## User Stories & Use Cases
**How will users interact with the solution?**

- As the tool user, I paste a **new** listing URL (different structure from
  example-site) and start a download; the tool derives a profile on the fly and
  downloads all videos on the current page without me editing any code.
- As the tool user, if the new page also has pagination, the tool follows it and
  downloads subsequent pages per the existing range controls.
- As the tool user, if I give a **partial title**, the tool downloads newest
  videos newer than but excluding that title, then stops (existing marker-range).
- As the tool user, if the tool **cannot confidently** derive video links for
  the pasted site, I want it to **download nothing** and tell me it could not
  understand the site — so a bad guess never mass-downloads wrong links.

- **Primary workflow (new site, current page):**
  1. User pastes a listing URL.
  2. Tool renders the page (crawl4ai) and derives a profile via
     `analyzer/derive.py` (`derive_video_patterns`, `derive_video_selector`,
     `derive_pagination`, and — if a detail page is sampled —
     `derive_detail_fields`).
  3. If derivation is confident, the derived profile is injected into the
     in-memory `config` for this run and the existing download flow
     (`DownloadOrchestrator` / discovery) runs against it.
  4. Videos on the current page download; pagination is followed if enabled.

- **Edge cases:**
  - Derivation finds no confident video-link cluster → **fail closed**: download
    nothing, report "could not derive a profile for this site."
  - Site matches an existing profile (e.g. example-site `/video-category/`) → the
    existing profile MUST still be used and behave exactly as today (no
    regression). Auto-derivation must not override a working known profile in a
    way that changes example-site behavior.
  - Page renders but is empty / lazy-loaded → existing scroll behavior applies;
    if still no cards, fail closed.
  - Title marker supplied on a non-ViewTube site whose cards marker-range can't
    extract → marker-range's own fail-closed path applies (downloads nothing),
    consistent with "reuse as-is."

## Success Criteria
**How will we know when we're done?**

- **No regression (hard requirement):** the existing example-site.com
  `/video-category/` flow — both normal discovery download and marker-range
  title-stop — works exactly as before. Guaranteed by construction: auto-derive
  only runs when `get_site_profile()` returns the generic `"default"` profile,
  so any URL matching a specific profile is untouched. Verified by the existing
  test suite passing, a test asserting example-site resolves to its specific profile
  (not the auto-derive path), and a documented example-site run behaving identically.
- Given a listing URL whose structure differs from example-site (different card
  selector, different pagination naming, different detail-URL pattern) but which
  is a "listing → detail pages" site, the tool derives a working profile at run
  time and downloads the current page's videos with **no code edits**.
- Derivation is **stateless**: after a run, `git status` shows no new/modified
  tracked files caused by derivation, `config.json` is unchanged by the feature,
  and no `docs/sites/*` artifacts are written by this flow.
- Derivation adds only ~one page-render of latency (target: profile ready in
  well under 1 minute; typically a few seconds). No LLM call.
- When derivation is not confident, the tool downloads **nothing** and reports a
  clear "could not understand this site" message (fail-closed).
- Title-stop, when requested, routes through the existing
  `MarkerRangeDownloader` unchanged.
- Unit tests cover: the confidence/fail-closed decision, that a known-profile
  URL (example-site) still resolves to the existing profile (no override), and that
  derived-profile fields are correctly injected into the run config. Existing
  marker-range and config tests continue to pass.

## Constraints & Assumptions
**What limitations do we need to work within?**

### Technical constraints
- Windows desktop, Python 3.13, Tkinter GUI, Playwright (headed Chrome),
  crawl4ai for rendering, yt-dlp for downloading.
- Reuse existing modules without breaking them: `analyzer/crawl.py`,
  `analyzer/derive.py`, `config.get_site_profile`, `discoverer.py`,
  `orchestrator.py`, `paginator.py`, `downloader.py`, `marker_range.py`.
- `config.py` currently **discards** disk-loaded `site_profiles` and treats code
  defaults as authoritative. Because the feature is stateless, we do NOT change
  this; derived profiles are injected into the in-memory config object, not
  persisted.
- Marker-range's `extract_cards` / `cover_to_mp4` are ViewTube-specific; reusing
  marker-range "as-is" means the title-stop guarantee is scoped to
  ViewTube-style sites this iteration.

### Assumptions
- Target sites are "listing/category page → per-video detail pages" structures
  that `derive.py`'s clustering heuristics can handle (the same class example-site
  belongs to). Fundamentally different sites (SPA infinite-scroll with no
  anchors, encrypted streams) are out of scope.
- crawl4ai render + BeautifulSoup heuristics are fast enough that "derive fresh
  each run" costs seconds, so no caching/state is needed.
- Listing order is newest-first for the title-stop use case (same assumption
  marker-range already documents).

### Business/scope constraints
- Single-user local tool; no multi-user/auth/server concerns.
- Feature is strictly additive; must not regress existing behavior.

## Questions & Open Items
**What do we still need to clarify?**

Resolved in Phase 1:
- Profile lifecycle → **derive fresh each run, stateless, no persistence** (user
  confirmed; avoids storage pollution; ~seconds, not minutes, since no LLM). ✅
- Low-confidence behavior → **fail closed** (download nothing, report). ✅
- Title-stop → **reuse `marker-range-download` as-is**. ✅
- LLM/model → **explicitly excluded**. ✅

Resolved in Phase 2 (review):
- Trigger/precedence → **auto-fallback only**: auto-derive runs solely when
  `get_site_profile()` yields the generic `"default"` profile; specific-profile
  URLs (example-site) are untouched. No new GUI opt-in. Guarantees no regression by
  construction. ✅
- New-site scope → **current-page + pagination download only**; title-stop is
  NOT extended to auto-derived sites this iteration. ✅

To resolve in Design (Phase 3):
- Exact "confidence" definition for derivation (e.g. non-empty
  `video_link_patterns` AND a derived selector or sample URLs above a threshold),
  used for the fail-closed decision.
- Whether the current page derives the detail/`.mp4` selector eagerly (sample one
  detail page) or lazily (let the existing per-video fallback in
  `orchestrator._process_single_video` handle it).
- Exact integration point in `DownloadOrchestrator` / `VideoDiscoverer` where the
  in-memory derived profile is injected for the run, and how the "default vs.
  specific" check is implemented cleanly.
