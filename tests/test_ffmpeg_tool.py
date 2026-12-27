"""winget outcomes, including the ones that must not be called "up to date"."""

from __future__ import annotations

import pytest

from cuekey import ffmpeg_tool as tool

FOUND = "Name   Id          Version\n-----\nFFmpeg Gyan.FFmpeg 10.0\n"


def _installed(version: str) -> str:
    return (
        "Name              Id                     Version Source\n-----\n"
        "FFmpeg Essentials Gyan.FFmpeg.Essentials 7.0     winget\n"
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
        ({"search": (1, "offline")}, False, "denetlenemedi"),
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
