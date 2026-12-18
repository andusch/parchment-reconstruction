"""Sync-root detection on synthetic homes, for all three platforms on any host."""

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from prw import syncroot
from prw.syncroot import (
    NO_MATCH_MESSAGE,
    Platform,
    SyncRootError,
    SyncRootMatch,
    detect,
    warning_message,
)

_PLATFORMS: tuple[Platform, ...] = ("darwin", "win32", "linux")
_REAL_HOME = Path.home().resolve()
_OPENED: list[str] = []
_RECORDING = [False]


def _record(event: str, args: tuple[object, ...]) -> None:
    if _RECORDING[0] and event in {"open", "os.listdir", "os.scandir"}:
        _OPENED.append(str(args[0]))


sys.addaudithook(_record)


@pytest.fixture
def recording() -> Iterator[list[str]]:
    _OPENED.clear()
    _RECORDING[0] = True
    try:
        yield _OPENED
    finally:
        _RECORDING[0] = False


def _home(tmp_path: Path) -> Path:
    home = tmp_path.resolve() / "home" / "reader"
    home.mkdir(parents=True)
    return home


def _env(home: Path, **extra: str) -> dict[str, str]:
    return {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        **extra,
    }


def _detect(
    path: Path, home: Path, platform: Platform, **extra: str
) -> SyncRootMatch | None:
    return detect(path, home=home, env=_env(home, **extra), platform=platform)


def _root_of(match: SyncRootMatch | None) -> Path:
    assert match is not None
    return match.root


@pytest.mark.parametrize(
    ("relative", "provider"),
    [
        ("Library/Mobile Documents", "iCloud Drive"),
        ("Library/CloudStorage/Dropbox", "Dropbox"),
        ("Library/CloudStorage/OneDrive-Personal", "OneDrive"),
        ("Library/CloudStorage/GoogleDrive-reader@example.org", "Google Drive"),
        ("Library/CloudStorage/Box-Box", "Box"),
        ("Dropbox", "Dropbox"),
        ("OneDrive", "OneDrive"),
        ("OneDrive - Example University", "OneDrive"),
        ("Google Drive", "Google Drive"),
        ("Box", "Box"),
    ],
)
def test_macos_known_roots(tmp_path: Path, relative: str, provider: str) -> None:
    home = _home(tmp_path)
    root = home / relative
    root.mkdir(parents=True)
    project = root / "folio-12" / "project"
    match = _detect(project, home, "darwin")
    assert match is not None
    assert match.provider == provider
    assert match.root == root
    assert match.reason != ""
    assert "inside" in warning_message(match)


def test_macos_unknown_cloud_storage_provider_is_named(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / "Library" / "CloudStorage" / "Acme-Sync").mkdir(parents=True)
    match = _detect(
        home / "Library" / "CloudStorage" / "Acme-Sync" / "x", home, "darwin"
    )
    assert match is not None
    assert "Acme-Sync" in match.provider


@pytest.mark.parametrize(
    ("relative", "provider"),
    [
        ("Dropbox", "Dropbox"),
        ("iCloudDrive", "iCloud Drive"),
        ("Google Drive", "Google Drive"),
    ],
)
def test_windows_home_roots(tmp_path: Path, relative: str, provider: str) -> None:
    home = _home(tmp_path)
    match = _detect(home / relative / "project", home, "win32")
    assert match is not None
    assert match.provider == provider
    assert match.root == home / relative


@pytest.mark.parametrize(
    "variable", ["OneDrive", "OneDriveConsumer", "OneDriveCommercial"]
)
def test_windows_onedrive_environment_roots(tmp_path: Path, variable: str) -> None:
    home = _home(tmp_path)
    onedrive = tmp_path.resolve() / "elsewhere" / "OneDrive - Example"
    onedrive.mkdir(parents=True)
    match = _detect(
        onedrive / "Desktop" / "project", home, "win32", **{variable: str(onedrive)}
    )
    assert match is not None
    assert match.provider == "OneDrive"
    assert match.root == onedrive
    assert variable in match.reason
    assert _detect(onedrive / "Desktop", home, "win32") is None


def test_windows_known_folder_move_is_under_onedrive(tmp_path: Path) -> None:
    home = _home(tmp_path)
    onedrive = home / "OneDrive"
    documents = onedrive / "Documents"
    documents.mkdir(parents=True)
    match = _detect(documents / "project", home, "win32", OneDrive=str(onedrive))
    assert _root_of(match) == onedrive


