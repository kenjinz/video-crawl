# Local build: produce the slim one-folder Windows release + zip.
# Mirrors what CI (.github/workflows/release.yml) does, so local and CI match.
#
# Usage (from repo root, with the venv active or via its python):
#   .\build.ps1
#
# Steps: generate version resource -> PyInstaller (spec) -> --selftest gate -> zip.

$ErrorActionPreference = "Stop"

# Resolve python: prefer the repo venv, else PATH python.
$py = Join-Path $PSScriptRoot "venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Write-Host "==> Generating Windows version resource"
& $py make_version_info.py

Write-Host "==> Building with PyInstaller (slim one-folder)"
& $py -m PyInstaller VideoAutoDownloader.spec --clean --noconfirm

$exe = Join-Path $PSScriptRoot "dist\VideoAutoDownloader\VideoAutoDownloader.exe"
if (-not (Test-Path $exe)) { throw "build failed: $exe not found" }

Write-Host "==> Smoke gate: --selftest (no network/site)"
# The exe is windowed (console=False), so PowerShell does NOT wait for it with
# '&' and $LASTEXITCODE stays empty. Start-Process -Wait -PassThru waits and
# returns the real exit code.
$proc = Start-Process -FilePath $exe -ArgumentList "--selftest" -Wait -PassThru -NoNewWindow
if ($proc.ExitCode -ne 0) { throw "selftest failed (exit $($proc.ExitCode))" }

$version = (& $py -c "import version; print(version.__version__)").Trim()
$zip = Join-Path $PSScriptRoot ("VideoAutoDownloader-v{0}.zip" -f $version)
Write-Host "==> Packaging $zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path (Join-Path $PSScriptRoot "dist\VideoAutoDownloader\*") -DestinationPath $zip

$hash = (Get-FileHash $zip -Algorithm SHA256).Hash
Set-Content -Path "$zip.sha256" -Value $hash -Encoding ascii
Write-Host "==> Done: $zip"
Write-Host "    SHA256: $hash"
