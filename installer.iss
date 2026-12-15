; Inno Setup script for Tableside Video Setup.exe  (compile with ISCC.exe installer.iss)
#define AppName "Tableside Video"
#define AppVersion "1.0.0"

[Setup]
AppId={{98D69C1C-62FE-487C-AFA7-F3315F7CF0F4}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Tableside
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=dist
OutputBaseFilename=Tableside Video Setup
SetupIconFile=app\tableside.ico
UninstallDisplayIcon={app}\Tableside Video.exe
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
CloseApplicationsFilter=*.exe,*.dll,*.pyd

[Tasks]
; Off by default: if the audio-only Tableside is installed too, both would pop up for every call.
Name: "startup"; Description: "Start Tableside Video with Windows (so it can offer to record when a meeting starts)"; GroupDescription: "Meetings:"; Flags: unchecked
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "dist\Tableside Video\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; The AppUserModelID matches the one the app sets, so the taskbar button pins correctly.
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\Tableside Video.exe"; AppUserModelID: "Tableside.MeetingNotes.Video"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\Tableside Video.exe"; AppUserModelID: "Tableside.MeetingNotes.Video"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Tableside Video"; ValueData: """{app}\Tableside Video.exe"" --background"; Flags: uninsdeletevalue; Tasks: startup

[UninstallRun]
Filename: "{cmd}"; Parameters: "/c taskkill /im ""Tableside Video.exe"" /f"; Flags: runhidden; RunOnceId: "StopTablesideVideo"

[Run]
Filename: "{app}\Tableside Video.exe"; Description: "Open Tableside Video now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
// Quit any running copy (it often sits hidden in the tray) before files are replaced.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /t /im "Tableside Video.exe"', '', SW_HIDE,
       ewWaitUntilTerminated, ResultCode);
  Sleep(800);
  Result := '';
end;