@pytest.mark.parametrize(
    ("relative", "provider"),
    [
        ("Dropbox", "Dropbox"),
        ("Nextcloud", "Nextcloud"),
        ("ownCloud", "ownCloud"),
        ("OneDrive", "OneDrive"),
        ("gdrive", "Google Drive"),
    ],
)
def test_linux_known_roots(tmp_path: Path, relative: str, provider: str) -> None:
    home = _home(tmp_path)
    match = _detect(home / relative / "project", home, "linux")
    assert match is not None
    assert match.provider == provider
    assert match.root == home / relative


def test_roots_of_other_platforms_do_not_apply(tmp_path: Path) -> None:
    home = _home(tmp_path)
    assert _detect(home / "Library" / "Mobile Documents" / "x", home, "linux") is None
    assert _detect(home / "Nextcloud" / "x", home, "darwin") is None
    assert _detect(home / "iCloudDrive" / "x", home, "linux") is None
    assert _detect(home / "gdrive" / "x", home, "win32") is None
    assert _detect(home / "Box" / "x", home, "win32") is None


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_case_insensitive_on_macos_and_windows(
    tmp_path: Path, platform: Platform
) -> None:
    home = _home(tmp_path)
    match = _detect(home / "DROPBOX" / "Project", home, platform)
    assert _root_of(match) == home / "Dropbox"


def test_case_sensitive_on_linux(tmp_path: Path) -> None:
    home = _home(tmp_path)
    assert _detect(home / "DROPBOX" / "project", home, "linux") is None
    assert _detect(home / "dropbox" / "project", home, "linux") is None
    assert _root_of(_detect(home / "Dropbox" / "project", home, "linux")).name == (
        "Dropbox"
    )


def test_macos_prefix_glob_is_case_insensitive(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / "ONEDRIVE - Example").mkdir()
    match = _detect(home / "ONEDRIVE - Example" / "x", home, "darwin")
    assert match is not None
    assert match.provider == "OneDrive"


def test_similar_names_are_not_sync_roots(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / "Dropboxes").mkdir()
    (home / "Library" / "CloudStorage").mkdir(parents=True)
    for platform in _PLATFORMS:
        assert _detect(home / "Dropboxes" / "project", home, platform) is None
        assert _detect(home / "My Dropbox" / "project", home, platform) is None
        assert _detect(home / "Documents" / "Dropbox" / "p", home, platform) is None
    assert _detect(home, home, "linux") is None
    assert _detect(home / "Library" / "CloudStorage" / "x", home, "darwin") is None


def test_the_root_itself_is_inside_it(tmp_path: Path) -> None:
    home = _home(tmp_path)
    assert _detect(home / "Dropbox", home, "linux") is not None


def test_path_symlinked_into_a_root_matches(tmp_path: Path) -> None:
    home = _home(tmp_path)
    inside = home / "Dropbox" / "folio"
    inside.mkdir(parents=True)
    link = tmp_path.resolve() / "shortcut"
    link.symlink_to(inside, target_is_directory=True)
    match = _detect(link / "project", home, "linux")
    assert _root_of(match) == home / "Dropbox"


def test_root_that_is_a_symlink_matches_its_target(tmp_path: Path) -> None:
    home = _home(tmp_path)
    volume = tmp_path.resolve() / "volume" / "Dropbox"
    volume.mkdir(parents=True)
    (home / "Dropbox").symlink_to(volume, target_is_directory=True)
    match = _detect(volume / "folio" / "project", home, "linux")
    assert _root_of(match) == volume


def test_symlink_inside_a_root_that_leads_out_does_not_match(tmp_path: Path) -> None:
    home = _home(tmp_path)
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    (home / "Dropbox").mkdir()
    (home / "Dropbox" / "away").symlink_to(outside, target_is_directory=True)
    assert _detect(home / "Dropbox" / "away" / "project", home, "linux") is None


