"""winget outcomes, including the ones that must not be called "up to date"."""

from __future__ import annotations

import pytest

from cuekey import ffmpeg_tool as tool

TABLE = "Name   Id          Version Available Source\n----\nFFmpeg Gyan.FFmpeg 8.0     8.1       winget\n"


def _fake(monkeypatch, **results):
    calls = []

    def run(command, timeout):
        calls.append(command)
        name = "upgradable" if "--upgrade-available" in command else command[1]
        return results[name]

    monkeypatch.setattr(tool, "_run", run)
    monkeypatch.setattr(tool, "winget_available", lambda: True)
    return calls


@pytest.mark.parametrize(
    ("results", "available", "text"),
    [
        ({"search": (1, "offline")}, False, "denetlenemedi"),
        ({"search": (0, ""), "list": (tool._NOT_FOUND, "")}, False, "winget ile kurulmamış"),
        ({"search": (0, ""), "list": (0, TABLE), "upgradable": (1, "")}, False, "denetlenemedi"),
        ({"search": (0, ""), "list": (0, TABLE), "upgradable": (tool._NOT_FOUND, "")}, False, "güncel."),
        ({"search": (0, ""), "list": (0, TABLE), "upgradable": (0, TABLE)}, True, "8.1"),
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
