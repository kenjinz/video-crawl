<#
    install_shortcut.ps1 — create double-clickable shortcut(s) for the
    Video Auto-Downloader so it opens like a normal app.

    Creates "Video Auto-Downloader.lnk" pointing at launch.vbs (silent, no
    console window) with app.ico as the icon.

    Usage:
        powershell -ExecutionPolicy Bypass -File install_shortcut.ps1
        powershell -ExecutionPolicy Bypass -File install_shortcut.ps1 -Desktop
        powershell -ExecutionPolicy Bypass -File install_shortcut.ps1 -Desktop -StartMenu
#>
param(
    [switch]$Desktop,
    [switch]$StartMenu
)

$ErrorActionPreference = 'Stop'
$here   = Split-Path -Parent $MyInvocation.MyCommand.Path
$name   = 'Video Auto-Downloader'
$vbs    = Join-Path $here 'launch.vbs'
$icon   = Join-Path $here 'app.ico'
$wscript = Join-Path $env:WINDIR 'System32\wscript.exe'

if (-not (Test-Path $vbs))  { throw "launch.vbs not found in $here" }
if (-not (Test-Path $icon)) { Write-Warning "app.ico not found; shortcut will use default icon" }

function New-AppShortcut([string]$linkPath) {
    $shell = New-Object -ComObject WScript.Shell
    $sc = $shell.CreateShortcut($linkPath)
    # Launch the VBS via wscript so no console window ever appears.
    $sc.TargetPath       = $wscript
    $sc.Arguments        = '"' + $vbs + '"'
    $sc.WorkingDirectory = $here
    $sc.WindowStyle      = 1
    $sc.Description      = 'Video Auto-Downloader'
    if (Test-Path $icon) { $sc.IconLocation = "$icon,0" }
    $sc.Save()
    Write-Host "Created: $linkPath"
}

# Always create one in the project folder.
New-AppShortcut (Join-Path $here "$name.lnk")

if ($Desktop) {
    $desktopDir = [Environment]::GetFolderPath('Desktop')
    New-AppShortcut (Join-Path $desktopDir "$name.lnk")
}

if ($StartMenu) {
    $programs = [Environment]::GetFolderPath('Programs')
    New-AppShortcut (Join-Path $programs "$name.lnk")
}

Write-Host ''
Write-Host 'Done. Double-click the shortcut to launch the app.' -ForegroundColor Green
