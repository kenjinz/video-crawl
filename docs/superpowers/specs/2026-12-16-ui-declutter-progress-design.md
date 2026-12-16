# Download page declutter and per-video progress

Date: 2026-12-16 · Branch: `feature/ui-declutter-progress`

## Intent

The Download page feels cramped: the optional site sign-in takes a full row
plus a permanent ~60-word hint and multi-sentence notes, and the Progress card
shows only one status line while the real progress (which video, how far)
is buried in the Activity log. The user wants a calmer page and a progress
view that shows, per listing page, which videos downloaded, the current
video's percentage, and how many of each page's videos are done, with pages
collapsible because a run can span many pages.

## Goals

- Sign-in becomes one compact row beside the URL; the long explanations go.
- The Progress card lists videos grouped by listing page: title, state,
  and a percentage bar for the active video; each page header shows
  `done/total` and can be collapsed.
- The Activity log stays, but loses the lines the new view now shows.

## Non-goals

- No change to what gets downloaded, retries, checkpoints, sign-in behaviour
  or the sign-in window itself.
- No new settings; no persistence of the progress list across app restarts.
- No redesign of the Settings or Activity pages beyond the log trimming.

## Anti-goals

- Progress must not be parsed out of log text (a video title could imitate a
  log line; the code already guards against this for stages).
- The progress view must never show a signed/tokenized URL.
- The window must not grow because of long titles or many pages.

## Approaches considered

Sign-in placement (user picked **A**):
- **A. Compact row beside the URL** — checkbox + small "Sign in…" link,
  explanation in tooltips. Chosen: reuse is per-origin of the URL in the
  field, so it stays next to it.
- B. Collapsed "Advanced" expander under Source — cleaner but an extra click
  on every sign-in site.
- C. Settings page — cleanest, but detaches the toggle from the URL it
  applies to.

Progress source:
- **Structured progress events from the engine** (chosen) — both
  orchestrators already know each card's `page`, `position` and `text`
  before downloading, and every download goes through yt-dlp, which reports
  a percentage.
- Parsing log lines — rejected (anti-goal above).

## Design

### 1. Sign-in row (Source card)

```
URL      [ https://example.com/videos/            ▾ ]
         [✓] Use saved sign-in               Sign in…
Save to  [ C:\Downloads\Videos                   📁 ]
```

- The row has no form label; it sits under the URL field (form row with an
  empty label, aligned with the fields).
- Checkbox text is just "Use saved sign-in"; the origin moves into its
  tooltip ("Reuse the app's saved sign-in for example.com").
- "Sign in" becomes a `HyperlinkButton`-style text link "Sign in…" with a
  tooltip carrying one short sentence: "Opens the app's own browser window
  (never your everyday browser). Close it when done."
- `SIGN_IN_HINT_TEXT` and the `sign_in_hint` label are removed.
- `sign_in_note` stays as a single caption line, hidden when empty, with
  shorter texts:
  - window open: "Sign-in window open for {origin} — close it when done."
  - window closed: "Sign-in window closed for {origin}. Tick Use saved
    sign-in to reuse it." — no claim that the sign-in worked. The caveat
    (the app cannot verify sign-in; sites expire sessions, sign in again if
    asked) moves into the checkbox tooltip.
  - retained (unticked): no note (cleared).
  - failure text: one line, same shape.
- Enable/disable rules, signals and tab order stay as they are.

### 2. Progress card

```
Progress                                         [ Stop ]
Page 3 of 5 · 19 of 31 downloaded
┌──────────────────────────────────────────────────────┐
│ ▸ Page 1   12/12 ✓                                    │
│ ▾ Page 2   11/12 · 1 failed                           │
│    ✓ Episode 212 — Some title                          │
│    ✗ Episode 213 — Another title                       │
│ ▾ Page 3    3/7                                       │
│    ✓ Episode 214 — Some title                          │
│    ◐ Episode 215 — Another title   ███████░░░  68%     │
│    ○ Episode 216 — …                                   │
└──────────────────────────────────────────────────────┘
Downloaded 19 video(s).                (existing result line)
```

