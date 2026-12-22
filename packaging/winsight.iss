; WinSight agent installer (Inno Setup 6). Build with packaging\build.ps1, which first runs
; PyInstaller (build\dist\WinSight) and passes the dashboard address:
;   ISCC /DDefaultServer=https://your-server packaging\winsight.iss
;
; Per-user install, no administrator rights: program in %LOCALAPPDATA%\Programs\WinSight,
; data in %LOCALAPPDATA%\WinSight, started at logon from the user's Startup folder.
;
; Unattended install (e.g. a lab): WinSight-Agent-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES
;   /SERVER=https://your-server /CODE=ABCD2345 [/ALLOWACTIONS=1]
; A silent uninstall keeps the data in %LOCALAPPDATA%\WinSight.

#define AppName "WinSight"
#define AppVersion "0.8.1"
#ifndef DefaultServer
  #define DefaultServer ""
#endif

[Setup]
AppId={{992B0E03-9C09-4255-A66F-E28B16451199}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} agent {#AppVersion}
AppPublisher=WinSight project
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\WinSight
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=privacy.txt
OutputDir=..\build\installer
OutputBaseFilename=WinSight-Agent-Setup-{#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName} agent
UninstallDisplayIcon={app}\WinSightAgent.exe
CloseApplications=no

[Messages]
LicenseLabel3=Please read what WinSight collects and sends. You must accept before installing.
LicenseAccepted=I &agree that WinSight collects and sends this data
LicenseNotAccepted=I &do not agree

[Files]
Source: "..\build\dist\WinSight\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "privacy.txt"; DestDir: "{app}"; Flags: ignoreversion
; The WinSight Tab Monitor browser extension, added to Chrome / Edge by the user ("Load unpacked").
Source: "..\browser_extension\*"; DestDir: "{app}\browser_extension"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: "desktopicon"; Description: "Put a WinSight Dashboard shortcut on the desktop"

[Icons]
Name: "{userstartup}\WinSight Agent"; Filename: "{app}\WinSightAgent.exe"; Parameters: "{code:AgentParams}"; \
  Comment: "WinSight performance agent (runs in the background)"
Name: "{userprograms}\WinSight\WinSight Dashboard"; Filename: "{app}\WinSightDashboard.exe"; \
  Comment: "This PC's performance, incidents and explanations (works offline)"
Name: "{userdesktop}\WinSight Dashboard"; Filename: "{app}\WinSightDashboard.exe"; Tasks: desktopicon
Name: "{userprograms}\WinSight\Connect to dashboard"; Filename: "{app}\winsight.exe"; Parameters: "connect"
Name: "{userprograms}\WinSight\Agent status"; Filename: "{cmd}"; \
  Parameters: "/k ""{app}\winsight.exe"" status"
Name: "{userprograms}\WinSight\What WinSight collects"; Filename: "{app}\privacy.txt"
Name: "{userprograms}\WinSight\Add WinSight to Chrome or Edge"; Filename: "{app}\browser_extension\HOW-TO-ADD.txt"
Name: "{userprograms}\WinSight\Uninstall WinSight"; Filename: "{uninstallexe}"

[Run]
; Register the browser helper (native messaging host) with Chrome, Edge and Brave (per user).
Filename: "{app}\winsight.exe"; Parameters: "browser setup"; Flags: runhidden waituntilterminated; \
  StatusMsg: "Linking WinSight with your browsers..."
Filename: "{app}\WinSightAgent.exe"; Parameters: "{code:AgentParams}"; \
  Description: "Start the WinSight agent now"; Flags: nowait postinstall
Filename: "{app}\WinSightDashboard.exe"; Description: "Open the WinSight Dashboard"; \
  Flags: nowait postinstall skipifsilent unchecked

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM WinSightAgent.exe"; Flags: runhidden; \
  RunOnceId: "StopAgent"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM WinSightDashboard.exe"; Flags: runhidden; \
  RunOnceId: "StopDashboard"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM WinSightBrowserHost.exe"; Flags: runhidden; \
  RunOnceId: "StopBrowserHost"
Filename: "{app}\winsight.exe"; Parameters: "browser remove"; Flags: runhidden; RunOnceId: "UnlinkBrowsers"

[Code]
var
  OptionsPage: TInputOptionWizardPage;
  ConnectPage: TInputQueryWizardPage;
  Connected: Boolean;

function CloudConfig(): String;
begin
  Result := ExpandConstant('{localappdata}\WinSight\agent_cloud.json');
end;

procedure InitializeWizard();
begin
  OptionsPage := CreateInputOptionPage(wpLicense, 'Remote actions',
    'Can this PC be controlled from your dashboard?',
    'With remote actions on, you can pause, resume or end a process on this PC from the ' +
    'dashboard or your phone (every command is signed and checked; system processes are ' +
    'always refused). You can leave this off and still get warnings and diagnoses.',
    False, False);
  OptionsPage.Add('Allow remote actions on this PC');
  OptionsPage.Values[0] := ExpandConstant('{param:ALLOWACTIONS|0}') = '1';

  // Shown after the files are installed, so the enrollment can run right away.
  ConnectPage := CreateInputQueryPage(wpInfoAfter, 'Connect to your dashboard',
    'Link this PC to your WinSight account.',
    'Sign in on the dashboard, open Devices > Add device and copy the enrollment code. ' +
    'Leave the code empty to connect later (Start menu > WinSight > Connect to dashboard).');
  ConnectPage.Add('Dashboard address:', False);
  ConnectPage.Add('Enrollment code:', False);
  ConnectPage.Values[0] := ExpandConstant('{param:SERVER|{#DefaultServer}}');
  ConnectPage.Values[1] := ExpandConstant('{param:CODE|}');
end;

function AgentParams(Param: String): String;
begin
  if OptionsPage.Values[0] then
    Result := ''
  else
    Result := '--no-actions';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  // Upgrading: stop the running agent so its files can be replaced.
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM WinSightAgent.exe', '', SW_HIDE,
       ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM WinSightDashboard.exe', '', SW_HIDE,
       ewWaitUntilTerminated, Code);
  // The browser restarts its helper by itself (the extension reconnects every minute).
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM WinSightBrowserHost.exe', '', SW_HIDE,
       ewWaitUntilTerminated, Code);
  Result := '';
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  // Already connected (upgrade): keep the existing link to the dashboard.
  Result := (PageID = ConnectPage.ID) and FileExists(CloudConfig());
