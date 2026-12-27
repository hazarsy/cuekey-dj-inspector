"""FFmpeg version check and user-confirmed install/update through winget."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading

PACKAGE = "Gyan.FFmpeg"
MANUAL_COMMAND = f"winget install {PACKAGE}"
_SOURCE = ["--id", PACKAGE, "--exact", "--source", "winget", "--accept-source-agreements"]
_NOT_FOUND = 0x8A150014  # APPINSTALLER_CLI_ERROR_NO_APPLICATIONS_FOUND
_QUERY_TIMEOUT = 30
_INSTALL_TIMEOUT = 30 * 60  # a large download on a slow connection
_install_lock = threading.Lock()


class FfmpegError(RuntimeError):
    """A failure with a message meant for the user."""


def _run(command: list[str], timeout: float) -> tuple[int, str]:
    proc = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    # Windows reports HRESULTs signed or unsigned depending on the caller.
    return proc.returncode & 0xFFFFFFFF, proc.stdout or ""


def is_elevated() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def refresh_path() -> None:
    """Make a fresh winget install visible without restarting the program."""
    if sys.platform != "win32":
        return
    import winreg

    found: list[str] = []
    for root, key in (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ):
        try:
            with winreg.OpenKey(root, key) as handle:
                found += os.path.expandvars(winreg.QueryValueEx(handle, "Path")[0]).split(os.pathsep)
        except OSError:
            pass
    for variable, relative in (("ProgramFiles", r"WinGet\Links"), ("LOCALAPPDATA", r"Microsoft\WinGet\Links")):
        if os.environ.get(variable):
            found.append(str(Path(os.environ[variable]) / relative))
    current = os.environ.get("PATH", "").split(os.pathsep)
    known = {entry.rstrip("\\").lower() for entry in current}
    for entry in found:
        if entry and entry.rstrip("\\").lower() not in known:
            known.add(entry.rstrip("\\").lower())
            current.append(entry)
    os.environ["PATH"] = os.pathsep.join(current)


def winget_available() -> bool:
    return shutil.which("winget") is not None


def installed_version() -> tuple[str | None, str | None]:
    """(version, path); both None when FFmpeg is not installed."""
    exe = shutil.which("ffmpeg")
    if not exe:
        return None, None
    try:
        _, output = _run([exe, "-version"], timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "bilinmiyor", exe
    match = re.search(r"ffmpeg\s+version\s+(\S+)", output, re.IGNORECASE)
    return (match.group(1) if match else "bilinmiyor"), exe


def check_update() -> tuple[bool, str | None, str]:
    """(update available, new version, message). Read-only.

    "Up to date" is only claimed when winget manages this FFmpeg and its source
    could really be searched; anything else is reported as unknown.
    """
    unknown = "Güncelleme denetlenemedi. İnternet bağlantınızı kontrol edip yeniden deneyin."
    if not winget_available():
        return False, None, "Bu sistemde winget yok, güncelleme denetlenemiyor."
    try:
        if _run(["winget", "search", *_SOURCE], _QUERY_TIMEOUT)[0] != 0:
            return False, None, unknown
        code, output = _run(["winget", "list", *_SOURCE], _QUERY_TIMEOUT)
        if code == _NOT_FOUND:
            return False, None, "Bu FFmpeg winget ile kurulmamış, güncel olup olmadığı buradan anlaşılamıyor."
        if code != 0 or PACKAGE not in output:
            return False, None, unknown
        code, output = _run(["winget", "list", *_SOURCE, "--upgrade-available"], _QUERY_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return False, None, unknown
    if code == _NOT_FOUND:
        return False, None, "FFmpeg güncel."
    if code != 0:
        return False, None, unknown
    for line in output.splitlines():
        if PACKAGE in line:
            # Id, installed version, available version (the source column is optional).
            columns = line.split(PACKAGE, 1)[1].split()
            latest = columns[1] if len(columns) >= 2 and columns[1].lower() != "winget" else None
            return True, latest, f"Yeni FFmpeg sürümü var: {latest}." if latest else "Yeni bir FFmpeg sürümü var."
    return False, None, "FFmpeg güncel."


def _last_message(output: str) -> str:
    lines = [line.strip() for line in re.split(r"[\r\n]+", output)]
    lines = [line for line in lines if len(re.findall(r"[^\W\d_]", line)) > 8]
    return lines[-1][:240] if lines else ""


def install_or_update() -> str:
    """Install or update; the caller must already have the user's approval."""
    if not winget_available():
        raise FfmpegError("Bu sistemde winget yok. Elle kurulum: https://www.gyan.dev/ffmpeg/builds/")
    if not _install_lock.acquire(blocking=False):
        raise FfmpegError("FFmpeg kurulumu zaten sürüyor, bitmesini bekleyin.")
    try:
        updating = installed_version()[0] is not None
        command = ["winget", "upgrade" if updating else "install", *_SOURCE, "--silent"]
        command += ["--accept-package-agreements", "--disable-interactivity"]
        elevated = is_elevated()
        if elevated and not updating:
            # winget refuses per-user packages from an administrator process.
            command += ["--scope", "machine"]
        try:
            code, output = _run(command, _INSTALL_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise FfmpegError("İndirme 30 dakikada bitmedi. Bağlantınızı kontrol edip yeniden deneyin.") from exc
        except OSError as exc:
            raise FfmpegError(f"winget çalıştırılamadı: {exc}") from exc
        refresh_path()
        if code != 0:
            manual = f"winget {'upgrade' if updating else 'install'} {PACKAGE}"
            reason = "CueKey yönetici olarak çalıştığı için winget izin vermemiş olabilir. " if elevated else ""
            raise FfmpegError(
                f"FFmpeg {'güncellenemedi' if updating else 'kurulamadı'}. {reason}"
                f"Yönetici olmayan bir PowerShell penceresinde şunu çalıştırın: {manual} "
                f"(winget: {_last_message(output) or 'açıklama yok'}, kod 0x{code:08X})"
            )
        version = installed_version()[0]
        if version is None:
            return "FFmpeg kuruldu. Kullanmak için CueKey'i kapatıp yeniden açın."
        return f"FFmpeg {'güncellendi' if updating else 'kuruldu'}: {version}"
    finally:
        _install_lock.release()
