# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# Shared GenPulse Windows installer logic. Dot-source this file from the GUI,
# the command-line installer, the uninstaller, and the installer tests.

Set-StrictMode -Version Latest

$script:GenPulseVersion = "0.7.0"
$script:NukeBegin = "# BEGIN GenPulse hook"
$script:NukeEnd = "# END GenPulse hook"
$script:NatronMarker = "GenPulse hook"
$script:AcesRepoZip = "https://github.com/BISAM20/ComfyUI-ACES-IO/archive/refs/heads/main.zip"
$script:UninstallRegPath = "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GenPulseOFX"

function Get-GenPulseVersion { return $script:GenPulseVersion }

function Get-InstallerRoot {
    if ($PSScriptRoot) { return $PSScriptRoot }
    return (Split-Path -Parent $MyInvocation.MyCommand.Path)
}

function Get-SourceRoot {
    return (Resolve-Path (Join-Path (Get-InstallerRoot) "..")).Path
}

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-UserPaths {
    param(
        [string]$UserProfile = "",
        [string]$AppData = "",
        [string]$LocalAppData = ""
    )
    if (-not $UserProfile) { $UserProfile = $env:USERPROFILE }
    if (-not $AppData) { $AppData = $env:APPDATA }
    if (-not $LocalAppData) { $LocalAppData = $env:LOCALAPPDATA }
    return [pscustomobject]@{
        UserProfile  = $UserProfile
        AppData      = $AppData
        LocalAppData = $LocalAppData
        ConfigDir    = Join-Path $LocalAppData "GenPulse"
        ConfigFile   = Join-Path $LocalAppData "GenPulse\config.json"
        NatronSnippet = Join-Path $LocalAppData "GenPulse\natron_initgui_snippet.py"
        NatronInitGui = Join-Path $UserProfile ".Natron\initGui.py"
        NukeMenu     = Join-Path $UserProfile ".nuke\menu.py"
        ResolveHookDir = Join-Path $AppData "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Comp\GenPulse"
        ResolveHookFile = Join-Path $AppData "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Comp\GenPulse\genpulse_fusion.py"
        InstalledTools = Join-Path $LocalAppData "GenPulse\installer"
    }
}

function Get-OfxPluginDir {
    $common = $env:CommonProgramFiles
    if (-not $common) { $common = "C:\Program Files\Common Files" }
    return (Join-Path $common "OFX\Plugins")
}

function Get-InstalledBundleDir {
    return (Join-Path (Get-OfxPluginDir) "GenPulseOFX.ofx.bundle")
}

function Get-InstalledBridgeDir {
    return (Join-Path (Get-InstalledBundleDir) "Contents\Resources\bridge")
}

function Get-InstalledResourcesDir {
    return (Join-Path (Get-InstalledBundleDir) "Contents\Resources")
}

function Find-BundleSource {
    param([string]$Explicit = "")
    $candidates = @()
    if ($Explicit) { $candidates += $Explicit }
    $root = Get-InstallerRoot
    $candidates += (Join-Path $root "payload\GenPulseOFX.ofx.bundle")
    $candidates += (Join-Path $root "..\build\GenPulseOFX.ofx.bundle")
    foreach ($candidate in $candidates) {
        $full = [System.IO.Path]::GetFullPath($candidate)
        $plugin = Join-Path $full "Contents\Win64\GenPulseOFX.ofx"
        if (Test-Path -LiteralPath $plugin) { return $full }
    }
    return ""
}

