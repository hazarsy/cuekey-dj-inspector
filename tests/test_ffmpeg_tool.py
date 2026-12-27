"""winget outcomes, including the ones that must not be called "up to date"."""

from __future__ import annotations

import pytest

from cuekey import ffmpeg_tool as tool

FOUND = "Name   Id          Version\n-----\nFFmpeg Gyan.FFmpeg 10.0\n"
ESSENTIALS = "Name   Id          Version\n-----\nFFmpeg Gyan.FFmpeg.Essentials 10.0\n"


def _installed(version: str) -> str:
    return (
        "Name              Id                     Version Source\n-----\n"
        "FFmpeg Shared     Gyan.FFmpeg.Shared     7.0     winget\n"
        f"FFmpeg            Gyan.FFmpeg            {version} winget\n"
    )


def _fake(monkeypatch, **results):
    calls = []

    def run(command, timeout):
        calls.append(command)
        return results[command[1]]

    monkeypatch.setattr(tool, "_run", run)
    monkeypatch.setattr(tool, "winget_available", lambda: True)
    return calls


@pytest.mark.parametrize(
    ("results", "available", "text"),
    [
        ({"search": (1, "offline"), "list": (0, _installed("10.0"))}, False, "denetlenemedi"),
        ({"search": (0, FOUND), "list": (1, "")}, False, "denetlenemedi"),
        ({"search": (0, FOUND), "list": (tool._NOT_FOUND, "")}, False, "winget ile kurulmamış"),
        ({"search": (0, FOUND), "list": (0, _installed("10.0"))}, False, "güncel (10.0)"),
        ({"search": (0, FOUND), "list": (0, _installed("9.1"))}, True, "10.0"),
    ],
)
def test_check_update(monkeypatch, results, available, text) -> None:
    _fake(monkeypatch, **results)
    found, _, message = tool.check_update()
    assert found is available and text in message


def test_admin_install_uses_machine_scope_and_explains_failure(monkeypatch) -> None:
    calls = _fake(monkeypatch, install=(5, "- \\ |\r\nThe requested operation is not permitted\r\n"))
    monkeypatch.setattr(tool, "installed_version", lambda: (None, None))
    monkeypatch.setattr(tool, "is_elevated", lambda: True)
    with pytest.raises(tool.FfmpegError, match="yönetici.*winget install Gyan.FFmpeg.*not permitted"):
        tool.install_or_update()
    assert calls[0][-2:] == ["--scope", "machine"]
    assert tool._install_lock.acquire(blocking=False)
    tool._install_lock.release()


def test_small_build_is_checked_under_its_own_id(monkeypatch) -> None:
    listed = "FFmpeg Gyan.FFmpeg.Essentials 9.1 winget\n"
    calls = _fake(monkeypatch, search=(0, ESSENTIALS), list=(0, listed))
    found, latest, _ = tool.check_update()
    assert found and latest == "10.0"
    assert "Gyan.FFmpeg.Essentials" in calls[-1]


def test_new_install_uses_the_small_build(monkeypatch) -> None:
    calls = _fake(monkeypatch, install=(0, ""))
    monkeypatch.setattr(tool, "installed_version", lambda: (None, None))
    tool.install_or_update()
    assert "Gyan.FFmpeg.Essentials" in calls[0]


def test_already_installed_is_not_a_failure(monkeypatch) -> None:
    _fake(monkeypatch, install=(0x8A15002B, "No newer package versions are available"))
    monkeypatch.setattr(tool, "installed_version", lambda: (None, None))
    assert "zaten kurulu" in tool.install_or_update()


def test_finds_newest_winget_build_without_path(monkeypatch, tmp_path) -> None:
    packages = tmp_path / "Microsoft" / "WinGet" / "Packages"
    for version in ("9.1", "10.0"):
        bin_dir = packages / "Gyan.FFmpeg_source" / f"ffmpeg-{version}-full_build" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "ffmpeg.exe").write_bytes(b"")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("ProgramFiles", raising=False)
    assert "10.0" in tool._winget_bin_dirs()[0]
