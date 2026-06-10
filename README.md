# IDM Video Auto-Downloader

A Python desktop tool that automates downloading videos from any page using Internet Download Manager (IDM). It opens a real Chrome browser with the IDM extension loaded, discovers video links on a page, opens each one, triggers playback, and uses IDM's browser panel to download at the highest available resolution.

---

## Table of Contents
- [How It Works](#how-it-works)
- [Architecture](#architecture)
- [File Structure](#file-structure)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Usage](#usage)
- [Pagination](#pagination)
- [Calibration (First-Time Setup)](#calibration-first-time-setup)
- [Configuration](#configuration)
- [Site Profiles](#site-profiles)
- [Troubleshooting](#troubleshooting)
- [Design Decisions & Context](#design-decisions--context)
- [Known Risks & Mitigations](#known-risks--mitigations)
- [How Each Module Works (for debugging)](#how-each-module-works-for-debugging)
- [Development Notes](#development-notes)

---

## How It Works

```
┌─────────────────────────────────────────────────────────┐
│                    Tkinter GUI (app.py)                  │
│  [URL input] [Download Path] [Start] [Stop] [Calibrate] │
└──────────────────────────┬──────────────────────────────┘
                           │ (background thread)
                           ▼
┌─────────────────────────────────────────────────────────┐
│               Orchestrator (orchestrator.py)             │
│  For each video: open tab → play → IDM panel → close    │
└──────────────────────────┬──────────────────────────────┘
                           │
         ┌─────────────────┼─────────────────┐
         ▼                 ▼                 ▼
┌──────────────┐  ┌──────────────┐  ┌──────────────────┐
│  Discoverer  │  │    Player    │  │  IDM Interactor  │
│ (find links) │  │ (play video) │  │ (click download) │
└──────────────┘  └──────────────┘  └────────┬─────────┘
                                             │ (fallback)
                                             ▼
                                    ┌──────────────────┐
                                    │ Network Monitor  │
                                    │ (capture URLs →  │
                                    │  IDM CLI)        │
                                    └──────────────────┘
```

**Flow:**
1. User pastes a page URL (e.g., a page with multiple video thumbnails)
2. Tool opens Chrome with IDM extension + AdGuard AdBlocker loaded
3. Navigates to the page and discovers all video links
4. For EACH video (sequentially):
   - Opens it in a new tab
   - Waits for `<video>` element to load
   - Triggers playback (multi-strategy: JS, click, play button selectors)
   - Waits for IDM's injected download panel to appear
   - Parses resolution options, selects the highest (e.g., 1080p over 720p)
   - Clicks download → IDM handles it silently
   - Closes tab, moves to next video
5. If IDM panel doesn't appear → falls back to capturing video stream URLs from network traffic and passing them to `IDMan.exe` CLI

---

## Architecture

### Primary Method: IDM Browser Extension Panel
- IDM's Chrome extension injects a floating download panel on video pages
- This tool automates clicking that panel
- **Advantage**: IDM handles cookies, headers, DRM, authentication natively through the browser session
- **Requires**: IDM extension loaded in the automated Chrome instance

### Fallback Method: Network Interception + IDM CLI
- Playwright monitors all network responses for `content-type: video/*`
- Captures the direct video stream URL
- Passes it to `IDMan.exe /d URL /p path /n` (silent mode)
- **Limitation**: No cookies/custom headers, so some protected streams won't work
- **When used**: Only if IDM panel doesn't appear within timeout

---

## File Structure

```
c:\Test\idm-crawl\
├── app.py              # Main entry point, Tkinter GUI
├── browser.py          # Playwright browser launch with extensions
├── discoverer.py       # Video link detection on a page
├── player.py           # Multi-strategy video playback trigger
├── idm_interactor.py   # IDM panel detection and interaction
├── calibration.py      # One-time IDM selector discovery (DOM diff)
├── network_monitor.py  # Network interception + IDM CLI fallback
├── orchestrator.py     # Download loop coordinator (with pagination)
├── paginator.py        # Page navigation (clicking page numbers)
├── config.py           # Config loading/saving/defaults
├── config.json         # User configuration (auto-created)
├── requirements.txt    # Python dependencies
└── README.md           # This file
```

---

## Prerequisites

### Software Required
1. **Python 3.9+** (with pip)
2. **Internet Download Manager (IDM)** installed
   - Default path: `C:\Program Files (x86)\Internet Download Manager\IDMan.exe`
3. **Google Chrome** installed
4. **IDM Chrome Extension** installed and enabled in Chrome
   - Extension ID: `ngpampappnmepgilojfohadhhmbhlaek`
5. **AdGuard AdBlocker** (optional but recommended for ad filtering)
   - Extension ID: `bgnkhhnnamicmpeenaelnjfhikgbkllg`

### IDM Configuration (ONE-TIME, CRITICAL)
Without this, IDM will show popup dialogs that the automation cannot handle:

1. Open IDM → **Options** → **Downloads** tab:
   - ☐ **UNCHECK** "Show start download dialog"
   - ☐ **UNCHECK** "Show download complete dialog"
   - Click "Edit" near "Customize Download Progress dialog" → select **"Don't show"** or **"Show minimized"**
2. Open IDM → **Options** → **Save To** tab:
   - Set the **Videos** category path to your desired download folder (e.g., `D:\Downloads\Videos`)

**Why?** IDM normally shows a native Windows dialog asking where to save. Playwright cannot interact with OS-level dialogs. Silent mode makes IDM download to the configured location automatically.

---

## Installation

```powershell
# 1. Clone the repo
git clone <your-repo-url>
cd idm-crawl

# 2. Create virtual environment (recommended)
python -m venv venv
.\venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Install Playwright browsers
python -m playwright install chromium
```

---

## Usage

```powershell
# Run the app
python app.py
```

### GUI Controls:
- **URL field**: Paste the page containing multiple video links
- **Download Location**: Where videos will be saved (also configure in IDM settings)
- **Pagination**: Enable to process multiple pages (set start/end page numbers)
- **▶ Start Download All**: Discovers videos and starts sequential download
- **■ Stop**: Stops after current video finishes
- **🔧 Calibrate IDM**: Run this first to discover IDM's DOM selectors
- **⚙ Settings**: Configure paths and timeouts

---

## Pagination

For pages that have a pagination component (e.g., 10 videos per page, 10 pages total = 100 videos):

### How It Works:
1. Check **"Enable pagination"** in the UI
2. Set **Start page** and **End page** (e.g., 1 to 10)
3. Optionally set a **Page selector** CSS selector for the pagination links
4. Click Start — the tool will:
   - Download all videos on page 1
   - Click the page 2 link in the pagination component
   - Download all videos on page 2
   - Continue until end page is reached

### Configuration in `config.json`:
```json
{
    "pagination": {
        "enabled": true,
        "start_page": 1,
        "end_page": 10,
        "page_number_selector": ".pagination a, .page-link",
        "delay_between_pages": 3000
    }
}
```

### Pagination Fields:
| Field | Description |
|-------|-------------|
| `enabled` | Enable/disable pagination (false = single page mode) |
| `start_page` | First page to process (can skip pages, e.g., start at 3) |
| `end_page` | Last page to process |
| `page_number_selector` | CSS selector to find page number links in the pagination bar |
| `delay_between_pages` | Milliseconds to wait after clicking a page number (for content to load) |

### How Page Navigation Works:
- The tool finds all elements matching `page_number_selector`
- Looks for elements whose text content matches the target page number
- Clicks that element
- Verifies the page content actually changed (via content fingerprinting)
- If start_page > 1, navigates to start page first (tries direct click, falls back to sequential)

### Site-Specific Page Selector:
You can override the page selector per site in site profiles:
```json
{
    "site_profiles": {
        "mysite.com": {
            "page_number_selector": ".custom-pager a.page-num"
        }
    }
}
```

### Edge Cases:
- **Page link not found**: Logs warning and stops pagination (downloads from pages already processed are kept)
- **Page didn't change after click**: Retries once with extra wait, then proceeds anyway
- **Start page > 1**: Clicks directly to start page; if that fails, navigates sequentially 1→2→3→...→start
- **Stop requested mid-page**: Finishes current video, then stops (doesn't abandon mid-download)

---

## Calibration (First-Time Setup)

IDM's browser extension injects proprietary DOM elements that aren't publicly documented. The calibration mode discovers these selectors automatically:

### How Calibration Works:
1. Opens Chrome with IDM extension
2. Navigates to a page with a video
3. Takes a DOM snapshot BEFORE video plays
4. Triggers video playback (which causes IDM to inject its panel)
5. Takes a DOM snapshot AFTER
6. Diffs the two → finds newly injected elements
7. Applies heuristics to identify:
   - Panel container (element with "idm"/"download" in class/id)
   - Resolution items (elements matching `\d{3,4}p` pattern)
   - Download button (clickable element with "download" text)
8. Stores discovered selectors in `config.json`

### To Calibrate:
1. (Optional) Put a video page URL in the URL field
2. Click **🔧 Calibrate IDM**
3. Watch the log for results
4. If it says "Calibration SUCCESSFUL!" → you're good
5. If it fails → check `idm_dom_dump.html` for manual inspection

### Manual Selector Configuration:
If auto-calibration fails, you can manually set selectors in `config.json`:
```json
{
    "idm_selectors": {
        "panel_container": "#idm-download-panel",
        "resolution_items": ".idm-quality-item",
        "download_button": ".idm-download-btn",
        "calibrated": true
    }
}
```
To find these manually: Open Chrome DevTools (F12) on a video page with IDM active, right-click IDM's download button → Inspect, note the element's class/ID.

---

## Configuration

`config.json` is auto-created on first run. Key settings:

```json
{
    "idm_path": "C:\\Program Files (x86)\\Internet Download Manager\\IDMan.exe",
    "download_dir": "C:\\Downloads\\Videos",
    "chrome_user_data_dir": "",        // Empty = uses temp profile
    "idm_extension_path": "",          // Auto-detected or set manually
    "adguard_extension_path": "",       // Auto-detected or set manually
    "timeout_page_load": 30000,        // ms to wait for page load
    "timeout_video_play": 5000,        // ms to wait for video element
    "timeout_idm_panel": 8000,         // ms to wait for IDM panel to appear
    "timeout_between_videos": 3000,    // ms delay between videos
    "idm_selectors": { ... },          // Set by calibration
    "site_profiles": { ... }           // Per-site configuration
}
```

### Extension Path Auto-Detection:
The tool tries to auto-detect extension paths from:
```
C:\Users\{username}\AppData\Local\Google\Chrome\User Data\Default\Extensions\
├── ngpampappnmepgilojfohadhhmbhlaek\{version}\   ← IDM extension
└── bgnkhhnnamicmpeenaelnjfhikgbkllg\{version}\   ← AdGuard AdBlocker
```

If auto-detection fails (e.g., you use a non-default Chrome profile), set the path manually in Settings.

---

## Site Profiles

Site profiles configure how the tool discovers video links on different sites. Defined in `config.json` under `site_profiles`:

```json
{
    "site_profiles": {
        "default": {
            "video_link_selector": "a[href*='video'], a[href*='watch']",
            "video_link_patterns": ["/watch", "/video", "/embed"],
            "thumbnail_selector": "a:has(img)",
            "play_button_selectors": ["video", ".play-button"],
            "exclude_patterns": ["*ad*", "*sponsor*"]
        },
        "youtube.com": {
            "video_link_selector": "a#video-title, ytd-thumbnail a",
            "video_link_patterns": ["/watch?v="],
            "play_button_selectors": [".ytp-play-button"],
            "exclude_patterns": ["/shorts/", "*ad*"]
        }
    }
}
```

### Adding a New Site Profile:
1. Visit the site, inspect video link elements (F12)
2. Note the CSS selector that matches video links
3. Add a new profile key matching the domain
4. Set `video_link_selector` and optionally `play_button_selectors`

The tool matches the current page URL against profile keys using substring matching.

---

## Troubleshooting

### "IDM extension not loaded"
- Check `idm_extension_path` in Settings
- The path should point to the version folder, e.g.:
  `C:\Users\you\AppData\Local\Google\Chrome\User Data\Default\Extensions\ngpampappnmepgilojfohadhhmbhlaek\6.42.3_0\`
- Make sure the folder contains a `manifest.json` file
- Extensions require **headed mode** (not headless) — this is already configured

### "IDM panel not detected"
- Run Calibration first (🔧 button)
- Increase `timeout_idm_panel` in Settings (try 15000ms)
- Make sure IDM is running (check system tray)
- Video must actually start playing for IDM to detect it
- Some sites need specific play button clicks — check/update site profile

### "Video playback not triggered"
- The site may use an unusual player
- Check the log for which play strategies were tried
- Add a site-specific `play_button_selectors` entry in the site profile
- Open Chrome DevTools → inspect the play button → get its CSS selector

### "No video links found"
- The page may use JavaScript-rendered links (SPA)
- Wait longer for page load: increase `timeout_page_load`
- Add a site-specific `video_link_selector` in the site profile
- Check that `exclude_patterns` isn't filtering valid links

### "IDM shows dialog popup"
- You haven't configured IDM silent mode. See [Prerequisites](#prerequisites)
- In IDM → Options → Downloads → UNCHECK "Show start download dialog"

### "Downloads go to wrong folder"
- Configure in BOTH places:
  1. This tool's Settings/config.json → `download_dir`
  2. IDM → Options → Save To → Videos category path
- The IDM setting is what actually controls where files are saved

### "Playwright error / browser won't launch"
```powershell
# Reinstall Playwright browsers
python -m playwright install chromium
```

### "Network fallback: no video URLs captured"
- Some sites use encrypted/DRM video streams that don't expose direct URLs
- The primary IDM panel method is the only way for these sites
- Make sure IDM extension is properly loaded

---

## Design Decisions & Context

This section preserves the full context of design discussions for future debugging.

### Why Playwright + IDM Extension (not just IDM CLI)?
- **IDM CLI limitations**: `IDMan.exe /d URL` doesn't support cookies, auth headers, or session tokens. Many video sites require these.
- **IDM extension advantage**: It operates within the browser session, so it has full access to cookies, headers, and DRM decryption. It sees the actual video stream URL that the browser is loading.
- **Trade-off**: More complex (need to automate UI), but handles 95%+ of sites vs ~30% for CLI-only.

### Why Calibration Mode (not hardcoded selectors)?
- IDM's extension DOM is **proprietary and undocumented**. No public documentation exists for its injected elements.
- Selectors may change between IDM versions.
- Calibration via DOM diff is version-agnostic — it discovers whatever the current version injects.

### Why Sequential (not parallel)?
- User preference — simpler and less resource-intensive
- Avoids IDM queue management complexity
- Easier to debug when things go wrong

### Why AdGuard AdBlocker?
- Pages with videos often have ads/popups
- Ad links can look like video links (same `<a>` with `<img>` pattern)
- AdGuard filters ad elements from the DOM before the discoverer scans it
- Prevents popup windows from interfering with automation

### Why Headed Mode?
- Chrome extensions **require** headed mode in Playwright — they don't load in headless
- Benefit: User can watch the automation happen and intervene if needed

### Why Tkinter (not Electron/PyQt)?
- **Zero extra dependencies** — built into Python
- Lightweight — no 100MB+ framework download
- Sufficient for URL input + log display + settings
- Cross-platform (though this tool is Windows-targeted due to IDM)

### Why Persistent Context (not regular browser launch)?
- Playwright's `launch_persistent_context()` is required for loading Chrome extensions
- Also preserves cookies/state between runs (useful for sites that remember preferences)

---

## Known Risks & Mitigations

### Risk 1: IDM Panel DOM Selectors Unknown
**Problem**: IDM extension's injected DOM structure is proprietary.
**Mitigation**: Calibration mode uses DOM diff (before/after video play) to discover newly injected elements. Auto-detects IDM panel by matching patterns: resolution text (`720p`, `1080p`), file sizes (`MB`/`GB`), "download" keywords in class/ID.
**If it fails**: Manual inspection of `idm_dom_dump.html` + set selectors in config.json manually.

### Risk 2: IDM Shows Native Windows Dialog
**Problem**: Playwright cannot interact with OS-level dialogs.
**Mitigation**: IDM has built-in silent mode (Options → Downloads → uncheck "Show start download dialog"). With this configured, no dialog appears.
**If forgotten**: Tool shows first-run setup instructions reminding user to configure this.

### Risk 3: Video Must Autoplay for IDM to Detect
**Problem**: Many sites don't autoplay videos.
**Mitigation**: `player.py` implements 5 strategies tried in sequence:
1. `video.play()` via JavaScript (with muted to bypass autoplay policy)
2. Click `<video>` element directly
3. Click common play button selectors (site-specific + generic)
4. Click center of video container
5. Find and click overlay buttons positioned over the video
**Configurable**: Per-site play button selectors in site profiles.

### Risk 4: Different Sites Have Different Structures
**Problem**: No single CSS selector works everywhere.
**Mitigation**: Site profiles system in config.json. Each profile defines selectors for video links, play buttons, and exclusion patterns. Default profile uses generic heuristics. Users add profiles without code changes.
**Learning approach**: Tool logs which selectors worked/failed so user can iteratively build profiles.

---

## How Each Module Works (for debugging)

### `app.py` — GUI & Threading
- Tkinter runs on main thread
- Download/calibration run in background threads using `asyncio.new_event_loop()`
- Logging is thread-safe via `queue.Queue` (background → queue → main thread polls every 100ms)
- `_poll_log_queue()` runs every 100ms to update the log text widget

### `browser.py` — Browser Launch
- Uses `playwright.chromium.launch_persistent_context()`
- Extensions loaded via Chrome args: `--load-extension=path1,path2` and `--disable-extensions-except=path1,path2`
- `ignore_default_args=["--disable-extensions"]` prevents Playwright from disabling extensions
- Must be headed (`headless=False`)
- User data dir: uses `chrome_user_data_dir` from config, or creates temp dir

### `discoverer.py` — Link Discovery
- Three strategies combined: CSS selector, URL pattern matching, thumbnail proximity
- Filters out excluded patterns (ads) using fnmatch
- Filters out non-video URLs (login, signup, images, scripts)
- Filters external domain links (likely ads) unless they're known video hosts
- Returns deduplicated sorted list of absolute URLs

### `player.py` — Playback Trigger
- Strategy order: JS play() → click selectors → click video center → overlay detection
- `video.muted = true` before play() to bypass browser autoplay restrictions
- Verifies play worked by checking `!video.paused && readyState >= 2`
- Falls through all strategies gracefully (returns False if none work)

### `calibration.py` — DOM Diff
- `_take_dom_snapshot()`: Evaluates JS to capture all elements with tag, id, class, text, position, and a unique path
- `_compute_diff()`: Set difference on element paths (before vs after)
- `_identify_idm_components()`: Heuristics on new elements — resolution regex, file size regex, download keywords, idm in class/id
- `_check_iframes()`: If no diff in main frame, checks all iframes for IDM elements
- `_dump_page_for_inspection()`: Saves full HTML to `idm_dom_dump.html` for manual debugging

### `idm_interactor.py` — Panel Interaction
- `_wait_for_idm_panel()`: First tries calibrated selector, then dynamic detection (polls every 500ms for IDM-characteristic elements)
- `_select_highest_resolution()`: Finds all elements with resolution text, sorts by numeric value (highest first), clicks via coordinates
- `_click_download_button()`: First tries calibrated selector, then finds any clickable element with "download" text
- Resolution parsing: regex `(\d{3,4})p` on element textContent

### `network_monitor.py` — Fallback
- Attaches to `page.on("response")` event
- Checks `content-type` header for `video/` prefix
- Also checks URL patterns (`.mp4`, `videoplayback`, `itag=`)
- `get_best_video_url()`: Sorts captured URLs by resolution (highest) then file size (largest)
- `download_with_idm_cli()`: Invokes `IDMan.exe /n /d URL /p path /f filename`
- `/n` flag = silent mode (no questions asked)

### `orchestrator.py` — Main Loop
- If pagination enabled: wraps per-page processing in a page loop
- Per page: discover links → download all → navigate to next page via paginator
- Per video: new tab → network monitor start → navigate → wait for video → play → wait for IDM → interact → fallback → close tab
- `request_stop()`: Sets flag checked between videos AND between pages (graceful stop)
- Generates filenames from URL path + resolution + content type
- Reports summary at end (pages processed, downloaded/failed/skipped counts)

### `paginator.py` — Page Navigation
- `navigate_to_page(page, url, target)`: Finds page number link by matching element text content to target number, clicks it
- `_get_content_fingerprint()`: Captures page title + first 20 link hrefs + body text length to detect page changes
- `get_current_page()`: Detects active page by looking for `active`/`current`/`selected` class, `aria-current`, or non-link elements (span/strong) in pagination container
- `navigate_to_start_page()`: If start > 1, tries direct click first, then sequential navigation
- `_get_selector()`: Checks site profile for `page_number_selector`, falls back to global pagination config
- Also checks parent `<li>` elements (some pagination wraps links in list items)

---

## Development Notes

### Testing Without IDM (development machine)
This project was developed on a work machine that does NOT have IDM installed.
The code was written, structured, and committed here, then pushed to GitHub to be
cloned and run on the home machine which has IDM + Chrome + IDM extension.

These components work without IDM installed:
- ✅ Tkinter GUI launches
- ✅ Playwright opens Chrome (without extensions)
- ✅ Video link discovery works on real pages
- ✅ Play button trigger strategies work
- ✅ Network interception captures video URLs
- ✅ Config loading/saving
- ✅ Pagination navigation (clicking page numbers)

These require the home machine with IDM:
- ❌ IDM extension loading in browser
- ❌ Calibration mode (needs real IDM panel)
- ❌ IDM panel interaction
- ❌ Actual file downloads
- ❌ End-to-end full flow

### First Run on Home Machine:
1. Install dependencies: `pip install -r requirements.txt`
2. Install Playwright: `python -m playwright install chromium`
3. Configure IDM for silent downloads (see Prerequisites)
4. Run `python app.py`
5. Click Settings → verify/set IDM extension path
6. Click **Calibrate IDM** with any video page URL
7. If calibration succeeds → you're ready to use Start Download
8. If calibration fails → check log, inspect `idm_dom_dump.html`, set selectors manually

### Adding Support for a New Site:
1. Visit the site, open DevTools (F12)
2. Identify CSS selector for video links (right-click video title/thumbnail → Inspect)
3. Add to `config.json` under `site_profiles`:
```json
"newsite.com": {
    "video_link_selector": "your-css-selector-here",
    "video_link_patterns": ["/watch/", "/v/"],
    "play_button_selectors": [".site-specific-play-btn"],
    "exclude_patterns": ["*ad*"]
}
```
4. Test with a small page first

---

## License
Personal use tool. Not intended for distribution or commercial use.
IDM is proprietary software — ensure you have a valid IDM license.

---

## Original Discussion Context (for future debugging)

This section preserves the full requirements discussion in case the project needs
debugging or modification in a future session on a different machine.

### Requirements Summary
- **Goal**: Go to any video website page that lists multiple videos, automatically
  click each one, and use IDM's browser extension to download at highest resolution.
- **Target sites**: YouTube, Streamtape, and any site with embedded videos that IDM
  can detect. Not limited to one site.
- **IDM interaction**: Primarily via IDM's Chrome extension panel (not CLI), because
  the extension handles cookies/headers/DRM natively within the browser session.
- **Authentication**: No login needed — all target content is public.
- **Page navigation pattern**: Clicking a video opens in a new tab → download → close tab.
- **Concurrency**: Sequential (one video at a time).
- **Pagination**: Optional. When enabled, processes page-by-page (download all on
  page N, click page N+1, repeat). User configures start/end page and CSS selector
  for page number links.
- **Ad filtering**: AdGuard AdBlocker extension loaded alongside IDM to prevent
  ads from being mistakenly identified as video links.
- **UI**: Tkinter desktop GUI (lightweight, built into Python, no extra deps).
- **Download location**: Configurable in both the tool's config AND IDM's settings
  (IDM's setting is what actually controls where files land).

### Key Technical Decisions Made During Discussion
1. **Playwright + real Chrome** (not Selenium) — better extension support, modern API
2. **IDM extension panel as primary** — handles 95%+ of sites vs 30% for CLI-only
3. **Network interception as fallback** — captures video URLs for IDM CLI when panel fails
4. **Calibration mode** — DOM diff approach because IDM's panel selectors are proprietary
5. **IDM silent mode** — eliminates need for pywinauto/OS dialog automation
6. **Multi-strategy video play trigger** — 5 strategies for different player implementations
7. **Site profiles** — JSON-based per-site config without code changes
8. **Pagination via page number click** — user configures start/end page in UI
9. **AdGuard** (not uBlock Origin) — user's preferred ad blocker
10. **Headed mode required** — Chrome extensions don't load in headless Playwright

### What Was NOT Built (out of scope)
- No login/authentication handling
- No parallel downloads
- No video format conversion
- No playlist expansion (YouTube playlists, etc.)
- No CLI mode (GUI only)
- No auto-detection of IDM panel without calibration first