function Get-FixedDrives {
    $drives = @()
    try {
        $drives = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object { $_.DeviceID })
    } catch {
        $drives = @(Get-PSDrive -PSProvider FileSystem | ForEach-Object { $_.Root.TrimEnd('\') })
    }
    if ($drives.Count -eq 0) { $drives = @("C:") }
    return $drives
}

function Get-UninstallInstallLocations {
    param([string[]]$NamePatterns)
    $keys = @(
        "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*"
    )
    $found = New-Object System.Collections.Generic.List[string]
    foreach ($key in $keys) {
        Get-ItemProperty $key -ErrorAction SilentlyContinue | ForEach-Object {
            $props = $_.PSObject.Properties
            if (-not $props["DisplayName"]) { return }
            $display = [string]$_.DisplayName
            if (-not $display) { return }
            foreach ($pattern in $NamePatterns) {
                if ($display -like $pattern) {
                    foreach ($field in @("InstallLocation", "DisplayIcon", "UninstallString")) {
                        if (-not $props[$field]) { continue }
                        $value = [string]$_.$field
                        if ($value) { $found.Add($value.Trim('"')) }
                    }
                }
            }
        }
    }
    return $found
}

function Find-ExecutableNear {
    param(
        [string]$PathHint,
        [string[]]$ExeNames
    )
    if (-not $PathHint) { return "" }
    $hint = $PathHint.Trim('"')
    if (Test-Path -LiteralPath $hint -PathType Leaf) {
        $leaf = Split-Path $hint -Leaf
        foreach ($name in $ExeNames) {
            if ($leaf -like $name) { return (Resolve-Path -LiteralPath $hint).Path }
        }
        $hint = Split-Path $hint -Parent
    }
    if (-not (Test-Path -LiteralPath $hint -PathType Container)) { return "" }
    $searchRoots = @($hint, (Join-Path $hint "bin"))
    Get-ChildItem -LiteralPath $hint -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        $searchRoots += $_.FullName
        $searchRoots += (Join-Path $_.FullName "bin")
    }
    foreach ($root in $searchRoots) {
        if (-not (Test-Path -LiteralPath $root -PathType Container)) { continue }
        foreach ($name in $ExeNames) {
            $direct = Join-Path $root $name
            if (Test-Path -LiteralPath $direct) { return (Resolve-Path -LiteralPath $direct).Path }
            $nested = Get-ChildItem -LiteralPath $root -Filter $name -File -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($nested) { return $nested.FullName }
        }
    }
    return ""
}

function Test-NukePath {
    param([string]$PathHint)
    return [bool](Find-ExecutableNear -PathHint $PathHint -ExeNames @("Nuke*.exe", "NukeX*.exe"))
}

function Test-NatronPath {
    param([string]$PathHint)
    return [bool](Find-ExecutableNear -PathHint $PathHint -ExeNames @("Natron.exe"))
}

function Test-ResolvePath {
    param([string]$PathHint)
    return [bool](Find-ExecutableNear -PathHint $PathHint -ExeNames @("Resolve.exe"))
}

function Test-ComfyDir {
    param([string]$PathHint)
    if (-not $PathHint) { return $false }
    return (Test-Path -LiteralPath (Join-Path $PathHint "main.py")) -and
           (Test-Path -LiteralPath (Join-Path $PathHint "custom_nodes"))
}

function Find-NukeInstall {
    $hits = New-Object System.Collections.Generic.List[string]
    foreach ($location in (Get-UninstallInstallLocations -NamePatterns @("Nuke*", "NukeX*"))) {
        $exe = Find-ExecutableNear -PathHint $location -ExeNames @("Nuke*.exe", "NukeX*.exe")
        if ($exe) { $hits.Add($exe) }
    }
    foreach ($drive in Get-FixedDrives) {
        $roots = @(
            (Join-Path $drive "Program Files"),
            (Join-Path $drive "Program Files\Nuke"),
            (Join-Path $drive "Nuke")
        )
        foreach ($root in $roots) {
            if (-not (Test-Path -LiteralPath $root)) { continue }
            Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like "Nuke*" } |
                ForEach-Object {
                    $exe = Find-ExecutableNear -PathHint $_.FullName -ExeNames @("Nuke*.exe", "NukeX*.exe")
                    if ($exe) { $hits.Add($exe) }
                }
            $exe = Find-ExecutableNear -PathHint $root -ExeNames @("Nuke*.exe", "NukeX*.exe")
            if ($exe) { $hits.Add($exe) }
        }
    }
    return @($hits | Select-Object -Unique)
}

function Find-NatronInstall {
    $hits = New-Object System.Collections.Generic.List[string]
    foreach ($location in (Get-UninstallInstallLocations -NamePatterns @("Natron*"))) {
        $exe = Find-ExecutableNear -PathHint $location -ExeNames @("Natron.exe")
        if ($exe) { $hits.Add($exe) }
    }
    foreach ($drive in Get-FixedDrives) {
        $roots = @(
            (Join-Path $drive "Program Files\Natron"),
            (Join-Path $drive "Program Files"),
            (Join-Path $drive "Natron")
        )
        foreach ($root in $roots) {
            if (-not (Test-Path -LiteralPath $root)) { continue }
            $exe = Find-ExecutableNear -PathHint $root -ExeNames @("Natron.exe")
            if ($exe) { $hits.Add($exe) }
            Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like "Natron*" } |
                ForEach-Object {
                    $exe = Find-ExecutableNear -PathHint $_.FullName -ExeNames @("Natron.exe")
                    if ($exe) { $hits.Add($exe) }
                }
        }
    }
    return @($hits | Select-Object -Unique)
}

