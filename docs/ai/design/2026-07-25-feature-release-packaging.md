---
phase: design
title: System Design & Architecture
description: Define the technical architecture, components, and data models
---

# System Design & Architecture

> Feature: **release-packaging** · Branch `feature-release-packaging`
> Requirements: `docs/ai/requirements/2026-07-25-feature-release-packaging.md`
> Design is organized as a shared **Architecture Overview** + one section per
> work part (A–D), mirroring the requirements structure.

## Locked decisions carried into design

From requirements Q&A + Phase-3 research (see Design Decisions for sources):

- **ffmpeg:** bundled via **`imageio-ffmpeg`** (`get_ffmpeg_exe()` → yt-dlp
  `ffmpeg_location`). Consequence: the **only** first-run network fetch is
  **Chromium**. ffmpeg ships inside the build.
- **Exe layout:** **one-folder, distributed as a `.zip`** (AV-friendly, fast
  start).
- **License:** MIT, `Copyright (c) 2026 kenjinz`.
- **Single shared Chromium** serves both `browser.py` and crawl4ai via
  `PLAYWRIGHT_BROWSERS_PATH`, which **must be set before Playwright/crawl4ai are
  imported**.

## Architecture Overview

```mermaid
graph TD
    subgraph "Release build (one-folder .zip, unsigned)"
      EXE["VideoAutoDownloader.exe<br/>(PyInstaller one-folder)"]
      FF["imageio-ffmpeg<br/>(ffmpeg baked in)"]
      YTDLP["yt-dlp (pinned)"]
      PWDRV["Playwright driver<br/>(no browsers)"]
    end

    EXE -->|"1. main() entry"| BOOT["bootstrap.py<br/>(NEW, runs first)"]
    BOOT -->|"set env BEFORE import"| ENV["PLAYWRIGHT_BROWSERS_PATH<br/>= %LOCALAPPDATA%/VideoAutoDownloader/browsers"]
    BOOT -->|"detect + fetch if missing"| CHROMIUM["Chromium<br/>(first-run download)"]
    BOOT -->|"get_ffmpeg_exe()"| FF
    BOOT -->|"best-effort self-update"| YTDLP
    BOOT -->|"then construct"| APP["App() (app.py)<br/>existing GUI"]

    APP --> BROWSER["browser.py<br/>chromium.launch_persistent_context"]
    APP --> CRAWL["analyzer/crawl.py<br/>crawl4ai AsyncWebCrawler"]
    BROWSER --> CHROMIUM
    CRAWL --> CHROMIUM
    APP --> DL["downloader.py<br/>yt-dlp + ffmpeg_location"]
    DL --> YTDLP
    DL --> FF

    subgraph "CI (Part D)"
      TAG["git tag v*.*.*"] --> GHA["GitHub Actions<br/>windows-latest"]
      GHA --> BUILD["PyInstaller build (Part C)"]
      BUILD --> SMOKE["--selftest smoke check"]
      SMOKE --> REL["GitHub Release<br/>+ .zip + .sha256"]
    end
```

**Core structural change:** a new `bootstrap.py` becomes the *true* entry point.
`app.py:main()` calls `bootstrap.ensure_runtime()` **before** it constructs
`App()` (which imports `browser`/`orchestrator`/`marker_range`, transitively
Playwright + crawl4ai). This ordering is the linchpin — the research confirmed
`PLAYWRIGHT_BROWSERS_PATH` is read once at Playwright import and ignored if set
later.

**Technology choices:** PyInstaller (one-folder), `imageio-ffmpeg` (new dep),
Playwright driver in-process install for frozen runtime, GitHub Actions +
default `GITHUB_TOKEN`. No new services, no persistence beyond the per-user data
dir and existing `config.json`.

---

## Part A — OSS / legal hygiene (design)

Part A has **no architectural surface** — it is content + a data-defaults audit.
The "design" is therefore a precise change list and the scrub methodology.

### Components / changes

1. **`LICENSE`** (new, repo root): standard MIT text, `Copyright (c) 2026
   kenjinz`. No code depends on it.
