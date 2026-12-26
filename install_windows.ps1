<#
.SYNOPSIS
    CueKey DJ Inspector - Otomatik Windows Kurulum Sihirbazi (PowerShell)
.DESCRIPTION
    - Kurulum klasorunu secmenize izin verir (varsayilan: %LOCALAPPDATA%\Programs\CueKey DJ Inspector).
    - Python 3.11+ ve FFmpeg kontrolu yapar; eksikse winget ile otomatik kurulum onerir veya indirme sayfasini acar.
    - Sanal ortami (.venv) kurar, paketleri yukler, Masaustu ve Baslat Menusu kisayollarini olusturur.
    - Windows "Program Ekle veya Kaldir" listesine uninstaller (uninstall_windows.ps1) ekler.
#>
param(
    [string]$InstallDir = "",
    [switch]$Silent,
    [switch]$SkipShortcuts,
    [switch]$SkipRegistry
)

$ErrorActionPreference = "Stop"
$AppName = "CueKey DJ Inspector"
$AppVersion = "0.10.0"
$UninstallRegKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\CueKeyDJInspector"
$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

function Refresh-Path {
    $machine = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

function Test-CommandExists([string]$Name) {
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

function Get-PythonVersion {
    if (-not (Test-CommandExists "python")) { return $null }
    try {
        $verStr = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $verStr) {
            return [version]$verStr.Trim()
        }
    } catch {}
    return $null
}

function Prompt-YesNo([string]$Message, [bool]$DefaultYes = $true) {
    if ($Silent) { return $DefaultYes }
    $hint = if ($DefaultYes) { "[E/h]" } else { "[e/H]" }
    $ans = Read-Host "$Message $hint"
    if ([string]::IsNullOrWhiteSpace($ans)) { return $DefaultYes }
    return ($ans.Trim().ToLower() -in @("e", "evet", "y", "yes"))
}

function Pick-InstallFolder([string]$DefaultPath) {
    if (-not $Silent) {
        try {
            Add-Type -AssemblyName System.Windows.Forms
            $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
            $dialog.Description = "$AppName kurulum klasorunu secin"
            $dialog.ShowNewFolderButton = $true
            $parent = Split-Path -Parent $DefaultPath
            if (Test-Path $parent) { $dialog.SelectedPath = $parent }
            if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
                $chosen = $dialog.SelectedPath
                if ((Split-Path -Leaf $chosen) -ne "CueKey DJ Inspector") {
                    return (Join-Path $chosen "CueKey DJ Inspector")
                }
                return $chosen
            }
        } catch {}
        $typed = Read-Host "Kurulum klasoru [$DefaultPath]"
        if (-not [string]::IsNullOrWhiteSpace($typed)) {
            return $typed.Trim().Trim('"')
        }
    }
    return $DefaultPath
}

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  $AppName v$AppVersion — Windows Kurulum" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Kurulum klasoru secimi
$DefaultInstallDir = Join-Path $env:LOCALAPPDATA "Programs\CueKey DJ Inspector"
if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    $InstallDir = Pick-InstallFolder $DefaultInstallDir
}
Write-Host "[*] Hedef klasor: $InstallDir" -ForegroundColor Yellow

# 2. Python 3.11+ kontrolu
$pyVer = Get-PythonVersion
if ($null -eq $pyVer -or $pyVer -lt [version]"3.11.0") {
    Write-Host "[!] Python 3.11 veya uzeri bulunamadi." -ForegroundColor Yellow
    if (Test-CommandExists "winget") {
        if (Prompt-YesNo "Python 3.12 winget ile otomatik kurulsun mu?") {
            Write-Host "[*] Python 3.12 kuruluyor..." -ForegroundColor Cyan
            winget install --id Python.Python.3.12 --exact --accept-package-agreements --accept-source-agreements
            Refresh-Path
            $pyVer = Get-PythonVersion
        }
    }
    if ($null -eq $pyVer -or $pyVer -lt [version]"3.11.0") {
        Write-Host "[HATA] Python 3.11+ gerekli. Indirme sayfasi aciliyor..." -ForegroundColor Red
        if (-not $Silent) { Start-Process "https://www.python.org/downloads/windows/" }
        Write-Host "Kurulum sirasinda 'Add Python to PATH' secenegini isaretleyip bu betigi yeniden calistirin."
        exit 1
    }
}
Write-Host "[OK] Python $pyVer bulundu." -ForegroundColor Green

# 3. FFmpeg kontrolu
if (Test-CommandExists "ffmpeg") {
    Write-Host "[OK] FFmpeg bulundu." -ForegroundColor Green
} else {
    Write-Host "[!] FFmpeg bulunamadi (MP3/M4A okuma ve 320 CBR donusumu icin onerilir)." -ForegroundColor Yellow
    if (Test-CommandExists "winget") {
        if (Prompt-YesNo "FFmpeg winget ile otomatik kurulsun mu?") {
            Write-Host "[*] FFmpeg kuruluyor..." -ForegroundColor Cyan
            winget install --id Gyan.FFmpeg --exact --accept-package-agreements --accept-source-agreements
            Refresh-Path
            if (Test-CommandExists "ffmpeg") {
                Write-Host "[OK] FFmpeg kuruldu." -ForegroundColor Green
            } else {
                Write-Host "[!] FFmpeg kuruldu ancak PATH guncellemesi icin yeni terminal/oturum gerekebilir." -ForegroundColor Yellow
            }
        }
    } else {
        Write-Host "    Manuel kurulum: https://www.gyan.dev/ffmpeg/builds/" -ForegroundColor Gray
        if (-not $Silent -and (Prompt-YesNo "FFmpeg indirme sayfasini tarayicida acalim mi?" $false)) {
            Start-Process "https://www.gyan.dev/ffmpeg/builds/"
        }
    }
}

