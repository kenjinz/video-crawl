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
for _pkg in ("yt_dlp", "crawl4ai", "playwright", "imageio_ffmpeg",
             "qfluentwidgets", "qframelesswindow"):
    d, b, h = collect_all(_pkg)
    datas += d
    binaries += b
    hiddenimports += h

# The app's own GPLv3 notice ships inside the bundle (the Activity notice
# says "See LICENSE"), and the window icon is loaded from the file next to
# the frozen app module, not from the EXE resource.
datas += [
    ("LICENSE", "."),
    ("app.ico", "."),
]

# Trim crawl4ai's optional heavy dependencies that our code path never imports.
# Verified (importing crawl4ai + our render imports does NOT load these):
#   scipy, tokenizers, hf_xet, torch, transformers, sentence_transformers, sklearn.
# NOTE: numpy, tiktoken, patchright, PIL ARE loaded transitively by crawl4ai at
# import — they must stay, or --selftest (which imports crawl4ai) breaks.
_EXCLUDE = [
    "scipy", "tokenizers", "torch", "transformers",
    "sentence_transformers", "sklearn", "hf_xet",
    "matplotlib", "pandas",
    # The Tk UI is gone; tkinter must not ship.
    "tkinter", "_tkinter",
    # Unused Qt modules — keep the bundle slim. Full dotted names: a bare
    # "QtQuick" never matches "PySide6.QtQuick" in the module graph.
    # (collect_all's hidden imports drag in qfluentwidgets.multimedia ->
    # QtMultimedia and qframelesswindow.webengine -> QtWebEngineCore, so
    # these are excluded, not merely unimported.) If the offscreen Qt
    # selftest (bootstrap._qt_selftest, gated in build.ps1) fails in the
    # frozen build, remove entries from this list one at a time.
    *[f"PySide6.{_qt}" for _qt in (
        "QtWebEngineCore", "QtWebEngineWidgets", "QtWebEngineQuick",
        "QtWebChannel", "QtQml", "QtQuick", "QtQuickWidgets",
        "QtQuickControls2", "QtQuick3D", "Qt3DAnimation", "Qt3DCore",
        "Qt3DExtras", "Qt3DInput", "Qt3DLogic", "Qt3DRender", "QtMultimedia",
        "QtMultimediaWidgets", "QtCharts", "QtDataVisualization", "QtGraphs",
        "QtPdf", "QtPdfWidgets", "QtBluetooth", "QtPositioning", "QtLocation",
        "QtSensors", "QtSerialPort", "QtNfc", "QtRemoteObjects", "QtScxml",
        "QtDesigner", "QtTest", "QtSpatialAudio", "QtHttpServer",
        "QtTextToSpeech", "QtOpenGL", "QtQuickParticles", "QtQuickShapes",
        "QtQuickTest", "QtQuickTimeline", "QtQuickDialogs2", "QtQuickEffects",
        "QtQuickLayouts", "QtQuickVectorImage", "QtNetwork", "QtQuick3DParticles",
    )],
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

# The module excludes above remove the unused Qt Python bindings, but two
# bundled Qt plugins drag their native libraries along anyway:
# qtvirtualkeyboardplugin needs Qt6Quick/Qml/VirtualKeyboard, and the qpdf
# image-format plugin needs Qt6Pdf. Nothing imports them, so drop the
# plugins and the now-orphaned DLLs after analysis. The frozen --selftest
# (build.ps1 gate) re-verifies the app still renders; if it fails, remove
# entries from this set one at a time. The platform plugins (qwindows.dll,
# qoffscreen.dll) are NOT in this set and must stay.
_TRIMMED_BINARIES = {
    "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlMeta.dll", "Qt6QmlModels.dll",
    "Qt6QmlWorkerScript.dll", "Qt6Pdf.dll", "Qt6VirtualKeyboard.dll",
    "qpdf.dll", "qtvirtualkeyboardplugin.dll",
}
a.binaries = [b for b in a.binaries
              if os.path.basename(b[0]) not in _TRIMMED_BINARIES]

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