function Find-ResolveInstall {
    $hits = New-Object System.Collections.Generic.List[string]
    foreach ($location in (Get-UninstallInstallLocations -NamePatterns @("DaVinci Resolve*", "DaVinci Resolve"))) {
        $exe = Find-ExecutableNear -PathHint $location -ExeNames @("Resolve.exe")
        if ($exe) { $hits.Add($exe) }
    }
    foreach ($drive in Get-FixedDrives) {
        $candidates = @(
            (Join-Path $drive "Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe"),
            (Join-Path $drive "Blackmagic Design\DaVinci Resolve\Resolve.exe"),
            (Join-Path $drive "DaVinci Resolve\Resolve.exe")
        )
        foreach ($candidate in $candidates) {
            if (Test-Path -LiteralPath $candidate) { $hits.Add((Resolve-Path -LiteralPath $candidate).Path) }
        }
    }
    return @($hits | Select-Object -Unique)
}

function Find-ComfyInstall {
    param([string]$ConfigFile = "")
    $hits = New-Object System.Collections.Generic.List[string]
    if ($ConfigFile -and (Test-Path -LiteralPath $ConfigFile)) {
        try {
            $cfg = Get-Content -LiteralPath $ConfigFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg.comfy_dir -and (Test-ComfyDir $cfg.comfy_dir)) { $hits.Add($cfg.comfy_dir) }
        } catch {}
    }
    if ($env:GENPULSE_COMFY_DIR -and (Test-ComfyDir $env:GENPULSE_COMFY_DIR)) {
        $hits.Add($env:GENPULSE_COMFY_DIR)
    }
    foreach ($drive in Get-FixedDrives) {
        foreach ($name in @("ComfyUI", "ComfyUI_windows_portable\ComfyUI")) {
            $candidate = Join-Path $drive $name
            if (Test-ComfyDir $candidate) { $hits.Add($candidate) }
        }
        $portable = Join-Path $drive "ComfyUI_windows_portable"
        if (Test-Path -LiteralPath (Join-Path $portable "ComfyUI\main.py")) {
            $hits.Add((Join-Path $portable "ComfyUI"))
        }
    }
    return @($hits | Select-Object -Unique)
}

