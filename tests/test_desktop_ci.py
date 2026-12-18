"""Desktop CI matrix: required macOS and Ubuntu, Windows present and not required."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"
GATE = ROOT / "scripts" / "check_no_tracked_cursor_logs.sh"
SMOKE = ROOT / "scripts" / "offscreen_workbench_smoke.py"

_LEG = re.compile(r"(?m)^ {10}- leg: (macos|ubuntu|windows)\n {12}os: (\S+)\n")
_BASHISM = ("[[", "source ", "function ")


def _ci() -> str:
    return CI.read_text(encoding="utf-8")


def test_matrix_runs_macos_and_ubuntu_as_required_and_windows_as_present() -> None:
    text = _ci()
    legs = _LEG.findall(text)
    assert legs == [
        ("macos", "macos-latest"),
        ("ubuntu", "ubuntu-latest"),
        ("windows", "windows-latest"),
    ]
    assert "continue-on-error: ${{ matrix.leg == 'windows' }}" in text
    assert "fail-fast: false" in text
    assert "shell: bash" in text
    assert "QT_QPA_PLATFORM: offscreen" in text
    assert 'PYTHONUTF8: "1"' in text
    assert "PYTHONIOENCODING: utf-8" in text


def test_ubuntu_installs_libegl1_before_the_checks() -> None:
    text = _ci()
    install = text.index("libegl1")
    assert "libgl1" in text
    assert "if: matrix.leg == 'ubuntu'" in text
    assert install < text.index('uv run pytest -m "not slow"')
    assert install < text.index("scripts/offscreen_workbench_smoke.py")


def test_each_leg_runs_the_checks_the_smoke_and_the_log_gate() -> None:
    text = _ci()
    for step in (
        "uv sync --frozen",
        "uv run ruff check .",
        "uv run ruff format --check .",
        "uv run mypy src",
        'uv run pytest -m "not slow"',
        "uv run python scripts/offscreen_workbench_smoke.py",
        "sh scripts/check_no_tracked_cursor_logs.sh",
    ):
        assert step in text
    assert "--group htr" not in text
    lowered = text.lower()
    for tool in ("pyinstaller", "briefcase", "cx_freeze", "nuitka"):
        assert tool not in lowered


def test_log_gate_is_posix_sh_with_lf_endings() -> None:
    raw = GATE.read_bytes()
    assert b"\r" not in raw
    assert raw.startswith(b"#!/bin/sh\n")
    text = raw.decode("utf-8")
    for bashism in _BASHISM:
        assert bashism not in text
    assert "os.sep" not in text


def test_log_gate_compares_git_paths_with_forward_slashes() -> None:
    """git ls-files prints '/' on every OS. The gate test must not use os.sep."""
    tests = (ROOT / "tests" / "test_no_tracked_cursor_logs.py").read_text(
        encoding="utf-8"
    )
    assert '".cursor/debug-ec5036.log\\n"' in tests
    assert "os.sep" not in (
        ROOT / "scripts" / "check_no_tracked_cursor_logs.sh"
    ).read_text(encoding="utf-8")


def test_explicit_utf8_subprocess_round_trip() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", "print('\\u03c0')"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert completed.returncode == 0
    assert completed.stdout == "π\n"


def test_offscreen_workbench_smoke_keeps_the_join_actions() -> None:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [sys.executable, str(SMOKE)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "offscreen workbench smoke ok"