end;

function SafeText(S: String): Boolean;
var
  I: Integer;
begin
  Result := True;
  for I := 1 to Length(S) do
    if (S[I] = '"') or (S[I] = ' ') or (S[I] = '&') or (S[I] = '|') or (S[I] = '^') then
      Result := False;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Server, Code, ResultFile, Params: String;
  Msg: AnsiString;
  ExitCode: Integer;
begin
  Result := True;
  if CurPageID <> ConnectPage.ID then
    exit;
  Server := Trim(ConnectPage.Values[0]);
  Code := Uppercase(Trim(ConnectPage.Values[1]));
  if Code = '' then begin
    Result := SuppressibleMsgBox('Connect later?' + #13#10#13#10 +
      'Until it is connected, the agent only records on this PC and nothing appears on your ' +
      'dashboard. Use Start menu > WinSight > Connect to dashboard when you have a code.',
      mbConfirmation, MB_YESNO, IDYES) = IDYES;
    exit;
  end;
  if ((Pos('https://', Lowercase(Server)) <> 1) and (Pos('http://', Lowercase(Server)) <> 1))
     or not SafeText(Server) or not SafeText(Code) then begin
    SuppressibleMsgBox('Please check the dashboard address (it starts with https://) and the code.',
      mbError, MB_OK, IDOK);
    Result := False;
    exit;
  end;
  ResultFile := ExpandConstant('{tmp}\enroll_result.txt');
  DeleteFile(ResultFile);
  Params := 'enroll --server "' + Server + '" --code "' + Code + '" --result-file "' + ResultFile + '"';
  WizardForm.NextButton.Enabled := False;
  try
    if not Exec(ExpandConstant('{app}\winsight.exe'), Params, '', SW_HIDE,
                ewWaitUntilTerminated, ExitCode) then
      ExitCode := -1;
  finally
    WizardForm.NextButton.Enabled := True;
  end;
  if (ExitCode = 0) then begin
    Connected := True;
    exit;
  end;
  if not LoadStringFromFile(ResultFile, Msg) then
    Msg := 'The connection could not be made (error ' + IntToStr(ExitCode) + ').';
  SuppressibleMsgBox(String(Msg) + #13#10#13#10 +
    'Fix it and press Next again, or clear the code to connect later.', mbError, MB_OK, IDOK);
  Result := WizardSilent();  // unattended: finish without the link instead of looping
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = ConnectPage.ID then
    WizardForm.NextButton.Caption := 'Connect';
  if (CurPageID = wpFinished) and Connected then
    WizardForm.FinishedLabel.Caption := 'This PC is connected to your dashboard. ' +
      'It appears there within a minute after the agent starts.';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep <> usPostUninstall then
    exit;
  if DirExists(ExpandConstant('{localappdata}\WinSight')) and
     (SuppressibleMsgBox('Also delete WinSight''s data on this PC (recent recordings, log and the link to ' +
             'your dashboard)?' + #13#10#13#10 +
             'To delete the data held by the server, remove the device on the dashboard.',
             mbConfirmation, MB_YESNO, IDNO) = IDYES) then
    DelTree(ExpandConstant('{localappdata}\WinSight'), True, True, True);
end;