function Find-ComfyPython {
    param([string]$ComfyDir)
    if (-not $ComfyDir) { return "" }
    $candidates = @(
        (Join-Path $ComfyDir "venv\Scripts\python.exe"),
        (Join-Path $ComfyDir ".venv\Scripts\python.exe"),
        (Join-Path $ComfyDir "python_embeded\python.exe"),
        (Join-Path (Split-Path $ComfyDir -Parent) "python_embeded\python.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return ""
}

function Read-TextFile {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return "" }
    return [System.IO.File]::ReadAllText($Path)
}

function Write-TextFile {
    param([string]$Path, [string]$Text)
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $tmp = "$Path.tmp"
    [System.IO.File]::WriteAllText($tmp, $Text, $utf8)
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Get-NukeHookBlock {
    param([string]$ResourcesDir)
    return @(
        $script:NukeBegin
        "import nuke"
        "nuke.pluginAddPath(r`"$ResourcesDir`")"
        "import genpulse_nuke"
        $script:NukeEnd
        ""
    ) -join "`n"
}

function Remove-NukeHookBlock {
    param([string]$Text)
    if (-not $Text) { return "" }
    $pattern = "(?s)\r?\n?# BEGIN GenPulse hook.*?# END GenPulse hook\r?\n?"
    $cleaned = [regex]::Replace($Text, $pattern, "`n")
    $lines = $cleaned -split "\r?\n", -1
    $kept = foreach ($line in $lines) {
        if ($line -match "genpulse_nuke" -or $line -match "GenPulseOFX\.ofx\.bundle") { continue }
        $line
    }
    return (($kept -join "`n").TrimEnd() + "`n")
}

function Install-NukeHook {
    param(
        [string]$MenuPath,
        [string]$ResourcesDir
    )
    $existing = Read-TextFile $MenuPath
    $without = Remove-NukeHookBlock $existing
    if ($without -and -not $without.EndsWith("`n")) { $without += "`n" }
    if ($without) { $without += "`n" }
    $desired = $without + (Get-NukeHookBlock -ResourcesDir $ResourcesDir)
    Write-TextFile -Path $MenuPath -Text $desired
}

function Uninstall-NukeHook {
    param([string]$MenuPath)
    if (-not (Test-Path -LiteralPath $MenuPath)) { return }
    $cleaned = Remove-NukeHookBlock (Read-TextFile $MenuPath)
    if ($cleaned.Trim()) {
        Write-TextFile -Path $MenuPath -Text $cleaned
    } else {
        Remove-Item -LiteralPath $MenuPath -Force
    }
}

function Remove-NatronHookLines {
    param([string]$Text)
    if (-not $Text) { return "" }
    $kept = New-Object System.Collections.Generic.List[string]
    foreach ($line in ($Text -split "\r?\n", -1)) {
        if ($line -match "ComfyBridge hook" -or $line -match "GenPulse hook" -or $line -match "natron_initgui_snippet\.py") {
            continue
        }
        $kept.Add($line)
    }
    $joined = ($kept -join "`n").TrimEnd()
    if ($joined) { return $joined + "`n`n" }
    return ""
}

function Install-NatronHook {
    param(
        [string]$SnippetSource,
        [string]$SnippetDest,
        [string]$InitGuiPath
    )
    if (-not (Test-Path -LiteralPath $SnippetSource)) {
        throw "Natron hook snippet was not found: $SnippetSource"
    }
    $destDir = Split-Path $SnippetDest -Parent
    if (-not (Test-Path -LiteralPath $destDir)) {
        New-Item -ItemType Directory -Path $destDir -Force | Out-Null
    }
    Copy-Item -LiteralPath $SnippetSource -Destination $SnippetDest -Force
    $generic = ($SnippetDest -replace '\\', '/')
    $loader = "# $($script:NatronMarker)`nexec(open(r`"$generic`", encoding=`"utf-8`").read())`n"
    $existing = Read-TextFile $InitGuiPath
    $desired = (Remove-NatronHookLines $existing) + $loader
    Write-TextFile -Path $InitGuiPath -Text $desired
}

function Uninstall-NatronHook {
    param(
        [string]$InitGuiPath,
        [string]$SnippetDest
    )
    if (Test-Path -LiteralPath $InitGuiPath) {
        $cleaned = Remove-NatronHookLines (Read-TextFile $InitGuiPath)
        if ($cleaned.Trim()) {
            Write-TextFile -Path $InitGuiPath -Text $cleaned.TrimEnd() + "`n"
        } else {
            Remove-Item -LiteralPath $InitGuiPath -Force
        }
    }
    if (Test-Path -LiteralPath $SnippetDest) {
        Remove-Item -LiteralPath $SnippetDest -Force
    }
}

function Install-ResolveHook {
    param(
        [string]$HookSource,
        [string]$HookDest
    )
    if (-not (Test-Path -LiteralPath $HookSource)) {
        throw "Resolve hook was not found: $HookSource"
    }
    $dir = Split-Path $HookDest -Parent
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    Copy-Item -LiteralPath $HookSource -Destination $HookDest -Force
}

function Copy-DirectoryClean {
    param([string]$Source, [string]$Destination)
    if (Test-Path -LiteralPath $Destination) {
        Remove-Item -LiteralPath $Destination -Recurse -Force
    }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    robocopy $Source $Destination /E /XD __pycache__ /XF *.pyc .copied /NFL /NDL /NJH /NJS /NC /NS | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "Could not copy $Source to $Destination (robocopy $LASTEXITCODE)"
    }
}

function Install-OfxBundle {
    param([string]$BundleSource)
    $dest = Get-InstalledBundleDir
    $parent = Split-Path $dest -Parent
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    Copy-DirectoryClean -Source $BundleSource -Destination $dest
    $plugin = Join-Path $dest "Contents\Win64\GenPulseOFX.ofx"
    if (-not (Test-Path -LiteralPath $plugin)) {
        throw "The OFX plugin was not copied to $plugin"
    }
}

