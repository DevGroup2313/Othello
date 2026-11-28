; Inno Setup recipe for Othello-Setup.exe (build_app.py passes the defines below).
; Installs for the current user only, so no administrator password is needed.
; Othello's data (database, models, backups) lives in the user's OthelloData folder,
; so updating or removing the program never touches it.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\Othello"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\out"
#endif
#ifndef IconFile
  #define IconFile "..\..\build\icons\othello.ico"
#endif

[Setup]
AppId={{6C1E2B7A-4F3D-4E59-9B8C-2D7A51F0E3B4}
AppName=Othello
AppVersion={#AppVersion}
AppVerName=Othello {#AppVersion}
AppPublisher=DevGroup2313
DefaultDirName={localappdata}\Programs\Othello
DefaultGroupName=Othello
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=Othello-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\Othello.exe
UninstallDisplayName=Othello
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Put Othello on the desktop"; GroupDescription: "Shortcuts:"

[InstallDelete]
; an update replaces the program's own files completely
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\engine"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Othello"; Filename: "{app}\Othello.exe"
Name: "{autodesktop}\Othello"; Filename: "{app}\Othello.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Othello.exe"; Description: "Open Othello now"; Flags: nowait postinstall skipifsilent
