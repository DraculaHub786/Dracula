<#
.SYNOPSIS
    Build and optionally Authenticode-sign the Dracula Windows bundle (T10.5).
#>
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    pnpm --dir ui run build
    uv run python scripts/build_native.py --optional
    uv run pyinstaller --noconfirm --clean packaging/windows.spec

    $ExePath = Join-Path $Root "dist\dracula\dracula.exe"
    if ($env:DRACULA_CERT_THUMBPRINT -and (Test-Path $ExePath)) {
        & signtool sign /fd SHA256 /sha1 $env:DRACULA_CERT_THUMBPRINT /tr http://timestamp.digicert.com /td SHA256 $ExePath
    } else {
        Write-Host "Skipping Authenticode signing (set DRACULA_CERT_THUMBPRINT to sign)."
    }

    New-Item -ItemType Directory -Force -Path (Join-Path $Root "dist\releases") | Out-Null
    $Archive = Join-Path $Root "dist\releases\dracula-windows-x64.zip"
    if (Test-Path $Archive) { Remove-Item $Archive -Force }
    Compress-Archive -Path (Join-Path $Root "dist\dracula\*") -DestinationPath $Archive
    Write-Host "Built archive: $Archive"
}
finally {
    Pop-Location
}
