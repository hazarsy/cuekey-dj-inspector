"""Static guards for the Windows launch scripts, which Linux/macOS CI cannot run."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import cuekey

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ["start_windows.bat", "install_windows.ps1", "uninstall_windows.ps1"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_are_pure_ascii(name: str) -> None:
    # Windows PowerShell 5.1 decodes BOM-less files with the ANSI code page: a
    # UTF-8 em dash becomes a closing quote and the script no longer parses.
    assert (ROOT / name).read_bytes().isascii()


def test_launcher_has_no_parenthesised_blocks() -> None:
    # Inside "IF ... (" blocks cmd.exe ends the block at any ")" in ECHO text and
    # aborts, closing the window. The launcher uses GOTO instead.
    for line in (ROOT / "start_windows.bat").read_text(encoding="ascii").splitlines():
        if not line.lower().startswith(("rem ", "echo ")):
            assert not line.rstrip().endswith("("), line


def test_versions_agree() -> None:
    iss = (ROOT / "packaging" / "cuekey_setup.iss").read_text(encoding="utf-8")
    ps1 = (ROOT / "install_windows.ps1").read_text(encoding="ascii")
    toml = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'MyAppVersion "([^"]+)"', iss).group(1) == cuekey.__version__
    assert re.search(r'AppVersion = "([^"]+)"', ps1).group(1) == cuekey.__version__
    assert re.search(r'^version = "([^"]+)"', toml, re.M).group(1) == cuekey.__version__
