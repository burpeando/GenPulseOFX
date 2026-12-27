; Copyright (c) 2026 Mildred
; SPDX-License-Identifier: MIT
; Compile with ISCC.exe to produce GenPulse-0.7.0-Setup.exe

#define MyAppName "GenPulse"
#define MyAppVersion "0.7.0"
#define MyAppPublisher "Burp"

[Setup]
AppId={{8F3C2A71-6B14-4E9D-9C55-2A7E1B90D4F1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\GenPulse\installer
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=GenPulse-{#MyAppVersion}-Setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
WizardImageFile=GenPulse-Wizard.png
WizardSmallImageFile=GenPulse-Logo.png
SetupIconFile=GenPulse-Setup.ico
UninstallDisplayName=GenPulse OFX
UninstallFilesDir={localappdata}\GenPulse\installer
CloseApplications=no
SetupLogging=yes
VersionInfoVersion={#MyAppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[CustomMessages]
english.HostsTitle=Hosts
english.HostsSubtitle=Select Nuke, Natron and DaVinci Resolve. If a host is on another drive, use Browse.
english.ComfyTitle=ComfyUI
english.ComfySubtitle=Choose the ComfyUI folder once. Settings will reuse this path.
english.Browse=Browse...
english.SkipComfy=Skip ComfyUI for now
english.InstallPackages=Install Python packages from requirements.txt
english.InstallAces=Install ComfyUI-ACES-IO if it is missing
english.NeedHostPath=Choose a valid executable for %1, or uncheck that host.
english.NeedComfy=Choose the ComfyUI folder that contains main.py and custom_nodes.
english.CloseHosts=Close these hosts before installing: %1
english.ResolveHint=After setup, run Workspace > Scripts > GenPulse > genpulse_fusion once per Resolve session.
english.SearchingHosts=Searching for hosts. This may take a moment.
spanish.HostsTitle=Hosts
spanish.HostsSubtitle=Selecciona Nuke, Natron y DaVinci Resolve. Si un host esta en otro disco, usa Buscar.
spanish.ComfyTitle=ComfyUI
spanish.ComfySubtitle=Elige la carpeta de ComfyUI una sola vez. Settings reutilizara esa ruta.
spanish.Browse=Buscar...
spanish.SkipComfy=Omitir ComfyUI por ahora
spanish.InstallPackages=Instalar paquetes de Python de requirements.txt
spanish.InstallAces=Instalar ComfyUI-ACES-IO si falta
spanish.NeedHostPath=Elige un ejecutable valido de %1, o desmarca ese host.
spanish.NeedComfy=Elige la carpeta de ComfyUI que contiene main.py y custom_nodes.
spanish.CloseHosts=Cierra estos hosts antes de instalar: %1
spanish.ResolveHint=Despues de instalar, ejecuta Workspace > Scripts > GenPulse > genpulse_fusion una vez por sesion de Resolve.
spanish.SearchingHosts=Buscando hosts. Esto puede tomar un momento.

[Files]
Source: "..\build\GenPulseOFX.ofx.bundle\*"; DestDir: "{app}\payload\GenPulseOFX.ofx.bundle"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__,*.pyc,.copied"
Source: "GenPulse.Install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "GenPulse.Cli.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "GenPulseSetup.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "Install-GenPulse.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "Uninstall-GenPulse.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "GenPulse.Install.ps1"; Flags: dontcopy
Source: "GenPulse.Cli.ps1"; Flags: dontcopy

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\GenPulse.Cli.ps1"" -Action Uninstall -UserProfile ""{code:GetUserProfile}"" -AppData ""{userappdata}"" -LocalAppData ""{localappdata}"""; Flags: runhidden waituntilterminated; RunOnceId: "GenPulseUninstall"

[Code]
var
  HostsPage: TWizardPage;
  ComfyPage: TWizardPage;
  NukeCheck, NatronCheck, ResolveCheck: TNewCheckBox;
  NukeEdit, NatronEdit, ResolveEdit, ComfyEdit: TNewEdit;
  SkipComfyCheck, PackagesCheck, AcesCheck: TNewCheckBox;
  DetectedComfy: String;
  HasConfig: Boolean;
  DetectionDone: Boolean;
  WaitForm: TSetupForm;

function GetUserProfile(Param: String): String;
begin
  Result := GetEnv('USERPROFILE');
end;

function PsQuote(const Value: String): String;
begin
  Result := '"' + Value + '"';
end;

function CliPath: String;
begin
  // Use the temporary script. Expanding the app constant here fails with runtime error 485.
  Result := ExpandConstant('{tmp}\GenPulse.Cli.ps1');
end;

function ReadAllText(const FileName: String): String;
var
  Lines: TArrayOfString;
  I: Integer;
begin
  Result := '';
  if not LoadStringsFromFile(FileName, Lines) then
    Exit;
  for I := 0 to GetArrayLength(Lines) - 1 do
  begin
    if Result <> '' then
      Result := Result + #13#10;
    Result := Result + Lines[I];
  end;
end;

function RunCli(const Args: String; var Output: String): Boolean;
var
  ResultCode: Integer;
  OutFile: String;
begin
  OutFile := ExpandConstant('{tmp}\genpulse-cli-out.txt');
  if FileExists(OutFile) then
    DeleteFile(OutFile);
  Result := Exec('powershell.exe',
    '-NoProfile -ExecutionPolicy Bypass -File ' + PsQuote(CliPath) + ' ' + Args + ' -OutFile ' + PsQuote(OutFile),
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Output := '';
  if FileExists(OutFile) then
    Output := ReadAllText(OutFile);
  Result := Result and (ResultCode = 0);
end;

function ReadDetectValue(const Lines: TArrayOfString; const Key: String): String;
var
  I: Integer;
  Prefix: String;
begin
  Result := '';
  Prefix := Key + '=';
  for I := 0 to GetArrayLength(Lines) - 1 do
  begin
    if Copy(Lines[I], 1, Length(Prefix)) = Prefix then
    begin
      Result := Copy(Lines[I], Length(Prefix) + 1, MaxInt);
      Exit;
    end;
  end;
end;

procedure ShowWaitWindow;
var
  Msg: TNewStaticText;
begin
  if WizardSilent then
    Exit;
  WaitForm := CreateCustomForm(ScaleX(420), ScaleY(120), False, True);
  WaitForm.Caption := 'GenPulse';
  WaitForm.Position := poScreenCenter;
  WaitForm.BorderStyle := bsDialog;

  Msg := TNewStaticText.Create(WaitForm);
  Msg.Parent := WaitForm;
  Msg.Left := ScaleX(24);
  Msg.Top := ScaleY(40);
  Msg.Width := ScaleX(372);
  Msg.Height := ScaleY(48);
  Msg.AutoSize := False;
  Msg.WordWrap := True;
  Msg.Caption := CustomMessage('SearchingHosts');

  WaitForm.FlipAndCenterIfNeeded(True, WizardForm, False);
  WaitForm.Show;
  WaitForm.Refresh;
end;

procedure HideWaitWindow;
begin
  if WaitForm <> nil then
  begin
    WaitForm.Hide;
    WaitForm.Free;
    WaitForm := nil;
  end;
end;

procedure LoadDetection;
var
  Output: String;
  Lines: TArrayOfString;
begin
  if not RunCli('-Action Detect -UserProfile ' + PsQuote(GetEnv('USERPROFILE')) +
    ' -AppData ' + PsQuote(ExpandConstant('{userappdata}')) +
    ' -LocalAppData ' + PsQuote(ExpandConstant('{localappdata}')), Output) then
    Exit;
  if not LoadStringsFromFile(ExpandConstant('{tmp}\genpulse-cli-out.txt'), Lines) then
    Exit;
  NukeEdit.Text := ReadDetectValue(Lines, 'Nuke');
  NatronEdit.Text := ReadDetectValue(Lines, 'Natron');
  ResolveEdit.Text := ReadDetectValue(Lines, 'Resolve');
  DetectedComfy := ReadDetectValue(Lines, 'Comfy');
  HasConfig := ReadDetectValue(Lines, 'HasConfig') = '1';
  NukeCheck.Checked := NukeEdit.Text <> '';
  NatronCheck.Checked := NatronEdit.Text <> '';
  ResolveCheck.Checked := ResolveEdit.Text <> '';
  ComfyEdit.Text := DetectedComfy;
  DetectionDone := True;
end;

procedure BrowseExe(Edit: TNewEdit; const Filter: String);
var
  FileName: String;
begin
  FileName := Edit.Text;
  if GetOpenFileName('GenPulse', FileName, '', Filter, 'exe') then
    Edit.Text := FileName;
end;

procedure BrowseNuke(Sender: TObject);
begin
  BrowseExe(NukeEdit, 'Nuke (Nuke*.exe)|Nuke*.exe|Programs (*.exe)|*.exe');
  NukeCheck.Checked := NukeEdit.Text <> '';
end;

procedure BrowseNatron(Sender: TObject);
begin
  BrowseExe(NatronEdit, 'Natron (Natron.exe)|Natron.exe|Programs (*.exe)|*.exe');
  NatronCheck.Checked := NatronEdit.Text <> '';
end;

procedure BrowseResolve(Sender: TObject);
begin
  BrowseExe(ResolveEdit, 'Resolve (Resolve.exe)|Resolve.exe|Programs (*.exe)|*.exe');
  ResolveCheck.Checked := ResolveEdit.Text <> '';
end;

procedure BrowseComfy(Sender: TObject);
var
  Dir: String;
begin
  Dir := ComfyEdit.Text;
  if BrowseForFolder(CustomMessage('ComfyTitle'), Dir, True) then
    ComfyEdit.Text := Dir;
end;

procedure AddHostRow(Page: TWizardPage; Top: Integer; const Caption: String;
  var Check: TNewCheckBox; var Edit: TNewEdit; OnBrowse: TNotifyEvent);
var
  Button: TNewButton;
begin
  Check := TNewCheckBox.Create(Page);
  Check.Parent := Page.Surface;
  Check.Top := Top;
  Check.Width := ScaleX(90);
  Check.Caption := Caption;

  Edit := TNewEdit.Create(Page);
  Edit.Parent := Page.Surface;
  Edit.Left := ScaleX(100);
  Edit.Top := Top - ScaleY(2);
  Edit.Width := Page.SurfaceWidth - ScaleX(190);

  Button := TNewButton.Create(Page);
  Button.Parent := Page.Surface;
  Button.Left := Page.SurfaceWidth - ScaleX(85);
  Button.Top := Top - ScaleY(4);
  Button.Width := ScaleX(85);
  Button.Caption := CustomMessage('Browse');
  Button.OnClick := OnBrowse;
end;

procedure CreateSetupPages;
var
  Hint: TNewStaticText;
  ComfyButton: TNewButton;
begin
  HostsPage := CreateCustomPage(wpWelcome, CustomMessage('HostsTitle'), CustomMessage('HostsSubtitle'));
  AddHostRow(HostsPage, ScaleY(8), 'Nuke', NukeCheck, NukeEdit, @BrowseNuke);
  AddHostRow(HostsPage, ScaleY(40), 'Natron', NatronCheck, NatronEdit, @BrowseNatron);
  AddHostRow(HostsPage, ScaleY(72), 'Resolve', ResolveCheck, ResolveEdit, @BrowseResolve);

  Hint := TNewStaticText.Create(HostsPage);
  Hint.Parent := HostsPage.Surface;
  Hint.Top := ScaleY(112);
  Hint.Width := HostsPage.SurfaceWidth;
  Hint.Height := ScaleY(48);
  Hint.AutoSize := False;
  Hint.WordWrap := True;
  Hint.Caption := CustomMessage('ResolveHint');

  ComfyPage := CreateCustomPage(HostsPage.ID, CustomMessage('ComfyTitle'), CustomMessage('ComfySubtitle'));
  ComfyEdit := TNewEdit.Create(ComfyPage);
  ComfyEdit.Parent := ComfyPage.Surface;
  ComfyEdit.Top := ScaleY(8);
  ComfyEdit.Width := ComfyPage.SurfaceWidth - ScaleX(95);

  ComfyButton := TNewButton.Create(ComfyPage);
  ComfyButton.Parent := ComfyPage.Surface;
  ComfyButton.Left := ComfyPage.SurfaceWidth - ScaleX(85);
  ComfyButton.Top := ScaleY(6);
  ComfyButton.Width := ScaleX(85);
  ComfyButton.Caption := CustomMessage('Browse');
  ComfyButton.OnClick := @BrowseComfy;

  SkipComfyCheck := TNewCheckBox.Create(ComfyPage);
  SkipComfyCheck.Parent := ComfyPage.Surface;
  SkipComfyCheck.Top := ScaleY(44);
  SkipComfyCheck.Width := ComfyPage.SurfaceWidth;
  SkipComfyCheck.Caption := CustomMessage('SkipComfy');

  PackagesCheck := TNewCheckBox.Create(ComfyPage);
  PackagesCheck.Parent := ComfyPage.Surface;
  PackagesCheck.Top := ScaleY(68);
  PackagesCheck.Width := ComfyPage.SurfaceWidth;
  PackagesCheck.Caption := CustomMessage('InstallPackages');
  PackagesCheck.Checked := True;

  AcesCheck := TNewCheckBox.Create(ComfyPage);
  AcesCheck.Parent := ComfyPage.Surface;
  AcesCheck.Top := ScaleY(92);
  AcesCheck.Width := ComfyPage.SurfaceWidth;
  AcesCheck.Caption := CustomMessage('InstallAces');
  AcesCheck.Checked := True;
end;

procedure InitializeWizard;
begin
  ShowWaitWindow;
  try
    ExtractTemporaryFile('GenPulse.Install.ps1');
    ExtractTemporaryFile('GenPulse.Cli.ps1');
    CreateSetupPages;
    LoadDetection;
  finally
    HideWaitWindow;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = HostsPage.ID) and (not DetectionDone) then
  begin
    ShowWaitWindow;
    try
      LoadDetection;
    finally
      HideWaitWindow;
    end;
  end;
end;

function HostPathOk(Check: TNewCheckBox; Edit: TNewEdit; const Kind: String): Boolean;
var
  FileName: String;
begin
  Result := True;
  if not Check.Checked then
    Exit;
  FileName := ExtractFileName(Edit.Text);
  if (Edit.Text = '') or (not FileExists(Edit.Text)) then
  begin
    MsgBox(FmtMessage(CustomMessage('NeedHostPath'), [Kind]), mbError, MB_OK);
    Result := False;
    Exit;
  end;
  if (Kind = 'Natron') and (CompareText(FileName, 'Natron.exe') <> 0) then
  begin
    MsgBox(FmtMessage(CustomMessage('NeedHostPath'), [Kind]), mbError, MB_OK);
    Result := False;
  end;
  if (Kind = 'Resolve') and (CompareText(FileName, 'Resolve.exe') <> 0) then
  begin
    MsgBox(FmtMessage(CustomMessage('NeedHostPath'), [Kind]), mbError, MB_OK);
    Result := False;
  end;
  if (Kind = 'Nuke') and (Pos('NUKE', Uppercase(FileName)) = 0) then
  begin
    MsgBox(FmtMessage(CustomMessage('NeedHostPath'), [Kind]), mbError, MB_OK);
    Result := False;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Output: String;
  Lines: TArrayOfString;
  Running: String;
begin
  Result := True;
  if CurPageID = HostsPage.ID then
  begin
    Result := HostPathOk(NukeCheck, NukeEdit, 'Nuke') and
              HostPathOk(NatronCheck, NatronEdit, 'Natron') and
              HostPathOk(ResolveCheck, ResolveEdit, 'Resolve');
    if Result then
    begin
      if RunCli('-Action Detect -UserProfile ' + PsQuote(GetEnv('USERPROFILE')) +
        ' -AppData ' + PsQuote(ExpandConstant('{userappdata}')) +
        ' -LocalAppData ' + PsQuote(ExpandConstant('{localappdata}')), Output) then
      begin
        if LoadStringsFromFile(ExpandConstant('{tmp}\genpulse-cli-out.txt'), Lines) then
        begin
          Running := ReadDetectValue(Lines, 'Running');
          if Running <> '' then
            if MsgBox(FmtMessage(CustomMessage('CloseHosts'), [Running]), mbConfirmation, MB_OKCANCEL) = IDCANCEL then
              Result := False;
        end;
      end;
    end;
  end;
  if CurPageID = ComfyPage.ID then
  begin
    if not SkipComfyCheck.Checked then
    begin
      if (ComfyEdit.Text = '') or (not FileExists(AddBackslash(ComfyEdit.Text) + 'main.py')) or
         (not DirExists(AddBackslash(ComfyEdit.Text) + 'custom_nodes')) then
      begin
        MsgBox(CustomMessage('NeedComfy'), mbError, MB_OK);
        Result := False;
      end;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Args: String;
  Output: String;
  Replace: Boolean;
begin
  if CurStep <> ssPostInstall then
    Exit;
  Replace := (not HasConfig) or ((ComfyEdit.Text <> '') and (CompareText(RemoveBackslash(ComfyEdit.Text), RemoveBackslash(DetectedComfy)) <> 0));
  Args := '-Action Install -SkipUninstallRegistry' +
    ' -BundleSource ' + PsQuote(ExpandConstant('{app}\payload\GenPulseOFX.ofx.bundle')) +
    ' -UserProfile ' + PsQuote(GetEnv('USERPROFILE')) +
    ' -AppData ' + PsQuote(ExpandConstant('{userappdata}')) +
    ' -LocalAppData ' + PsQuote(ExpandConstant('{localappdata}'));
  if NukeCheck.Checked then
    Args := Args + ' -NukePath ' + PsQuote(NukeEdit.Text);
  if NatronCheck.Checked then
    Args := Args + ' -NatronPath ' + PsQuote(NatronEdit.Text);
  if ResolveCheck.Checked then
    Args := Args + ' -ResolvePath ' + PsQuote(ResolveEdit.Text);
  if SkipComfyCheck.Checked then
    Args := Args + ' -SkipComfy'
  else
    Args := Args + ' -ComfyDir ' + PsQuote(ComfyEdit.Text);
  if PackagesCheck.Checked and (not SkipComfyCheck.Checked) then
    Args := Args + ' -InstallPackages';
  if AcesCheck.Checked and (not SkipComfyCheck.Checked) then
    Args := Args + ' -InstallAces';
  if Replace and (not SkipComfyCheck.Checked) then
    Args := Args + ' -ReplaceComfyPaths';
  if not RunCli(Args, Output) then
  begin
    if Output = '' then
      Output := 'GenPulse setup failed.';
    RaiseException(Output);
  end;
end;
