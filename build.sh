#!/usr/bin/env bash
# Local build for Git Bash — produces the slim one-folder Windows release + zip.
# Bash equivalent of build.ps1 (same steps, same output), for running in Git Bash
# without PowerShell/ExecutionPolicy hassle.
#
# Usage (from repo root):
#   ./build.sh
#
# Steps: generate version resource -> PyInstaller (spec) -> --selftest gate -> zip + sha256.

set -euo pipefail

# Resolve the repo-root dir this script lives in, so it works from anywhere.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Prefer the repo venv's python, else fall back to python on PATH.
if [ -x "venv/Scripts/python.exe" ]; then
    PY="venv/Scripts/python.exe"
elif command -v python >/dev/null 2>&1; then
    PY="python"
else
    echo "ERROR: no python found (expected venv/Scripts/python.exe or python on PATH)" >&2
    exit 1
fi

echo "==> Generating Windows version resource"
"$PY" make_version_info.py

echo "==> Building with PyInstaller (slim one-folder)"
"$PY" -m PyInstaller VideoAutoDownloader.spec --clean --noconfirm

EXE="dist/VideoAutoDownloader/VideoAutoDownloader.exe"
if [ ! -f "$EXE" ]; then
    echo "ERROR: build failed: $EXE not found" >&2
    exit 1
fi

echo "==> Smoke gate: --selftest (no network/site)"
"./$EXE" --selftest

VERSION="$("$PY" -c "import version; print(version.__version__)")"
ZIP="VideoAutoDownloader-v${VERSION}.zip"
echo "==> Packaging $ZIP"
rm -f "$ZIP" "$ZIP.sha256"
# Zip the CONTENTS of the one-folder dir (not the parent), matching build.ps1.
"$PY" - "$ZIP" <<'PYEOF'
import sys, shutil, hashlib, os
zip_path = sys.argv[1]
base = zip_path[:-4] if zip_path.endswith(".zip") else zip_path
shutil.make_archive(base, "zip", "dist/VideoAutoDownloader")
h = hashlib.sha256(open(zip_path, "rb").read()).hexdigest()
open(zip_path + ".sha256", "w").write(h + "\n")
print(f"    size: {round(os.path.getsize(zip_path)/1024/1024, 1)} MB")
print(f"    SHA256: {h}")
PYEOF

echo "==> Done: $ZIP"