2. **`README.md`** (edit): add a **"Legal / Responsible use"** section with the
   disclaimer (general-purpose tool; user is solely responsible for complying
   with source sites' ToS and copyright; provided "as is", no warranty — aligns
   with MIT).
3. **`config.py` `DEFAULT_CONFIG`** (audit + edit): ensure shipped defaults carry
   **no** personal identifiers — `download_dir` empty, `url_history` empty (or
   absent), and any `site_profiles` keyed by **placeholder** hostnames only, with
   structurally-valid selectors so the app still launches and auto-profile still
   works.
4. **In-app disclaimer surface** (small edit): one unobtrusive line (log on first
   run, or an About/footer label) pointing to the README/LICENSE. Reuses the
   existing `_check_first_run()` / log mechanism — no new dialog required for v1.

### Scrub methodology (data-flow, not architecture)

- **Source of truth for "what to scrub":** the real site hostname(s). These live
  only in **git-ignored local files** (`config.json`, `web-structure.md`,
  `docs/sites/*`) per the existing `.gitignore`, but must be **verified absent**
  from *tracked, shippable* files.
- **Method:** a scoped `grep` over tracked files excluding the git-ignored set;
  any hit in a shippable file is replaced with a neutral placeholder
  (`example-site.com` / `some-page.com`, matching README's existing style).
- **Fail condition:** the grep must return **zero** hits in shippable files
  before Part A is done (this is the Part A success criterion).

### Design decisions (Part A)

- **MIT over Apache/GPL:** smallest, most permissive, standard for a solo tool;
  its as-is/no-warranty clause complements the "users responsible" stance.
- **Disclaimer in README + one in-app line, not a click-through EULA:** the
  requirements name a click-through EULA as a non-goal; keep friction minimal.
- **Placeholders must stay valid selectors:** scrubbing changes *names/values*,
  never discovery *behavior* — existing tests must still pass (regression guard).

### Non-functional (Part A)

- **Security/privacy:** no personal site names, paths, or history in any tracked
  shippable file or generated default config.
- **Reliability:** zero behavior change — the existing test suite is the guard.

### Open questions (Part A)

- **None.** License (MIT) and holder (`kenjinz`) are resolved; the exact
  placeholder hostname string is an implementation detail chosen during the scrub.

---

## Part B — First-run bootstrap (design)

### Component: `bootstrap.py` (new, repo root)

A dependency-light module (stdlib + `imageio_ffmpeg` + the Playwright driver
helper only). It exposes **pure path/detection functions** (unit-testable
without network) separated from **fetch functions** (mocked in tests).

```python
# --- path resolution (pure, testable) ---
def is_frozen() -> bool:
    """getattr(sys, 'frozen', False) — True under PyInstaller."""

def app_data_dir() -> Path:
    """%LOCALAPPDATA%/VideoAutoDownloader (frozen) — always writable.
    From source (dev), returns the same dir so behavior is uniform, unless
    PLAYWRIGHT_BROWSERS_PATH is already set (respect an existing dev setup)."""

def browsers_dir() -> Path:   # app_data_dir()/"browsers"
def tools_dir() -> Path:      # app_data_dir()/"tools"  (reserved / future)

# --- environment (MUST run before Playwright/crawl4ai import) ---
def set_browser_env() -> None:
    """os.environ['PLAYWRIGHT_BROWSERS_PATH'] = str(browsers_dir()).
    Idempotent. Called at the very top of main(), before importing App."""

# --- detection (pure, testable) ---
def chromium_present() -> bool:
    """Validate, don't just exist-check: glob browsers_dir() for
    'chromium-*/chrome-win/chrome.exe' (or headless_shell) and confirm the
    binary file exists and is non-empty. Handles partial/corrupt downloads."""

def ffmpeg_path() -> str:
    """imageio_ffmpeg.get_ffmpeg_exe() — absolute path to the bundled binary.
    No download; the binary ships in the build."""

# --- fetch (side-effecting, mocked in tests) ---
def install_chromium(progress=None) -> None:
    """Frozen path: locate the bundled driver via
    playwright._impl._driver.compute_driver_executable() and subprocess
    '<driver> install chromium' with PLAYWRIGHT_BROWSERS_PATH set.
    Streams driver stdout to `progress` for the GUI log.
    Raises BootstrapError with an actionable message on failure."""

def update_ytdlp(progress=None) -> None:
    """Best-effort: yt-dlp self-update (pip/self mechanism). Non-fatal —
    swallow+log network errors, keep the pinned baseline."""

# --- orchestration (called once from main()) ---
def ensure_runtime(progress=None) -> None:
    """1. set_browser_env()
       2. if not chromium_present(): install_chromium(progress)   # ONLY download
       3. update_ytdlp(progress)                                  # non-fatal
       ffmpeg needs no step — it's bundled; downloader.py reads ffmpeg_path().
       Raises BootstrapError (halt before UI download flow) only for the
       hard requirement: a usable Chromium."""

class BootstrapError(Exception):
    """Carries a user-facing, dependency-named remediation message."""
```

### Integration points

- **`app.py:main()`** — becomes:
  ```python
  def main():
      import bootstrap
      bootstrap.set_browser_env()          # BEFORE importing App (Playwright)
      # show a minimal Tk progress window, run ensure_runtime(progress=log),
      # on BootstrapError show the message and exit; else:
      from app import App                  # or construct after env is set
      App().run()
  ```
  Concretely: split the Playwright-touching imports so `set_browser_env()`
  provably runs first. `App`'s module-level imports (`browser`,
  `orchestrator`, `marker_range`) transitively import Playwright, so either
  (a) call `set_browser_env()` at the top of the `if __name__` block before
  those imports resolve, or (b) move them to lazy/function-local imports. Design
  choice: **(a)** — set env in `main()` before the `from app import App` line;
  keep `bootstrap` import-clean (no Playwright import).
