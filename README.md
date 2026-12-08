# Video Auto-Downloader

![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)

A Python desktop tool that automatically downloads videos from any listing page using **yt-dlp**. It opens a real Chrome browser, discovers video links, and downloads each video sequentially — no IDM required.

---

## Legal / Responsible use

This is a **general-purpose** video downloader. It is provided as free,
open-source software under **[GPLv3](LICENSE)** — **"as is", without
warranty of any kind**.

**You are solely responsible for how you use it.** Downloading content may be
restricted by the terms of service of the site you target and by copyright law.
By using this tool you agree that:

- You will respect the terms of service of any site you access with it.
- You will only download content you have the legal right to download.
- The authors and contributors are **not liable** for how you use the software
  (see the LICENSE's limitation-of-liability clause).

The tool ships with **no site-specific presets for any particular service** —
site names in examples are placeholders (e.g. `example-site.com`).

---

## Table of Contents

- [Legal / Responsible use](#legal--responsible-use)
- [How It Works](#how-it-works)
- [Architecture](#architecture)
- [File Structure](#file-structure)
- [Prerequisites](#prerequisites)
- [Download & run (release build)](#download--run-release-build)
- [Installation](#installation)
- [Usage](#usage)
- [Pagination](#pagination)
- [Configuration](#configuration)
- [Site Profiles](#site-profiles)
- [Troubleshooting](#troubleshooting)
- [How Each Module Works (for debugging)](#how-each-module-works-for-debugging)
- [Development Notes](#development-notes)

---

## How It Works

```
┌─────────────────────────────────────────────────────────┐
│          PySide6 / Fluent GUI (app.py)                  │
│      [URL + history] [Save to] [Download / Stop]        │
└──────────────────────────┬──────────────────────────────┘
                           │ (background thread)
                           ▼
┌─────────────────────────────────────────────────────────┐
│               Orchestrator (orchestrator.py)             │
│  Discoverer → for each video URL → Downloader           │
└──────────────────────────┬──────────────────────────────┘
                           │
         ┌─────────────────┴─────────────────┐
         ▼                                   ▼
┌──────────────────┐              ┌──────────────────────┐
│   Discoverer     │              │  YtDlpDownloader     │
│ (find video URLs │              │  (primary: direct    │
│  on listing page)│              │   yt-dlp download)   │
└──────────────────┘              └──────────┬───────────┘
                                             │ (fallback)
                                             ▼
                                  ┌──────────────────────┐
                                  │ Browser tab +        │
                                  │ NetworkMonitor →     │
                                  │ direct link / stream │
                                  │ → yt-dlp download    │
                                  └──────────────────────┘
```

**Flow:**

1. User pastes a listing page URL (e.g. a category page with 10 video cards)
2. Tool opens Chrome (with optional AdGuard AdBlocker) and navigates to the page
3. `VideoDiscoverer` finds all detail-page URLs on the listing (using per-site CSS selectors)
4. For **each video URL**, sequentially:
   - **Primary path** (sites yt-dlp supports natively, e.g. YouTube): yt-dlp downloads directly — no browser tab opened per video
   - **Fallback path** (e.g. some-page.com): opens the detail page in a tab, looks for a direct `.mp4` download link; if none found, captures the video stream URL from network traffic and passes it to yt-dlp with request headers and cookies
5. Closes tab (if opened), waits `timeout_between_videos`, moves to next video
6. If pagination is enabled, navigates to the next page and repeats

---

## Architecture

### Primary Method: yt-dlp Direct Download

- yt-dlp has built-in extractors for ~1800 sites (YouTube, Vimeo, Twitch, etc.)
- No browser tab is opened per video — yt-dlp fetches the page and stream itself
- Handles HLS, DASH, progressive MP4; merges video+audio via ffmpeg
- **Format selection**: configurable via `yt_dlp_format` (default `bv*+ba/b` = best video + best audio)

### Fallback Method: Browser Tab + Direct Link / Network Capture

- Used when yt-dlp has no native extractor for the site (e.g. some-page.com)
- Opens the detail page in a Playwright tab
- **Step 1**: looks for a direct `<a href=".mp4">` download link (configured via `direct_link_selector` in the site profile)
- **Step 2**: if no direct link, triggers video playback and captures the stream URL from network traffic, then passes it to yt-dlp with the captured request headers and page cookies
- Headers + cookies are forwarded, so soft-auth-gated streams work

---

## File Structure

```
video-crawl/
├── app.py              # Main entry point, PySide6 / Fluent Widgets GUI
├── ui/                 # GUI package (pages, dialogs, worker bridge, pure logic)
├── browser.py          # Playwright browser launch with optional AdGuard extension
├── discoverer.py       # Video link detection on a listing page
├── player.py           # Multi-strategy video playback trigger (fallback path only)
├── downloader.py       # yt-dlp wrapper (YtDlpDownloader)
├── network_monitor.py  # Network stream capture + cookie export (fallback path)
├── orchestrator.py     # Download loop coordinator (with pagination)
├── paginator.py        # Page navigation (URL-template or DOM click)
├── config.py           # Config loading/saving/defaults
├── config.json         # User configuration (auto-created on first run)
├── requirements.txt    # Python dependencies
├── web-structure.md    # Page structure reference for target site
└── README.md           # This file
```

---

## Prerequisites

### Software Required

1. **Python 3.9+**
2. **Google Chrome** installed
3. **ffmpeg** — required for merging video+audio streams (HLS/DASH/best quality)
   - Download: https://ffmpeg.org/download.html
   - Add to PATH so `ffmpeg` is callable from the command line
   - Without ffmpeg: change `yt_dlp_format` to `best` in Settings (lower max quality, single-file only)
4. **AdGuard AdBlocker** Chrome extension (optional, reduces ad noise during discovery)
   - Extension ID: `bgnkhhnnamicmpeenaelnjfhikgbkllg`

> **No IDM required.** IDM has been replaced entirely by yt-dlp.

---

## Download & run (release build)

The easiest way — no Python, no clone, no build:

1. Go to the [**Releases**](https://github.com/kenjinz/video-crawl/releases) page
   and download **`VideoAutoDownloader-<version>.zip`**.
2. **Unzip** it (right-click → Extract All) and keep the whole folder together.
3. Run **`VideoAutoDownloader.exe`** from inside the folder.

**First launch** downloads a browser component (~150 MB, one-time) and shows a
short setup window; **ffmpeg is already bundled**. Later launches start
immediately.

**SmartScreen note:** the build is open-source and **unsigned**, so Windows may
warn about an "unknown publisher". Click **More info → Run anyway**.

> Prefer to run from source instead? See [Installation](#installation) below.

---

## Installation

> For development / running from source. End users should use
> [Download & run](#download--run-release-build) instead.

```powershell
# 1. Clone the repo
git clone https://github.com/kenjinz/video-crawl.git
cd video-crawl

# 2. Create virtual environment (recommended)
python -m venv venv
.\venv\Scripts\activate

# 3. Install Python dependencies
pip install -r requirements.txt

# 4. Install Playwright's Chromium browser
python -m playwright install chromium
```

---

## Usage

```powershell
python app.py
```

### GUI Controls

The window is a Fluent-style app with a left navigation rail: **Download**
(the main page), **Activity** (the log) and **Settings**.

| Control                  | Description                                                                              |
| ------------------------ | ---------------------------------------------------------------------------------------- |
| **URL field**            | Paste the listing page URL (e.g. `https://some-page.com/video-category/amv/`); the dropdown lists previously used URLs, each with a ✕ that forgets it |
| **Save to**              | Local folder where videos are saved (folder button picks it)                            |
| **Up to title / Page range** | Mode switch: stop at a title (everyday), or download pages From N to M                 |
| **Title to stop at**     | Part of the video title to stop at; the saved checkpoint fills it automatically          |
| **From / To page**       | Page range (e.g. 1 to 1 = just this page; 1 to 5 = 50 videos at 10/page)                 |
| **⬇ Download / ■ Stop**  | The one action button: starts a run, becomes Stop while it runs                         |
| **⚙ Settings page**      | Chrome profile, AdGuard path, yt-dlp format, timeouts — edits save immediately           |

---

## Pagination

For listing pages with multiple pages (e.g. 10 videos/page × 5 pages = 50 videos):

1. Switch the Download page to **Page range**
2. Set **From** and **To**
3. Click **Download**

From 1 to 1 downloads just this page; 1 to 5 follows the pagination links.
The tool supports two navigation modes, chosen automatically per site:

**URL-template mode** (some-page.com and similar `/page/N/` sites):

- Constructs the next page URL directly — fast and reliable
- Configured via `pagination_url_template` in the site profile
- No CSS selector needed in the UI

**Link-click mode** (other sites):

- Finds the page number link in the DOM and clicks it
- Configure via the **Fallback page selector** field in Settings (Advanced), or `page_number_selector` in the site profile

### `config.json` example

```json
{
  "pagination": {
    "enabled": true,
    "start_page": 1,
    "end_page": 5,
    "delay_between_pages": 3000
  }
}
```

---

## Configuration

`config.json` is auto-created on first run. Key settings:

```json
{
    "download_dir": "C:\\Downloads\\Videos",
    "chrome_user_data_dir": "",
    "adguard_extension_path": "",
    "yt_dlp_format": "bv*+ba/b",
    "yt_dlp_merge_format": "mp4",
    "timeout_page_load": 30000,
    "timeout_video_play": 5000,
    "timeout_between_videos": 3000,
    "pagination": { ... },
    "site_profiles": { ... }
}
```

### yt-dlp Format String

| Value                                    | Meaning                                                    | Requires ffmpeg |
| ---------------------------------------- | ---------------------------------------------------------- | --------------- |
| `bv*+ba/b`                               | Best video + best audio (merges if separate) — **default** | Yes             |
| `best`                                   | Best single-file stream, no merging                        | No              |
| `bestvideo[height<=1080]+bestaudio/best` | Cap at 1080p                                               | Yes             |

Change in **⚙ Settings → yt-dlp format string**, or edit `config.json` directly.

---

## Site Profiles

Site profiles configure per-site discovery and download behaviour in `config.json` under `site_profiles`.

### some-page.com (built-in)

```json
"some-page.com": {
    "video_link_selector": "h5 a",
    "video_link_patterns": ["/video/"],
    "direct_link_selector": "a.dl-btn, a[href$='.mp4']",
    "pagination_url_template": "{base}page/{n}/",
    "exclude_patterns": []
}
```

`direct_link_selector` targets the **DL** button on the detail page. If it doesn't match, inspect the DL button in Chrome DevTools (F12 → right-click → Inspect) and update the value.

### Adding a New Site

```json
"newsite.com": {
    "video_link_selector": "article h5 a",
    "video_link_patterns": ["/video/", "/watch/"],
    "direct_link_selector": "a.download-btn",
    "pagination_url_template": "{base}page/{n}/",
    "exclude_patterns": ["*ad*"]
}
```

If the site has no direct download link and no yt-dlp extractor, the network capture fallback runs automatically.

### Automatic profile derivation (unknown sites)

You don't have to hand-write a profile for every site. When you start a download
on a URL that matches **no** specific site profile (i.e. it would fall back to
the generic `default` profile), the tool automatically:

1. Renders the listing page once with crawl4ai.
2. Derives a profile (video-link selector, URL patterns, pagination) using the
   same heuristics as `site_analyzer.py` — **no AI/LLM, just a few seconds**.
3. Uses that profile for the run to download the current page and follow
   pagination.

This is **stateless**: the derived profile lives in memory for that run only —
nothing is written to `config.json`, so your config stays clean.

**Fail-closed:** if a confident profile can't be derived, the tool downloads
**nothing** and logs "could not derive a profile for this site" rather than
guessing and grabbing wrong links.

Notes:
- Sites with a specific profile (e.g. the built-in `/video-category/` ViewTube
  profile used by example-site) are **never** affected — they use their profile
  exactly as before.
- The **"Up to title"** (marker-range) mode is currently scoped to the
  ViewTube/`/video-category/` layout; auto-derivation powers the normal
  Page range + pagination flow on new sites.

### Remembered marker checkpoints

**Download up to title** makes one initial attempt and up to five retries per
video if it cannot find a video URL or the download fails. The run continues
with the other videos after a failure. The app lists exhausted failures by
title and reason in a warning, with the detail-page URLs in the log.

When the marker is found and every queued video has either downloaded or
exhausted its retries, the app saves the newest successful video's full
**[Author] Title** label. A matched run with no new videos saves the matched
marker's full label. If every queued video fails, the run is stopped, a video
is skipped, or the marker is unmatched, the previous checkpoint is retained.

Checkpoints are stored per category in the local **config.json**. Selecting the
same URL later automatically fills **Stop at title**, including after restarting
the app. Failed videos older than the saved checkpoint can fall outside the
next run's range.

---

## Troubleshooting

### "No video links found"

- The listing page may render links via JavaScript — increase `timeout_page_load` (try 10000)
- Update `video_link_selector` in the site profile: open DevTools on the listing page, find the video card title `<a>`, and copy its CSS path

### "DL link not found on detail page"

- `direct_link_selector` doesn't match the current page structure
- Inspect the DL button in DevTools and update the selector in `config.json`

### "yt-dlp download failed"

- Check the log for the specific yt-dlp error
- **"ffmpeg not found"**: install ffmpeg and add to PATH, or change `yt_dlp_format` to `best`
- Run `yt-dlp <url>` in the terminal to see the raw error

### "Playwright error / browser won't launch"

```powershell
python -m playwright install chromium
```

### "Stop doesn't work immediately"

Stop is checked between videos. The current download will finish before stopping.

---

## How Each Module Works (for debugging)

### `app.py` — GUI & Threading

- PySide6 + Fluent Widgets on the main thread; downloads run in a background
  thread via `asyncio.new_event_loop()`
- A Qt signal bridge (`ui/worker_bridge.py`) delivers worker log lines and
  results to the UI thread; no polling queue
- Pure UI logic (result texts, problem-line detection, run-status rules) lives
  in `ui/logic.py` with no Qt import

### `browser.py` — Browser Launch

- `playwright.chromium.launch_persistent_context()` — required for extensions
- Loads AdGuard if path is configured; otherwise no extensions
- Always headed (`headless=False`)

### `discoverer.py` — Link Discovery

- Three strategies: CSS selector + URL pattern matching + thumbnail proximity
- Filters excluded patterns and non-video URLs; deduplicates results

### `downloader.py` — yt-dlp Wrapper

- `is_likely_supported(url)`: checks yt-dlp's extractor registry — no network requests
- `download(url, extra_headers, cookies)`: runs `yt_dlp.YoutubeDL().download()` via `asyncio.to_thread`
- Logs progress at 10% intervals; skips already-downloaded files

### `network_monitor.py` — Stream Capture (fallback)

- Attaches to `page.on("response")`, captures `video/*` responses with request headers
- `export_cookies(context, url)`: exports cookies from the Playwright context for the video's domain

### `orchestrator.py` — Main Loop

- Pagination loop → per-page discovery → per-video download
- `_process_single_video`: yt-dlp direct → open tab → direct link → network capture → yt-dlp with headers/cookies

### `paginator.py` — Page Navigation

- URL-template mode: builds `/page/N/` URL and `goto()`s it
- Click mode: finds page number `<a>` by text, clicks, verifies content changed

### `player.py` — Playback Trigger (fallback only)

- Only runs when no direct link found and yt-dlp doesn't support the site
- Strategies: JS `video.play()` → click `<video>` → play button selectors → center click → overlay detection

---

## Development Notes

### Verifying the Setup

```powershell
# Confirm yt-dlp is installed
python -c "import yt_dlp; print(yt_dlp.version.__version__)"

# Confirm extractor detection works
python -c "
from downloader import YtDlpDownloader
d = YtDlpDownloader({})
print(d.is_likely_supported('https://www.youtube.com/watch?v=abc'))   # True
print(d.is_likely_supported('https://some-page.com/video/some-slug/'))  # False
"

# Test yt-dlp standalone on a YouTube URL (no actual download)
yt-dlp "https://www.youtube.com/watch?v=BaW_jenozKc" -f best --no-download
```

### Adding Support for a New Site

1. Check if yt-dlp already supports it: `yt-dlp <url> --no-download`
2. If yes: nothing to do — `is_likely_supported()` returns True and yt-dlp handles it
3. If no: add a site profile with `direct_link_selector` if the page has a DL link; otherwise the network capture fallback runs automatically

---

## Building & Releasing (maintainer)

**Local build** (produces the slim one-folder exe + zip + checksum):

```powershell
# PowerShell:
.\build.ps1
```
```bash
# Git Bash (same result, no ExecutionPolicy hassle):
./build.sh
```
```text
# both produce:
#   dist/VideoAutoDownloader/VideoAutoDownloader.exe
#   VideoAutoDownloader-v<version>.zip (+ .sha256)
```

Both scripts do the same thing: generate the Windows version resource, run
PyInstaller (`VideoAutoDownloader.spec`), gate on
`VideoAutoDownloader.exe --selftest` (verifies the frozen bundle without any
network/download), then zip + checksum. `build.ps1` needs PowerShell (if you hit
"running scripts is disabled", run it as
`powershell -ExecutionPolicy Bypass -File .\build.ps1`); `build.sh` runs in Git
Bash directly.

**Automated release** (GitHub Actions, `.github/workflows/release.yml`):

1. Bump `__version__` in `version.py`.
2. Tag and push: `git tag v<version> && git push --tags`.
3. CI (on `windows-latest`) asserts the tag matches `version.py`, builds, runs
   `--selftest`, and publishes a **GitHub Release** with the `.zip` + `.sha256`
   attached. A broken build or failed selftest publishes **nothing**.

Use **Actions → Release → Run workflow** (`workflow_dispatch`) for a dry run: it
builds and uploads the zip as a workflow artifact **without** creating a Release.

> **Note on size:** the download is ~187 MB (zip). This bundles the Playwright +
> crawl4ai driver runtimes and ffmpeg; the ~150 MB Chromium is **not** bundled
> (fetched on first run). It is not code-signed.

---

## License

[GPLv3](LICENSE) © 2026 kenjinz. Provided "as is", without warranty. See
[Legal / Responsible use](#legal--responsible-use).

Versions up to v0.1.0 were released under the MIT License.
