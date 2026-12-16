; =============================================================================
; MouseHumanizer v1.0 — Inno Setup 6 Script for Windows 11
; Compiles PyInstaller (--onedir) output into dist\MouseHumanizer_Setup_v1.0.exe
; =============================================================================

#define MyAppName "MouseHumanizer"
#define MyAppVersion "1.0.0"
#define MyAppDisplayVer "1.0"
#define MyAppPublisher "MouseHumanizer Desktop Automation"
#define MyAppExeName "MouseHumanizer.exe"
#define PyInstallerDistDir "dist\MouseHumanizer"

[Setup]
; Unique GUID identifying MouseHumanizer in Windows 11 Installed Apps
AppId={{8F6E4A2D-7B3C-4E91-A5D2-9C1F0E3B8A74}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppDisplayVer}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}

; Clean per-user install without mandatory UAC admin prompt (with optional elevation dialog)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

; Output single distributable setup executable into dist\
OutputDir=dist
OutputBaseFilename=MouseHumanizer_Setup_v{#MyAppDisplayVer}
SetupIconFile=assets\app_icon.ico

; Windows 11 Installed Apps uninstaller metadata
CreateUninstallRegKey=yes
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}

; Windows 11 64-bit Modern Wizard & LZMA2 compression
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
Compression=lzma2/ultra64
SolidCompression=yes
DisableProgramGroupPage=yes
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Main executable and all PyInstaller --onedir runtime files (_internal\*)
Source: "{#PyInstallerDistDir}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PyInstallerDistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; Start Menu shortcut
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Comment: "Humanized Mouse Macro Recorder & Looper"
; Optional Desktop shortcut
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
; Final wizard screen checkbox: "Launch MouseHumanizer"
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
