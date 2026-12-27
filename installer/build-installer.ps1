# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# Package the Release OFX bundle and compile GenPulse-Setup.exe with Inno Setup.
$ErrorActionPreference = "Stop"
$Installer = $PSScriptRoot
$Root = (Resolve-Path "$Installer\..").Path
$Bundle = Join-Path $Root "build\GenPulseOFX.ofx.bundle"
$Plugin = Join-Path $Bundle "Contents\Win64\GenPulseOFX.ofx"
if (-not (Test-Path -LiteralPath $Plugin)) {
    throw "Build the Release plugin first. Missing $Plugin"
}

. (Join-Path $Installer "GenPulse.Install.ps1")
$version = Get-GenPulseVersion
$distRoot = Join-Path $Root "dist"
$stage = Join-Path $distRoot "GenPulse-$version-Setup"
$payload = Join-Path $stage "payload\GenPulseOFX.ofx.bundle"

if (Test-Path -LiteralPath $stage) {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
New-Item -ItemType Directory -Path $payload -Force | Out-Null

robocopy $Bundle $payload /E /XD __pycache__ /XF *.pyc .copied /NFL /NDL /NJH /NJS /NC /NS | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Could not copy the OFX bundle into the setup folder." }

foreach ($name in @(
    "GenPulse.Install.ps1",
    "GenPulse.Cli.ps1",
    "GenPulseSetup.ps1",
    "GenPulseSetup.iss",
    "GenPulse-Wizard.png",
    "GenPulse-Logo.png",
    "GenPulse-Setup.ico",
    "Install-GenPulse.cmd",
    "Uninstall-GenPulse.cmd"
)) {
    Copy-Item -LiteralPath (Join-Path $Installer $name) -Destination (Join-Path $stage $name) -Force
}

$isccCandidates = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "${env:LOCALAPPDATA}\Programs\Inno Setup 6\ISCC.exe"
)
$iscc = $isccCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $iscc) {
    throw "Inno Setup 6 was not found. Install JRSoftware.InnoSetup and run this script again."
}

$iss = Join-Path $Installer "GenPulseSetup.iss"
& $iscc $iss
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit code $LASTEXITCODE" }

$exe = Join-Path $distRoot "GenPulse-$version-Setup.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    throw "The setup executable was not created: $exe"
}

$zip = Join-Path $distRoot "GenPulse-$version-Setup.zip"
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zip

Write-Host "Setup exe:    $exe"
Write-Host "Setup folder: $stage"
Write-Host "Setup zip:    $zip"
Write-Host "Run $exe"
