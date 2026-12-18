; 落子 Luozi v2 - per-user Windows installer (Inno Setup 6)
; ---------------------------------------------------------------------------
; Build:  powershell -NoProfile -ExecutionPolicy Bypass -File tools\build_app.ps1
;         (or, after dist_app\LuoziV2 exists:
;          "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=0.2.0 /DVersionInfoVersion=0.2.0.0 tools\luozi_v2.iss)
; Output: dist_installer\LuoziV2-Setup-<VERSION>.exe
;
; - per-user install (PrivilegesRequired=lowest), default
;   {localappdata}\Programs\LuoziV2, user may change the directory in the wizard.
;   No admin rights, no Windows service, no machine-wide registry writes.
; - AppVersion / VersionInfoVersion come from VERSION (passed in by
;   tools\build_app.ps1 via /DAppVersion and /DVersionInfoVersion).
; - AppId is a NEW GUID: v2 installs side by side with the old
;   "落子 Luozi" 0.6.x app and never replaces/upgrades it.
; - uninstaller removes program files + shortcuts only.  User data under
;   %APPDATA%\LuoziV2 (settings, sandbox, ...) and logs/cache under
;   %LOCALAPPDATA%\LuoziV2 (logs, traces, browser profile) are KEPT:
;   they live outside {app} and [UninstallDelete] deliberately lists nothing.
; - this file MUST stay UTF-8 WITH BOM (Inno Setup requirement for non-ASCII).
; ---------------------------------------------------------------------------

#define AppName "落子 Luozi v2"
#define AppShortName "Luozi v2"
#define AppPublisher "Luozi"
#define AppExeName "LuoziV2.exe"
; New v2 AppId (never reuse the old Luozi 0.6.x {6E2C7B4A-9D31-4F58-A1C6-3B8E5D2F7A90}).
#define AppId "{{97E79310-74BE-400A-90BF-672747E269FA}"

; AppVersion is read from VERSION by tools\build_app.ps1, which passes it to
; ISCC as /DAppVersion=<version> (ISPP has no ReadFile builtin).  Direct ISCC
; builds must pass the same define, otherwise compilation stops with a clear
; message.
#ifndef AppVersion
  #error AppVersion is not defined. Run tools\build_app.ps1 (it reads VERSION), or pass /DAppVersion=<version> to ISCC.
#endif
#ifndef VersionInfoVersion
  ; numeric x.y.z.w form of VERSION (build_app.ps1 passes it explicitly)
  #define VersionInfoVersion "0.2.0.0"
#endif

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppCopyright=Copyright (C) 2026 Luozi contributors
AppComments=Luozi v2 desktop mini-window: tool-first computer-use assistant (Windows x64, per-user install).
; Windows file version resource is numeric; keep in sync with VERSION's leading x.y.z
VersionInfoVersion={#VersionInfoVersion}
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#VersionInfoVersion}
VersionInfoDescription={#AppName} 安装程序
VersionInfoCompany={#AppPublisher}
VersionInfoCopyright=Copyright (C) 2026 Luozi contributors
; Separate install dir / Start Menu group / uninstall entry from old "落子 Luozi".
DefaultDirName={localappdata}\Programs\LuoziV2
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
AllowNoIcons=yes
LicenseFile=..\LICENSE
OutputDir=..\dist_installer
OutputBaseFilename=LuoziV2-Setup-{#AppVersion}
SetupIconFile=..\assets\v2\luozi-v2.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName} {#AppVersion}
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
SetupMutex=LuoziV2SetupMutex

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Entire PyInstaller one-folder output (LuoziV2.exe + _internal\...).
Source: "..\dist_app\LuoziV2\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Human-readable install / usage / data-retention / uninstall notes.
; Also bundled inside _internal\assets\v2\APP-README.txt by PyInstaller.
Source: "..\assets\v2\APP-README.txt"; DestDir: "{app}"; DestName: "README.txt"; Flags: ignoreversion isreadme
; MIT license next to the executable (the same file is also bundled in _internal\).
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Comment: "启动 {#AppName}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"; Comment: "卸载 {#AppName}（保留用户数据）"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Comment: "启动 {#AppName}"; Tasks: desktopicon

[Run]
; Optional launch on the Finished page; skipifsilent keeps /SILENT and /VERYSILENT installs from auto-starting the app.
Filename: "{app}\{#AppExeName}"; Description: "启动 {#AppName}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Intentionally empty: nothing here may delete user data.
; The uninstaller only removes files/shortcuts that Setup installed.
; KEPT on uninstall (user data / logs / cache):
;   %APPDATA%\LuoziV2\        (settings.json, sandbox\, ...)
;   %LOCALAPPDATA%\LuoziV2\   (logs\, traces\, browser_profile\, ...)
; These are outside {app} (= %LOCALAPPDATA%\Programs\LuoziV2), so they are
; never removed by the uninstaller.  To wipe everything, the user must delete
; those two folders manually after uninstalling.
