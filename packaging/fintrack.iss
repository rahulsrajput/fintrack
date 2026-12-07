#define AppVersion "1.0.0-rc.10"
[Setup]
AppId={{E5065708-18CC-4DF2-9339-0CA75A3BE9B2}
AppName=fin.track
AppVersion={#AppVersion}
VersionInfoVersion=1.0.0.10
DefaultDirName={localappdata}\Programs\FinTrack
DefaultGroupName=fin.track
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.22000
DisableProgramGroupPage=yes
DisableDirPage=yes
AppMutex=Local\FinTrackPhase1
CloseApplications=no
RestartApplications=no
SetupIconFile=..\assets\fintrack.ico
UninstallDisplayIcon={app}\FinTrack.exe
OutputDir=..\release
OutputBaseFilename=FinTrack-Setup-{#AppVersion}-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
InfoBeforeFile=INSTALL_NOTICE.txt
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
[Files]
Source: "..\dist\FinTrack\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\fin.track"; Filename: "{app}\FinTrack.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\fin.track"; Filename: "{app}\FinTrack.exe"; Tasks: desktopicon; WorkingDir: "{app}"
[Run]
Filename: "{app}\FinTrack.exe"; Description: "Launch fin.track"; Flags: nowait postinstall skipifsilent
