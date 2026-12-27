<#
.SYNOPSIS
    CueKey DJ Inspector - Otomatik Windows Kurulum Sihirbazi (PowerShell)
.DESCRIPTION
    - Kurulum klasorunu secmenize izin verir (varsayilan: %LOCALAPPDATA%\Programs\CueKey DJ Inspector).
    - Python 3.11+ ve FFmpeg kontrolu yapar; eksikse winget ile otomatik kurulum onerir veya indirme sayfasini acar.
    - Sanal ortami (.venv) kurar, paketleri yukler, Masaustu ve Baslat Menusu kisayollarini olusturur.
    - Windows "Program Ekle veya Kaldir" listesine uninstaller (uninstall_windows.ps1) ekler.
.NOTES
    Bu dosya yalnizca ASCII karakter icermelidir. Windows PowerShell 5.1, BOM'suz
    dosyalari sistemin ANSI kod sayfasiyla okur; UTF-8 uzun tire gibi karakterler
    tirnak isaretine donusup betigin hic calismamasina yol acar.
#>
param(
    [string]$InstallDir = "",
    [switch]$Silent,
    [switch]$SkipShortcuts,
    [switch]$SkipRegistry,
    [switch]$SkipPython,
    [switch]$SkipFfmpeg,
    [switch]$NoLaunch
)

$ErrorActionPreference = "Stop"
$AppName = "CueKey DJ Inspector"
$AppVersion = "0.12.2"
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

# PATH bu surece henuz ulasmamis olabilir; winget'in actigi klasorlere de bakilir.
function Find-Ffmpeg {
    if (Test-CommandExists "ffmpeg") { return $true }
    Refresh-Path
    foreach ($base in "$env:LOCALAPPDATA\Microsoft\WinGet", "$env:ProgramFiles\WinGet") {
        $env:Path = "$env:Path;$base\Links"
        $exe = Get-Item -Path "$base\Packages\Gyan.FFmpeg*\*\bin\ffmpeg.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($exe) { $env:Path = "$env:Path;$($exe.DirectoryName)" }
    }
    return (Test-CommandExists "ffmpeg")
}

function Write-Log([string]$Line) {
    if ($script:LogFile) { Add-Content -LiteralPath $script:LogFile -Value $Line -Encoding UTF8 }
}

function Write-Step([string]$Message, [string]$Color = "Gray") {
    Write-Host $Message -ForegroundColor $Color
    Write-Log $Message
}

function Stop-Install([string]$Message) {
    Write-Step "[HATA] $Message" "Red"
    exit 1
}

# Komutu calistirir, ciktisini hem ekrana hem kurulum.log dosyasina yazar.
# Sonuc $LASTEXITCODE icindedir.
function Invoke-Logged([string]$Exe, [string[]]$Arguments) {
    $ErrorActionPreference = "Continue"
    & $Exe @Arguments 2>&1 | ForEach-Object {
        $line = "$_"
        Write-Host $line
        Write-Log $line
    }
}

# Calisan, 64 bit ve surumu uygun bir python.exe ise surumunu dondurur.
# Microsoft Store takma adi (WindowsApps) bilerek elenir: Python kurulu degilken de
# "python" komutu varmis gibi gorunur, kuruluysa da .venv klasorunu baska yere yonlendirir.
function Test-Python([string]$Exe) {
    $ErrorActionPreference = "Continue"
    if ([string]::IsNullOrWhiteSpace($Exe) -or $Exe -like "*\WindowsApps\*") { return $null }
    if (-not (Test-Path -LiteralPath $Exe)) { return $null }
    try {
        $out = & $Exe -c "import sys; print('%d.%d.%d' % sys.version_info[:3] if sys.maxsize > 2**32 else 'x86')" 2>$null
        if ($LASTEXITCODE -ne 0 -or "$out" -notmatch '^\d+\.\d+\.\d+$') { return $null }
        $ver = [version]"$out"
        if ($ver -ge [version]"3.11" -and $ver -lt [version]"3.16") { return $ver }
    } catch {}
    return $null
}

