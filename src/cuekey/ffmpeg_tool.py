"""FFmpeg version check and user-confirmed install/update through winget."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading

# New installs get the small build: it reads M4A and writes 320 kbps MP3, which is
# all CueKey needs. An existing full build is kept and updated as it is.
PACKAGE = "Gyan.FFmpeg.Essentials"
PACKAGES = (PACKAGE, "Gyan.FFmpeg")
MANUAL_COMMAND = f"winget install {PACKAGE}"
# "No newer version" and "already installed": the package is there.
_ALREADY_INSTALLED = (0x8A15002B, 0x8A150061)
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


def _source(package: str) -> list[str]:
    return ["--id", package, "--exact", "--source", "winget", "--accept-source-agreements"]


def _winget_bin_dirs() -> list[str]:
    """FFmpeg folders that winget unpacked, newest first.

    Used when the new PATH has not reached this process yet: Windows may only
    hand it to programs after the user signs in again.
    """
    found: list[Path] = []
    for variable, relative in (("LOCALAPPDATA", r"Microsoft\WinGet\Packages"), ("ProgramFiles", r"WinGet\Packages")):
        base = os.environ.get(variable)
        if base:
            root = Path(base, *relative.split("\\"))
            found += root.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")
    found.sort(key=lambda exe: _version_key(exe.parent.parent.name), reverse=True)
    return [str(exe.parent) for exe in found]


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
    found += _winget_bin_dirs()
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
        refresh_path()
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
        package, installed, code = _installed_package()
        if code not in (0, _NOT_FOUND):
            return False, None, unknown
        if package is None:
            return False, None, "Bu FFmpeg winget ile kurulmamış, güncel olup olmadığı buradan anlaşılamıyor."
        code, output = _run(["winget", "search", *_source(package)], _QUERY_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return False, None, unknown
    latest = _listed_version(output, package)
    if code != 0 or latest is None:
        return False, None, unknown
    if _version_key(latest) > _version_key(installed):
        return True, latest, f"Yeni FFmpeg sürümü var: {latest} (kurulu olan {installed})."
    return False, None, f"FFmpeg güncel ({installed})."


def _installed_package() -> tuple[str | None, str | None, int]:
    """(package id, version, winget exit code) of the Gyan build winget manages."""
    # By name: winget does not find this installed package by its --id.
    code, output = _run(["winget", "list", "--name", "FFmpeg", "--accept-source-agreements"], _QUERY_TIMEOUT)
    rows = {package: _listed_version(output, package) for package in PACKAGES}
    installed = [package for package in PACKAGES if rows[package]]
    if not installed:
        return None, None, code
    # With both builds installed, pick the one that is actually being run.
    exe = os.path.realpath(shutil.which("ffmpeg") or "")
    package = next((name for name in installed if f"{name}_" in exe), installed[-1])
    return package, rows[package], code


def _listed_version(output: str, package: str) -> str | None:
    """Version column of the exact package in a winget table."""
    for line in output.splitlines():
        columns = line.split()
        if package in columns[:-1]:
            return columns[columns.index(package) + 1]
    return None


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version))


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
        package = PACKAGE
        if updating:
            try:
                package = _installed_package()[0] or PACKAGE
            except (OSError, subprocess.SubprocessError):
                pass
        # "install" also replaces an older version; "upgrade" looks the package up
        # by --id among the installed ones and does not find it.
        command = ["winget", "install", *_source(package), "--silent"]
        command += ["--accept-package-agreements", "--disable-interactivity"]
        elevated = is_elevated()
        if elevated:
            # winget refuses per-user packages from an administrator process.
            command += ["--scope", "machine"]
        try:
            code, output = _run(command, _INSTALL_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise FfmpegError("İndirme 30 dakikada bitmedi. Bağlantınızı kontrol edip yeniden deneyin.") from exc
        except OSError as exc:
            raise FfmpegError(f"winget çalıştırılamadı: {exc}") from exc
        refresh_path()
        if code in _ALREADY_INSTALLED:
            version = installed_version()[0]
            if version is None:
                return "FFmpeg zaten kurulu. Görünmesi için bilgisayarı yeniden başlatın."
            return f"FFmpeg zaten kurulu: {version}"
        if code != 0:
            reason = "CueKey yönetici olarak çalıştığı için winget izin vermemiş olabilir. " if elevated else ""
            raise FfmpegError(
                f"FFmpeg {'güncellenemedi' if updating else 'kurulamadı'}. {reason}"
                f"Yönetici olmayan bir PowerShell penceresinde şunu çalıştırın: {MANUAL_COMMAND} "
                f"(winget: {_last_message(output) or 'açıklama yok'}, kod 0x{code:08X})"
            )
        version = installed_version()[0]
        if version is None:
            return "FFmpeg kuruldu. Kullanmak için CueKey'i kapatıp yeniden açın."
        return f"FFmpeg {'güncellendi' if updating else 'kuruldu'}: {version}"
    finally:
        _install_lock.release()
