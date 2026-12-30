"""Unit tests for ``prw.rank_project.write_sheet_split``.

Synthetic fixtures only. No read of ``data/``, ``scans/``, ``real_data/``,
or model weights.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import numpy as np
import pytest

from prw.rank_project import write_sheet_split
from prw.schema import StoreError
from prw.sheet_split import SheetSplit, split_sheet
from prw.store import ProjectStore, init_project, open_project
from prw.synthetic_tear import _uncompressed_grayscale_tiff

_RECORDED = "2026-12-30T00:00:00Z"
_HOME_ENV: dict[str, str] = {}
_BOXES = (
    (20, 20, 120, 100),
    (160, 20, 260, 100),
    (300, 20, 400, 100),
    (20, 150, 120, 230),
    (160, 150, 260, 230),
    (300, 150, 400, 230),
)


def _kwargs(home: Path) -> dict[str, object]:
    return {"home": home, "env": _HOME_ENV, "platform": "linux"}


def _payload(pieces: int) -> bytes:
    array = np.full((400, 600), 235, dtype=np.uint8)
    for index, (x0, y0, x1, y1) in enumerate(_BOXES[:pieces]):
        array[y0:y1, x0:x1] = 40 + index * 10
    height, width = array.shape
    return _uncompressed_grayscale_tiff(width, height, array.tobytes())


def _split(payload: bytes, project_id: uuid.UUID) -> SheetSplit:
    result = split_sheet(
        payload,
        label_prefix="sheet",
        foreground_threshold=128,
        foreground="dark",
        min_component_area_px=100,
        code_version="test-code",
        recorded_at=_RECORDED,
        project_id=project_id,
    )
    assert isinstance(result, SheetSplit)
    return result


def _open(home: Path, root: Path) -> ProjectStore:
    return open_project(root, **_kwargs(home))


def test_write_persists_rows_and_marks_group_scan(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "project"
    store = init_project(root, **_kwargs(home))
    try:
        payload = _payload(6)
        source = tmp_path / "sheet.tif"
        source.write_bytes(payload)
        split = _split(payload, uuid.UUID(store.project_id))
        write_sheet_split(store, split, source)
        rows = store.list_rows("source_image")
        assert len(rows) == 1
        assert rows[0]["group_scan"] is True
        assert rows[0]["media_type"] == "image/tiff"
        assert rows[0]["fragment_id"] == str(split.fragments[0].fragment.id)
        assert len(store.list_rows("fragment")) == 6
        assert len(store.list_rows("fragment_outline_revision")) == 6
        runs = store.list_rows("algorithm_run")
        assert len(runs) == 1
        assert runs[0]["status"] == "completed"
        # A repeated write keeps the first rows.
        write_sheet_split(store, split, source)
        assert len(store.list_rows("source_image")) == 1
        assert len(store.list_rows("fragment")) == 6
    finally:
        store.close()


def test_single_kept_fragment_records_group_scan_false(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "project"
    store = init_project(root, **_kwargs(home))
    try:
        payload = _payload(1)
        source = tmp_path / "sheet.tif"
        source.write_bytes(payload)
        split = _split(payload, uuid.UUID(store.project_id))
        assert len(split.fragments) == 1
        write_sheet_split(store, split, source)
        rows = store.list_rows("source_image")
        assert len(rows) == 1
        assert rows[0]["group_scan"] is False
    finally:
        store.close()


def test_project_id_mismatch_is_refused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "project"
    store = init_project(root, **_kwargs(home))
    try:
        payload = _payload(6)
        source = tmp_path / "sheet.tif"
        source.write_bytes(payload)
        split = _split(payload, uuid.uuid4())
        with pytest.raises(StoreError, match="different project"):
            write_sheet_split(store, split, source)
        assert store.list_rows("source_image") == ()
    finally:
        store.close()


def test_source_hash_mismatch_is_refused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "project"
    store = init_project(root, **_kwargs(home))
    try:
        payload = _payload(6)
        source = tmp_path / "sheet.tif"
        source.write_bytes(payload)
        split = _split(payload, uuid.UUID(store.project_id))
        other = tmp_path / "other.tif"
        other.write_bytes(_payload(3))
        with pytest.raises(StoreError, match="does not match the split source hash"):
            write_sheet_split(store, split, other)
        assert store.list_rows("source_image") == ()
    finally:
        store.close()


def test_reopen_and_verify_after_write(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "project"
    store = init_project(root, **_kwargs(home))
    payload = _payload(6)
    source = tmp_path / "sheet.tif"
    source.write_bytes(payload)
    split = _split(payload, uuid.UUID(store.project_id))
    write_sheet_split(store, split, source)
    store.close()
    reopened = _open(home, root)
    try:
        assert reopened.verify() == ()
        assert len(reopened.list_rows("fragment_outline_revision")) == 6
    finally:
        reopened.close()
