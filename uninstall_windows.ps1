<#
.SYNOPSIS
    CueKey DJ Inspector - Windows Kaldirma (Uninstaller) Betigi
#>
param(
    [switch]$Silent,
    [switch]$RemoveCache
)

$ErrorActionPreference = "SilentlyContinue"
$AppName = "CueKey DJ Inspector"
$UninstallRegKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\CueKeyDJInspector"
$InstallDir = Split-Path -Parent $MyInvocation.MyCommand.Path

if (Test-Path $UninstallRegKey) {
    $regDir = (Get-ItemProperty -Path $UninstallRegKey -Name "InstallLocation").InstallLocation
    if ($regDir) { $InstallDir = $regDir }
}

if (-not $Silent) {
    Write-Host "==========================================================" -ForegroundColor Yellow
    Write-Host "  $AppName Kaldirma (Uninstaller)" -ForegroundColor Yellow
    Write-Host "==========================================================" -ForegroundColor Yellow
    Write-Host "Silinecek klasor: $InstallDir"
    $ans = Read-Host "Devam edilsin mi? [e/H]"
    if ($ans.Trim().ToLower() -notin @("e", "evet", "y", "yes")) {
        Write-Host "Islem iptal edildi."
        exit 0
    }
    $cacheAns = Read-Host "Analiz onbellegi ve yuklenen gecici dosyalar (%LOCALAPPDATA%\CueKey) da silinsin mi? [e/H]"
    if ($cacheAns.Trim().ToLower() -in @("e", "evet", "y", "yes")) {
        $RemoveCache = $true
    }
}

# 1. Kisayollari temizle
$DesktopShortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
if (Test-Path $DesktopShortcut) { Remove-Item $DesktopShortcut -Force }

$StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$AppName"
if (Test-Path $StartMenuDir) { Remove-Item $StartMenuDir -Recurse -Force }

# 2. Windows Program Ekle / Kaldir kaydini sil
if (Test-Path $UninstallRegKey) {
    Remove-Item $UninstallRegKey -Recurse -Force
}

# 3. Istege bagli cache/uploads temizligi
if ($RemoveCache) {
    $CacheDir = Join-Path $env:LOCALAPPDATA "CueKey"
    if (Test-Path $CacheDir) {
        Remove-Item $CacheDir -Recurse -Force
    }
}

# 4. Uygulama dosyalarini sil
if ($InstallDir -and (Test-Path $InstallDir)) {
    # Yalnizca programin kendi dosyalari silinir; kullanici var olan bir klasoru
    # sectiyse icindeki diger dosyalara dokunulmaz.
    Set-Location $env:TEMP
    [Environment]::CurrentDirectory = $env:TEMP
    foreach ($name in ".venv", "src\cuekey", "pyproject.toml", "README.md", "LICENSE", "kurulum.log", "start_windows.bat", "install_windows.ps1", "uninstall_windows.ps1") {
        $target = Join-Path $InstallDir $name
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
    }
    foreach ($dir in (Join-Path $InstallDir "src"), $InstallDir) {
        if ((Test-Path -LiteralPath $dir) -and -not (Get-ChildItem -LiteralPath $dir -Force)) { Remove-Item -LiteralPath $dir -Force }
    }
}

Write-Host ""
Write-Host "[OK] $AppName basariyla kaldirildi." -ForegroundColor Green
if (-not $Silent) { Start-Sleep -Seconds 2 }
