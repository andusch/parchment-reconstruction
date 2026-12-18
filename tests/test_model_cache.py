"""Pinned model cache paths, labels, and the status command. No fetch."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from prw.model_cache import (
    PINNED_MODEL,
    PINNED_SHA256,
    cache_status,
    default_cache_dir,
    resolve_cache_dir,
)

ROOT = Path(__file__).resolve().parents[1]


def _run(home: Path, *args: str, **env_extra: str) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        **env_extra,
    }
    return subprocess.run(
        [sys.executable, "-m", "prw.cli", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_default_cache_is_outside_the_checkout_on_each_platform(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    linux = default_cache_dir(home=home, env={}, platform="linux")
    assert linux == home / ".local" / "share" / "parchment-workbench" / "models"
    xdg = tmp_path / "xdg"
    assert default_cache_dir(
        home=home, env={"XDG_DATA_HOME": str(xdg)}, platform="linux"
    ) == (xdg / "parchment-workbench" / "models")
    assert default_cache_dir(home=home, env={}, platform="darwin") == (
        home / "Library" / "Application Support" / "parchment-workbench" / "models"
    )
    local = home / "AppData" / "Local"
    assert default_cache_dir(
        home=home, env={"LOCALAPPDATA": str(local)}, platform="win32"
    ) == (local / "parchment-workbench" / "models")
    for path in (
        linux,
        xdg / "parchment-workbench" / "models",
        default_cache_dir(home=home, env={}, platform="darwin"),
    ):
        assert ROOT not in path.resolve().parents
        assert path.resolve() != ROOT


def test_flag_overrides_the_environment_variable(tmp_path: Path) -> None:
    home = tmp_path / "home"
    chosen = tmp_path / "chosen"
    fallback = tmp_path / "from-env"
    assert (
        resolve_cache_dir(
            chosen,
            home=home,
            env={"PRW_MODEL_CACHE": str(fallback)},
            platform="linux",
        )
        == chosen
    )
    assert (
        resolve_cache_dir(
            None,
            home=home,
            env={"PRW_MODEL_CACHE": str(fallback)},
            platform="linux",
        )
        == fallback
    )


def test_absent_cache_is_not_the_pinned_model(tmp_path: Path) -> None:
    status = cache_status(tmp_path / "missing")
    assert status.present is False
    assert status.pinned is False
    assert status.label == "absent"
    assert status.sha256 == "absent"
    assert not (tmp_path / "missing").exists()


def test_a_different_hash_is_not_the_pinned_model(tmp_path: Path) -> None:
    path = tmp_path / PINNED_MODEL.filename
    path.write_bytes(b"not-the-weights")
    status = cache_status(tmp_path)
    assert status.present is True
    assert status.pinned is False
    assert status.label == "not the pinned model"
    assert status.sha256 == "sha256:" + hashlib.sha256(b"not-the-weights").hexdigest()
    assert status.sha256 != "sha256:" + PINNED_SHA256


def test_a_symlink_is_not_a_cache_file(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_bytes(b"weights")
    (tmp_path / PINNED_MODEL.filename).symlink_to(target)
    status = cache_status(tmp_path)
    assert status.present is False
    assert status.label == "absent"


def test_status_command_does_not_fetch_and_names_the_pin(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    cache = tmp_path / "cache"
    completed = _run(home, "model", "status", "--cache", str(cache))
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["record"] == "ModelCacheStatus"
    assert payload["present"] is False
    assert payload["pinned"] is False
    assert payload["label"] == "absent"
    assert payload["filename"] == "medium.safetensors"
    assert payload["expected_sha256"] == "sha256:" + PINNED_SHA256
    assert payload["expected_md5"] == PINNED_MODEL.md5_hex
    assert payload["license"] == "Apache-2.0"
    assert payload["zenodo_record"] == "21788410"
    assert payload["stated_size"] == "63.8 MB"
    assert payload["url"] == PINNED_MODEL.url
    assert "epistemic_class" not in payload
    assert "hypothesis" not in completed.stdout
    assert not cache.exists()
    assert (
        completed.stderr.strip()
        == "No known sync folder detected. That does not make the folder safe."
    )


def test_status_warns_when_the_cache_is_under_a_sync_root(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cache = home / "Dropbox" / "models"
    home.mkdir()
    completed = _run(home, "model", "status", "--cache", str(cache))
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr.strip() == (
        "This folder is inside Dropbox. Unpublished images may upload. "
        "Choose another folder if that is not intended."
    )
    assert json.loads(completed.stdout)["label"] == "absent"


def test_status_cache_flag_overrides_the_environment(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    chosen = tmp_path / "chosen"
    other = tmp_path / "other"
    (other / "medium.safetensors").parent.mkdir()
    (other / "medium.safetensors").write_bytes(b"from-env")
    completed = _run(
        home,
        "model",
        "status",
        "--cache",
        str(chosen),
        PRW_MODEL_CACHE=str(other),
    )
    payload = json.loads(completed.stdout)
    assert payload["cache"] == str(chosen)
    assert payload["present"] is False


def test_fetch_help_requires_code_version_and_has_no_url_flag(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    help_text = _run(home, "model", "fetch", "--help")
    assert help_text.returncode == 0
    assert "--code-version" in help_text.stdout
    assert "--cache" in help_text.stdout
    assert "--url" not in help_text.stdout
    assert "--sha" not in help_text.stdout
    missing = _run(home, "model", "fetch", "--cache", str(tmp_path / "cache"))
    assert missing.returncode == 2
    assert missing.stdout == ""


def test_status_does_not_import_the_fetch_module(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    code = (
        "import sys\n"
        "from prw.cli import main\n"
        "status = main(['model', 'status', '--cache', sys.argv[1]])\n"
        "bad = [name for name in ('prw.model_fetch', 'urllib.request') "
        "if name in sys.modules]\n"
        "print(status)\n"
        "print(','.join(bad))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code, str(cache)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines()[-2:] == ["0", ""]
