; =============================================================================
; AI Modeling Robot Workbench (AIMR) - Windows Inno Setup 6 Installer Script
; License: GNU General Public License v3.0 (GPL-3.0)
; Supports zero-Python embedded runtime bundles & per-user non-admin installs.
; User CAD projects & SQLite archive in %LOCALAPPDATA%\AIMR are NEVER deleted
; during upgrades or uninstalls.
; =============================================================================

#ifndef MyAppVersion
  #define MyAppVersion "4.8.0"
#endif
#ifndef MySourceDir
  #define MySourceDir "..\output\installer_stage"
#endif
#ifndef MyOutputDir
  #define MyOutputDir "..\deliverables"
#endif

#define MyAppName "AI Modeling Robot Workbench"
#define MyAppNameZh "机设 AI · 开源工程建模工作台"
#define MyAppPublisher "AIMR Open-Source Contributors"
#define MyAppURL "https://github.com/aimr-cad/ai-modeling-robot"

[Setup]
AppId={{8E9F7B41-6C5A-4D83-9A2B-1E4F0A7C4000}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\AIMR
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
; Non-admin per-user install by default; dialog lets admins choose all-users
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#MyOutputDir}
OutputBaseFilename=AIMR_Setup_v{#MyAppVersion}_win64
SetupIconFile={#MySourceDir}\assets\workbench.ico
UninstallDisplayIcon={app}\assets\workbench.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=auto
UninstallDisplayName={#MyAppName} v{#MyAppVersion}
; Keep user data directory (%LOCALAPPDATA%\AIMR) completely untouched on uninstall
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut (创建桌面快捷方式)"; GroupDescription: "Additional shortcuts:"

[Files]
; Staged clean application payload (includes python-embed\ and site-packages\ in standalone builds)
Source: "{#MySourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\AIMR_Desktop.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\workbench.ico"; Comment: "{#MyAppNameZh}"
Name: "{group}\AIMR Diagnostics (环境自检)"; Filename: "{app}\AIMR_Desktop.cmd"; Parameters: "--check"; WorkingDir: "{app}"; IconFilename: "{app}\assets\workbench.ico"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\AIMR_Desktop.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\workbench.ico"; Comment: "{#MyAppNameZh}"; Tasks: desktopicon

[Run]
Filename: "{sys}\wscript.exe"; Parameters: """{app}\AIMR_Desktop.vbs"""; WorkingDir: "{app}"; Description: "Launch {#MyAppName} now (立即启动工作台)"; Flags: nowait postinstall skipifsilent

[Messages]
WelcomeLabel2=This will install [name/ver] on your computer.%n%nSelf-contained Windows release with built-in Python 3.13 runtime, pure open-source 3D CAD (OpenCASCADE), DFM audit, GB/T A3 drawings, and 6-folder factory release packaging. Zero Python setup and zero SolidWorks license required.%n%nYour engineering projects and SQLite archive are stored separately in %%LOCALAPPDATA%%\AIMR and are preserved across upgrades.
