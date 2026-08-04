---
phase: requirements
title: Requirements & Problem Understanding
description: Clarify the problem space, gather requirements, and define success criteria
---

# Requirements & Problem Understanding

> Feature: **marker-range-download**
> Branch: `feature-marker-range-download`

## Problem Statement
**What problem are we solving?**

- The downloader today processes a **fixed, pre-configured page range**
  (`pagination.start_page` / `end_page`). The user must know in advance *which
  page* their cut-off video is on and count pages manually.
- What the user actually wants is: "download everything newer than, but not
  including, *this specific video*, which I'll identify by part of its title."
  They know the video, not its page number.
- Affected user: the single desktop user of this tool, downloading from
  WordPress/ViewTube video-category listings (e.g. example-site.com), which are
  ordered **newest-first, 10 cards per page**.
- Current workaround: manually browse to find which page the video is on, then
  set `start_page=1`, `end_page=<that page>` — and it still over-downloads the
  tail of the last page (videos older than the marker).

## Goals & Objectives
**What do we want to achieve?**

### Primary goals
- Let the user enter a **partial title** and download every video from page 1
  (newest) **up to but excluding** the first video whose card label contains
  that string, then stop.
- Discover the stop point automatically by scanning pages in order — the user
  never supplies a page number or position.
- Stop **mid-page** before the marker: on the page containing the match,
  download only the cards before it (neither the marker nor the rest of the
  page).

### Secondary goals
- Derive each video's direct `.mp4` URL from the **listing page cover image**
  (`_cover.jpg` → `.mp4`), avoiding a detail-page visit per video where
  possible (fewer page loads, less bot-detection surface).
- Reuse the existing `YtDlpDownloader` so format, retry, resume, and progress
  behavior stay identical to the rest of the tool.

### Non-goals
- Not changing the existing fixed-range pagination download mode; this is an
  additional mode, not a replacement.
- Not selecting between multiple resolutions — the target site serves **one
  physical mp4 per video** (resolution baked into the filename).
- Not a general-purpose "search the whole site" feature; scanning is bounded
  (see success criteria) and oriented to a nearby recent marker.
- Not supporting "download from marker to end" or arbitrary marker-to-marker
  ranges in this iteration (only page-1 → marker).

## User Stories & Use Cases
**How will users interact with the solution?**

- As the tool user, I want to type part of a video's title and have the tool
  download every newer video but not that one, so I don't have to figure out
  page numbers.
- As the tool user, if I mistype the title, I want the tool to tell me it
  couldn't find the marker and download **nothing**, so a typo never triggers a
  massive unintended download.
- **Primary workflow:**
  1. User enters the category URL (or it's prefilled from history).
  2. User enters a partial title, e.g. `Porcelain Smile`.
  3. User starts the "download up to marker" mode.
  4. Tool fetches page 1, lists its 10 cards, checks each label; not found →
     fetches page 2; … until a card label contains the string.
  5. Tool downloads pages 1..(X-1) fully and page X only up to (but excluding)
     the match, then stops and reports.
- **Edge cases:**
  - Marker on page 1 (only the newer cards before it download).
  - Marker is the very first card (the marker is found and zero videos
    download).
  - Marker never found within the page cap → abort, 0 downloads, clear message.
  - Multiple cards match the string → stop at the **first (newest)** one.
  - A card's cover URL can't be cleanly derived → fall back to opening that
    detail page and reading the `.mp4` link (existing logic).
  - Title ending in `.` produces `..mp4` in derivation → normalized to `.mp4`.
  - A page returns zero cards (end of category reached before match) → treat as
    "not found", abort.

## Success Criteria
**How will we know when we're done?**

- Given a partial title that matches a card on page N at position P, the tool
  downloads exactly: all cards on pages 1..N-1, plus cards 1..P-1 on page N —
  excluding the marker and every card older than it.
- Matching is **case-insensitive substring** against the **full `[Author]
  Title`** card label.
- When the string matches multiple cards, the **newest (first-encountered)**
  match is the stop point.
- When no card matches within the page cap (or a page yields no cards), the tool
  downloads **nothing** and reports "marker not found" with the number of pages
  scanned.
- mp4 URLs are derived from listing covers; a card that can't be derived falls
  back to the detail-page path without aborting the run.
- Downloads go through the existing `YtDlpDownloader` (same output template,
  resume via `nooverwrites`/`continuedl`).
- Available as both a **GUI control** and a **standalone CLI** entrypoint.
- Unit tests cover: title matching, cover→mp4 derivation (incl. the `..mp4` and
  thumbnail-size edge cases), and the scan/stop loop (marker on page 1, later
  page, first card, not found).

## Constraints & Assumptions
**What limitations do we need to work within?**

### Technical constraints
- Windows desktop, Python 3.13, Tkinter GUI, Playwright (headed Chrome),
  crawl4ai available for rendering, yt-dlp for downloading.
- Listing pages are lazy-loaded; cards/covers render only after scroll (existing
  `_scroll_to_bottom` handles this).
- Reuse existing modules: `YtDlpDownloader`, site profile matching, browser
  manager, and the detail-page `_extract_direct_video_link` fallback.

### Assumptions
- Listing order is newest-first and stable during a run (site convention,
  confirmed by scrape of example-site.com).
- Cover→mp4 rule (`_cover.<ext>` → `.mp4`, strip `-WxH` thumb suffix, collapse
  `..mp4`) holds for the ViewTube theme (verified 4/5 sampled; 5th was the
  `..mp4` edge case, handled).
- A **page cap** bounds scanning to avoid runaway crawls when the marker is
  absent. Default assumption: 50 pages, configurable. (User chose "abort on no
  match"; the cap is the mechanism that ends an unbounded scan.)
- Match target is the **whole `[Author] Title` label** (user may match on author
  or title text).
- The direct mp4 is a public GET (no auth), consistent with the site profile.

### Business/scope constraints
- Single-user local tool; no multi-user, auth, or server concerns.
- Feature is additive; must not regress the existing fixed-range mode.

## Questions & Open Items
**What do we still need to clarify?**

All Phase-1 material questions resolved:
- Stop boundary → **exclusive**: the matching card is a sentinel and is not
  downloaded. ✅
- No-match behavior → **abort, download nothing**, report pages scanned
  (bounded by a page cap). ✅
- Surface → **GUI control + standalone CLI**. ✅
- Match target → **whole `[Author] Title` label**, case-insensitive substring. ✅
- Ambiguous (multi-match) → **stop at first/newest**. ✅
- URL source → **cover-derive with detail-page fallback**. ✅
- Download engine → **reuse existing `YtDlpDownloader`**. ✅

Deferred (explicit non-goals this iteration):
- Marker-to-end / marker-to-marker ranges.
- Resolution selection.
- Persisting the page-cap value in Settings UI (may be config-only initially —
  to be decided in design).