- Status line: range mode "Page n of m · x of y downloaded"; title mode
  "x of y downloaded". Before any video is known it shows the existing stage
  texts (Searching for title…, Working on page…), with the existing
  indeterminate bar. The indeterminate bar hides once the first page group
  appears.
- The list sits in a scroll area that takes the page's remaining height
  (replacing the page's bottom stretch), so many pages scroll instead of
  growing the window. The scroll area has a minimum of about 4 rows, which
  feeds into `_apply_window_metrics`; the removed sign-in hint frees roughly
  that much, so the minimum window height stays about the same (builder's
  call by the author: a usable list beats an unchanged pixel minimum).
- Page group header: chevron, "Page n", `done/total`, and when non-zero
  "· k failed", "· k stopped", "· k watched skipped". Clicking the header
  toggles it.
- Rows: state icon + title (single line, elided, full title in tooltip).
  The active row also shows a determinate progress bar and `NN%`.
  States: queued ○, active ◐, done ✓, failed ✗, skipped (stopped) –.
- Collapse rules: the page being worked on is expanded; a page collapses
  itself when all its videos finished with no failures; a page with a
  failure stays expanded. Once the user toggles a page by hand, automatic
  collapsing leaves that page alone.
- The list clears when a new run starts and otherwise stays after the run
  ends, so the user can review it.
- Title mode: once the marker is found, all to-download cards are known;
  groups are created at once from each card's `page`. Range mode: a group
  is added when its page is read (later pages are unknown until reached).
- Watched videos are not rows; they appear only as the header count.
  Duplicate cards already seen on earlier pages are not shown at all.

### 3. Progress events (engine → UI)

- A new optional `on_progress` callback (default no-op) on `PageRangeRun`
  / `MarkerRangeDownloader` (whose existing `progress` counters property
  stays as it is), passed down to `VideoResolver` and
  `YtDlpDownloader`. It receives small dicts:
  - `{"kind": "page", "page": n, "pages_total": m|None, "videos":
    [{"id": (page, position), "title": card.text}], "watched": k}`
  - `{"kind": "video", "id": (page, position), "state":
    "active"|"done"|"failed"|"skipped"}`
  - `{"kind": "percent", "id": (page, position), "percent": float}`
- IDs are `(page, position)`, never URLs, so nothing tokenized reaches the
  UI.
- The downloader's progress hook reports percent on every whole-percent
  change (not every hook call). The resolver tags it with the active card id.
  When yt-dlp downloads video and audio separately the bar runs twice; that
  is accepted.
- `WorkerBridge` gets `progress = Signal(int, object)` (run_id, event); the
  window drops events for a run that is not the current one, like the other
  signals.
- Pure state (groups, counts, collapse decisions, status text) lives in
  `ui/logic.py` as a testable model; the widget only renders it.

### 4. Log trimming

Removed from the GUI's log (the view shows them): the per-10% yt-dlp lines
and "Waiting Xs before next video...". They are skipped only when an
`on_progress` callback is given, so the CLI (`series_downloader.py`), which
has no progress view, keeps logging them. No user-facing setting. Everything else stays, including the
`--- Video i/n ---` and `Marker matched:` lines that `stage_from_log` relies
on, all problem lines, and the final summary.

## Constraints

- PySide6 + qfluentwidgets, as today. Window minimum size unchanged.
- Signed runs: no URLs in events (see IDs above).
- Existing tests in `tests/test_app_ui.py` / `tests/test_ui_logic.py` that
  assert old sign-in texts get updated, not deleted; new behaviour gets
  tests. Checks run offscreen.
- `scripts/render_ui.py` gains a render state with a sample progress list
  for visual review.

## Left to the builder

- Exact widget composition (custom widget vs. tree view) for the list, as
  long as it meets the behaviour above.
- Percent throttling details and icon choice (Fluent icons preferred).
- Wording polish of the shortened notes, keeping them one line.