def test_dropbox_info_json_lists_roots_outside_the_conventional_folder(
    tmp_path: Path,
) -> None:
    home = _home(tmp_path)
    personal = tmp_path.resolve() / "volumes" / "Dropbox (Personal)"
    business = tmp_path.resolve() / "volumes" / "Dropbox (Team)"
    (home / ".dropbox").mkdir()
    (home / ".dropbox" / "info.json").write_text(
        json.dumps(
            {"personal": {"path": str(personal)}, "business": {"path": str(business)}}
        ),
        encoding="utf-8",
    )
    for platform in ("darwin", "linux"):
        match = _detect(business / "project", home, platform)
        assert _root_of(match) == business
        assert match is not None
        assert match.provider == "Dropbox"
        assert "info.json" in match.reason
    assert _detect(personal / "project", home, "darwin") is not None
    assert _detect(tmp_path.resolve() / "volumes" / "other", home, "linux") is None


def test_dropbox_info_json_on_windows_uses_local_app_data(tmp_path: Path) -> None:
    home = _home(tmp_path)
    folder = tmp_path.resolve() / "D" / "Dropbox"
    info = home / "AppData" / "Local" / "Dropbox" / "info.json"
    info.parent.mkdir(parents=True)
    info.write_text(json.dumps({"personal": {"path": str(folder)}}), encoding="utf-8")
    assert _root_of(_detect(folder / "project", home, "win32")) == folder
    assert _detect(folder / "project", home, "linux") is None


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"personal": []}',
        '{"personal": {"host": 1}}',
        '{"a": {"path": ""}}',
    ],
)
def test_malformed_dropbox_info_json_is_an_error(tmp_path: Path, text: str) -> None:
    home = _home(tmp_path)
    (home / ".dropbox").mkdir()
    (home / ".dropbox" / "info.json").write_text(text, encoding="utf-8")
    with pytest.raises(SyncRootError, match=r"info\.json"):
        _detect(home / "work", home, "linux")


def test_user_roots_from_the_environment(tmp_path: Path) -> None:
    home = _home(tmp_path)
    lab = tmp_path.resolve() / "lab-share"
    other = tmp_path.resolve() / "other-share"
    # A Windows drive letter contains ":". Feeding that path to the Linux
    # or macOS separator splits the drive off, so those cases run only
    # where the host path has no colon. Linux CI still covers both
    # separators.
    cases: tuple[Platform, ...] = (
        ("win32",) if os.name == "nt" else ("linux", "darwin", "win32")
    )
    for platform in cases:
        separator = ";" if platform == "win32" else ":"
        joined = separator.join([str(lab), "", "~/Shared"])
        match = _detect(lab / "project", home, platform, PRW_SYNC_ROOTS=joined)
        assert match is not None
        assert match.root == lab
        assert match.provider == f"the folder {lab}"
        assert "PRW_SYNC_ROOTS" in match.reason
        home_match = _detect(
            home / "Shared" / "p", home, platform, PRW_SYNC_ROOTS=joined
        )
        assert _root_of(home_match) == home / "Shared"
        assert _detect(other / "p", home, platform, PRW_SYNC_ROOTS=joined) is None
    assert _detect(lab / "p", home, "linux") is None


def test_relative_user_root_is_an_error(tmp_path: Path) -> None:
    home = _home(tmp_path)
    with pytest.raises(SyncRootError, match="PRW_SYNC_ROOTS"):
        _detect(home / "p", home, "linux", PRW_SYNC_ROOTS="shared")


def test_most_specific_root_wins(tmp_path: Path) -> None:
    home = _home(tmp_path)
    nested = home / "Dropbox" / "Team"
    platform: Platform = "win32" if os.name == "nt" else "linux"
    match = _detect(nested / "p", home, platform, PRW_SYNC_ROOTS=str(nested))
    assert _root_of(match) == nested


def test_unknown_platform_is_rejected(tmp_path: Path) -> None:
    home = _home(tmp_path)
    with pytest.raises(ValueError, match="platform"):
        detect(home, home=home, env={}, platform="plan9")  # type: ignore[arg-type]


def test_current_platform_is_one_of_the_three() -> None:
    assert syncroot.current_platform() in {"darwin", "win32", "linux"}


def test_messages_use_the_adr_wording(tmp_path: Path) -> None:
    match = SyncRootMatch(tmp_path, "Dropbox", "reason")
    assert warning_message(match) == (
        "This folder is inside Dropbox. Unpublished images may upload. "
        "Choose another folder if that is not intended."
    )
    assert NO_MATCH_MESSAGE == (
        "No known sync folder detected. That does not make the folder safe."
    )


