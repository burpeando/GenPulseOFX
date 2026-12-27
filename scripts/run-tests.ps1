# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# Run every GenPulse suite selected by tests/suite.json.
# Default: unit and component layers for this OS, host "any".
#   .\scripts\run-tests.ps1
#   .\scripts\run-tests.ps1 -Layer integration -Host natron
#   .\scripts\run-tests.ps1 -Layer all
#   .\scripts\run-tests.ps1 -Os windows
param(
    [string]$Layer = "",
    [string]$Os = "",
    [Alias("Host")]
    [string]$HostName = ""
)

# Continue: test programs write progress to stderr, and that must not abort the run.
$ErrorActionPreference = "Continue"
$Root = (Resolve-Path "$PSScriptRoot\..").Path
$Build = Join-Path $Root "build"
$ManifestPath = Join-Path $Root "tests\suite.json"

function Current-OsName {
    if ($env:OS -eq "Windows_NT") { return "windows" }
    if ($IsMacOS) { return "macos" }
    return "linux"
}

$manifest = Get-Content -Raw -Path $ManifestPath | ConvertFrom-Json
$suites = @($manifest.suites)

$runLayers = @("unit", "component")
if ($Layer -eq "all") {
    $runLayers = @("all")
} elseif ($Layer -ne "") {
    $runLayers = @($Layer.Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" })
}

$runOs = Current-OsName
if ($Os -ne "") { $runOs = $Os.Trim().ToLower() }

$runHost = "any"
if ($HostName -ne "") { $runHost = $HostName.Trim().ToLower() }

Write-Host ("Regression run: layer={0} os={1} host={2}" -f ($runLayers -join ","), $runOs, $runHost)

$selected = New-Object System.Collections.Generic.List[object]
$skipped = New-Object System.Collections.Generic.List[object]

foreach ($suite in $suites) {
    $reasons = New-Object System.Collections.Generic.List[string]
    $layerOk = ($runLayers -contains "all") -or ($runLayers -contains [string]$suite.layer)
    if (-not $layerOk) { $reasons.Add("layer=$($suite.layer)") }
    $suiteOs = [string]$suite.os
    if ($suiteOs -ne "any" -and $suiteOs -ne $runOs) { $reasons.Add("os=$suiteOs") }
    $suiteHost = [string]$suite.host
    if ($suiteHost -ne "any" -and $suiteHost -ne $runHost) { $reasons.Add("host=$suiteHost") }
    if ($reasons.Count -eq 0) {
        $selected.Add($suite)
    } else {
        $skipped.Add([pscustomobject]@{ Id = [string]$suite.id; Reason = ($reasons -join ", ") })
    }
}

foreach ($skip in $skipped) {
    Write-Host ("SKIP  {0}  {1} (run host={2}, os={3})" -f $skip.Id, $skip.Reason, $runHost, $runOs)
}

$passed = New-Object System.Collections.Generic.List[string]
$failed = New-Object System.Collections.Generic.List[string]

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$ArgumentList = @()
    )
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $FilePath @ArgumentList 2>&1
        return @{ Code = $LASTEXITCODE; Output = @($output) }
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Write-NativeOutput($output) {
    foreach ($line in @($output)) {
        if ($null -eq $line) { continue }
        if ($line -is [System.Management.Automation.ErrorRecord]) {
            $message = [string]$line.Exception.Message
            if (-not [string]::IsNullOrWhiteSpace($message)) { Write-Host $message }
        } else {
            Write-Host $line
        }
    }
}

function Add-Outcome([string]$id, [int]$code) {
    if ($code -eq 0) {
        Write-Host "PASS  $id"
        $script:passed.Add($id)
    } else {
        Write-Host "FAIL  $id"
        $script:failed.Add($id)
    }
}

$cpp = @($selected | Where-Object { $_.kind -eq "ctest" })
if ($cpp.Count -gt 0) {
    if (-not (Test-Path $Build)) {
        Write-Host "C++ tests need a CMake build directory at $Build."
        foreach ($suite in $cpp) { Add-Outcome $suite.id 1 }
        $cpp = @()
    } elseif (-not (Get-Command cmake -ErrorAction SilentlyContinue) -or -not (Get-Command ctest -ErrorAction SilentlyContinue)) {
        Write-Host "cmake and ctest must be on PATH to run the C++ suites."
        foreach ($suite in $cpp) { Add-Outcome $suite.id 1 }
        $cpp = @()
    } else {
        Write-Host "Building C++ tests..."
        $built = Invoke-Native cmake @("--build", $Build, "--config", "Release", "--target", "genpulse_tests")
        Write-NativeOutput $built.Output
        if ($built.Code -ne 0) {
            Write-Host "C++ test build failed."
            foreach ($suite in $cpp) { Add-Outcome $suite.id 1 }
            $cpp = @()
        }
    }
}

foreach ($suite in $cpp) {
    Write-Host "RUN   $($suite.id)"
    $pattern = "^{0}$" -f [regex]::Escape([string]$suite.name)
    $ctest = Invoke-Native ctest @("--test-dir", $Build, "-C", "Release", "-R", $pattern, "--output-on-failure")
    $code = $ctest.Code
    Write-NativeOutput $ctest.Output
    $text = ($ctest.Output | Out-String)
    if ($text -match "No tests were found") { $code = 1 }
    Add-Outcome $suite.id $code
}

Push-Location $Root
try {
    foreach ($suite in @($selected | Where-Object { $_.kind -eq "python" })) {
        Write-Host "RUN   $($suite.id)"
        if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
            Write-Host "python must be on PATH to run $($suite.id)."
            Add-Outcome $suite.id 1
            continue
        }
        $python = Invoke-Native python @("-m", "unittest", [string]$suite.module)
        $code = $python.Code
        Write-NativeOutput $python.Output
        $text = ($python.Output | Out-String)
        $ran = 0
        $skippedTests = 0
        if ($text -match "Ran (\d+) tests?") { $ran = [int]$Matches[1] }
        if ($text -match "OK \(skipped=(\d+)\)") { $skippedTests = [int]$Matches[1] }
        if ($code -eq 0 -and $ran -gt 0 -and $skippedTests -eq $ran) {
            Write-Host "SKIP  $($suite.id)  every test in the suite skipped"
            $script:skipped.Add([pscustomobject]@{ Id = [string]$suite.id; Reason = "every test in the suite skipped" })
        } else {
            Add-Outcome $suite.id $code
        }
    }

    foreach ($suite in @($selected | Where-Object { $_.kind -eq "node" })) {
        Write-Host "RUN   $($suite.id)"
        if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
            Write-Host "node must be on PATH to run $($suite.id)."
            Add-Outcome $suite.id 1
            continue
        }
        $node = Invoke-Native node @("--test", (Join-Path $Root $suite.script))
        Write-NativeOutput $node.Output
        Add-Outcome $suite.id $node.Code
    }
} finally {
    Pop-Location
}

Write-Host "----"
Write-Host ("{0} passed, {1} failed, {2} skipped" -f $passed.Count, $failed.Count, $skipped.Count)

if ($failed.Count -gt 0 -or $passed.Count -eq 0) {
    if ($passed.Count -eq 0 -and $failed.Count -eq 0) {
        Write-Host "No suites passed."
    }
    exit 1
}
exit 0
