"""Detect a path under a known cloud-sync root.

ADR-0018 decides that the app warns when a path is under a known sync root
and never refuses. Detection is best effort. A missed match does not make a
folder safe, and the text this module returns says so.

``detect`` takes the home directory, the environment, and the platform as
arguments. It never calls ``Path.home()`` and never reads ``os.environ``, so a
test on any host can cover macOS, Windows, and Linux with a synthetic home.
It lists directories and reads one file only under the ``home`` it is given
and under paths the ``env`` it is given names. Nothing here writes, opens a
network connection, or imports Qt.

Both sides of a comparison go through ``Path.resolve()``. A symlink that
leads into a sync root matches. A symlink inside a sync root that leads out
does not, because the bytes live outside it. Comparison is case-insensitive
on macOS and Windows and case-sensitive on Linux.

``PRW_SYNC_ROOTS`` extends the known roots. Entries are absolute paths, or
start with ``~`` for the given home, and are separated by ``;`` on Windows
and ``:`` elsewhere.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, get_args

Platform = Literal["darwin", "win32", "linux"]

SYNC_ROOTS_VARIABLE = "PRW_SYNC_ROOTS"
NO_MATCH_MESSAGE = "No known sync folder detected. That does not make the folder safe."

_PLATFORMS: tuple[str, ...] = get_args(Platform)
_CASE_INSENSITIVE: frozenset[str] = frozenset({"darwin", "win32"})
_WINDOWS_ENVIRONMENT_ROOTS: tuple[tuple[str, str], ...] = (
    ("OneDrive", "OneDrive"),
    ("OneDriveConsumer", "OneDrive"),
    ("OneDriveCommercial", "OneDrive"),
)
_CLOUD_STORAGE_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("googledrive", "Google Drive"),
    ("dropbox", "Dropbox"),
    ("onedrive", "OneDrive"),
    ("icloud", "iCloud Drive"),
    ("box", "Box"),
)


class SyncRootError(ValueError):
    """A sync-root input is unreadable or malformed, so detection cannot finish."""


@dataclass(frozen=True)
class SyncRootMatch:
    """A known sync root that contains the path."""

    root: Path
    provider: str
    reason: str


@dataclass(frozen=True)
class _Candidate:
    root: Path
    provider: str
    reason: str


def current_platform() -> Platform:
    """Return the platform name of this interpreter."""
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("win"):
        return "win32"
    return "linux"


def warning_message(match: SyncRootMatch) -> str:
    """Return the ADR-0018 warning for a match."""
    return (
        f"This folder is inside {match.provider}. "
        "Unpublished images may upload. "
        "Choose another folder if that is not intended."
    )


def detect(
    path: Path,
    *,
    home: Path,
    env: Mapping[str, str],
    platform: Platform,
) -> SyncRootMatch | None:
    """Return the most specific known sync root containing ``path``, or None."""
    if platform not in _PLATFORMS:
        raise ValueError(f"The platform is one of {', '.join(_PLATFORMS)}.")
    fold = platform in _CASE_INSENSITIVE
    target = _parts(path.resolve(), fold)
    best: SyncRootMatch | None = None
    best_depth = -1
    for candidate in _candidates(home=home, env=env, platform=platform):
        root = candidate.root.resolve()
        root_parts = _parts(root, fold)
        if target[: len(root_parts)] != root_parts:
            continue
        if len(root_parts) > best_depth:
            best_depth = len(root_parts)
            best = SyncRootMatch(
                root=root, provider=candidate.provider, reason=candidate.reason
            )
    return best


def _parts(path: Path, fold: bool) -> tuple[str, ...]:
    if fold:
        return tuple(part.casefold() for part in path.parts)
    return path.parts


def _candidates(
    *, home: Path, env: Mapping[str, str], platform: Platform
) -> list[_Candidate]:
    found: list[_Candidate] = []
    fold = platform in _CASE_INSENSITIVE
    if platform == "darwin":
        found.append(
            _Candidate(
                home / "Library" / "Mobile Documents",
                "iCloud Drive",
                "The folder ~/Library/Mobile Documents holds iCloud Drive files.",
            )
        )
        for child in _child_directories(home / "Library" / "CloudStorage"):
            found.append(
                _Candidate(
                    child,
                    _cloud_storage_provider(child.name),
                    "A folder in ~/Library/CloudStorage is a File Provider sync root.",
                )
            )
        found.extend(_named(home, "Dropbox", "Dropbox"))
        found.extend(_prefixed(home, "OneDrive", "OneDrive", fold))
        found.extend(_named(home, "Google Drive", "Google Drive"))
        found.extend(_named(home, "Box", "Box"))
        found.extend(_dropbox_info(home / ".dropbox" / "info.json"))
    elif platform == "win32":
        for name, provider in _WINDOWS_ENVIRONMENT_ROOTS:
            value = env.get(name, "")
            if value != "":
                found.append(
                    _Candidate(
                        Path(value),
                        provider,
                        f"The environment variable {name} names this folder.",
                    )
                )
        found.extend(_named(home, "Dropbox", "Dropbox"))
        found.extend(_named(home, "iCloudDrive", "iCloud Drive"))
        found.extend(_named(home, "Google Drive", "Google Drive"))
        for variable in ("LOCALAPPDATA", "APPDATA"):
            base = env.get(variable, "")
            if base != "":
                found.extend(_dropbox_info(Path(base) / "Dropbox" / "info.json"))
    else:
        found.extend(_named(home, "Dropbox", "Dropbox"))
        found.extend(_named(home, "Nextcloud", "Nextcloud"))
        found.extend(_named(home, "ownCloud", "ownCloud"))
        found.extend(_named(home, "OneDrive", "OneDrive"))
        found.extend(_named(home, "gdrive", "Google Drive"))
        found.extend(_dropbox_info(home / ".dropbox" / "info.json"))
    found.extend(_user_roots(home=home, env=env, platform=platform))
    return found


def _named(home: Path, name: str, provider: str) -> list[_Candidate]:
    return [
        _Candidate(
            home / name,
            provider,
            f"The folder ~/{name} is a conventional {provider} location.",
        )
    ]


def _prefixed(home: Path, prefix: str, provider: str, fold: bool) -> list[_Candidate]:
    wanted = prefix.casefold() if fold else prefix
    found: list[_Candidate] = []
    for child in _child_directories(home):
        name = child.name.casefold() if fold else child.name
        if name.startswith(wanted):
            found.append(
                _Candidate(
                    child,
                    provider,
                    f"The folder ~/{child.name} matches ~/{prefix}*, "
                    f"a conventional {provider} location.",
                )
            )
    return found


def _child_directories(parent: Path) -> list[Path]:
    if not parent.is_dir():
        return []
    try:
        with os.scandir(parent) as entries:
            return sorted(Path(entry.path) for entry in entries if entry.is_dir())
    except OSError as exc:
        raise SyncRootError(f"Could not list {parent}: {exc}") from exc


def _cloud_storage_provider(name: str) -> str:
    lowered = name.casefold()
    for prefix, provider in _CLOUD_STORAGE_PROVIDERS:
        if lowered.startswith(prefix):
            return provider
    return f"the cloud storage folder {name}"


def _dropbox_info(info: Path) -> list[_Candidate]:
    if not info.is_file():
        return []
    try:
        loaded = json.loads(info.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SyncRootError(f"Could not read the Dropbox file {info}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise SyncRootError(f"The Dropbox file {info} is not a JSON object.")
    found: list[_Candidate] = []
    for account, entry in loaded.items():
        if not isinstance(entry, dict) or "path" not in entry:
            raise SyncRootError(
                f"The Dropbox file {info} has no path for account {account}."
            )
        folder = entry["path"]
        if not isinstance(folder, str) or folder == "":
            raise SyncRootError(
                f"The Dropbox file {info} has a path for account {account} "
                "that is not text."
            )
        found.append(
            _Candidate(
                Path(folder),
                "Dropbox",
                f"The Dropbox file {info} lists this folder.",
            )
        )
    return found


def _user_roots(
    *, home: Path, env: Mapping[str, str], platform: Platform
) -> list[_Candidate]:
    raw = env.get(SYNC_ROOTS_VARIABLE, "")
    separator = ";" if platform == "win32" else ":"
    found: list[_Candidate] = []
    for entry in raw.split(separator):
        text = entry.strip()
        if text == "":
            continue
        root = _expand_home(text, home)
        if not root.is_absolute():
            raise SyncRootError(
                f"{SYNC_ROOTS_VARIABLE} entries are absolute paths or start "
                f"with ~. Got {text}."
            )
        found.append(
            _Candidate(
                root,
                f"the folder {root}",
                f"{SYNC_ROOTS_VARIABLE} lists this folder.",
            )
        )
    return found


def _expand_home(text: str, home: Path) -> Path:
    if text == "~":
        return home
    if text.startswith(("~/", "~\\")):
        return home / text[2:]
    return Path(text)
