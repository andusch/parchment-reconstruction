"""Ranked-join review session, without a display."""

import json
import math
import subprocess
import sys
import uuid
from modulefinder import ModuleFinder
from pathlib import Path

import pytest

from prw.fixture_tiff import write_fixture_tiff
from prw.join_rank import HUMAN_REVIEW_COUNT
from prw.review import (
    LOCAL_OPERATOR,
    PoolImage,
    RankRequest,
    ReviewFailure,
    ReviewSession,
    failure_line,
    hypothesis_lines,
    load_ranked_joins,
    review_list_heading,
    shown_hypothesis_lines,
)
from prw.synthetic_tear import generate_synthetic_leaf


class _Finder(ModuleFinder):
    """Keep walking when a namespace package has no loader.

    Python 3.12's ModuleFinder crashes on ``setuptools._vendor``, which the
    optional ``htr`` extra installs. The modules this test bans are ordinary
    packages, so the walk still records them.
    """

    def import_hook(
        self,
        name: str,
        caller: object = None,
        fromlist: object = None,
        level: int = -1,
    ) -> object:
        try:
            return super().import_hook(name, caller, fromlist, level)
        except AttributeError:
            return None


_RUNTIME_NO_QT = """
import importlib
import json
import sys

PREFIXES = ("PySide2", "PySide6", "PyQt5", "PyQt6")

importlib.import_module(sys.argv[1])
loaded = sorted(
    name
    for name in sys.modules
    if any(name == prefix or name.startswith(prefix + ".") for prefix in PREFIXES)
)
print(json.dumps(loaded))
"""


_RECORDED = "2026-11-09T00:00:00Z"
_LATER = "2026-11-09T00:00:01Z"


def _fragments(tmp_path: Path) -> tuple[Path, tuple[Path, ...]]:
    benchmarks = tmp_path / "benchmarks"
    images = tmp_path / "images"
    generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=3,
        code_version="test-code",
    )
    found = tuple(sorted(images.glob("fragment-*.tif")))
    assert len(found) >= 3
    return benchmarks, found


def _request(
    paths: tuple[Path, ...] | list[Path],
    labels: tuple[str, ...],
    *,
    pixels_per_mm: float | None = 10,
    uncertainty: float | None = 0.1,
) -> RankRequest:
    return RankRequest(
        images=tuple(
            PoolImage(label=label, path=path)
            for label, path in zip(labels, paths, strict=True)
        ),
        foreground_threshold=1,
        pixels_per_mm=pixels_per_mm,
        uncertainty=uncertainty,
        minimum_edge_length_mm=0,
        code_version="test-code",
        recorded_at=_RECORDED,
    )


def _session(tmp_path: Path) -> ReviewSession:
    _benchmarks, found = _fragments(tmp_path)
    loaded = load_ranked_joins(_request((found[0], found[2]), ("piece-a", "piece-b")))
    assert isinstance(loaded, ReviewSession)
    return loaded


def _midpoint(edge: tuple[tuple[float, float], ...]) -> tuple[float, float]:
    start, end = edge
    return ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)


