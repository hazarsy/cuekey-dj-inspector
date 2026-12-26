; CueKey DJ Inspector — Inno Setup 6 Windows Installer Script
; Produces: CueKeyDJInspector-Setup.exe (with folder picker, Python/FFmpeg checks,
; winget auto-install option, shortcuts, and built-in Windows Uninstaller).

#define MyAppName "CueKey DJ Inspector"
#define MyAppVersion "0.10.0"
#define MyAppPublisher "hazarsy (forked from Supercarlillos/cuekey)"
#define MyAppURL "https://github.com/hazarsy/cuekey-dj-inspector"
#define MyAppExeName "start_windows.bat"

[Setup]
AppId={{8F6D3C91-4B2E-4A9A-9D7C-2C1B5E8A1042}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=dist
OutputBaseFilename=CueKeyDJInspector-Setup-{#MyAppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\packaging\icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "installffmpeg"; Description: "FFmpeg eksikse winget ile otomatik kur (MP3/M4A ve 320 CBR donusumu icin onerilir)"; GroupDescription: "Ek Bilesenler:"; Flags: checkedonce
Name: "installpython"; Description: "Python 3.11+ eksikse winget ile otomatik kur"; GroupDescription: "Ek Bilesenler:"; Flags: checkedonce

[Files]
Source: "..\pyproject.toml"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\start_windows.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\install_windows.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\uninstall_windows.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\src\*"; DestDir: "{app}\src"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "icon.ico"; DestDir: "{app}\packaging"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\packaging\icon.ico"
Name: "{group}\{#MyAppName} Kaldir"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\packaging\icon.ico"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; Parameters: "-ExecutionPolicy Bypass -Command ""if (-not (Get-Command python -ErrorAction SilentlyContinue)) {{ winget install --id Python.Python.3.12 --exact --accept-package-agreements --accept-source-agreements }}"""; StatusMsg: "Python kontrol ediliyor / kuruluyor..."; Flags: runhidden waituntilterminated; Tasks: installpython
Filename: "powershell.exe"; Parameters: "-ExecutionPolicy Bypass -Command ""if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {{ winget install --id Gyan.FFmpeg --exact --accept-package-agreements --accept-source-agreements }}"""; StatusMsg: "FFmpeg kontrol ediliyor / kuruluyor..."; Flags: runhidden waituntilterminated; Tasks: installffmpeg
Filename: "powershell.exe"; Parameters: "-ExecutionPolicy Bypass -NoProfile -Command ""& '{app}\install_windows.ps1' -InstallDir '{app}' -Silent -SkipShortcuts -SkipRegistry"""; StatusMsg: "Sanal ortam (.venv) ve kutuphaneler kuruluyor..."; Flags: waituntilterminated
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent shellexec

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\src\cuekey\__pycache__"
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  CacheDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    CacheDir := ExpandConstant('{localappdata}\CueKey');
    if DirExists(CacheDir) then
    begin
      if MsgBox('Analiz onbellegi ve yuklenen gecici dosyalar (' + CacheDir + ') da silinsin mi?', mbConfirmation, MB_YESNO) = IDYES then
        DelTree(CacheDir, True, True, True);
    end;
  end;
end;