- **`downloader.py`** — `_build_opts()` gains
  `opts["ffmpeg_location"] = bootstrap.ffmpeg_path()` so yt-dlp always finds the
  bundled ffmpeg (removes the current "install ffmpeg / change format to best"
  failure mode). Guarded: only set when the path exists.
- **`browser.py` / `analyzer/crawl.py`** — **unchanged**. They pick up the
  shared Chromium purely via the pre-set env var.

### `--selftest` flag (shared with Parts C/D)

`app.py` grows a `--selftest` argument: run `set_browser_env()`, assert
`ffmpeg_path()` exists, assert the Playwright driver is importable/locatable,
verify `import yt_dlp` and `import crawl4ai` succeed, print `SELFTEST OK`, exit 0
(nonzero on any failure). **No network, no real download, no live site.** This is
the CI gate (Part D) that proves the frozen bundle collected everything, without
a downloader hitting real sites in CI.

### Data / state

- **Per-user data dir:** `%LOCALAPPDATA%/VideoAutoDownloader/` — `browsers/`
  (Chromium, via `PLAYWRIGHT_BROWSERS_PATH`), `tools/` (reserved). No new config
  schema; existing `config.json` unchanged.
- **Idempotency:** `chromium_present()` gates the only download, so second launch
  performs no network fetch.

### Sequence (first run, frozen)

```mermaid
sequenceDiagram
    participant U as User
    participant M as main()
    participant B as bootstrap
    participant P as Playwright driver
    participant A as App/GUI
    U->>M: launch exe
    M->>B: set_browser_env()  (env before import)
    M->>B: ensure_runtime(progress)
    B->>B: chromium_present()? no
    B->>P: <driver> install chromium  (stream progress)
    P-->>B: done (or BootstrapError)
    B->>B: update_ytdlp()  (non-fatal)
    B-->>M: ok
    M->>A: from app import App; App().run()
    A->>A: downloads work (Chromium + bundled ffmpeg)
```

### Design decisions (Part B)

- **D-B1 — Bundled ffmpeg (`imageio-ffmpeg`), not a runtime zip fetch.**
  Chosen for reliability: eliminates a second point of first-run failure. Cost:
  ~+60 MB build and ffmpeg-only (no ffprobe). yt-dlp's merge path needs ffmpeg;
  ffprobe is optional for our formats. If a future format needs ffprobe, revisit.
- **D-B2 — In-process driver subprocess for Chromium (frozen).** A frozen exe
  can't `python -m playwright install`; `compute_driver_executable()` locates the
  bundled driver and we subprocess its `install chromium`. Matches the confirmed
  community pattern.
