# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# Rebuild GenPulseOFX (Release) and refresh bundle bridge payload from 01_src sources.
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path "$PSScriptRoot\..").Path
$Build = Join-Path $Root "build"
$BundleBridge = Join-Path $Build "GenPulseOFX.ofx.bundle\Contents\Resources\bridge"

Write-Host "Building Release..."
cmake --build $Build --config Release --target GenPulseOFX
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Syncing bridge (cmake should have run bridge_payload; this is a belt-and-suspenders copy)..."
$src = @(
    (Join-Path $Root "core"),
    (Join-Path $Root "daemon"),
    (Join-Path $Root "GenPulse")
)
foreach ($dir in $src) {
    if (-not (Test-Path $dir)) { continue }
    robocopy $dir (Join-Path $BundleBridge (Split-Path $dir -Leaf)) /MIR /XD __pycache__ /XF *.pyc | Out-Null
}
Copy-Item -Force (Join-Path $Root "requirements.txt") (Join-Path $BundleBridge "requirements.txt") -ErrorAction SilentlyContinue

Write-Host "Done."
Write-Host "OFX bundle: $Build\GenPulseOFX.ofx.bundle"
Write-Host "ComfyUI extension source: $(Join-Path $Root 'GenPulse')"
Write-Host "Package the Windows installer with: .\installer\build-installer.ps1"