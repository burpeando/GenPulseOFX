# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# Command-line entry used by GenPulse-Setup.exe.

param(
    [ValidateSet("Detect", "Install", "Uninstall")]
    [string]$Action = "Detect",
    [string]$OutFile = "",
    [string]$BundleSource = "",
    [string]$UserProfile = "",
    [string]$AppData = "",
    [string]$LocalAppData = "",
    [string]$NukePath = "",
    [string]$NatronPath = "",
    [string]$ResolvePath = "",
    [string]$ComfyDir = "",
    [switch]$SkipComfy,
    [switch]$InstallAces,
    [switch]$InstallPackages,
    [switch]$ReplaceComfyPaths,
    [switch]$SkipUninstallRegistry
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "GenPulse.Install.ps1")

if (-not $UserProfile) { $UserProfile = $env:USERPROFILE }
if (-not $AppData) { $AppData = $env:APPDATA }
if (-not $LocalAppData) { $LocalAppData = $env:LOCALAPPDATA }

function Write-DetectFile {
    param([string]$Path)
    $paths = Get-UserPaths -UserProfile $UserProfile -AppData $AppData -LocalAppData $LocalAppData
    $nuke = @(Find-NukeInstall)
    $natron = @(Find-NatronInstall)
    $resolve = @(Find-ResolveInstall)
    $comfy = @(Find-ComfyInstall -ConfigFile $paths.ConfigFile)
    $config = Read-ConfigTable $paths.ConfigFile
    $comfyDir = ""
    if ($config.ContainsKey("comfy_dir") -and [string]$config["comfy_dir"]) {
        $comfyDir = [string]$config["comfy_dir"]
    } elseif ($comfy.Count -gt 0) {
        $comfyDir = [string]$comfy[0]
    }
    $lines = @(
        "Nuke=$($(if ($nuke.Count -gt 0) { $nuke[0] } else { '' }))"
        "Natron=$($(if ($natron.Count -gt 0) { $natron[0] } else { '' }))"
        "Resolve=$($(if ($resolve.Count -gt 0) { $resolve[0] } else { '' }))"
        "Comfy=$comfyDir"
        "HasConfig=$([int](Test-Path -LiteralPath $paths.ConfigFile))"
        "Running=$((@(Get-RunningHostProcesses) -join ','))"
    )
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllLines($Path, $lines, $utf8)
}

try {
    if ($Action -eq "Detect") {
        if (-not $OutFile) { throw "Detect needs -OutFile" }
        Write-DetectFile -Path $OutFile
        exit 0
    }
    if ($Action -eq "Install") {
        if (-not $BundleSource) { $BundleSource = Find-BundleSource }
        Invoke-GenPulseInstall -BundleSource $BundleSource `
            -UserProfile $UserProfile -AppData $AppData -LocalAppData $LocalAppData `
            -NukePath $NukePath -NatronPath $NatronPath -ResolvePath $ResolvePath `
            -ComfyDir $ComfyDir -SkipComfy:$SkipComfy -InstallAces:$InstallAces `
            -InstallPackages:$InstallPackages -ReplaceComfyPaths:$ReplaceComfyPaths
        if ($SkipUninstallRegistry -and (Test-Path -LiteralPath "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GenPulseOFX")) {
            Remove-Item -LiteralPath "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GenPulseOFX" -Recurse -Force -ErrorAction SilentlyContinue
        }
        $stateDir = Join-Path $LocalAppData "GenPulse\installer"
        if (-not (Test-Path -LiteralPath $stateDir)) {
            New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
        }
        $utf8 = New-Object System.Text.UTF8Encoding $false
        [System.IO.File]::WriteAllText((Join-Path $stateDir "install-state.txt"), "ComfyDir=$ComfyDir`n", $utf8)
        exit 0
    }
    if ($Action -eq "Uninstall") {
        if (-not $ComfyDir) {
            $state = Join-Path $LocalAppData "GenPulse\installer\install-state.txt"
            if (Test-Path -LiteralPath $state) {
                foreach ($line in [System.IO.File]::ReadAllLines($state)) {
                    if ($line.StartsWith("ComfyDir=")) { $ComfyDir = $line.Substring(9) }
                }
            }
        }
        Invoke-GenPulseUninstall -UserProfile $UserProfile -AppData $AppData -LocalAppData $LocalAppData -ComfyDir $ComfyDir
        exit 0
    }
} catch {
    $message = $_.Exception.Message
    if ($OutFile) {
        $utf8 = New-Object System.Text.UTF8Encoding $false
        [System.IO.File]::WriteAllText($OutFile, $message, $utf8)
    }
    Write-Error $message
    exit 1
}
