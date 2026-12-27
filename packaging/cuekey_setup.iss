; CueKey DJ Inspector - Inno Setup 6 Windows Installer Script
; Produces: CueKeyDJInspector-Setup.exe (with folder picker, Python/FFmpeg checks,
; winget auto-install option, shortcuts, and built-in Windows Uninstaller).

#define MyAppName "CueKey DJ Inspector"
#define MyAppVersion "0.12.0"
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
UsePreviousTasks=no
; 0.10.0 kaldirma kaydi "{app}" klasorunun tamamini siliyordu; kayit birlestirilirse
; bu kural yukseltmeden sonra da kalirdi.
UninstallLogMode=overwrite

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "installffmpeg"; Description: "FFmpeg eksikse winget ile otomatik kur (M4A ve 320 CBR donusumu icin onerilir)"; GroupDescription: "Ek Bilesenler:"
Name: "installpython"; Description: "Python 3.11+ eksikse winget ile otomatik kur"; GroupDescription: "Ek Bilesenler:"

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
Filename: "{sysnative}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "{code:InstallArgs}"; WorkingDir: "{app}"; StatusMsg: "Python ve kutuphaneler hazirlaniyor (birkac dakika surebilir)..."; Flags: waituntilterminated; AfterInstall: CheckInstallResult
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent shellexec

[UninstallDelete]
; Bilerek "{app}" klasorunun tamami silinmez: kullanici var olan bir klasoru sectiyse
; icindeki kendi dosyalari korunur. Bos kalirsa klasor de kaldirilir.
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\src\cuekey"
Type: dirifempty; Name: "{app}\src"
Type: dirifempty; Name: "{app}\packaging"
Type: files; Name: "{app}\kurulum.log"
Type: dirifempty; Name: "{app}"

[Code]
function InstallArgs(Param: String): String;
begin
  Result := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\install_windows.ps1') + '"' +
    ' -InstallDir "' + ExpandConstant('{app}') + '" -Silent -NoLaunch -SkipShortcuts -SkipRegistry';
  if not WizardIsTaskSelected('installpython') then
    Result := Result + ' -SkipPython';
  if not WizardIsTaskSelected('installffmpeg') then
    Result := Result + ' -SkipFfmpeg';
end;

procedure CheckInstallResult;
begin
  if not FileExists(ExpandConstant('{app}\.venv\cuekey-ready.txt')) then
    SuppressibleMsgBox('Python kutuphaneleri kurulamadi, program henuz calismaz.' + #13#10#13#10 +
      'Internet baglantinizi kontrol edip masaustundeki kisayolu acin; kurulum kaldigi yerden denenir.' + #13#10#13#10 +
      'Ayrinti: ' + ExpandConstant('{app}\kurulum.log'), mbError, MB_OK, IDOK);
end;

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
