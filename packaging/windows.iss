; Inno Setup script, run through windows_installer.py. Installs for the current user only: no administrator needed.
#define Name "a2a-fleet"

[Setup]
AppId={{6E0B7A53-3C1D-4B52-9C5E-A2AF1EE70001}
AppName={#Name}
AppVersion={#Version}
AppPublisher=a2a-fleet
AppPublisherURL=https://github.com/ChengTsungPao/a2a-fleet
DefaultDirName={localappdata}\Programs\a2a-fleet
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE
SetupIconFile=..\build\fleet.ico
UninstallDisplayIcon={app}\fleet-tray.exe
OutputDir=..\dist
OutputBaseFilename=fleet-windows-x86_64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ChangesEnvironment=yes
; the programs are ended by StopPrograms below
CloseApplications=no

[Messages]
; without administrator rights the installer cannot add a firewall rule itself
FinishedLabel=Setup has finished installing [name].%n%nOn one computer it works as it is. To connect several, each needs ZeroTier (free) on the same network: open the Settings page in [name] to set it up.%n%nIf Windows asks whether to allow fleet.exe on your networks, choose Allow. Otherwise your other computers cannot reach this one.

[Tasks]
Name: autostart; Description: "Start a2a-fleet when I sign in to Windows"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\a2a-fleet\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\a2a-fleet"; Filename: "{app}\fleet-tray.exe"

[Registry]
; the icon's menu changes the same value
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "a2a-fleet"; ValueData: """{app}\fleet-tray.exe"""; Tasks: autostart
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Check: NotOnPath

[Run]
Filename: "{app}\fleet-tray.exe"; Description: "Start a2a-fleet now"; Flags: postinstall nowait skipifsilent
; an update runs silently and brings the icon back
Filename: "{app}\fleet-tray.exe"; Flags: nowait; Check: WizardSilent

[Code]
function UserPath: String;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Result) then
    Result := '';
end;

function NotOnPath: Boolean;
begin
  Result := Pos(';' + Lowercase(ExpandConstant('{app}')) + ';', ';' + Lowercase(UserPath) + ';') = 0;
end;

procedure StopPrograms;
var
  Code: Integer;
begin
  if FileExists(ExpandConstant('{app}\fleet.exe')) then
    Exec(ExpandConstant('{app}\fleet.exe'), 'tray --stop', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopPrograms;
  Result := '';
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Path, Entry: String;
  At: Integer;
begin
  if Step <> usUninstall then
    exit;
  StopPrograms;
  RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'a2a-fleet');
  Path := UserPath;
  Entry := ';' + ExpandConstant('{app}');
  At := Pos(Lowercase(Entry) + ';', Lowercase(Path) + ';');
  if At > 0 then
  begin
    Delete(Path, At, Length(Entry));
    RegWriteExpandStringValue(HKCU, 'Environment', 'Path', Path);
  end;
end;