def test_review_does_not_import_qt_or_benchmark_writers() -> None:
    finder = _Finder()
    finder.import_hook("prw.review")
    names = set(finder.modules)
    assert "prw.synthetic_tear" not in names
    assert "prw.join_recall" not in names
    assert "prw.outline_agreement" not in names
    assert "prw.placement_error" not in names
    assert "prw.assembly_join_presence" not in names
    # Qt is banned from the running process, not from third-party sources.
    # Pillow's own TYPE_CHECKING import of PIL.ImageQt never executes, so
    # the static walk reaches PySide6 through site-packages; the runtime
    # check below is the gate, and the walk above still guards prw's edges.
    completed = subprocess.run(
        [sys.executable, "-c", _RUNTIME_NO_QT, "prw.review"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == []


def test_ranked_lines_call_every_row_a_hypothesis(tmp_path: Path) -> None:
    session = _session(tmp_path)
    rows = session.rows()
    lines = hypothesis_lines(session)
    assert len(rows) >= 2
    assert [row.rank for row in rows] == list(range(1, len(rows) + 1))
    scores = [row.score for row in rows]
    assert scores == sorted(scores, reverse=True)
    assert lines[0].startswith("Rank 1 hypothesis")
    paired = zip(rows, lines, strict=True)
    assert all(line.startswith(f"Rank {row.rank} hypothesis") for row, line in paired)
    assert {row.epistemic_class for row in rows} == {"hypothesis"}
    assert {row.channel for row in rows} == {"physical"}
    assert {row.status for row in rows} == {"proposed"}
    assert "hypothesis" in session.banner()
    assert "Rank 1" in session.banner()
    assert "not a historical join" in session.banner()
    assert "correct_join" not in session.banner()
    assert "correct_join" not in "\n".join(lines)
    assert "does not delete" in session.decision_note()
    assert {item.epistemic_class for item in session.fragments()} == {"interpretation"}
    assert "interpretation" in session.outline_line()
    assert "piece-a" in session.outline_line()
    assert "piece-b" in session.outline_line()


def test_review_order_matches_the_headless_rank_command(tmp_path: Path) -> None:
    _benchmarks, found = _fragments(tmp_path)
    loaded = load_ranked_joins(_request((found[0], found[2]), ("piece-a", "piece-b")))
    assert isinstance(loaded, ReviewSession)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "prw.cli",
            "rank",
            "--image",
            "piece-a",
            str(found[0]),
            "--image",
            "piece-b",
            str(found[2]),
            "--foreground-threshold",
            "1",
            "--code-version",
            "test-code",
            "--pixels-per-mm",
            "10",
            "--uncertainty",
            "0.1",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    printed = json.loads(completed.stdout)
    rows = loaded.rows()
    assert printed["slice"] == "top_n"
    assert printed["n"] == HUMAN_REVIEW_COUNT
    assert printed["hypothesis_count"] == len(rows)
    assert len(printed["joins"]) == HUMAN_REVIEW_COUNT
    assert [str(row.join_id) for row in rows[:HUMAN_REVIEW_COUNT]] == [
        item["id"] for item in printed["joins"]
    ]
    assert [row.score for row in rows[:HUMAN_REVIEW_COUNT]] == [
        float(item["score"]) for item in printed["joins"]
    ]
    wider = subprocess.run(
        [
            sys.executable,
            "-m",
            "prw.cli",
            "rank",
            "--image",
            "piece-a",
            str(found[0]),
            "--image",
            "piece-b",
            str(found[2]),
            "--foreground-threshold",
            "1",
            "--code-version",
            "test-code",
            "--pixels-per-mm",
            "10",
            "--uncertainty",
            "0.1",
            "--n",
            str(len(rows)),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert wider.returncode == 0, wider.stderr
    census = json.loads(wider.stdout)
    assert census["n"] == len(rows)
    assert census["hypothesis_count"] == len(rows)
    assert [str(row.join_id) for row in rows] == [
        item["id"] for item in census["joins"]
    ]
    assert census["envelope"]["parameter_hash"] == printed["envelope"]["parameter_hash"]
    assert "n" not in json.loads(printed["envelope"]["parameter_blob"])


def _pixel_session(tmp_path: Path) -> ReviewSession:
    _benchmarks, found = _fragments(tmp_path)
    loaded = load_ranked_joins(
        _request(
            (found[0], found[2]),
            ("piece-a", "piece-b"),
            pixels_per_mm=None,
            uncertainty=None,
        )
    )
    assert isinstance(loaded, ReviewSession)
    return loaded


def test_pixel_space_order_matches_the_headless_pixel_rank(tmp_path: Path) -> None:
    _benchmarks, found = _fragments(tmp_path)
    loaded = load_ranked_joins(
        _request(
            (found[0], found[2]),
            ("piece-a", "piece-b"),
            pixels_per_mm=None,
            uncertainty=None,
        )
    )
    assert isinstance(loaded, ReviewSession)
    rows = loaded.rows()
    assert rows
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "prw.cli",
            "rank",
            "--image",
            "piece-a",
            str(found[0]),
            "--image",
            "piece-b",
            str(found[2]),
            "--foreground-threshold",
            "1",
            "--code-version",
            "test-code",
            "--n",
            str(len(rows)),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    printed = json.loads(completed.stdout)
    assert printed["record"] == "physical_join_order"
    assert printed["slice"] == "top_n"
    assert printed["frame"] == "source_pixels"
    assert printed["length_unit"] == "px"
    assert printed["calibration"] == "absent"
    assert "pixels_per_mm" not in printed
    assert "pixels_per_mm" not in json.loads(printed["envelope"]["parameter_blob"])
    assert printed["hypothesis_count"] == len(rows)
    assert [str(row.join_id) for row in rows] == [
        item["id"] for item in printed["joins"]
    ]
    assert [row.score for row in rows] == [
        float(item["score"]) for item in printed["joins"]
    ]
    assert {row.epistemic_class for row in rows} == {"hypothesis"}
    assert {row.channel for row in rows} == {"physical"}
    shown = shown_hypothesis_lines(loaded, HUMAN_REVIEW_COUNT)
    assert shown[0].startswith("Rank 1 hypothesis")
    assert all("hypothesis" in line for line in shown)
    assert "correct_join" not in "\n".join(shown)
    assert review_list_heading(len(shown), len(rows)) == (
        f"Showing {HUMAN_REVIEW_COUNT} of {len(rows)} hypotheses."
    )


def test_pixel_placement_sketch_is_in_source_pixels(tmp_path: Path) -> None:
    session = _pixel_session(tmp_path)
    row = session.rows()[0]
    sketch = session.placement(row.join_id)
    assert sketch.frame == "source_pixels"
    assert sketch.epistemic_class == "hypothesis"
    assert sketch.anchor_label == row.fragment_b_label
    assert sketch.moved_label == row.fragment_a_label
    assert "source pixels" in sketch.caption
    assert "Calibration is absent" in sketch.caption
    assert "fragment-local millimetres" not in sketch.caption
    assert "hypothesis" in sketch.caption
    assert "not a page" in sketch.caption
    moved = _midpoint(sketch.moved_edge)
    anchor = _midpoint(sketch.anchor_edge)
    assert math.isclose(moved[0], anchor[0], abs_tol=1e-6)
    assert math.isclose(moved[1], anchor[1], abs_tol=1e-6)


def test_rank_request_validates_the_scale_pair_and_pixel_minimum(
    tmp_path: Path,
) -> None:
    _benchmarks, found = _fragments(tmp_path)
    base: dict[str, object] = {
        "images": (PoolImage("piece-a", found[0]),),
        "foreground_threshold": 1,
        "code_version": "test-code",
        "recorded_at": _RECORDED,
    }
    with pytest.raises(ValueError, match="supplied together or both absent"):
        RankRequest(
            **base, pixels_per_mm=10, uncertainty=None, minimum_edge_length_mm=0
        )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="supplied together or both absent"):
        RankRequest(
            **base, pixels_per_mm=None, uncertainty=0.1, minimum_edge_length_mm=0
        )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="applies only when pixels_per_mm is measured"):
        RankRequest(
            **base,  # type: ignore[arg-type]
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=1.0,
        )
    absent = RankRequest(
        **base, pixels_per_mm=None, uncertainty=None, minimum_edge_length_mm=0
    )  # type: ignore[arg-type]
    assert absent.pixels_per_mm is None
    assert absent.uncertainty is None


def test_shown_lines_are_the_top_of_the_full_order(tmp_path: Path) -> None:
    session = _session(tmp_path)
    rows = session.rows()
    assert len(rows) > HUMAN_REVIEW_COUNT
    shown = shown_hypothesis_lines(session, HUMAN_REVIEW_COUNT)
    assert len(shown) == HUMAN_REVIEW_COUNT
    assert shown[0].startswith("Rank 1 hypothesis")
    assert all("hypothesis" in line for line in shown)
    assert "correct_join" not in "\n".join(shown)
    wider = shown_hypothesis_lines(session, len(rows))
    assert wider[:HUMAN_REVIEW_COUNT] == shown
    assert len(hypothesis_lines(session)) == len(rows)
    assert review_list_heading(len(shown), len(rows)) == (
        f"Showing {HUMAN_REVIEW_COUNT} of {len(rows)} hypotheses."
    )
    assert session.hypothesis_ids()
    assert len(session.hypothesis_ids()) == len(rows)


def test_reject_and_accept_keep_every_hypothesis(tmp_path: Path) -> None:
    session = _session(tmp_path)
    rows = session.rows()
    assert len(rows) >= 2
    stored_ids = session.hypothesis_ids()
    first = rows[0]
    second = rows[1]
    before_first = session.content_bytes(first.join_id)
    before_second = session.content_bytes(second.join_id)
    rejected = session.decide(
        first.join_id,
        "reject",
        actor=LOCAL_OPERATOR,
        decided_at=_LATER,
    )
    assert rejected.decision == "reject"
    assert rejected.actor == LOCAL_OPERATOR
    assert rejected.id.version == 4
    assert rejected.target_hypothesis_id == first.join_id
    kept = session.decide(
        second.join_id,
        "accept",
        actor=LOCAL_OPERATOR,
        decided_at=_LATER,
    )
    assert kept.decision == "accept"
    assert session.hypothesis_ids() == stored_ids
    assert session.content_bytes(first.join_id) == before_first
    assert session.content_bytes(second.join_id) == before_second
    after = {row.join_id: row for row in session.rows()}
    assert set(after) == set(stored_ids)
    assert after[first.join_id].status == "rejected-via-ValidationDecision"
    assert after[first.join_id].decision == "reject"
    assert after[first.join_id].epistemic_class == "hypothesis"
    assert after[second.join_id].status == "proposed"
    assert after[second.join_id].decision == "accept"
    assert after[second.join_id].epistemic_class == "hypothesis"
    lines = hypothesis_lines(session)
    assert len(lines) == len(rows)
    assert all("hypothesis" in line for line in lines)
    assert any("rejected-via-ValidationDecision" in line for line in lines)
    assert any("validation accept" in line for line in lines)
    assert "correct_join" not in "\n".join(lines)


def test_defer_does_not_change_status_or_drop_a_row(tmp_path: Path) -> None:
    session = _session(tmp_path)
    before = session.rows()
    target = before[0]
    content = session.content_bytes(target.join_id)
    session.decide(
        target.join_id,
        "defer",
        actor=LOCAL_OPERATOR,
        decided_at=_LATER,
    )
    after = session.rows()
    assert [row.join_id for row in after] == [row.join_id for row in before]
    assert after[0].status == "proposed"
    assert after[0].decision == "defer"
    assert after[0].epistemic_class == "hypothesis"
    assert session.content_bytes(target.join_id) == content
    assert len(session.decisions()) == 1


def test_placement_sketch_is_a_hypothesis_in_local_millimetres(tmp_path: Path) -> None:
    session = _session(tmp_path)
    row = session.rows()[0]
    sketch = session.placement(row.join_id)
    assert sketch.frame == "fragment_local_mm"
    assert sketch.epistemic_class == "hypothesis"
    assert sketch.anchor_label == row.fragment_b_label
    assert sketch.moved_label == row.fragment_a_label
    assert len(sketch.anchor_polygon) >= 3
    assert len(sketch.moved_polygon) >= 3
    assert "hypothesis" in sketch.caption
    assert "fragment-local" in sketch.caption
    assert "not a page" in sketch.caption
    moved = _midpoint(sketch.moved_edge)
    anchor = _midpoint(sketch.anchor_edge)
    assert math.isclose(moved[0], anchor[0], abs_tol=1e-6)
    assert math.isclose(moved[1], anchor[1], abs_tol=1e-6)
    with pytest.raises(ValueError, match="No join hypothesis"):
        session.placement(uuid.uuid4())


def test_border_mount_treatment_is_omitted_or_one_of_two_rules() -> None:
    omitted = RankRequest(
        images=(),
        foreground_threshold=1,
        pixels_per_mm=None,
        uncertainty=None,
        minimum_edge_length_mm=0,
        code_version="test-code",
        recorded_at=_RECORDED,
    )
    assert omitted.border_mount_treatment is None
    for token in ("not_above_frame_split", "frame_mode_support"):
        named = RankRequest(
            images=(),
            foreground_threshold=1,
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=0,
            code_version="test-code",
            recorded_at=_RECORDED,
            border_mount_treatment=token,
        )
        assert named.border_mount_treatment == token
    with pytest.raises(ValueError, match="border_mount_treatment"):
        RankRequest(
            images=(),
            foreground_threshold=1,
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=0,
            code_version="test-code",
            recorded_at=_RECORDED,
            border_mount_treatment="hole",
        )
    with pytest.raises(ValueError, match="border_mount_treatment"):
        RankRequest(
            images=(),
            foreground_threshold=1,
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=0,
            code_version="test-code",
            recorded_at=_RECORDED,
            border_mount_treatment="",
        )


def _rectangle(x0: int, y0: int, x1: int, y1: int) -> set[tuple[int, int]]:
    return {
        (x_coord, y_coord)
        for x_coord in range(x0, x1 + 1)
        for y_coord in range(y0, y1 + 1)
    }


def _mounted_cutting(
    width: int,
    height: int,
    piece: set[tuple[int, int]],
    hole: tuple[int, int],
) -> bytes:
    """A bright mount around a cutting, with one dark sample enclosed in the mount."""
    samples = bytearray([20]) * (width * height)
    for x_coord, y_coord in piece:
        samples[y_coord * width + x_coord] = 180
    samples[hole[1] * width + hole[0]] = 0
    return write_fixture_tiff(width, height, bytes(samples))


def test_omitted_mount_treatment_still_fails_a_mounted_hole(tmp_path: Path) -> None:
    path = tmp_path / "mounted.tif"
    path.write_bytes(_mounted_cutting(30, 30, _rectangle(8, 8, 21, 21), (2, 2)))
    loaded = load_ranked_joins(
        RankRequest(
            images=(PoolImage(label="mounted", path=path),),
            foreground_threshold=1,
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=0,
            code_version="test-code",
            recorded_at=_RECORDED,
        )
    )
    assert isinstance(loaded, ReviewFailure)
    assert loaded.record == "FailedSegmentation"
    assert loaded.detail == "hole"
    assert failure_line(loaded) == "FailedSegmentation: hole"


def test_frame_mode_support_ranks_the_cutting_inside_the_mount(tmp_path: Path) -> None:
    first = tmp_path / "a.tif"
    second = tmp_path / "b.tif"
    first.write_bytes(_mounted_cutting(30, 30, _rectangle(8, 8, 21, 21), (2, 2)))
    second.write_bytes(_mounted_cutting(36, 36, _rectangle(10, 10, 25, 25), (3, 2)))
    loaded = load_ranked_joins(
        RankRequest(
            images=(
                PoolImage(label="piece-a", path=first),
                PoolImage(label="piece-b", path=second),
            ),
            foreground_threshold=1,
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=0,
            code_version="test-code",
            recorded_at=_RECORDED,
            border_mount_treatment="frame_mode_support",
        )
    )
    assert isinstance(loaded, ReviewSession)
    polygons = {item.label: item.polygon for item in loaded.fragments()}
    assert polygons["piece-a"] == (
        (8.0, 8.0),
        (21.0, 8.0),
        (21.0, 21.0),
        (8.0, 21.0),
    )
    assert polygons["piece-b"] == (
        (10.0, 10.0),
        (25.0, 10.0),
        (25.0, 25.0),
        (10.0, 25.0),
    )
    rows = loaded.rows()
    assert rows
    assert all(row.epistemic_class == "hypothesis" for row in rows)
    assert rows[0].rank == 1
    assert loaded.fragments()[0].epistemic_class == "interpretation"


def test_one_fragment_proposes_no_join(tmp_path: Path) -> None:
    _benchmarks, found = _fragments(tmp_path)
    loaded = load_ranked_joins(_request((found[0],), ("piece-a",)))
    assert isinstance(loaded, ReviewSession)
    assert loaded.hypothesis_ids() == ()
    assert hypothesis_lines(loaded) == ("No join hypothesis was proposed.",)
    assert loaded.fragments()[0].epistemic_class == "interpretation"
    assert loaded.fragments()[0].producer == "machine"


def test_a_label_file_and_a_non_tiff_are_not_joins(tmp_path: Path) -> None:
    benchmarks, _found = _fragments(tmp_path)
    labels = benchmarks / "labels.json"
    before = labels.read_bytes()
    with pytest.raises(ValueError, match="BenchmarkLabel"):
        load_ranked_joins(_request((labels,), ("piece-a",)))
    assert labels.read_bytes() == before
    note = tmp_path / "note.txt"
    note.write_bytes(b"not-a-tiff\n")
    failed = load_ranked_joins(_request((note,), ("piece-a",)))
    assert isinstance(failed, ReviewFailure)
    assert failed.record == "UnsupportedMediaType"
    line = failure_line(failed)
    assert line.startswith("UnsupportedMediaType")
    assert "Rank 1" not in line
    missing = tmp_path / "images" / "missing.tif"
    with pytest.raises(ValueError, match="not a fixture image"):
        load_ranked_joins(_request((missing,), ("piece-a",)))
