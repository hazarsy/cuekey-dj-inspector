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

# 4. Uygulama klasorunu guvenli sekilde sil (betik kendini kapatirken cmd arka planda temizler)
if ($InstallDir -and (Test-Path $InstallDir)) {
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c ping 127.0.0.1 -n 3 >nul & rmdir /s /q `"$InstallDir`"" -WindowStyle Hidden
}

Write-Host ""
Write-Host "[OK] $AppName basariyla kaldirildi." -ForegroundColor Green
if (-not $Silent) { Start-Sleep -Seconds 2 }
