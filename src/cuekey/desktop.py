"""Run CueKey in its own window, without a console left on screen.

    python -m cuekey.desktop            start hidden, wait for the window, return
    python -m cuekey.desktop --serve    the hidden process itself

The UI is the local web app shown in Edge/Chrome "app mode": a plain window
without tabs or address bar. No extra GUI library is needed, and Edge ships
with Windows. Without either browser the default browser is used.

Exit codes of the first form: 0 started, 1 failed to start, 3 packages missing.
Only the standard library may be imported at module level, so that a broken
installation can still be reported.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request

EXIT_FAILED = 1
EXIT_MISSING_PACKAGES = 3
FIRST_PORT = 8765
_PORTS = range(FIRST_PORT, FIRST_PORT + 20)
_START_TIMEOUT = 120.0
_FALLBACK_AFTER = 40.0  # app window never connected: try the default browser
_NEVER_OPENED_EXIT = 300.0
_CLOSED_EXIT = 8.0  # window process gone and page disconnected
_LOST_PAGE_EXIT = 600.0  # page disconnected but its window may only be asleep
_MAX_LOG_BYTES = 512 * 1024

log = logging.getLogger("cuekey.desktop")


def data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "CueKey"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CueKey"
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local" / "state") / "cuekey"


def log_path() -> Path:
    return data_dir() / "cuekey.log"


# ---------------------------------------------------------------- the window


def find_app_browser() -> str | None:
    """A Chromium browser that supports --app; Edge first because Windows has it."""
    if sys.platform == "win32":
        for relative in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                base = os.environ.get(variable)
                if base and (Path(base) / relative).is_file():
                    return str(Path(base) / relative)
        return None
    for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def window_command(browser: str, url: str, profile: Path) -> list[str]:
    command = [
        browser,
        f"--app={url}",
        # A profile of its own keeps the window a separate process and leaves
        # the user's normal browser tabs, history and extensions alone.
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
        "--disable-features=Translate",
    ]
    if not profile.exists():  # afterwards the browser remembers size and place
        command.append("--window-size=1440,900")
    return command


def open_window(url: str) -> subprocess.Popen | None:
    browser = find_app_browser()
    if browser:
        try:
            return subprocess.Popen(
                window_command(browser, url, data_dir() / "Window"),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            log.exception("app window could not be started: %s", browser)
    open_default_browser(url)
    return None


def open_default_browser(url: str) -> None:
    import webbrowser

    try:
        webbrowser.open(url)
    except Exception:
        log.exception("default browser could not be opened")


# ---------------------------------------------------------- the hidden server


def _running_version(port: int) -> str | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=3.0) as response:
            info = json.load(response)
        return info["version"] if info.get("app") == "cuekey" else None
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def choose_port(version: str) -> tuple[int, bool]:
    """(port, already_running). A different version in use gets its own port."""
    for port in _PORTS:
        with socket.socket() as probe:
            if sys.platform != "win32":  # recently closed connections do not count
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
                return port, False
            except OSError:
                pass
        if _running_version(port) == version:
            return port, True
    raise RuntimeError(f"{_PORTS[0]}-{_PORTS[-1]} arasında boş port yok.")


def should_exit(presence, window: subprocess.Popen | None, started: float, now: float) -> bool:
    """Whether the window has been closed, given who is still connected."""
    if presence.count > 0:
        return False
    if presence.last_seen is None:
        return now - started > _NEVER_OPENED_EXIT
    closed = window is not None and window.poll() is not None
    return now - presence.last_seen > (_CLOSED_EXIT if closed else _LOST_PAGE_EXIT)


def _supervise(server, presence, url: str, ready_file: Path | None) -> None:
    while not server.started:
        if server.should_exit:
            return
        time.sleep(0.05)
    log.info("serving on %s", url)
    window = open_window(url)
    started = time.monotonic()
    announced = fell_back = False
    while not server.should_exit:
        now = time.monotonic()
        if not announced and presence.last_seen is not None:
            announced = True
            log.info("window connected")
            _announce(ready_file)
        crashed = window is not None and window.poll() not in (None, 0)
        if not announced and not fell_back and window is not None and (crashed or now - started > _FALLBACK_AFTER):
            fell_back = True
            log.warning("app window did not connect, using the default browser")
            open_default_browser(url)
        if should_exit(presence, window, started, now):
            log.info("window closed, exiting")
            server.should_exit = True
        time.sleep(0.5)


def _announce(ready_file: Path | None) -> None:
    if ready_file is not None:
        try:
            ready_file.write_text("ok", encoding="ascii")
        except OSError:
            pass


def serve(ready_file: Path | None = None) -> int:
    logging.basicConfig(
        stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        import uvicorn

        from cuekey import __version__
        from cuekey.analyzer import _isolate_numba_cache, enable_crash_diagnostics
        from cuekey.server import create_app
    except ImportError:
        log.exception("packages missing")
        return EXIT_MISSING_PACKAGES

    try:
        enable_crash_diagnostics()
        _isolate_numba_cache()
        log.info("CueKey %s, Python %s, %s", __version__, sys.version.split()[0], sys.platform)
        port, already_running = choose_port(__version__)
        url = f"http://127.0.0.1:{port}/"
        if already_running:
            log.info("already running on %s, opening another window", url)
            open_window(url)
            _announce(ready_file)
            return 0
        app = create_app()
        server = uvicorn.Server(
            uvicorn.Config(
                app, host="127.0.0.1", port=port, log_config=None, access_log=False, timeout_graceful_shutdown=3
            )
        )
        threading.Thread(
            target=_supervise, args=(server, app.state.presence, url, ready_file), daemon=True
        ).start()
        server.run()
        return 0
    except Exception:
        log.exception("could not start")
        return EXIT_FAILED


# --------------------------------------------------------------- the launcher


def _open_log():
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_size > _MAX_LOG_BYTES:
            path.replace(path.with_suffix(".old.log"))
    except OSError:
        pass
    return open(path, "a", encoding="utf-8", errors="replace")


def launch() -> int:
    """Start the hidden process and stay until its window is really there."""
    with tempfile.TemporaryDirectory(prefix="cuekey-start-") as tmp, _open_log() as output:
        ready_file = Path(tmp) / "ready"
        # python.exe with a hidden console rather than pythonw.exe: ffmpeg then
        # inherits that console instead of flashing a black window of its own.
        options = (
            {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        process = subprocess.Popen(
            [sys.executable, "-u", "-m", "cuekey.desktop", "--serve", "--ready-file", str(ready_file)],
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            env={**os.environ, "PYTHONUTF8": "1"},
            **options,
        )
        deadline = time.monotonic() + _START_TIMEOUT
        while time.monotonic() < deadline:
            if ready_file.exists():
                return 0
            code = process.poll()
            if code is not None:
                return code if code in (0, EXIT_MISSING_PACKAGES) else EXIT_FAILED
            time.sleep(0.2)
        # Still alive after two minutes: slow, not failed. Leave it running.
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cuekey-desktop")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--ready-file", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.serve:
        code = serve(args.ready_file)
        logging.shutdown()
        # A running analysis thread must not keep a windowless process alive.
        os._exit(code)
    try:
        return launch()
    except Exception:
        traceback.print_exc()
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
