"""Build the text of a problem report. Nothing here sends anything.

The repository is public, so the user name and track names are masked before
the text is even shown; the user then decides what to do with it.
"""

from __future__ import annotations

from collections.abc import Iterable
from importlib import metadata
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import time

from cuekey import __version__

ISSUES_URL = "https://github.com/hazarsy/cuekey-dj-inspector/issues/new"
_LOG_LINES = 60
_CRASH_MAX_AGE = 7 * 24 * 3600
_PACKAGES = ("numpy", "scipy", "librosa", "numba", "soundfile", "fastapi", "uvicorn")
_HOME_RE = re.compile(r"(?i)([a-z]:)?[\\/]+(?:users|home)[\\/]+[^\\/\s\"':;]+")


def redact(text: str, track_names: Iterable[str] = ()) -> str:
    """Mask track names, then the home folder and user name."""
    names = sorted({n for name in track_names for n in (name, Path(name).stem) if len(n) > 2}, key=len, reverse=True)
    labels: dict[str, str] = {}
    for name in names:
        label = labels.setdefault(Path(name).stem, f"[parça {len(labels) + 1}]")
        text = text.replace(name, label)
    home = str(Path.home())
    if len(home) > 3:
        for variant in (home.replace("\\", "\\\\"), home, home.replace("\\", "/")):
            text = re.sub(re.escape(variant), "~", text, flags=re.IGNORECASE)
    text = _HOME_RE.sub("~", text)
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if len(user) > 2 and user.lower() != "root":
        text = re.sub(rf"(?i)\b{re.escape(user)}\b", "[kullanıcı]", text)
    return text


def _tail(path: Path, lines: int) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def _latest_crash(directory: Path) -> str:
    try:
        recent = [
            p for p in directory.glob("crash-*.log")
            if p.stat().st_size > 0 and time.time() - p.stat().st_mtime < _CRASH_MAX_AGE
        ]
        return _tail(max(recent, key=lambda p: p.stat().st_mtime), 40) if recent else ""
    except OSError:
        return ""


def _version(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return "yok"


def build_report(events: list[str], track_names: Iterable[str], log_file: Path, crash_dir: Path) -> str:
    parts = [
        "### Sistem",
        f"- CueKey {__version__}",
        f"- {platform.platform()}, Python {sys.version.split()[0]}",
        f"- FFmpeg: {'var' if shutil.which('ffmpeg') else 'yok'}",
        "- " + ", ".join(f"{name} {_version(name)}" for name in _PACKAGES),
        "",
        "### Son olaylar",
        *([f"- {event}" for event in events] or ["- kayıt yok"]),
    ]
    for title, content in (("Günlük", _tail(log_file, _LOG_LINES)), ("Çökme kaydı", _latest_crash(crash_dir))):
        if content:
            parts += ["", f"### {title}", "```", content.replace("```", "'''"), "```"]
    return redact("\n".join(parts), track_names)
