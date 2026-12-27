"""Own window lifecycle and the problem report's privacy."""

from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from cuekey import desktop, report
from cuekey.server import Presence, create_app


class _Window:
    def __init__(self, running: bool) -> None:
        self.running = running

    def poll(self) -> int | None:
        return None if self.running else 0


def _presence(count: int, last_seen: float | None) -> Presence:
    presence = Presence()
    presence.count, presence.last_seen = count, last_seen
    return presence


@pytest.mark.parametrize(
    ("count", "last_seen", "running", "now", "expected"),
    [
        (1, 0.0, False, 9999.0, False),  # a page is open, whatever the process says
        (0, 100.0, False, 105.0, False),  # reload: give the page time to come back
        (0, 100.0, False, 110.0, True),  # window closed
        (0, 100.0, True, 200.0, False),  # page asleep, window still there
        (0, 100.0, True, 800.0, True),
        (0, None, True, 60.0, False),  # slow first start
        (0, None, True, 400.0, True),  # never opened: do not linger invisibly
    ],
)
def test_exit_rule(count: int, last_seen: float | None, running: bool, now: float, expected: bool) -> None:
    assert desktop.should_exit(_presence(count, last_seen), _Window(running), 0.0, now) is expected


def test_busy_port_of_another_program_is_skipped(monkeypatch) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        monkeypatch.setattr(desktop, "_PORTS", range(port, port + 5))
        monkeypatch.setattr(desktop, "_running_version", lambda _port: None)
        chosen, running = desktop.choose_port("1.0")
        assert chosen != port and running is False
        monkeypatch.setattr(desktop, "_running_version", lambda _port: "1.0")
        assert desktop.choose_port("1.0") == (port, True)


def test_window_uses_its_own_profile(tmp_path: Path) -> None:
    command = desktop.window_command("edge", "http://127.0.0.1:1/", tmp_path / "Window")
    assert "--app=http://127.0.0.1:1/" in command
    assert f"--user-data-dir={tmp_path / 'Window'}" in command


def test_missing_packages_have_their_own_exit_code(tmp_path: Path) -> None:
    env = {**os.environ, "PYTHONPATH": str(Path(desktop.__file__).parents[1]), "XDG_STATE_HOME": str(tmp_path)}
    env["LOCALAPPDATA"] = str(tmp_path)
    code = subprocess.run([sys.executable, "-S", "-m", "cuekey.desktop", "--serve"], env=env, timeout=60).returncode
    assert code == desktop.EXIT_MISSING_PACKAGES


def test_redaction(monkeypatch) -> None:
    monkeypatch.setenv("USERNAME", "ayse")
    text = report.redact(
        r"C:\Users\ayse\Music\Artist - Song.wav failed; C:\\Users\\ayse\\x; ayse; Artist - Song (cut)",
        ["Artist - Song.wav"],
    )
    assert "ayse" not in text and "Artist" not in text
    assert text.count("[parça 1]") == 2


def test_report_contains_the_cause_but_not_the_track(tmp_path: Path, monkeypatch) -> None:
    log_file = tmp_path / "cuekey.log"
    log_file.write_text("ValueError in Secret Track.wav\n", encoding="utf-8")
    monkeypatch.setattr("cuekey.server.log_path", lambda: log_file)
    client = TestClient(create_app(upload_dir=tmp_path / "up", use_cache=False), base_url="http://127.0.0.1")
    client.post("/api/upload", files=[("files", ("Secret Track.wav", b"broken", "audio/wav"))])
    text = client.post("/api/report", json={"events": ["Analiz: Secret Track.wav"]}).json()["text"]
    assert "ValueError in" in text and "Secret" not in text


def test_handled_errors_are_logged_with_their_cause(tmp_path: Path, caplog) -> None:
    client = TestClient(create_app(upload_dir=tmp_path / "up", use_cache=False), base_url="http://127.0.0.1")
    track = client.post("/api/upload", files=[("files", ("x.wav", b"broken", "audio/wav"))]).json()["tracks"][0]
    assert client.get(f"/api/silence/{track['id']}").status_code == 422
    assert any(record.exc_info for record in caplog.records)
