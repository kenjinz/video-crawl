# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — slim one-folder Windows build of the GUI app.

Design: docs/ai/design/2026-07-25-feature-release-packaging.md (Part C).
  * Entry point: app.py (GUI). console=False, icon=app.ico.
  * collect_all for the packages PyInstaller can't introspect (lazy extractors /
    data files / driver / bundled ffmpeg).
  * Browsers are NOT bundled — bootstrap.py fetches Chromium on first run.
  * Windows version resource from file_version_info.txt (run make_version_info.py
    first; build.ps1 does this).
"""

import os
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []
for _pkg in ("yt_dlp", "crawl4ai", "playwright", "imageio_ffmpeg"):
    d, b, h = collect_all(_pkg)
    datas += d
    binaries += b
    hiddenimports += h

# Trim crawl4ai's optional heavy dependencies that our code path never imports.
# Verified (importing crawl4ai + our render imports does NOT load these):
#   scipy, tokenizers, hf_xet, torch, transformers, sentence_transformers, sklearn.
# NOTE: numpy, tiktoken, patchright, PIL ARE loaded transitively by crawl4ai at
# import — they must stay, or --selftest (which imports crawl4ai) breaks.
_EXCLUDE = [
    "scipy", "tokenizers", "torch", "transformers",
    "sentence_transformers", "sklearn", "hf_xet",
    "matplotlib", "pandas",
]

# Version resource is optional at analysis time: only pass it if generated.
_version_file = "file_version_info.txt" if os.path.exists("file_version_info.txt") else None

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=_EXCLUDE,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,          # one-folder: binaries live in the COLLECT dir
    name="VideoAutoDownloader",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                      # UPX often trips antivirus; we're unsigned
    console=False,                  # GUI app — no console window
    disable_windowed_traceback=False,
    icon="app.ico",
    version=_version_file,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="VideoAutoDownloader",     # -> dist/VideoAutoDownloader/
)