- **D-B3 — Env set in `main()` before `from app import App`.** The single hard
  ordering constraint (env read once at Playwright import). Keeps existing modules
  untouched.
- **D-B4 — Fail-closed only on Chromium.** Chromium missing = hard stop with a
  named message. ffmpeg (bundled) and yt-dlp update (best-effort) never block
  launch.
- **D-B5 — Validate, don't exist-check.** `chromium_present()` confirms a real
  binary to survive partial/corrupt downloads and re-fetch.

### Non-functional (Part B)

- **Reliability:** only one thing can fail on first run (Chromium fetch), and it
  fails loudly with remediation. Offline second-run works (cached).
- **Performance:** first run = one Chromium download (~100–150 MB); subsequent
  launches add only cheap detection.
- **Security:** downloads go through Playwright's own installer (official
  source); ffmpeg is a pinned wheel binary.

### Open questions (Part B) — resolved by Phase-3 research

- ffmpeg source → **`imageio-ffmpeg`** (D-B1). ✅
- Frozen Chromium fetch → **driver subprocess** (D-B2). ✅
- crawl4ai browser location → **honors `PLAYWRIGHT_BROWSERS_PATH`** (set pre-import). ✅
- Setup UX → **minimal blocking Tk progress window** in `main()` + GUI log. ✅
- Per-user dir → **`%LOCALAPPDATA%/VideoAutoDownloader/{browsers,tools}`**. ✅

## Part C — PyInstaller packaging (design)

### Component: `version.py` (new, repo root)

Single source of truth for the release version:

```python
__version__ = "0.1.0"   # bumped per release; CI tag v0.1.0 must match (Part D)
```

- Imported by `app.py` to show the version (title bar / log line / `--version`).
- Read by the PyInstaller spec to build the **Windows version-info resource**
  (so right-click → Properties shows a real version + product name, not
  "python").
- **Tag ↔ version consistency** is enforced in CI (Part D): the workflow asserts
  the pushed tag `vX.Y.Z` equals `version.__version__`, failing the release on
  mismatch. Design choice: keep `__version__` **static in the file** (committed,
  human-owned) rather than generated at build time — simplest, and the CI check
  guards drift.

### Component: `VideoAutoDownloader.spec` (new, repo root)

One-folder build (per locked decision), driven by a committed spec:

```python
# Key elements (pseudocode of the .spec):
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []
for pkg in ("yt_dlp", "crawl4ai", "playwright", "imageio_ffmpeg"):
    d, b, h = collect_all(pkg)          # extractors, data files, driver, ffmpeg
    datas += d; binaries += b; hiddenimports += h

a = Analysis(
    ["app.py"],
    datas=datas, binaries=binaries, hiddenimports=hiddenimports,
    excludes=[...],                      # keep slim; browsers are NOT here
)
exe = EXE(..., name="VideoAutoDownloader", console=False,
          icon="app.ico", version="file_version_info.txt")
coll = COLLECT(..., name="VideoAutoDownloader")   # one-folder output dir
```

- **`collect_all` for the four packages** covers the non-obvious pieces:
  - `yt_dlp` — lazily-imported extractors (else "no extractor" at runtime).
  - `crawl4ai` — bundled data files / JS.
  - `playwright` — the **driver** (Node runner) — **but not browsers** (fetched by
    Part B; validated slim by artifact size).
  - `imageio_ffmpeg` — the bundled **ffmpeg binary** (this is how ffmpeg ships).
- **`console=False`** — GUI app, no console window.
- **`icon="app.ico"`** — existing icon.
- **Windows version resource** — generated from `version.__version__` into
  `file_version_info.txt` (a small build step / helper the spec references).
- The exact hidden-import/excludes list is **finalized empirically** via the
  `--selftest` smoke run (Part B) during implementation — the spec is the
  starting point, `--selftest` is the oracle.

### Component: `build.ps1` (new, repo root)

Local one-command build for maintainer iteration before CI exists:

