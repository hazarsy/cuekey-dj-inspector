@echo off
rem Bu dosya bilerek yalnizca ASCII karakter kullanir ve parantezli IF bloklari
rem icermez: cmd.exe blok icindeki bir ECHO metninde gecen ")" karakterini blogun
rem sonu sayar ve pencere hata gosteremeden kapanir.
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title CueKey DJ Inspector
cd /d "%~dp0"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "READY=%~dp0.venv\cuekey-ready.txt"
set "PYTHONHOME="
set "PYTHONPATH=%~dp0src"
set "PATH=%PATH%;%LOCALAPPDATA%\Microsoft\WinGet\Links"

echo ========================================================
echo   CueKey DJ Inspector - Windows
echo ========================================================
echo.

if not exist "%READY%" goto INSTALL
"%VENV_PY%" -c "import fastapi, uvicorn, soundfile" >nul 2>nul
if errorlevel 1 goto INSTALL
goto START

:INSTALL
echo Gerekli bilesenler hazirlaniyor. Ilk seferde birkac dakika surebilir,
echo internet baglantisi gerekir. Lutfen bu pencereyi kapatmayin.
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_windows.ps1" -InstallDir "%~dp0." -NoLaunch -SkipShortcuts -SkipRegistry
if not exist "%READY%" goto INSTALL_FAILED

:START
where ffmpeg >nul 2>nul
if errorlevel 1 echo [UYARI] FFmpeg bulunamadi. WAV/FLAC/AIFF calisir; M4A ve donusturme icin: winget install Gyan.FFmpeg
echo.
echo Uygulama baslatiliyor, tarayicinizda kendiliginden acilacak:
echo     http://127.0.0.1:8765
echo Program acikken bu pencereyi kapatmayin. Kapatmak icin Ctrl+C.
echo.
"%VENV_PY%" -m cuekey.server --host 127.0.0.1 --port 8765
echo.
echo Uygulama durdu. Kod: %ERRORLEVEL%
echo Beklenmedik bir durumsa yukaridaki mesajin ekran goruntusunu alin.
pause
exit /b 0

:INSTALL_FAILED
echo.
echo [HATA] Kurulum tamamlanamadi. Ayrinti:
echo     "%~dp0kurulum.log"
echo.
pause
exit /b 1
