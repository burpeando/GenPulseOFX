# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# Windows GUI installer for GenPulse. Re-run it after installing a new host.

param(
    [string]$UserProfile = "",
    [string]$AppData = "",
    [string]$LocalAppData = "",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
. (Join-Path $PSScriptRoot "GenPulse.Install.ps1")

if (-not $UserProfile) { $UserProfile = $env:USERPROFILE }
if (-not $AppData) { $AppData = $env:APPDATA }
if (-not $LocalAppData) { $LocalAppData = $env:LOCALAPPDATA }

if (-not (Test-IsAdministrator)) {
    $argList = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"",
        "-UserProfile", "`"$UserProfile`"",
        "-AppData", "`"$AppData`"",
        "-LocalAppData", "`"$LocalAppData`""
    )
    if ($Uninstall) { $argList += "-Uninstall" }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "powershell.exe"
    $psi.Arguments = ($argList -join " ")
    $psi.Verb = "runas"
    $psi.UseShellExecute = $true
    try {
        [Diagnostics.Process]::Start($psi) | Out-Null
    } catch {
        [System.Windows.Forms.MessageBox]::Show("GenPulse setup needs administrator permission to copy the OFX plugin.", "GenPulse") | Out-Null
    }
    exit 0
}

[System.Windows.Forms.Application]::EnableVisualStyles()

$paths = Get-UserPaths -UserProfile $UserProfile -AppData $AppData -LocalAppData $LocalAppData
$spanish = [System.Globalization.CultureInfo]::CurrentUICulture.TwoLetterISOLanguageName -eq "es"

function T([string]$En, [string]$Es) {
    if ($spanish) { return $Es }
    return $En
}

function Add-Log([System.Windows.Forms.TextBox]$Box, [string]$Message) {
    $Box.AppendText(("[{0}] {1}`r`n" -f (Get-Date -Format "HH:mm:ss"), $Message))
}

function Pick-File([string]$Filter, [string]$Current) {
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Filter = $Filter
    if ($Current -and (Test-Path -LiteralPath $Current)) {
        if (Test-Path -LiteralPath $Current -PathType Leaf) {
            $dialog.InitialDirectory = Split-Path $Current -Parent
            $dialog.FileName = Split-Path $Current -Leaf
        } else {
            $dialog.InitialDirectory = $Current
        }
    }
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $dialog.FileName }
    return ""
}

function Pick-Folder([string]$Current) {
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    if ($Current -and (Test-Path -LiteralPath $Current)) { $dialog.SelectedPath = $Current }
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { return $dialog.SelectedPath }
    return ""
}

$form = New-Object System.Windows.Forms.Form
$form.Text = "GenPulse $(Get-GenPulseVersion)"
$form.Size = New-Object System.Drawing.Size(760, 700)
$form.StartPosition = "CenterScreen"
$form.MinimumSize = New-Object System.Drawing.Size(760, 700)

$title = New-Object System.Windows.Forms.Label
$title.Location = New-Object System.Drawing.Point(16, 12)
$title.Size = New-Object System.Drawing.Size(710, 36)
$title.Text = T "Install GenPulse for Nuke, Natron and DaVinci Resolve. You can run this setup again after installing another host." "Instala GenPulse para Nuke, Natron y DaVinci Resolve. Puedes volver a ejecutar este instalador si luego agregas otro host."
$form.Controls.Add($title)

function New-HostRow {
    param($Top, $Label, $Detected)
    $check = New-Object System.Windows.Forms.CheckBox
    $check.Location = New-Object System.Drawing.Point(20, $Top)
    $check.Size = New-Object System.Drawing.Size(120, 24)
    $check.Text = $Label
    $check.Checked = [bool]$Detected
    $form.Controls.Add($check)

    $box = New-Object System.Windows.Forms.TextBox
    $box.Location = New-Object System.Drawing.Point(145, $Top)
    $box.Size = New-Object System.Drawing.Size(470, 24)
    $box.Text = [string]$Detected
    $form.Controls.Add($box)

    $browse = New-Object System.Windows.Forms.Button
    $browse.Location = New-Object System.Drawing.Point(625, ($Top - 1))
    $browse.Size = New-Object System.Drawing.Size(100, 26)
    $browse.Text = T "Browse..." "Buscar..."
    $form.Controls.Add($browse)

    return [pscustomobject]@{ Check = $check; Path = $box; Browse = $browse }
}

$nukeFound = @(Find-NukeInstall)
$natronFound = @(Find-NatronInstall)
$resolveFound = @(Find-ResolveInstall)
$comfyFound = @(Find-ComfyInstall -ConfigFile $paths.ConfigFile)

$nukeRow = New-HostRow 56 "Nuke" ($(if ($nukeFound) { $nukeFound[0] } else { "" }))
$natronRow = New-HostRow 88 "Natron" ($(if ($natronFound) { $natronFound[0] } else { "" }))
$resolveRow = New-HostRow 120 "Resolve" ($(if ($resolveFound) { $resolveFound[0] } else { "" }))

$nukeRow.Browse.Add_Click({
    $picked = Pick-File "Nuke|Nuke*.exe;NukeX*.exe|Programs|*.exe" $nukeRow.Path.Text
    if ($picked) { $nukeRow.Path.Text = $picked; $nukeRow.Check.Checked = $true }
})
$natronRow.Browse.Add_Click({
    $picked = Pick-File "Natron|Natron.exe|Programs|*.exe" $natronRow.Path.Text
    if ($picked) { $natronRow.Path.Text = $picked; $natronRow.Check.Checked = $true }
})
$resolveRow.Browse.Add_Click({
    $picked = Pick-File "Resolve|Resolve.exe|Programs|*.exe" $resolveRow.Path.Text
    if ($picked) { $resolveRow.Path.Text = $picked; $resolveRow.Check.Checked = $true }
})

$comfyLabel = New-Object System.Windows.Forms.Label
$comfyLabel.Location = New-Object System.Drawing.Point(20, 160)
$comfyLabel.Size = New-Object System.Drawing.Size(120, 24)
$comfyLabel.Text = "ComfyUI"
$form.Controls.Add($comfyLabel)

$comfyBox = New-Object System.Windows.Forms.TextBox
$comfyBox.Location = New-Object System.Drawing.Point(145, 158)
$comfyBox.Size = New-Object System.Drawing.Size(470, 24)
$existingConfig = Read-ConfigTable $paths.ConfigFile
if ($existingConfig.ContainsKey("comfy_dir") -and [string]$existingConfig["comfy_dir"]) {
    $comfyBox.Text = [string]$existingConfig["comfy_dir"]
} elseif ($comfyFound) {
    $comfyBox.Text = [string]$comfyFound[0]
}
$form.Controls.Add($comfyBox)

$comfyBrowse = New-Object System.Windows.Forms.Button
$comfyBrowse.Location = New-Object System.Drawing.Point(625, 157)
$comfyBrowse.Size = New-Object System.Drawing.Size(100, 26)
$comfyBrowse.Text = T "Browse..." "Buscar..."
$comfyBrowse.Add_Click({
    $picked = Pick-Folder $comfyBox.Text
    if ($picked) { $comfyBox.Text = $picked }
})
$form.Controls.Add($comfyBrowse)

$skipComfy = New-Object System.Windows.Forms.CheckBox
$skipComfy.Location = New-Object System.Drawing.Point(145, 188)
$skipComfy.Size = New-Object System.Drawing.Size(560, 22)
$skipComfy.Text = T "Skip ComfyUI for now" "Omitir ComfyUI por ahora"
$form.Controls.Add($skipComfy)

$installPackages = New-Object System.Windows.Forms.CheckBox
$installPackages.Location = New-Object System.Drawing.Point(145, 212)
$installPackages.Size = New-Object System.Drawing.Size(560, 22)
$installPackages.Checked = $true
$installPackages.Text = T "Install Python packages from requirements.txt" "Instalar paquetes de Python de requirements.txt"
$form.Controls.Add($installPackages)

$installAces = New-Object System.Windows.Forms.CheckBox
$installAces.Location = New-Object System.Drawing.Point(145, 236)
$installAces.Size = New-Object System.Drawing.Size(560, 22)
$installAces.Checked = $true
$installAces.Text = T "Install ComfyUI-ACES-IO if it is missing" "Instalar ComfyUI-ACES-IO si falta"
$form.Controls.Add($installAces)

$hint = New-Object System.Windows.Forms.Label
$hint.Location = New-Object System.Drawing.Point(20, 264)
$hint.Size = New-Object System.Drawing.Size(705, 48)
$hint.Text = T "If a host is on another drive, use Browse. Resolve keeps a manual hook: after setup, run Workspace > Scripts > GenPulse > genpulse_fusion once per session. Settings will reuse the ComfyUI folder saved here." "Si un host esta en otro disco, usa Buscar. El hook de Resolve sigue siendo manual: despues de instalar, ejecuta Workspace > Scripts > GenPulse > genpulse_fusion una vez por sesion. Settings reutilizara la carpeta de ComfyUI guardada aqui."
$form.Controls.Add($hint)

$log = New-Object System.Windows.Forms.TextBox
$log.Location = New-Object System.Drawing.Point(20, 318)
$log.Size = New-Object System.Drawing.Size(705, 270)
$log.Multiline = $true
$log.ScrollBars = "Vertical"
$log.ReadOnly = $true
$form.Controls.Add($log)

$installBtn = New-Object System.Windows.Forms.Button
$installBtn.Location = New-Object System.Drawing.Point(20, 604)
$installBtn.Size = New-Object System.Drawing.Size(140, 32)
$installBtn.Text = T "Install" "Instalar"
$form.Controls.Add($installBtn)

$uninstallBtn = New-Object System.Windows.Forms.Button
$uninstallBtn.Location = New-Object System.Drawing.Point(170, 604)
$uninstallBtn.Size = New-Object System.Drawing.Size(140, 32)
$uninstallBtn.Text = T "Uninstall" "Desinstalar"
$form.Controls.Add($uninstallBtn)

$closeBtn = New-Object System.Windows.Forms.Button
$closeBtn.Location = New-Object System.Drawing.Point(585, 604)
$closeBtn.Size = New-Object System.Drawing.Size(140, 32)
$closeBtn.Text = T "Close" "Cerrar"
$closeBtn.Add_Click({ $form.Close() })
$form.Controls.Add($closeBtn)

$bundle = Find-BundleSource
if ($bundle) {
    Add-Log $log ((T "Bundle found:" "Bundle encontrado:") + " $bundle")
} else {
    Add-Log $log (T "GenPulseOFX.ofx.bundle was not found. Build the plugin or use the packaged setup folder." "No se encontro GenPulseOFX.ofx.bundle. Compila el plugin o usa la carpeta empaquetada del instalador.")
}
if ($existingConfig.ContainsKey("comfy_dir") -and [string]$existingConfig["comfy_dir"]) {
    Add-Log $log (T "Existing config.json found. ComfyUI is prefilled and other preferences will be kept." "Se encontro config.json. ComfyUI ya viene rellenado y se conservaran las demas preferencias.")
}

$installBtn.Add_Click({
    try {
        $running = @(Get-RunningHostProcesses)
        if ($running.Count -gt 0) {
            $answer = [System.Windows.Forms.MessageBox]::Show(
                ((T "Close these hosts before installing:" "Cierra estos hosts antes de instalar:") + " " + ($running -join ", ")),
                "GenPulse",
                [System.Windows.Forms.MessageBoxButtons]::OKCancel
            )
            if ($answer -ne [System.Windows.Forms.DialogResult]::OK) { return }
        }
        if ($nukeRow.Check.Checked -and -not (Test-NukePath $nukeRow.Path.Text)) {
            throw (T "Choose a valid Nuke executable, or uncheck Nuke." "Elige un ejecutable valido de Nuke, o desmarca Nuke.")
        }
        if ($natronRow.Check.Checked -and -not (Test-NatronPath $natronRow.Path.Text)) {
            throw (T "Choose a valid Natron executable, or uncheck Natron." "Elige un ejecutable valido de Natron, o desmarca Natron.")
        }
        if ($resolveRow.Check.Checked -and -not (Test-ResolvePath $resolveRow.Path.Text)) {
            throw (T "Choose a valid Resolve executable, or uncheck Resolve." "Elige un ejecutable valido de Resolve, o desmarca Resolve.")
        }
        if (-not $skipComfy.Checked -and -not (Test-ComfyDir $comfyBox.Text)) {
            throw (T "Choose the ComfyUI folder that contains main.py." "Elige la carpeta de ComfyUI que contiene main.py.")
        }

        $existingDir = ""
        if ($existingConfig.ContainsKey("comfy_dir")) { $existingDir = [string]$existingConfig["comfy_dir"] }
        $replace = (-not $existingDir) -or ($comfyBox.Text -and ($comfyBox.Text.TrimEnd('\') -ne $existingDir.TrimEnd('\')))

        $installBtn.Enabled = $false
        Invoke-GenPulseInstall -BundleSource $bundle `
            -UserProfile $UserProfile -AppData $AppData -LocalAppData $LocalAppData `
            -NukePath $(if ($nukeRow.Check.Checked) { $nukeRow.Path.Text } else { "" }) `
            -NatronPath $(if ($natronRow.Check.Checked) { $natronRow.Path.Text } else { "" }) `
            -ResolvePath $(if ($resolveRow.Check.Checked) { $resolveRow.Path.Text } else { "" }) `
            -ComfyDir $comfyBox.Text `
            -SkipComfy:$skipComfy.Checked `
            -InstallAces:$installAces.Checked `
            -InstallPackages:$installPackages.Checked `
            -ReplaceComfyPaths:$replace `
            -Log { param($Message) Add-Log $log $Message; [System.Windows.Forms.Application]::DoEvents() }

        $done = T "Install finished. Restart Nuke and Natron. In Resolve, run Workspace > Scripts > GenPulse > genpulse_fusion. Restart ComfyUI if it was open." "Instalacion terminada. Reinicia Nuke y Natron. En Resolve, ejecuta Workspace > Scripts > GenPulse > genpulse_fusion. Reinicia ComfyUI si estaba abierto."
        Add-Log $log $done
        [System.Windows.Forms.MessageBox]::Show($done, "GenPulse") | Out-Null
    } catch {
        Add-Log $log $_.Exception.Message
        [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, "GenPulse") | Out-Null
    } finally {
        $installBtn.Enabled = $true
    }
})

$uninstallBtn.Add_Click({
    $answer = [System.Windows.Forms.MessageBox]::Show(
        (T "Remove the GenPulse plugin, hooks and ComfyUI extension? Saved results and config.json will stay." "Quitar el plugin GenPulse, los hooks y la extension de ComfyUI? Los resultados guardados y config.json se conservan."),
        "GenPulse",
        [System.Windows.Forms.MessageBoxButtons]::YesNo
    )
    if ($answer -ne [System.Windows.Forms.DialogResult]::Yes) { return }
    try {
        Invoke-GenPulseUninstall -UserProfile $UserProfile -AppData $AppData -LocalAppData $LocalAppData `
            -ComfyDir $comfyBox.Text `
            -Log { param($Message) Add-Log $log $Message; [System.Windows.Forms.Application]::DoEvents() }
    } catch {
        Add-Log $log $_.Exception.Message
        [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, "GenPulse") | Out-Null
    }
})

if ($Uninstall) {
    $form.Add_Shown({ $uninstallBtn.PerformClick() })
}

[void]$form.ShowDialog()
