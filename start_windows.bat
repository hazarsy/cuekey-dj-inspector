@echo off
setlocal
chcp 65001 >nul
title CueKey DJ Inspector — Parca ve Loop Denetleyici

echo ========================================================
echo   CueKey DJ Inspector (Windows Yerel Baslatici)
echo ========================================================
echo.

where python >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo [HATA] Python bulunamadi!
    echo Lutfen Python 3.11 veya uzerini yukleyin: https://www.python.org/downloads/
    echo Kurulum sirasinda "Add Python to PATH" kutusunu isaretlemeyi unutmayin.
    pause
    exit /b 1
)

where ffmpeg >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo [UYARI] FFmpeg PATH uzerinde bulunamadi.
    echo WAV / FLAC / AIFF dosyalari dogrudan calisir; ancak MP3 / M4A analizi ve
    echo 320 CBR donusumu icin PowerShell veya CMD uzerinde su komutu calistirmaniz onerilir:
    echo     winget install Gyan.FFmpeg
    echo.
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Sanal ortam (.venv) olusturuluyor...
    python -m venv .venv
    if %ERRORLEVEL% NEQ 0 (
        echo [HATA] Sanal ortam olusturulamadi.
        pause
        exit /b 1
    )
    echo [2/2] Gerekli kutuphaneler yukleniyor (ilk calistirmada 1-2 dk surebilir)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -e .
    if %ERRORLEVEL% NEQ 0 (
        echo [HATA] Kutuphaneler yuklenirken bir sorun olustu.
        pause
        exit /b 1
    )
)

echo.
echo Uygulama baslatiliyor... Tarayicinizda otomatik olarak acilacak:
echo     http://127.0.0.1:8765
echo Kapatmak icin bu pencereyi kapatabilir veya Ctrl+C tuslayabilirsiniz.
echo.

".venv\Scripts\python.exe" -m cuekey.server --host 127.0.0.1 --port 8765
pause
