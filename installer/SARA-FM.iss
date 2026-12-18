; SARA FM installer (v0.9.216; v0.9.217 names) -- Inno Setup 6 (free: jrsoftware.org/isinfo.php)
; build_exe.bat runs this when Inno Setup is installed on the build PC:
;   ISCC /DMyVer=0.9.216 installer\SARA-FM.iss
;
; One installer for both kinds of PAREDN station. The first page asks which:
;
;   Volunteer station -- SARA FM is the station's one modem; Winlink Express
;     launches it for Packet and VARA FM sessions (Modem: Auto). Installs to
;     C:\SARA-FM (v0.9.229: easy to find; AppData is hidden).
;
;   PAREDN gateway -- BPQ32 runs VerityRF for VARA FM callers and SARA FM for
;     SARA FM callers, on one radio. Installs to C:\SARA-FM, puts PAREDN's
;     VerityRF in C:\VerityRF (the PATH in BPQ32.cfg), starts SARA FM with
;     Windows and again if it ever crashes, and opens the VerityRF gateway
;     setup on first start. BPQ32.cfg is left to the sysop.
;
; No administrator rights needed. A new version installs over the old one in
; place -- settings, levels, chat and logs are kept -- and remembers the role,
; so an upgrade asks nothing.

#ifndef MyVer
  #define MyVer "0.0.0"
#endif