```powershell
# 1. (optional) generate file_version_info.txt from version.__version__
# 2. pyinstaller VideoAutoDownloader.spec --clean --noconfirm
# 3. run dist/VideoAutoDownloader/VideoAutoDownloader.exe --selftest   # gate
# 4. zip dist/VideoAutoDownloader -> VideoAutoDownloader-v<version>.zip
```

CI (Part D) runs the same spec + `--selftest`, so local and CI builds match.

### Output shape

```
dist/VideoAutoDownloader/            <- one-folder (zipped for release)
├── VideoAutoDownloader.exe          <- GUI entry, icon, version resource
├── ffmpeg.exe (via imageio_ffmpeg)  <- bundled
├── _internal/                       <- python, yt_dlp, crawl4ai, playwright driver
└── ...                              <- NO browser binaries (Part B fetches)
```

Distributed as `VideoAutoDownloader-v<version>.zip`. Target size ~40–80 MB
(with bundled ffmpeg; still far under the ~400 MB fat-bundle we rejected).

### Design decisions (Part C)

- **D-C1 — One-folder in a `.zip` (locked).** AV-friendlier and faster-starting
  than one-file; the unsigned SmartScreen story is already a factor, so avoid the
  extra one-file AV false-positive risk. Cost: user unzips first (documented).
- **D-C2 — `collect_all` over hand-curated hidden imports.** yt_dlp/crawl4ai
  have too many lazy/data pieces to enumerate reliably; `collect_all` + a
  `--selftest` gate is more robust than a brittle manual list.
- **D-C3 — Static `__version__` + CI equality check.** Simpler than
  build-time git-describe injection; drift is caught by the Part-D assertion.
- **D-C4 — ffmpeg ships via the `imageio_ffmpeg` package collection**, not a
  separately-vendored binary — one dependency, one collection rule, matches D-B1.

### Non-functional (Part C)

- **Reliability:** `--selftest` in `build.ps1` fails the build if a package
  wasn't collected — catches the classic "works from source, missing extractor
  when frozen" defect before release.
- **Size:** slim target (browsers excluded) keeps the download small.
- **Reproducibility:** spec + pinned deps; no absolute machine paths in the spec.

### Open questions (Part C) — resolved

- One-file vs one-folder → **one-folder `.zip`** (D-C1). ✅
- `__version__` location/injection → **static `version.py` + CI check** (D-C3). ✅
- Hidden-imports list → **`collect_all` + empirical `--selftest`** (D-C2). ✅

## Part D — CI release pipeline (design)

### Component: `.github/workflows/release.yml` (new)

Triggered on version tags; builds on Windows; publishes only if the build and
`--selftest` gate pass.

```yaml
name: Release
on:
  push:
    tags: ["v*.*.*"]
  workflow_dispatch:            # manual dry-run without a real tag

permissions:
  contents: write               # create/update Releases with default GITHUB_TOKEN

jobs:
  build-release:
    runs-on: windows-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.13" }

      - name: Install build + runtime deps (NO browsers)
        run: |
          pip install -r requirements.txt
          pip install pyinstaller imageio-ffmpeg

      - name: Assert tag == version.__version__      # drift guard (D-C3)
        if: startsWith(github.ref, 'refs/tags/')
        run: |
          $v = python -c "import version; print(version.__version__)"
          $tag = "${{ github.ref_name }}".TrimStart("v")
          if ($v -ne $tag) { throw "tag $tag != version.py $v" }

      - name: Build (Part C spec)
        run: pyinstaller VideoAutoDownloader.spec --clean --noconfirm

      - name: Smoke gate (Part B --selftest, no network/site)
        run: dist/VideoAutoDownloader/VideoAutoDownloader.exe --selftest

      - name: Package + checksum
        run: |
          $zip = "VideoAutoDownloader-${{ github.ref_name }}.zip"
          Compress-Archive dist/VideoAutoDownloader/* $zip
          (Get-FileHash $zip -Algorithm SHA256).Hash > "$zip.sha256"

      - name: Publish Release (tags only)
        if: startsWith(github.ref, 'refs/tags/')
        uses: softprops/action-gh-release@v2
        with:
          files: |
            VideoAutoDownloader-*.zip
            VideoAutoDownloader-*.zip.sha256
          body_path: .github/RELEASE_NOTES_TEMPLATE.md   # SmartScreen + first-run
          generate_release_notes: true                   # + auto commit changelog
```

