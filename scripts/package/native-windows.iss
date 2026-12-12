; Отдельная per-user установка native runtime с собственным AppId.
#ifndef AWNativeStage
  #error AWNativeStage must point to the verified native staging directory
#endif
#ifndef AWNativeVersion
  #error AWNativeVersion must specify the product version
#endif
#ifndef AWNativeNumericVersion
  #error AWNativeNumericVersion must specify a Windows file version
#endif

#ifdef AWNativeResearch
  #define ProductName "ActivityWatch Native Research"
  #define LaunchArgs "launch --profile research --port 5667"
#else
  #define ProductName "ActivityWatch Native"
  #define LaunchArgs "launch --profile default"
#endif

[Setup]
#ifdef AWNativeResearch
AppId={{9A95A7C6-6B6A-4497-A84B-0DD2A06F875B}
#else
AppId={{36F0F19C-28B2-4A4D-A752-98396F67D423}
#endif
AppName={#ProductName}
AppVersion={#AWNativeVersion}
VersionInfoVersion={#AWNativeNumericVersion}
VersionInfoProductVersion={#AWNativeNumericVersion}
VersionInfoTextVersion={#AWNativeVersion}
VersionInfoProductTextVersion={#AWNativeVersion}
AppPublisher=ActivityWatch Contributors
DefaultDirName={localappdata}\Programs\{#ProductName}
DefaultGroupName={#ProductName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
DisableProgramGroupPage=yes
CloseApplications=no
RestartApplications=no
UninstallDisplayName={#ProductName}
UninstallDisplayIcon={app}\aw-agent.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
OutputBaseFilename=activitywatch-native-setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startup_paused"; Description: "Open the paused ActivityWatch tray when I sign in"; GroupDescription: "Optional startup:"; Flags: unchecked

[Files]
Source: "{#AWNativeStage}\aw-engine.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AWNativeStage}\aw-agent.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AWNativeStage}\native-build-evidence.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AWNativeStage}\release-info.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AWNativeStage}\sbom.cdx.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AWNativeStage}\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#ProductName}"; Filename: "{app}\aw-agent.exe"; Parameters: "{#LaunchArgs}"; WorkingDir: "{app}"
Name: "{userstartup}\{#ProductName}"; Filename: "{app}\aw-agent.exe"; Parameters: "{#LaunchArgs}"; WorkingDir: "{app}"; Tasks: startup_paused

; Профиль хранится вне {app}; installer не создаёт профиль и не запускает сборщики.
; Uninstall удаляет только файлы продукта, а данные и конфигурация остаются у пользователя.
