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
set "PATH=%PATH%;%LOCALAPPDATA%\Microsoft\WinGet\Links;%ProgramFiles%\WinGet\Links"

echo ========================================================
echo   CueKey DJ Inspector - Windows
echo ========================================================
echo.

set "RETRIED="

if not exist "%READY%" goto INSTALL
goto START

:INSTALL
set "RETRIED=1"
echo Gerekli bilesenler hazirlaniyor. Ilk seferde birkac dakika surebilir,
echo internet baglantisi gerekir. Lutfen bu pencereyi kapatmayin.
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_windows.ps1" -InstallDir "%~dp0." -NoLaunch -SkipShortcuts -SkipRegistry
if not exist "%READY%" goto INSTALL_FAILED

:START
echo CueKey aciliyor. Program kendi penceresinde acilinca bu pencere kapanir.
"%VENV_PY%" -m cuekey.desktop
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="0" exit /b 0
rem 1 = program baslarken hata verdi. Digerleri = Python ya da kutuphaneler eksik,
rem bu durumda kurulum bir kez onarilir.
if "%RESULT%"=="1" goto START_FAILED
if not defined RETRIED goto INSTALL

:START_FAILED
echo.
echo [HATA] CueKey baslatilamadi. Kod: %RESULT%
echo Ayrinti:
echo     "%LOCALAPPDATA%\CueKey\cuekey.log"
echo.
pause
exit /b 1

:INSTALL_FAILED
echo.
echo [HATA] Kurulum tamamlanamadi. Ayrinti:
echo     "%~dp0kurulum.log"
echo.
pause
exit /b 1