def _scratch_outside_the_real_home(tmp_path: Path) -> Path:
    """A directory detect can scan without touching the operator's home.

    GitHub's Windows runner puts pytest's temporary directory under the
    user profile, so that directory cannot prove the real home was unread.
    """
    resolved = tmp_path.resolve()
    if not str(resolved).startswith(str(_REAL_HOME)):
        return tmp_path
    parent = Path(
        os.environ.get("PUBLIC", os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    )
    return Path(tempfile.mkdtemp(prefix="prw-sync-", dir=parent))


def test_detect_never_reads_the_real_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    recording: list[str],
) -> None:
    scratch = _scratch_outside_the_real_home(tmp_path)
    home = _home(scratch)
    decoy = scratch.resolve() / "decoy"
    (decoy / "Dropbox").mkdir(parents=True)
    assert not str(scratch.resolve()).startswith(str(_REAL_HOME))

    def refuse(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("detect asked the process for a home directory.")

    monkeypatch.setattr(Path, "home", refuse)
    monkeypatch.setattr(os.path, "expanduser", refuse)
    monkeypatch.setenv("HOME", str(decoy))
    monkeypatch.setenv("USERPROFILE", str(decoy))
    monkeypatch.setenv("PRW_SYNC_ROOTS", str(decoy))
    for platform in _PLATFORMS:
        assert (
            detect(decoy / "Dropbox" / "p", home=home, env={}, platform=platform)
            is None
        )
        assert (
            detect(_REAL_HOME / "Dropbox" / "p", home=home, env={}, platform=platform)
            is None
        )
        assert (
            detect(home / "Dropbox" / "p", home=home, env={}, platform=platform)
            is not None
        )
    assert [item for item in recording if item.startswith(str(_REAL_HOME))] == []
    assert [item for item in recording if item.startswith(str(decoy))] == []


def _cli(home: Path, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {"PRW_SYNC_ROOTS", "OneDrive", "OneDriveConsumer", "OneDriveCommercial"}
    }
    env.update(_env(home, **extra))
    return subprocess.run(
        [sys.executable, "-m", "prw.cli", "sync-check", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_cli_warns_without_refusing(tmp_path: Path) -> None:
    home = _home(tmp_path)
    root = home / "Dropbox"
    project = root / "folio-12"
    project.mkdir(parents=True)
    completed = _cli(home, str(project))
    assert completed.returncode == 0
    assert completed.stderr == ""
    record = json.loads(completed.stdout)
    assert record["record"] == "SyncCheck"
    assert record["path"] == str(project)
    assert record["match"] == {
        "root": str(root),
        "provider": "Dropbox",
        "reason": record["match"]["reason"],
    }
    assert record["message"] == (
        "This folder is inside Dropbox. Unpublished images may upload. "
        "Choose another folder if that is not intended."
    )
    assert list(project.iterdir()) == []


def test_cli_reports_no_match_without_calling_the_folder_safe(tmp_path: Path) -> None:
    home = _home(tmp_path)
    clean = tmp_path.resolve() / "work" / "folio-12"
    clean.mkdir(parents=True)
    completed = _cli(home, str(clean))
    assert completed.returncode == 0
    record = json.loads(completed.stdout)
    assert "match" not in record
    assert record["message"] == (
        "No known sync folder detected. That does not make the folder safe."
    )


def test_cli_accepts_a_path_that_does_not_exist_yet(tmp_path: Path) -> None:
    home = _home(tmp_path)
    completed = _cli(home, str(home / "Dropbox" / "new-project"))
    assert completed.returncode == 0
    assert json.loads(completed.stdout)["match"]["provider"] == "Dropbox"


def test_cli_reads_the_user_extension(tmp_path: Path) -> None:
    home = _home(tmp_path)
    share = tmp_path.resolve() / "lab-share"
    share.mkdir()
    completed = _cli(home, str(share / "p"), PRW_SYNC_ROOTS=str(share))
    assert json.loads(completed.stdout)["match"]["root"] == str(share)


def test_cli_usage_errors_exit_2_with_empty_stdout(tmp_path: Path) -> None:
    home = _home(tmp_path)
    missing_argument = _cli(home)
    assert missing_argument.returncode == 2
    assert missing_argument.stdout == ""
    relative = _cli(home, str(home), PRW_SYNC_ROOTS="shared")
    assert relative.returncode == 2
    assert relative.stdout == ""
    assert "PRW_SYNC_ROOTS" in relative.stderr
    assert "Traceback" not in relative.stderr
