# PySide6 + Fluent UI — manual visible checks

Run these only in the **owner-approved final phase**, after the automated
checks (`pytest`, the render PNG review, and the build) are green. They need a
real window, a real title bar/Mica, real folder pickers, or a live
crawl/download, so they cannot run silently.

Steps that crawl a real site or download real files are marked
**(owner live-run approval)** and must not be performed without that explicit
approval. Nothing here asks you to remove, delete or relocate your real
browser or Chrome profile.

Launch the app normally (`python app.py`, or the built
`dist\VideoAutoDownloader\VideoAutoDownloader.exe`) and work through each item.
Each item lists the steps and the expected result. Record a pass/fail for each
against AC 42.

## AC 42 checklist

### 1. Real window with Fluent title bar and Mica (Windows 11)
1. Launch the app on Windows 11.
2. Look at the title bar and the window background.
- **Expected:** the window uses the Fluent title bar (no classic Windows caption
  buttons over a plain frame), and Mica (a translucent, blurred desktop tint) is
  visible behind the left navigation rail and the page surface.

### 2. Theme follows the system light/dark setting
1. With the app open and its window **kept open the whole time**, switch Windows
   between light and dark mode (Settings → Personalization → Colors → Choose your
   mode).
2. Watch the open window change as the system setting changes; do **not** close
   or restart it.
- **Expected:** the already-open window re-applies the theme in place — the rail,
  cards, text and icons switch from light to dark and back while the window stays
  open. A window that only changes after a restart is a failure.

### 3. Real folder pickers
1. On the Download page, click the folder button next to **Save to**.
2. Pick a folder, then repeat for **Settings → Chrome user data directory** and
   **Settings → AdGuard extension path**.
- **Expected:** each opens the native folder picker with the right title, fills
   its field, and saves the Download page's **Save to** immediately (Settings
   fields save on pick too). Cancelling leaves the field unchanged.

### 4. The ✕ on a history entry
1. Open the URL dropdown and hover a saved entry.
2. Click its ✕.
- **Expected:** that entry is removed from the dropdown and from
  `config.json`'s `url_history`. If it was the URL currently in the field, the
  field, title and checkpoint tag clear; the saved checkpoint for that URL is
  kept.

### 5. Keyboard tab order across the Download page
1. Focus the URL field and press Tab repeatedly.
- **Expected:** focus moves in the visual order — URL (including its dropdown
  arrow) → Save to → folder button → mode switch options → the mode's fields
  (title, or From/To) → action button — in both modes, and wraps; no control is
  skipped.

### 6. InfoBar and failure MessageBox look
- **InfoBar (deterministic, no live run, no network):** with the browser already
  provisioned, confirm the error InfoBar by emitting a recognised problem line
  through an owner-approved troubleshooting launch. From the repo root in
  PowerShell:

  ```powershell
  .\venv\Scripts\python.exe -c "import sys; from PySide6.QtWidgets import QApplication; import app; a=QApplication(sys.argv); w=app.MainWindow(); w.show(); w.log('ERROR: troubleshooting check'); sys.exit(a.exec())"
  ```

  `w.log('ERROR: …')` is a stub that logs a line starting with `ERROR: `, the
  same class of line a real failure logs, so the problem InfoBar is shown without
  any page navigation, network interruption or live crawl.
  **Expected:** an error InfoBar appears at the top of the window, themed and
  closable, and closes when its ✕ is clicked (close the window to exit).
- **Failure MessageBox (owner live-run approval):** run **Up to title** against a
  URL with a known title, and arrange for at least one video to fail after its
  retries. **Expected:** a modal Fluent MessageBox titled "Video downloads
  failed" appears with the failed titles and reasons. Click its **OK** button to
  dismiss it and confirm the app returns to normal. (This box is intentionally
  modal; dismissing it with OK is the expected flow, not a defect.)

### 7. First-run setup window, success and failure, in isolation
Use an **isolated temporary app-data directory** so your real browser and Chrome
profile are untouched, and a **fresh directory for the success case and a fresh
temporary file for the failure case** below. In PowerShell, before launching:

```powershell
# Success case (one fresh directory):
$env:LOCALAPPDATA = "$env:TEMP\idm-visible-setup-ok"
$env:PLAYWRIGHT_BROWSERS_PATH = "$env:LOCALAPPDATA\VideoAutoDownloader\browsers"
```

Launch the app from the same PowerShell window.
- **Success path:** with the fresh directory empty, the app shows a small setup
  window that starts at "Starting…" and updates with live progress while
  Chromium downloads into the temp directory; when it finishes the window closes
  and the main window opens. No files are written to your real app-data folder.

Then use a **different** fresh location for the failure case. Point the app-data
target at an **isolated temporary file** (not a directory) and launch again:

```powershell
New-Item -ItemType File -Path "$env:TEMP\idm-visible-setup-fail-target" -Force | Out-Null
$env:LOCALAPPDATA = "$env:TEMP\idm-visible-setup-fail-target"
$env:PLAYWRIGHT_BROWSERS_PATH = "$env:LOCALAPPDATA\VideoAutoDownloader\browsers"
```

- **Failure path:** the splash window appears first, then the guarded setup path
  tries to create the app-data directory under the temporary file and fails. That
  failure is reported through the modal "Setup failed" box — no network
  interruption and no browser download.
  **Expected:** the setup window is already visible, then a modal "Setup failed"
  box appears with the actionable message; clicking OK (or closing the box) exits
  the app with a non-zero status. The main window does not open.

Afterwards, close the app, clear `$env:LOCALAPPDATA` and
`$env:PLAYWRIGHT_BROWSERS_PATH` (or start a fresh shell), and remove the temp
directory and file if you wish.

### 8. A real title run and a real 1–1 page-range run (owner live-run approval)
1. On an owner-chosen URL: run **Up to title** with a title that matches a known
   video, then run **Page range** From 1 To 1.
- **Expected:** the title run downloads up to (but not including) the matched
  video and saves its checkpoint; the 1–1 range run downloads just that page.
  Both report sensible result lines and stay within the site's terms. This step
  requires the owner's explicit authorisation.

### 9. The built exe launched normally
1. Double-click `dist\VideoAutoDownloader\VideoAutoDownloader.exe` (no
   `--selftest`).
- **Expected:** the app opens normally, provisioning and downloads behave as in
  source mode, and the window shows the same Fluent UI.