function Install-ComfyExtension {
    param(
        [string]$ComfyDir,
        [string]$ExtensionSource
    )
    if (-not (Test-ComfyDir $ComfyDir)) {
        throw "Not a ComfyUI folder: $ComfyDir"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $ExtensionSource "__init__.py"))) {
        throw "GenPulse ComfyUI extension was not found: $ExtensionSource"
    }
    $dest = Join-Path $ComfyDir "custom_nodes\GenPulse"
    Copy-DirectoryClean -Source $ExtensionSource -Destination $dest
}

function Test-AcesIoNodeDir {
    param([string]$NodeDir)
    $init = Join-Path $NodeDir "__init__.py"
    $nodes = Join-Path $NodeDir "nodes.py"
    return (Test-Path -LiteralPath $init -PathType Leaf) -and
        (Test-Path -LiteralPath $nodes -PathType Leaf) -and
        (Select-String -LiteralPath $nodes -Pattern '^\s*class\s+ACESIOEXRLoader\s*[:(]' -Quiet)
}

function Test-AcesIoInstalled {
    param([string]$ComfyDir)
    $custom = Join-Path $ComfyDir "custom_nodes"
    if (-not (Test-Path -LiteralPath $custom)) { return $false }
    foreach ($nodeDir in Get-ChildItem -LiteralPath $custom -Directory) {
        if (Test-AcesIoNodeDir $nodeDir.FullName) {
            return $true
        }
    }
    return $false
}

