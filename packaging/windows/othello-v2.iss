; Inno Setup recipe for Othello-v2-Setup.exe (build_v2.py passes the defines below).
; Installs for the current user only, so no administrator password is needed. Othello v2 is a separate program
; from Othello (v1): it installs to its own folder and keeps its data in OthelloData\v2, so neither touches the other.

#ifndef AppVersion
  #define AppVersion "2.0.0"
#endif
#ifndef AppLabel
  #define AppLabel AppVersion
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist-v2\Othello v2"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\out-v2"
#endif
#ifndef IconFile
  #define IconFile "..\..\build\icons\othello.ico"
#endif

[Setup]
AppId={{9FAC3D0A-8CA6-4D68-A371-9C5E730542E2}
AppName=Othello v2
AppVersion={#AppVersion}
AppVerName=Othello v2 ({#AppLabel})
VersionInfoVersion={#AppVersion}
AppPublisher=DevGroup2313
DefaultDirName={localappdata}\Programs\Othello v2
DefaultGroupName=Othello v2
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=Othello-v2-Setup-{#AppLabel}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\Othello v2.exe
UninstallDisplayName=Othello v2
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Put Othello v2 on the desktop"; GroupDescription: "Shortcuts:"

[InstallDelete]
; an update replaces the program's own files completely
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\engine"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Othello v2"; Filename: "{app}\Othello v2.exe"
Name: "{autoprograms}\Clavis Othello"; Filename: "{app}\Clavis Othello.exe"
Name: "{autodesktop}\Othello v2"; Filename: "{app}\Othello v2.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Othello v2.exe"; Description: "Open Othello v2 now"; Flags: nowait postinstall skipifsilent