function Find-Python {
    $candidates = @()
    foreach ($minor in 13, 12, 14, 11, 15) {
        $candidates += "$env:LOCALAPPDATA\Programs\Python\Python3$minor\python.exe"
        $candidates += "$env:LOCALAPPDATA\Python\pythoncore-3.$minor-64\python.exe"
        $candidates += "$env:ProgramFiles\Python3$minor\python.exe"
    }
    foreach ($root in "HKCU:\Software\Python\PythonCore", "HKLM:\Software\Python\PythonCore") {
        Get-ChildItem -Path $root -ErrorAction SilentlyContinue | ForEach-Object {
            $key = Get-Item -Path "$($_.PSPath)\InstallPath" -ErrorAction SilentlyContinue
            if ($key) {
                $candidates += "$($key.GetValue('ExecutablePath'))"
                if ($key.GetValue('')) { $candidates += (Join-Path $key.GetValue('') "python.exe") }
            }
        }
    }
    $candidates += @(Get-Command python -All -CommandType Application -ErrorAction SilentlyContinue | ForEach-Object { $_.Path })
    foreach ($exe in $candidates) {
        $ver = Test-Python $exe
        if ($ver) { return [pscustomobject]@{ Exe = $exe; Version = $ver } }
    }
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
Write-Host "  $AppName v$AppVersion - Windows Kurulum" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Kurulum klasoru secimi
$DefaultInstallDir = Join-Path $env:LOCALAPPDATA "Programs\CueKey DJ Inspector"
if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    $InstallDir = Pick-InstallFolder $DefaultInstallDir
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$LogFile = Join-Path $InstallDir "kurulum.log"
Set-Content -LiteralPath $LogFile -Value "$AppName $AppVersion - $(Get-Date -Format s) - Windows $([Environment]::OSVersion.Version) - PowerShell $($PSVersionTable.PSVersion)" -Encoding UTF8
trap {
    Write-Log "[HATA] $_"
    Write-Log $_.ScriptStackTrace
    Write-Host "[HATA] $_" -ForegroundColor Red
    exit 1
}
Write-Step "[*] Hedef klasor: $InstallDir" "Yellow"

$VenvDir = Join-Path $InstallDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$ReadyFile = Join-Path $VenvDir "cuekey-ready.txt"
if (Test-Path -LiteralPath $ReadyFile) { Remove-Item -LiteralPath $ReadyFile -Force }

# 2. Python kontrolu (3.11 - 3.15, 64 bit)
$py = Find-Python
if (-not $py -and -not $SkipPython) {
    Write-Step "[!] Uygun bir Python bulunamadi." "Yellow"
    if ((Test-CommandExists "winget") -and (Prompt-YesNo "Python 3.12 winget ile otomatik kurulsun mu?")) {
        Write-Step "[*] Python 3.12 kuruluyor..." "Cyan"
        & winget install --id Python.Python.3.12 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
        Write-Log "winget Python cikis kodu: $LASTEXITCODE"
        Refresh-Path
        $py = Find-Python
    }
}
if (-not $py) {
    if (-not $Silent) { Start-Process "https://www.python.org/downloads/windows/" }
    Stop-Install "64 bit Python 3.11 - 3.15 gerekli. https://www.python.org/downloads/windows/ adresinden kurup yeniden deneyin."
}
Write-Step "[OK] Python $($py.Version): $($py.Exe)" "Green"

# 3. FFmpeg kontrolu (istege bagli; eksikse kurulum yine de tamamlanir)
if (Find-Ffmpeg) {
    Write-Step "[OK] FFmpeg bulundu." "Green"
} elseif (-not $SkipFfmpeg) {
    Write-Step "[!] FFmpeg bulunamadi (M4A okuma ve 320 CBR donusumu icin onerilir)." "Yellow"
    if ((Test-CommandExists "winget") -and (Prompt-YesNo "FFmpeg winget ile otomatik kurulsun mu?")) {
        Write-Step "[*] FFmpeg kuruluyor..." "Cyan"
        # winget yonetici penceresinden kullaniciya ozel paket kurmayi reddeder.
        $scope = @()
        $me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        if ($me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { $scope = @("--scope", "machine") }
        & winget install --id Gyan.FFmpeg.Essentials --exact --source winget --silent --accept-package-agreements --accept-source-agreements @scope
        Write-Log "winget FFmpeg cikis kodu: $LASTEXITCODE"
        Refresh-Path
    }
}

# 4. Dosyalari hedef klasore kopyala (eger farkli bir klasore kuruluyorsa)
$SrcNorm = [System.IO.Path]::GetFullPath($ScriptRoot).TrimEnd('\')
if ($SrcNorm -ine $InstallDir) {
    Write-Step "[*] Uygulama dosyalari kopyalaniyor: $InstallDir" "Cyan"
    foreach ($name in "src", "pyproject.toml", "README.md", "LICENSE", "start_windows.bat", "install_windows.ps1", "uninstall_windows.ps1") {
        Copy-Item -LiteralPath (Join-Path $ScriptRoot $name) -Destination $InstallDir -Recurse -Force
    }
}

# 5. Sanal ortam ve bagimliliklar (yarim kalmis bir .venv varsa bastan olusturulur)
if (-not (Test-Python $VenvPython)) {
    Write-Step "[*] Sanal ortam (.venv) olusturuluyor..." "Cyan"
    Invoke-Logged $py.Exe @("-m", "venv", "--clear", $VenvDir)
    if ($LASTEXITCODE -ne 0) { Stop-Install "Sanal ortam olusturulamadi." }
}

Write-Step "[*] Python kutuphaneleri kuruluyor (birkac dakika surebilir)..." "Cyan"
$env:PYTHONPATH = ""
Invoke-Logged $VenvPython @("-m", "pip", "install", "--disable-pip-version-check", "--prefer-binary", $InstallDir)
if ($LASTEXITCODE -ne 0) { Stop-Install "Kutuphaneler kurulamadi. Internet baglantinizi kontrol edip yeniden deneyin." }

Invoke-Logged $VenvPython @("-c", "import cuekey.server, librosa, soundfile, uvicorn")
if ($LASTEXITCODE -ne 0) { Stop-Install "Kutuphaneler kuruldu ama uygulama yuklenemiyor." }
Set-Content -LiteralPath $ReadyFile -Value $AppVersion -Encoding ASCII
Write-Step "[OK] Kutuphaneler hazir." "Green"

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

if (-not $Silent -and -not $NoLaunch -and (Prompt-YesNo "Uygulamayi simdi baslatalim mi?")) {
    Start-Process -FilePath (Join-Path $InstallDir "start_windows.bat") -WorkingDirectory $InstallDir
}
exit 0