function Install-AcesIo {
    param([string]$ComfyDir, [string]$PythonExe)
    if (Test-AcesIoInstalled $ComfyDir) { return "already-installed" }
    $custom = Join-Path $ComfyDir "custom_nodes"
    $dest = Join-Path $custom "ComfyUI-ACES-IO"
    if (Test-Path -LiteralPath $dest) {
        throw "ComfyUI-ACES-IO exists but could not be recognized. Check $dest before installing."
    }
    if (-not $PythonExe) { throw "Could not find ComfyUI Python under $ComfyDir; cannot install ComfyUI-ACES-IO dependencies." }
    $temp = Join-Path $env:TEMP ("genpulse-aces-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $temp -Force | Out-Null
    try {
        $zip = Join-Path $temp "aces.zip"
        Invoke-WebRequest -Uri $script:AcesRepoZip -OutFile $zip -UseBasicParsing
        Expand-Archive -LiteralPath $zip -DestinationPath $temp -Force
        $extracted = Get-ChildItem -LiteralPath $temp -Directory | Where-Object { $_.Name -like "ComfyUI-ACES-IO*" } | Select-Object -First 1
        if (-not $extracted) { throw "The ACES-IO archive did not contain the expected folder." }
        if (-not (Test-AcesIoNodeDir $extracted.FullName)) { throw "The ACES-IO archive did not contain the EXR loader." }
        Install-PythonRequirements -PythonExe $PythonExe -RequirementsFile (Join-Path $extracted.FullName "requirements.txt") `
            -AdditionalPackages @("opencolorio>=2.3.0")
        Copy-DirectoryClean -Source $extracted.FullName -Destination $dest
        if (-not (Test-AcesIoInstalled $ComfyDir)) {
            throw "ComfyUI-ACES-IO was copied but its EXR loader could not be found in $dest."
        }
        return "installed"
    } finally {
        Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Install-PythonRequirements {
    param(
        [string]$PythonExe,
        [string]$RequirementsFile,
        [string[]]$AdditionalPackages = @()
    )
    if (-not (Test-Path -LiteralPath $PythonExe)) {
        throw "ComfyUI Python was not found: $PythonExe"
    }
    if (-not (Test-Path -LiteralPath $RequirementsFile)) {
        throw "requirements.txt was not found: $RequirementsFile"
    }
    $log = Join-Path $env:TEMP "genpulse-pip-install.log"
    & $PythonExe -m pip install --disable-pip-version-check -r $RequirementsFile @AdditionalPackages *>&1 |
        Tee-Object -FilePath $log | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "pip install failed. See $log"
    }
}

function ConvertTo-Hashtable {
    param($Object)
    $table = @{}
    if ($null -eq $Object) { return $table }
    foreach ($prop in $Object.PSObject.Properties) {
        $table[$prop.Name] = $prop.Value
    }
    return $table
}

function Read-ConfigTable {
    param([string]$ConfigFile)
    if (-not (Test-Path -LiteralPath $ConfigFile)) { return @{} }
    $raw = Read-TextFile $ConfigFile
    if (-not $raw.Trim()) { return @{} }
    return ConvertTo-Hashtable (ConvertFrom-Json $raw)
}

function Write-ConfigTable {
    param([string]$ConfigFile, [hashtable]$Table)
    $dir = Split-Path $ConfigFile -Parent
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $ordered = [ordered]@{}
    foreach ($key in @(
        "comfy_dir", "comfy_python", "comfy_url", "extra_args", "daemon_python", "daemon_src",
        "upload_format", "results_export_dir", "comfy_input_keep", "comfy_output_keep",
        "session_keep", "language", "sequence_chunk_frames", "sequence_io_pack",
        "color_space_aliases", "natron_exe"
    )) {
        if ($Table.ContainsKey($key)) { $ordered[$key] = $Table[$key] }
    }
    foreach ($key in $Table.Keys) {
        if (-not $ordered.Contains($key)) { $ordered[$key] = $Table[$key] }
    }
    $json = ($ordered | ConvertTo-Json -Depth 8)
    Write-TextFile -Path $ConfigFile -Text ($json + "`n")
}

function Update-GenPulseConfig {
    param(
        [string]$ConfigFile,
        [string]$ComfyDir,
        [string]$ComfyPython,
        [string]$BridgeDir,
        [string]$NatronExe = "",
        [switch]$ReplaceComfyPaths
    )
    $table = Read-ConfigTable $ConfigFile
    $hadComfy = $table.ContainsKey("comfy_dir") -and [string]$table["comfy_dir"]
    if ($ComfyDir -and ($ReplaceComfyPaths -or -not $hadComfy)) {
        $table["comfy_dir"] = $ComfyDir
        if ($ComfyPython) {
            $table["comfy_python"] = $ComfyPython
            $table["daemon_python"] = $ComfyPython
        }
    }
    if (-not $table.ContainsKey("comfy_url") -or -not [string]$table["comfy_url"]) {
        $table["comfy_url"] = "http://127.0.0.1:8188"
    }
    if (-not $table.ContainsKey("extra_args")) { $table["extra_args"] = @() }
    if ($BridgeDir) { $table["daemon_src"] = $BridgeDir }
    if (-not $table.ContainsKey("upload_format") -or -not [string]$table["upload_format"]) {
        $table["upload_format"] = "exr"
    }
    if (-not $table.ContainsKey("results_export_dir")) { $table["results_export_dir"] = "" }
    if (-not $table.ContainsKey("comfy_output_keep")) { $table["comfy_output_keep"] = 25 }
    if (-not $table.ContainsKey("comfy_input_keep")) { $table["comfy_input_keep"] = 25 }
    if (-not $table.ContainsKey("session_keep")) { $table["session_keep"] = 50 }
    if (-not $table.ContainsKey("language") -or -not [string]$table["language"]) { $table["language"] = "en" }
    if (-not $table.ContainsKey("sequence_chunk_frames")) { $table["sequence_chunk_frames"] = 32 }
    if (-not $table.ContainsKey("sequence_io_pack")) { $table["sequence_io_pack"] = "" }
    if (-not $table.ContainsKey("color_space_aliases")) {
        $table["color_space_aliases"] = @{ sRGB = @("sRGB", "Output - sRGB", "Output/Output - sRGB") }
    }
    if ($NatronExe) { $table["natron_exe"] = $NatronExe }
    elseif (-not $table.ContainsKey("natron_exe")) { $table["natron_exe"] = "" }
    if ($ComfyPython -and (-not $table.ContainsKey("comfy_python") -or -not [string]$table["comfy_python"])) {
        $table["comfy_python"] = $ComfyPython
        $table["daemon_python"] = $ComfyPython
    }
    Write-ConfigTable -ConfigFile $ConfigFile -Table $table
}

function Get-RunningHostProcesses {
    $names = @()
    Get-Process -ErrorAction SilentlyContinue | ForEach-Object {
        $n = $_.ProcessName
        if ($n -like "Nuke*" -or $n -eq "Natron" -or $n -eq "Resolve") { $names += $n }
    }
    return @($names | Select-Object -Unique)
}

function Install-UninstallEntry {
    param(
        [string]$UninstallCmd,
        [string]$InstallLocation
    )
    if (-not (Test-Path -LiteralPath $script:UninstallRegPath)) {
        New-Item -Path $script:UninstallRegPath -Force | Out-Null
    }
    New-ItemProperty -Path $script:UninstallRegPath -Name "DisplayName" -Value "GenPulse OFX" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $script:UninstallRegPath -Name "DisplayVersion" -Value (Get-GenPulseVersion) -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $script:UninstallRegPath -Name "Publisher" -Value "Burp" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $script:UninstallRegPath -Name "InstallLocation" -Value $InstallLocation -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $script:UninstallRegPath -Name "UninstallString" -Value "`"$UninstallCmd`"" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $script:UninstallRegPath -Name "NoModify" -Value 1 -PropertyType DWord -Force | Out-Null
    New-ItemProperty -Path $script:UninstallRegPath -Name "NoRepair" -Value 1 -PropertyType DWord -Force | Out-Null
}

function Copy-InstallerTools {
    param(
        [string]$Destination,
        [string]$SourceRoot
    )
    if (-not (Test-Path -LiteralPath $Destination)) {
        New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    }
    foreach ($name in @(
        "GenPulse.Install.ps1",
        "GenPulse.Cli.ps1",
        "GenPulseSetup.ps1",
        "Install-GenPulse.cmd",
        "Uninstall-GenPulse.cmd"
    )) {
        $src = Join-Path $SourceRoot $name
        if (Test-Path -LiteralPath $src) {
            Copy-Item -LiteralPath $src -Destination (Join-Path $Destination $name) -Force
        }
    }
}

function Invoke-GenPulseInstall {
    param(
        [string]$BundleSource,
        [string]$UserProfile,
        [string]$AppData,
        [string]$LocalAppData,
        [string]$NukePath = "",
        [string]$NatronPath = "",
        [string]$ResolvePath = "",
        [string]$ComfyDir = "",
        [switch]$SkipComfy,
        [switch]$InstallAces,
        [switch]$InstallPackages,
        [switch]$ReplaceComfyPaths,
        [scriptblock]$Log = { param($Message) Write-Host $Message }
    )

    $paths = Get-UserPaths -UserProfile $UserProfile -AppData $AppData -LocalAppData $LocalAppData
    if (-not $BundleSource) { $BundleSource = Find-BundleSource }
    if (-not $BundleSource) { throw "GenPulseOFX.ofx.bundle was not found next to the installer or in build\." }

    & $Log "Copying OFX bundle to $(Get-InstalledBundleDir)"
    Install-OfxBundle -BundleSource $BundleSource

    $resources = Get-InstalledResourcesDir
    $bridge = Get-InstalledBridgeDir

    if ($NukePath) {
        if (-not (Test-NukePath $NukePath)) { throw "Nuke was not found at $NukePath" }
        & $Log "Installing Nuke hook in $($paths.NukeMenu)"
        Install-NukeHook -MenuPath $paths.NukeMenu -ResourcesDir $resources
    }
    if ($NatronPath) {
        if (-not (Test-NatronPath $NatronPath)) { throw "Natron was not found at $NatronPath" }
        & $Log "Installing Natron hook in $($paths.NatronInitGui)"
        Install-NatronHook -SnippetSource (Join-Path $resources "natron_initgui_snippet.py") `
            -SnippetDest $paths.NatronSnippet -InitGuiPath $paths.NatronInitGui
    }
    if ($ResolvePath) {
        if (-not (Test-ResolvePath $ResolvePath)) { throw "DaVinci Resolve was not found at $ResolvePath" }
        & $Log "Copying Resolve hook to $($paths.ResolveHookFile)"
        Install-ResolveHook -HookSource (Join-Path $resources "genpulse_fusion.py") -HookDest $paths.ResolveHookFile
    }

    $comfyPython = ""
    if (-not $SkipComfy) {
        if (-not (Test-ComfyDir $ComfyDir)) { throw "Choose a ComfyUI folder that contains main.py and custom_nodes." }
        $comfyPython = Find-ComfyPython $ComfyDir
        & $Log "Copying ComfyUI extension to $ComfyDir\custom_nodes\GenPulse"
        Install-ComfyExtension -ComfyDir $ComfyDir -ExtensionSource (Join-Path $bridge "GenPulse")
        if ($InstallPackages) {
            if (-not $comfyPython) { throw "Could not find ComfyUI Python under $ComfyDir" }
            & $Log "Installing Python packages with $comfyPython"
            Install-PythonRequirements -PythonExe $comfyPython -RequirementsFile (Join-Path $bridge "requirements.txt")
        }
        if ($InstallAces) {
            if (Test-AcesIoInstalled $ComfyDir) {
                & $Log "ComfyUI-ACES-IO is already installed."
            } else {
                & $Log "Downloading and installing ComfyUI-ACES-IO"
                [void](Install-AcesIo -ComfyDir $ComfyDir -PythonExe $comfyPython)
            }
        } elseif (-not (Test-AcesIoInstalled $ComfyDir)) {
            & $Log "ComfyUI-ACES-IO was not found. EXR workflows need that custom node."
        }
    }

    $natronExe = ""
    if ($NatronPath) { $natronExe = Find-ExecutableNear -PathHint $NatronPath -ExeNames @("Natron.exe") }
    & $Log "Writing $($paths.ConfigFile)"
    Update-GenPulseConfig -ConfigFile $paths.ConfigFile -ComfyDir $ComfyDir -ComfyPython $comfyPython `
        -BridgeDir $bridge -NatronExe $natronExe -ReplaceComfyPaths:$ReplaceComfyPaths

    Copy-InstallerTools -Destination $paths.InstalledTools -SourceRoot (Get-InstallerRoot)
    $uninstallCmd = Join-Path $paths.InstalledTools "Uninstall-GenPulse.cmd"
    if (Test-Path -LiteralPath $uninstallCmd) {
        try { Install-UninstallEntry -UninstallCmd $uninstallCmd -InstallLocation (Get-InstalledBundleDir) } catch {
            & $Log "Could not write the Windows uninstall entry: $($_.Exception.Message)"
        }
    }
    & $Log "Install finished."
}

function Invoke-GenPulseUninstall {
    param(
        [string]$UserProfile,
        [string]$AppData,
        [string]$LocalAppData,
        [string]$ComfyDir = "",
        [scriptblock]$Log = { param($Message) Write-Host $Message }
    )
    $paths = Get-UserPaths -UserProfile $UserProfile -AppData $AppData -LocalAppData $LocalAppData
    $bundle = Get-InstalledBundleDir
    if (Test-Path -LiteralPath $bundle) {
        & $Log "Removing $bundle"
        Remove-Item -LiteralPath $bundle -Recurse -Force
    }
    & $Log "Removing Nuke hook block from $($paths.NukeMenu)"
    Uninstall-NukeHook -MenuPath $paths.NukeMenu
    & $Log "Removing Natron hook from $($paths.NatronInitGui)"
    Uninstall-NatronHook -InitGuiPath $paths.NatronInitGui -SnippetDest $paths.NatronSnippet
    if (Test-Path -LiteralPath $paths.ResolveHookFile) {
        & $Log "Removing Resolve hook $($paths.ResolveHookFile)"
        Remove-Item -LiteralPath $paths.ResolveHookFile -Force
        $resolveDir = $paths.ResolveHookDir
        if ((Test-Path -LiteralPath $resolveDir) -and -not (Get-ChildItem -LiteralPath $resolveDir -Force | Select-Object -First 1)) {
            Remove-Item -LiteralPath $resolveDir -Force
        }
    }
    if (-not $ComfyDir) {
        $cfg = Read-ConfigTable $paths.ConfigFile
        if ($cfg.ContainsKey("comfy_dir")) { $ComfyDir = [string]$cfg["comfy_dir"] }
    }
    if ($ComfyDir) {
        $ext = Join-Path $ComfyDir "custom_nodes\GenPulse"
        if (Test-Path -LiteralPath $ext) {
            & $Log "Removing ComfyUI extension $ext"
            Remove-Item -LiteralPath $ext -Recurse -Force
        }
    }
    if (Test-Path -LiteralPath $script:UninstallRegPath) {
        Remove-Item -LiteralPath $script:UninstallRegPath -Recurse -Force -ErrorAction SilentlyContinue
    }
    & $Log "Uninstall finished. config.json, logs, saved results and ComfyUI-ACES-IO were left in place."
}