[Setup]
AppId={{9C7B6F3E-2D41-4A8B-9E5C-50A2E3D4F1B7}
AppName=SARA FM
AppVersion={#MyVer}
AppVerName=SARA FM {#MyVer}
AppPublisher=PAREDN (Philippine Amateur Radio Emergency Data Network)
AppPublisherURL=https://github.com/PAREDN/sara-fm
DefaultDirName=C:\SARA-FM
DisableDirPage=auto
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..
OutputBaseFilename=SARA-FM-Setup-{#MyVer}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; a running SARA FM (and the VerityRF it started) is closed for the update
CloseApplications=force
RestartApplications=no
UninstallDisplayIcon={app}\SARA-FM.exe
UninstallDisplayName=SARA FM
LicenseFile=..\dist\SARA-FM\LICENSE.txt

[Tasks]
Name: "desktopicon"; Description: "Put a SARA FM shortcut on the desktop"
Name: "startup"; Description: "Start SARA FM with Windows (always-on stations)"; Flags: unchecked; Check: not IsGateway

[Files]
Source: "..\dist\SARA-FM\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; gateway: PAREDN's VerityRF where BPQ32.cfg's PATH points (a running one was moved aside first: see PrepareToInstall)
; v0.9.235: a station's second radio (Settings > Devices > Modem > Add a second radio) is updated too;
; its own settings, logs and station-radio.txt are not in the package, so they stay
Source: "..\dist\SARA-FM\*"; DestDir: "C:\SARA-FM-2"; Flags: recursesubdirs createallsubdirs ignoreversion uninsneveruninstall; Check: HasSecondRadio
Source: "..\dist\SARA-FM\verityrf\*"; DestDir: "C:\VerityRF"; Flags: recursesubdirs createallsubdirs ignoreversion uninsneveruninstall; Check: IsGateway

[Icons]
Name: "{autoprograms}\SARA FM"; Filename: "{app}\SARA-FM.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\SARA FM"; Filename: "{app}\SARA-FM.exe"; WorkingDir: "{app}"; Tasks: desktopicon
; same name as SARA FM's own "Start with Windows" shortcut, so there is never two
Name: "{userstartup}\SARA FM"; Filename: "{app}\SARA-FM.exe"; WorkingDir: "{app}"; Tasks: startup
; gateway: always, through the keep-running launcher (starts it again after a crash, not after a normal close)
Name: "{userstartup}\SARA FM"; Filename: "{app}\SARA-FM-keep-running.bat"; WorkingDir: "{app}"; IconFilename: "{app}\SARA-FM.exe"; Flags: runminimized; Check: IsGateway

[Run]
Filename: "{app}\SARA-FM.exe"; Parameters: "{code:RunParams}"; Description: "Start SARA FM now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\logs"
Type: files; Name: "{app}\station-role.txt"
Type: files; Name: "{app}\SARA-FM-keep-running.bat"

[Messages]
FinishedLabel=SARA FM is installed.

[Code]
var
  RolePage: TInputOptionWizardPage;
  PrevRole: String;

const
  GatewayDir = 'C:\SARA-FM';
  VerityDir = 'C:\VerityRF';

function IsUpgrade: Boolean;
begin
  Result := WizardForm.PrevAppDir <> '';
end;

function HasSecondRadio: Boolean;
begin
  { v0.9.235: made by SARA FM itself; this install keeps it up to date }
  Result := FileExists('C:\SARA-FM-2\station-radio.txt') and
            (CompareText(ExpandConstant('{app}'), 'C:\SARA-FM-2') <> 0);
end;

function IsGateway: Boolean;
begin
  if RolePage = nil then
    Result := PrevRole = 'gateway'
  else
    Result := RolePage.SelectedValueIndex = 2;
end;

function RoleWord: String;
begin
  if IsGateway then
    Result := 'gateway'
  else if (RolePage = nil) and (PrevRole = 'always_on') then
    Result := 'always_on'
  else if (RolePage <> nil) and (RolePage.SelectedValueIndex = 1) then
    Result := 'always_on'    { v0.9.243 }
  else
    Result := 'volunteer';
end;

procedure InitializeWizard;
begin
  PrevRole := GetPreviousData('StationRole', '');
  RolePage := CreateInputOptionPage(wpWelcome,
    'What is this PC?', 'SARA FM sets itself up for the kind of station this is.',
    'Pick one, then click Next.', True, False);
  RolePage.Add('Volunteer station -- Winlink Express on this PC; SARA FM is its modem for Packet and VARA FM sessions');
  RolePage.Add('Volunteer station, always on -- SARA FM keeps SARA and VARA FM listening; open Winlink Express sessions without restarting it');
  RolePage.Add('PAREDN gateway -- BPQ32 on this PC, answering both SARA FM and VARA FM (VerityRF) callers on one radio');
  if PrevRole = 'gateway' then
    RolePage.SelectedValueIndex := 2
  else if PrevRole = 'always_on' then
    RolePage.SelectedValueIndex := 1
  else
    RolePage.SelectedValueIndex := 0;
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'StationRole', RoleWord);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  { an upgrade that already knows its role asks nothing }
  Result := (PageID = RolePage.ID) and (PrevRole <> '');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = RolePage.ID) and not IsUpgrade then
  begin
    if IsGateway then
      WizardForm.DirEdit.Text := GatewayDir
    else
      WizardForm.DirEdit.Text := GatewayDir;     { v0.9.229: volunteers too -- easy to find }
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Exe, Old: String;
begin
  Result := '';
  if not IsGateway then Exit;
  { BPQ32 may be running VerityRF from C:\VerityRF right now. Windows lets a running
    program be renamed but not replaced, so the running one is moved aside -- BPQ32 and
    its VARA FM callers carry on -- and the new one is used from BPQ32's next start. }
  Exe := VerityDir + '\verityrf.exe';
  Old := VerityDir + '\verityrf-old.exe';
  if FileExists(Exe) then
  begin
    DeleteFile(Old);
    if not RenameFile(Exe, Old) then
      Result := 'C:\VerityRF\verityrf.exe could not be replaced. Close BPQ32 (it runs VerityRF), then click Back and Next.';
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Bat: String;
begin
  if CurStep <> ssPostInstall then Exit;
  SaveStringToFile(ExpandConstant('{app}\station-role.txt'), RoleWord + #13#10, False);
  if IsGateway then
  begin
    Bat := '@echo off' + #13#10 +
           'rem SARA FM on a PAREDN gateway: started with Windows, and again if it ever crashes.' + #13#10 +
           'rem Closing SARA FM normally ends this too.' + #13#10 +
           'cd /d "%~dp0"' + #13#10 +
           ':loop' + #13#10 +
           '"%~dp0SARA-FM.exe"' + #13#10 +
           'if errorlevel 1 (' + #13#10 +
           '  echo SARA FM stopped unexpectedly -- starting it again in 15 seconds.' + #13#10 +
           '  timeout /t 15 /nobreak >nul' + #13#10 +
           '  goto loop' + #13#10 +
           ')' + #13#10;
    SaveStringToFile(ExpandConstant('{app}\SARA-FM-keep-running.bat'), Bat, False);
  end;
end;

function RunParams(Param: String): String;
begin
  { a new gateway: open Set up VARA FM (sound card, PTT, BPQ32 lines) }
  if IsGateway and (PrevRole <> 'gateway') then
    Result := '--setup-gateway'
  else
    Result := '';
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID <> wpFinished then Exit;
  if IsGateway then
    WizardForm.FinishedLabel.Caption :=
      'SARA FM is installed for a PAREDN gateway in ' + ExpandConstant('{app}') + ', and PAREDN''s VerityRF in C:\VerityRF.' + #13#10#13#10 +
      'SARA FM starts with Windows. On its first start it opens "Set up VARA FM" (BPQ32''s VerityRF): pick the radio''s sound card and PTT there; ' +
      'it then shows the lines for BPQ32.cfg (VARA port: ADDR 127.0.0.1 8300 PATH C:\VerityRF\verityrf.exe).' + #13#10#13#10 +
      'Restart BPQ32 afterwards so it runs the new VerityRF.'
  else
    WizardForm.FinishedLabel.Caption :=
      'SARA FM is installed.' + #13#10#13#10 +
      'In Winlink Express, point the "auto-launch" of both the Packet and the VARA FM session at:' + #13#10#13#10 +
      ExpandConstant('{app}') + '\SARA-FM.exe' + #13#10#13#10 +
      'SARA FM then picks the modem by itself (Settings > Devices > Modem: Auto).';
end;