### Component: `.github/RELEASE_NOTES_TEMPLATE.md` (new)

Static preamble prepended to every release, covering the two things a downloader
of an **unsigned** build must know:

1. **SmartScreen bypass** — "Windows protected your PC → **More info** → **Run
   anyway**" (expected for unsigned open-source software).
2. **First-run note** — "On first launch the app downloads its browser component
   (~100–150 MB, one-time). ffmpeg is already included."
3. **Verify** — how to check the `.sha256`.

### Flow

```mermaid
graph LR
    T["git push tag v0.1.0"] --> J["windows-latest job"]
    J --> D1["deps (no browsers)"]
    D1 --> V{"tag == __version__?"}
    V -- no --> X1["FAIL, no release"]
    V -- yes --> B["pyinstaller spec"]
    B --> S{"--selftest OK?"}
    S -- no --> X2["FAIL, no release"]
    S -- yes --> Z["zip + sha256"]
    Z --> R["GitHub Release (attach)"]
```

### Design decisions (Part D)

- **D-D1 — `--selftest` gate, not a live-download test.** A downloader hitting
  real sites in CI is flaky and questionable; `--selftest` proves the frozen
  bundle imports/collects correctly (the real packaging risk) without network or
  a target site. Full end-to-end download stays a manual clean-VM step
  (documented in testing).
- **D-D2 — `workflow_dispatch` for dry-runs.** Lets us prove the build green
  (build + selftest + zip) **without** publishing, before trusting a real tag.
  The publish step is tag-gated (`if startsWith(...'refs/tags/')`).
- **D-D3 — Default `GITHUB_TOKEN` + `contents: write`.** No signing, no secrets;
  public repo. Matches the unsigned decision.
- **D-D4 — Tag↔version assertion fails the release.** Enforces the single source
  of truth from D-C3 so the published exe's version always equals the tag.
- **D-D5 — `.sha256` sidecar + `action-gh-release`.** Checksum lets users verify
  an unsigned download; the action idempotently creates/updates the Release
  (safe re-runs, per requirements edge case).

### Non-functional (Part D)

- **Reliability:** broken build or failed selftest ⇒ **no Release** (never ship a
  broken exe). Re-tagging updates the existing Release idempotently.
- **Security:** least privilege (`contents: write` only), no custom secrets,
  checksum published for integrity.
- **Reproducibility:** CI uses the same spec + `--selftest` as `build.ps1`.

### Open questions (Part D) — resolved

- Smoke-test depth → **`--selftest`, no live download** (D-D1). ✅
- Version scheme → **`vX.Y.Z` semver tags**, asserted against `version.py` (D-D4). ✅
- Checksum → **`.sha256` sidecar** (D-D5). ✅
- Changelog → **`generate_release_notes: true`** + static template preamble. ✅

---

## Requirements coverage cross-check

| Requirement (part) | Design coverage |
|---|---|
| A: LICENSE + disclaimer + scrub | Part A change list + grep methodology |
| B: detect/fetch on first run, fail loud | `ensure_runtime`, `BootstrapError`, `chromium_present` |
| B: frozen paths, env before import | `app_data_dir`, `set_browser_env` in `main()` (D-B3) |
| B: yt-dlp self-update non-fatal | `update_ytdlp` (D-B4) |
| B: idempotent (no re-download) | `chromium_present` gate |
| B: ffmpeg available to yt-dlp | `imageio-ffmpeg` → `downloader.py ffmpeg_location` (D-B1) |
| C: slim GUI exe, version, icon | `.spec`, `version.py`, `app.ico`, `collect_all` (D-C*) |
| C: collected yt_dlp/crawl4ai/playwright | `collect_all` + `--selftest` oracle (D-C2) |
| D: tag → build → Release, unsigned | `release.yml`, `GITHUB_TOKEN` (D-D*) |
| D: SmartScreen + checksum surfaced | RELEASE_NOTES template + `.sha256` (D-D5) |
| D: don't publish broken build | selftest/version gates (D-D1/D-D4) |

**No uncovered requirements.** No requirements gaps found → no backward
transition needed.
