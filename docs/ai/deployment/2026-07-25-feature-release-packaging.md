---
phase: deployment
title: Deployment Strategy
description: Define deployment process, infrastructure, and release procedures
---

# Deployment Strategy

> Feature: **release-packaging**. This is a **desktop app distributed via GitHub
> Releases**, not a hosted service — "deployment" = building and publishing a
> downloadable Windows artifact.

## Infrastructure

- **No servers.** The only infrastructure is **GitHub** (repo + Releases +
  Actions on the `windows-latest` runner).
- End users run the app locally on **Windows**. First run fetches Chromium from
  Playwright's CDN; ffmpeg is bundled.
- No dev/staging/prod split — there is one artifact per tagged version.

## Deployment Pipeline

### Build Process
- Local: `.\build.ps1` → `make_version_info.py` → `pyinstaller
  VideoAutoDownloader.spec` → `--selftest` gate → zip + `.sha256`.
- CI mirrors the same steps in `.github/workflows/release.yml`.

### CI/CD Pipeline (`.github/workflows/release.yml`)
- **Triggers:** push a `v*.*.*` tag (publish), or `workflow_dispatch` (dry-run).
- **Gates (all must pass or nothing publishes):**
  1. `version.py` == tag assertion.
  2. PyInstaller build succeeds.
  3. Frozen `--selftest` exits 0.
- **Publish:** `softprops/action-gh-release@v2` attaches the `.zip` + `.sha256`
  and prepends `RELEASE_NOTES_TEMPLATE.md`. Uses default `GITHUB_TOKEN`
  (`contents: write`).

## Environment Configuration
- **Runtime (user machine):** per-user data dir
  `%LOCALAPPDATA%\VideoAutoDownloader\` holds the fetched Chromium; set via
  `PLAYWRIGHT_BROWSERS_PATH` by `bootstrap.set_browser_env()`.
- **No environment-specific config** — the same build runs everywhere; user
  settings live in `config.json` (git-ignored, generated on first run).

## Release Steps (maintainer checklist)
1. **Pre-release:** all tests green (`pytest`), `build.ps1` produces a working
   exe, complete the **clean-VM manual checklist** (testing doc) at least once
   per meaningful change.
2. Bump `__version__` in `version.py`; commit.
3. `git tag v<version> && git push origin <branch> --tags`.
4. CI builds + gates + publishes the Release automatically.
5. **Post-release validation:** download the published zip, verify `.sha256`,
   run on a clean machine, confirm SmartScreen bypass + first-run download work.

## Secrets Management
- **None beyond the default `GITHUB_TOKEN`.** No signing certificate (unsigned
  build, documented). No API keys.

## Rollback Plan
- **Trigger:** a published build is broken (crash on launch, failed download).
- **Steps:** delete/mark the bad GitHub Release as pre-release; the build gates
  (`--selftest`) should prevent most broken publishes. Fix forward: bump patch
  version, re-tag, let CI publish a corrected build. Prior Releases remain
  downloadable, so users can pin the last-good version.
- **User impact:** low — desktop app; no shared state to migrate or corrupt.

## GitHub Actions cost & storage (free tier)
- **Public repo (intended): Actions are free and unmetered** on standard runners
  incl. `windows-latest` — no minute cap, no storage cost.
- **Minutes (if private):** Free plan = 2,000 min/month; **Windows bills at 2×**.
  Build ~8–15 min → ~16–30 billed min/run, only on tag/dispatch → fine.
- **Storage — the key distinction (shared 500 MB pool with other repos):**
  - **Release assets** (the real published zip + `.sha256`, on tag) **do NOT
    count** against the Actions/Packages storage quota and never expire.
  - **Actions artifacts / caches DO count.** So this workflow **uploads no
    artifact and uses no pip cache** — the dry-run only proves build + selftest +
    packaging succeed, then discards the zip with the runner. Net footprint of
    this project against the shared 500 MB pool: **~0**.
- **Guard kept:** `concurrency` (cancel superseded runs) — saves minutes, no
  storage cost.

## Known limitations (carried from implementation)
- Download size ~187 MB (zip); unsigned (SmartScreen warning documented).
- Live CI dry-run (`workflow_dispatch`) not yet executed — requires the branch
  pushed to GitHub. First real push should run it before relying on a tag.
