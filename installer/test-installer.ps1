# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# Non-admin tests for installer hook, config and path helpers.
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "GenPulse.Install.ps1")

$failed = 0
function Assert-True($Condition, $Message) {
    if (-not $Condition) {
        Write-Host "FAIL  $Message"
        $script:failed++
    } else {
        Write-Host "PASS  $Message"
    }
}

$temp = Join-Path $env:TEMP ("genpulse-installer-test-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $temp | Out-Null
try {
    $menu = Join-Path $temp "menu.py"
    Set-Content -LiteralPath $menu -Value "import existing_plugin`n" -Encoding ASCII
    Install-NukeHook -MenuPath $menu -ResourcesDir "C:\Program Files\Common Files\OFX\Plugins\GenPulseOFX.ofx.bundle\Contents\Resources"
    $first = Get-Content -LiteralPath $menu -Raw
    Assert-True ($first -match "BEGIN GenPulse hook") "Nuke hook block is written"
    Assert-True ($first -match "import existing_plugin") "Existing Nuke menu.py content is kept"
    Install-NukeHook -MenuPath $menu -ResourcesDir "D:\OFX\GenPulseOFX.ofx.bundle\Contents\Resources"
    $second = Get-Content -LiteralPath $menu -Raw
    $beginCount = ([regex]::Matches($second, "BEGIN GenPulse hook")).Count
    Assert-True ($beginCount -eq 1) "Reinstalling the Nuke hook does not duplicate the block"
    Assert-True ($second -match [regex]::Escape("D:\OFX\GenPulseOFX.ofx.bundle\Contents\Resources")) "Nuke hook path is updated on reinstall"
    Uninstall-NukeHook -MenuPath $menu
    $after = Get-Content -LiteralPath $menu -Raw
    Assert-True ($after -match "import existing_plugin") "Uninstall keeps other Nuke menu.py lines"
    Assert-True ($after -notmatch "genpulse_nuke") "Uninstall removes the GenPulse Nuke hook"

    $initGui = Join-Path $temp "initGui.py"
    $snippetSrc = Join-Path $temp "natron_initgui_snippet.py"
    $snippetDest = Join-Path $temp "config\natron_initgui_snippet.py"
    Set-Content -LiteralPath $snippetSrc -Value "# snippet`n" -Encoding ASCII
    Set-Content -LiteralPath $initGui -Value "print('keep me')`n" -Encoding ASCII
    Install-NatronHook -SnippetSource $snippetSrc -SnippetDest $snippetDest -InitGuiPath $initGui
    Install-NatronHook -SnippetSource $snippetSrc -SnippetDest $snippetDest -InitGuiPath $initGui
    $natronText = Get-Content -LiteralPath $initGui -Raw
    $markerCount = ([regex]::Matches($natronText, "GenPulse hook")).Count
    Assert-True ($markerCount -eq 1) "Reinstalling the Natron hook does not duplicate the loader"
    Assert-True ($natronText -match "keep me") "Existing Natron initGui.py content is kept"
    Assert-True (Test-Path -LiteralPath $snippetDest) "Natron snippet is copied to the config folder"
    Uninstall-NatronHook -InitGuiPath $initGui -SnippetDest $snippetDest
    $natronAfter = Get-Content -LiteralPath $initGui -Raw
    Assert-True ($natronAfter -match "keep me") "Uninstall keeps other Natron initGui.py lines"
    Assert-True ($natronAfter -notmatch "natron_initgui_snippet") "Uninstall removes the Natron loader"

    $hookSrc = Join-Path $temp "genpulse_fusion.py"
    $hookDest = Join-Path $temp "Scripts\Comp\GenPulse\genpulse_fusion.py"
    Set-Content -LiteralPath $hookSrc -Value "# fusion hook`n" -Encoding ASCII
    Install-ResolveHook -HookSource $hookSrc -HookDest $hookDest
    Assert-True (Test-Path -LiteralPath $hookDest) "Resolve hook is copied to Scripts\\Comp\\GenPulse"
    Install-ResolveHook -HookSource $hookSrc -HookDest $hookDest
    Assert-True ((Get-Content -LiteralPath $hookDest -Raw) -match "fusion hook") "Resolve hook can be recopied on reinstall"

    $config = Join-Path $temp "config.json"
    Update-GenPulseConfig -ConfigFile $config -ComfyDir "D:\ComfyUI" -ComfyPython "D:\ComfyUI\venv\Scripts\python.exe" -BridgeDir "C:\bridge" -ReplaceComfyPaths
    $table = Read-ConfigTable $config
    Assert-True ($table["comfy_dir"] -eq "D:\ComfyUI") "Installer writes comfy_dir to config.json"
    Assert-True ($table["daemon_src"] -eq "C:\bridge") "Installer writes daemon_src to config.json"
    $table["language"] = "es"
    $table["session_keep"] = 9
    Write-ConfigTable -ConfigFile $config -Table $table
    Update-GenPulseConfig -ConfigFile $config -ComfyDir "E:\OtherComfy" -ComfyPython "E:\OtherComfy\venv\Scripts\python.exe" -BridgeDir "C:\bridge-new"
    $kept = Read-ConfigTable $config
    Assert-True ($kept["comfy_dir"] -eq "D:\ComfyUI") "Reinstall keeps the existing ComfyUI folder unless replacement is requested"
    Assert-True ($kept["language"] -eq "es") "Reinstall keeps saved language"
    Assert-True ([int]$kept["session_keep"] -eq 9) "Reinstall keeps saved retention settings"
    Assert-True ($kept["daemon_src"] -eq "C:\bridge-new") "Reinstall updates daemon_src to the installed bridge"
    Update-GenPulseConfig -ConfigFile $config -ComfyDir "E:\OtherComfy" -ComfyPython "E:\OtherComfy\venv\Scripts\python.exe" -BridgeDir "C:\bridge-new" -ReplaceComfyPaths
    $replaced = Read-ConfigTable $config
    Assert-True ($replaced["comfy_dir"] -eq "E:\OtherComfy") "Installer updates comfy_dir when the user chooses another folder"

    $comfy = Join-Path $temp "ComfyUI"
    New-Item -ItemType Directory -Path (Join-Path $comfy "custom_nodes") | Out-Null
    Set-Content -LiteralPath (Join-Path $comfy "main.py") -Value "print('comfy')`n" -Encoding ASCII
    Assert-True (Test-ComfyDir $comfy) "ComfyUI folder validation accepts main.py and custom_nodes"
    Assert-True (-not (Test-ComfyDir $temp)) "ComfyUI folder validation rejects a folder without main.py"

    $natronRoot = Join-Path $temp "Natron"
    New-Item -ItemType Directory -Path (Join-Path $natronRoot "bin") | Out-Null
    Set-Content -LiteralPath (Join-Path $natronRoot "bin\Natron.exe") -Value "natron" -Encoding ASCII
    Assert-True (Test-NatronPath $natronRoot) "Natron folder validation finds bin\\Natron.exe"

    $extSrc = Join-Path $temp "ext-src"
    New-Item -ItemType Directory -Path (Join-Path $extSrc "js") | Out-Null
    Set-Content -LiteralPath (Join-Path $extSrc "__init__.py") -Value "# ext`n" -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $extSrc "js\genpulse.js") -Value "// js`n" -Encoding ASCII
    Install-ComfyExtension -ComfyDir $comfy -ExtensionSource $extSrc
    Assert-True (Test-Path -LiteralPath (Join-Path $comfy "custom_nodes\GenPulse\__init__.py")) "ComfyUI extension is copied to custom_nodes\\GenPulse"

    $genpulseNodes = Join-Path $comfy "custom_nodes\GenPulse"
    Set-Content -LiteralPath (Join-Path $genpulseNodes "reference.js") -Value 'const loader = "ACESIOEXRLoader";' -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $genpulseNodes "nodes.py") -Value 'loader = "ACESIOEXRLoader"' -Encoding ASCII
    Assert-True (-not (Test-AcesIoInstalled $comfy)) "References to the ACES loader do not count as an installation"

    $archiveRoot = Join-Path $temp "archive\ComfyUI-ACES-IO-main"
    New-Item -ItemType Directory -Path $archiveRoot -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $archiveRoot "__init__.py") -Value "# ACES" -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $archiveRoot "nodes.py") -Value "class ACESIOEXRLoader:" -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $archiveRoot "requirements.txt") -Value "numpy" -Encoding ASCII
    $archive = Join-Path $temp "aces-test.zip"
    Compress-Archive -Path $archiveRoot -DestinationPath $archive

    & {
        function Invoke-WebRequest {
            param($Uri, $OutFile, [switch]$UseBasicParsing)
            Copy-Item -LiteralPath $archive -Destination $OutFile
        }
        function Install-PythonRequirements {
            param($PythonExe, $RequirementsFile, $AdditionalPackages)
            throw "Dependency installation failed"
        }
        $rejected = $false
        try { Install-AcesIo -ComfyDir $comfy -PythonExe "test-python.exe" } catch { $rejected = $true }
        Assert-True ($rejected -and -not (Test-Path -LiteralPath (Join-Path $comfy "custom_nodes\ComfyUI-ACES-IO"))) "Dependency failure is reported without leaving a partial node"
    }

    & {
        function Invoke-WebRequest {
            param($Uri, $OutFile, [switch]$UseBasicParsing)
            Copy-Item -LiteralPath $archive -Destination $OutFile
        }
        function Install-PythonRequirements {
            param($PythonExe, $RequirementsFile, $AdditionalPackages)
            Assert-True ((Test-Path -LiteralPath $RequirementsFile) -and ($AdditionalPackages -contains "opencolorio>=2.3.0")) "ACES installation requests its dependencies"
        }
        $result = Install-AcesIo -ComfyDir $comfy -PythonExe "test-python.exe"
        Assert-True ($result -eq "installed") "ACES is installed when only references exist"
        Assert-True (Test-AcesIoInstalled $comfy) "Installed ACES implementation is detected"
        Assert-True ((Install-AcesIo -ComfyDir $comfy) -eq "already-installed") "Existing ACES installation is left untouched"
    }

    $renamedComfy = Join-Path $temp "renamed-comfy"
    $renamedNode = Join-Path $renamedComfy "custom_nodes\renamed-aces"
    New-Item -ItemType Directory -Path $renamedNode -Force | Out-Null
    Copy-Item -Path (Join-Path $archiveRoot "*") -Destination $renamedNode
    Assert-True (Test-AcesIoInstalled $renamedComfy) "ACES installation is detected in a renamed node folder"

    $invalidComfy = Join-Path $temp "invalid-comfy"
    $invalidNode = Join-Path $invalidComfy "custom_nodes\ComfyUI-ACES-IO"
    New-Item -ItemType Directory -Path $invalidNode -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $invalidNode "keep.txt") -Value "keep" -Encoding ASCII
    $rejected = $false
    try { Install-AcesIo -ComfyDir $invalidComfy -PythonExe "test-python.exe" } catch { $rejected = $true }
    Assert-True ($rejected -and (Test-Path -LiteralPath (Join-Path $invalidNode "keep.txt"))) "Unrecognized existing ACES folder is not overwritten"
} finally {
    Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
}

if ($failed -gt 0) {
    Write-Host "$failed installer tests failed"
    exit 1
}
Write-Host "All installer tests passed"
exit 0