# 4. Dosyalari hedef klasore kopyala (eger farkli bir klasore kuruluyorsa)
$SrcNorm = [System.IO.Path]::GetFullPath($ScriptRoot).TrimEnd('\')
$DstNorm = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')

if ($SrcNorm -ine $DstNorm) {
    Write-Host "[*] Uygulama dosyalari kopyalaniyor: $InstallDir" -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    $exclude = @(".venv", ".git", ".pytest_cache", "__pycache__")
    Get-ChildItem -Path $ScriptRoot -Force | Where-Object { $_.Name -notin $exclude } | ForEach-Object {
        Copy-Item -Path $_.FullName -Destination $InstallDir -Recurse -Force
    }
}

# 5. Sanal ortam ve bagimliliklar
$VenvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[*] Sanal ortam (.venv) olusturuluyor..." -ForegroundColor Cyan
    & python -m venv (Join-Path $InstallDir ".venv")
}

Write-Host "[*] Python kutuphaneleri kuruluyor (1-2 dk surebilir)..." -ForegroundColor Cyan
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -e $InstallDir
if ($LASTEXITCODE -ne 0) {
    Write-Host "[HATA] Paket kurulumu basarisiz oldu." -ForegroundColor Red
    exit 1
}

# 6. Masaustu ve Baslat Menusu kisayollari
if (-not $SkipShortcuts) {
    $WshShell = New-Object -ComObject WScript.Shell
    $LauncherBat = Join-Path $InstallDir "start_windows.bat"
    $StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$AppName"
    New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null

    $DesktopShortcutPath = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
    $DesktopShortcut = $WshShell.CreateShortcut($DesktopShortcutPath)
    $DesktopShortcut.TargetPath = $LauncherBat
    $DesktopShortcut.WorkingDirectory = $InstallDir
    $DesktopShortcut.Description = "CueKey DJ Inspector - Parca ve Loop Denetleyici"
    $DesktopShortcut.Save()

    $MenuShortcut = $WshShell.CreateShortcut((Join-Path $StartMenuDir "$AppName.lnk"))
    $MenuShortcut.TargetPath = $LauncherBat
    $MenuShortcut.WorkingDirectory = $InstallDir
    $MenuShortcut.Save()

    $UninstallPs = Join-Path $InstallDir "uninstall_windows.ps1"
    $UnMenuShortcut = $WshShell.CreateShortcut((Join-Path $StartMenuDir "$AppName Kaldir.lnk"))
    $UnMenuShortcut.TargetPath = "powershell.exe"
    $UnMenuShortcut.Arguments = "-ExecutionPolicy Bypass -File `"$UninstallPs`""
    $UnMenuShortcut.WorkingDirectory = $InstallDir
    $UnMenuShortcut.Save()

    Write-Host "[OK] Masaustu ve Baslat Menusu kisayollari olusturuldu." -ForegroundColor Green
}

# 7. Windows Program Ekle / Kaldir kaydi (Inno Setup kendi uninstaller kaydini olusturur)
if (-not $SkipRegistry) {
    $UninstallScript = Join-Path $InstallDir "uninstall_windows.ps1"
    New-Item -Path $UninstallRegKey -Force | Out-Null
    Set-ItemProperty -Path $UninstallRegKey -Name "DisplayName" -Value $AppName
    Set-ItemProperty -Path $UninstallRegKey -Name "DisplayVersion" -Value $AppVersion
    Set-ItemProperty -Path $UninstallRegKey -Name "Publisher" -Value "hazarsy (forked from Supercarlillos/cuekey)"
    Set-ItemProperty -Path $UninstallRegKey -Name "InstallLocation" -Value $InstallDir
    Set-ItemProperty -Path $UninstallRegKey -Name "UninstallString" -Value "powershell.exe -ExecutionPolicy Bypass -File `"$UninstallScript`""
    Set-ItemProperty -Path $UninstallRegKey -Name "NoModify" -Value 1 -Type DWord
    Set-ItemProperty -Path $UninstallRegKey -Name "NoRepair" -Value 1 -Type DWord
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "  Kurulum basariyla tamamlandi!" -ForegroundColor Green
Write-Host "  Klasor: $InstallDir" -ForegroundColor Gray
Write-Host "  Masaustundeki '$AppName' kisayoluyla baslatabilirsiniz." -ForegroundColor Gray
Write-Host "==========================================================" -ForegroundColor Green

if (-not $Silent -and (Prompt-YesNo "Uygulamayi simdi baslatalim mi?")) {
    Start-Process -FilePath (Join-Path $InstallDir "start_windows.bat") -WorkingDirectory $InstallDir
}
