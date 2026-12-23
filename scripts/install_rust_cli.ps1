# Install the Rust + Tauri v2 native desktop app as the `dracula` CLI command.
# Backs up the legacy Python `dracula.exe` shim to `dracula-python.exe` on first run.
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BinDir = Join-Path $env:USERPROFILE ".local\bin"
$Source = Join-Path $RepoRoot "rust\src-tauri\target\debug\dracula-desktop.exe"
$ReleaseSource = Join-Path $RepoRoot "rust\src-tauri\target\release\dracula-desktop.exe"

if (Test-Path $ReleaseSource) {
    $Source = $ReleaseSource
}
if (-not (Test-Path $Source)) {
    throw "dracula-desktop.exe not found. Run: cargo +stable build --manifest-path rust/src-tauri/Cargo.toml"
}

New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$Target = Join-Path $BinDir "dracula.exe"
$LegacyBackup = Join-Path $BinDir "dracula-python.exe"

Get-Process dracula, dracula-desktop, dracula-server -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 300

if ((Test-Path $Target) -and -not (Test-Path $LegacyBackup)) {
    Copy-Item $Target $LegacyBackup -Force
    Write-Host "Backed up legacy Python CLI to $LegacyBackup"
}

Copy-Item $Source $Target -Force
Write-Host "Installed Rust + Tauri v2 Dracula CLI from $Source -> $Target"
