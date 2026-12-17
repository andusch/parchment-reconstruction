"""A canvas move writes a new human assembly. The earlier row stays."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from prw.assemblies import (
    commit_placement_revision,
    revise_placement,
)
from prw.assembly_view import PagePlacement, placement_at, translate_placement
from prw.codec import decode_as, encode
from prw.frames import CoordinateFrame, PageFrame
from prw.joins import RigidTransform
from prw.provenance import AssemblyContent, Placement
from prw.review import LOCAL_OPERATOR
from prw.store import init_project

_RECORDED = "2020-01-01T00:00:00Z"
_TRIANGLE = ((0.0, 0.0), (2.0, 0.0), (0.0, 2.0))


def _local() -> CoordinateFrame:
    return CoordinateFrame.fragment_local_mm(
        owner_id=uuid.uuid4(),
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=_TRIANGLE,
    )


def _page() -> PageFrame:
    frame = CoordinateFrame.page_global_mm(owner_id=uuid.uuid4())
    return PageFrame.create(
        frame,
        min_width_mm=0.0,
        max_width_mm=100.0,
        min_height_mm=0.0,
        max_height_mm=100.0,
    )


def _pose(page: PageFrame) -> RigidTransform:
    local = _local()
    frame = CoordinateFrame.page_global_mm(owner_id=page.frame_id)
    from prw.assemblies import placement_pose

    return placement_pose(
        from_frame=local,
        to_frame=frame,
        rotation_radians=0.0,
        translation_x=3.0,
        translation_y=4.0,
        provenance_id=uuid.uuid4(),
    )


def _assembly(page: PageFrame, pose: RigidTransform) -> AssemblyContent:
    return AssemblyContent.create(
        page_frame_id=page.id,
        producer="machine",
        placements=(
            Placement(
                fragment_id=uuid.uuid4(),
                outline_revision_id=uuid.uuid4(),
                transform_id=pose.id,
            ),
        ),
        provenance_id=pose.provenance_id,
    )


def test_a_move_is_a_new_human_hypothesis_and_the_earlier_row_stays() -> None:
    page = _page()
    pose = _pose(page)
    earlier = _assembly(page, pose)
    before = earlier.content_bytes()
    moved, revision = revise_placement(
        earlier,
        {pose.id: pose},
        fragment_id=earlier.placements[0].fragment_id,
        delta_x=1.5,
        delta_y=-2.0,
        operator_id=LOCAL_OPERATOR,
        session_id="session-1",
    )
    assert earlier.content_bytes() == before
    assert earlier.placements[0].transform_id == pose.id
    assert "supersedes_id" not in json.loads(before)
    assert revision.id != earlier.id
    assert revision.supersedes_id == earlier.id
    assert revision.producer == "human"
    assert revision.epistemic_class == "hypothesis"
    assert revision.run_id is None
    assert revision.provenance_id is None
    assert revision.operator_id == LOCAL_OPERATOR
    assert revision.session_id == "session-1"
    assert revision.scores == ()
    assert revision.placements[0].transform_id == moved.id
    assert moved.producer == "human"
    assert moved.provenance_id is None
    assert moved.epistemic_class == "hypothesis"
    assert moved.rotation_radians == pose.rotation_radians
    assert moved.translation_x == pose.translation_x + 1.5
    assert moved.translation_y == pose.translation_y - 2.0
    assert decode_as(AssemblyContent, encode(revision)) == revision
    assert decode_as(RigidTransform, encode(moved)) == moved
    first = revision.content_bytes()
    again, second = revise_placement(
        revision,
        {pose.id: pose, moved.id: moved},
        fragment_id=earlier.placements[0].fragment_id,
        delta_x=1.0,
        delta_y=0.0,
        operator_id=LOCAL_OPERATOR,
        session_id="session-1",
    )
    assert earlier.content_bytes() == before
    assert revision.content_bytes() == first
    assert second.supersedes_id == revision.id
    assert second.producer == "human"
    assert again.translation_x == moved.translation_x + 1.0
    with pytest.raises(ValueError, match="moves the fragment"):
        revise_placement(
            earlier,
            {pose.id: pose},
            fragment_id=earlier.placements[0].fragment_id,
            delta_x=0.0,
            delta_y=0.0,
            operator_id=LOCAL_OPERATOR,
            session_id="session-1",
        )


def test_a_stored_revision_does_not_rewrite_the_earlier_row(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    page = _page()
    pose = _pose(page)
    earlier = _assembly(page, pose)
    before = earlier.content_bytes()
    moved, revision = revise_placement(
        earlier,
        {pose.id: pose},
        fragment_id=earlier.placements[0].fragment_id,
        delta_x=2.0,
        delta_y=0.0,
        operator_id=LOCAL_OPERATOR,
        session_id="session-1",
    )
    project = init_project(
        tmp_path / "project",
        home=home,
        env={},
        platform="linux",
    )
    try:
        commit_placement_revision(
            project,
            earlier=earlier,
            revision=revision,
            pose=moved,
            recorded_at=_RECORDED,
            actor=LOCAL_OPERATOR,
            poses=(pose,),
        )
        assert earlier.content_bytes() == before
        stored = project.fetch("assembly_hypothesis", str(earlier.id))
        assert stored is not None
        assert stored["producer"] == "machine"
        assert "supersedes_id" not in stored
        assert "operator_id" not in stored
        assert "session_id" not in stored
        revised = project.fetch("assembly_hypothesis", str(revision.id))
        assert revised is not None
        assert revised["producer"] == "human"
        assert revised["supersedes_id"] == str(earlier.id)
        assert revised["operator_id"] == LOCAL_OPERATOR
        assert revised["session_id"] == "session-1"
        assert "run_id" not in revised
        pose_row = project.fetch("rigid_transform", str(moved.id))
        assert pose_row is not None
        assert pose_row["producer"] == "human"
        assert "provenance_id" not in pose_row
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            project.connection.execute(
                'UPDATE "assembly_hypothesis" SET "producer" = "producer"'
            )
        assert project.fetch("assembly_hypothesis", str(earlier.id)) == stored
    finally:
        project.close()


def test_the_topmost_polygon_is_the_one_under_the_point() -> None:
    lower = PagePlacement(
        fragment_id=uuid.uuid4(),
        label="lower",
        polygon=((0.0, 0.0), (4.0, 0.0), (0.0, 4.0)),
    )
    upper = PagePlacement(
        fragment_id=uuid.uuid4(),
        label="upper",
        polygon=((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)),
    )
    assert placement_at((lower, upper), (0.2, 0.2)) == upper
    assert placement_at((lower, upper), (3.0, 0.2)) == lower
    assert placement_at((lower,), (5.0, 5.0)) is None
    shifted = translate_placement(lower, 1.0, 0.0)
    assert lower.polygon[0] == (0.0, 0.0)
    assert shifted.polygon[0] == (1.0, 0.0)


_OFFSCREEN = r"""
import json
import os
import uuid

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton

from prw.assemblies import placement_pose
from prw.assembly_view import AssemblyRow, PageBounds, PagePlacement
from prw.frames import CoordinateFrame
from prw.provenance import AssemblyContent, Placement
from prw.review import LOCAL_OPERATOR
from prw.worker.jobs import AssembleJob
from prw.workbench_qt import WorkbenchWindow


def send(canvas, kind, x, y, button_down):
    event = QMouseEvent(
        kind,
        QPointF(float(x), float(y)),
        Qt.MouseButton.LeftButton,
        button_down,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(canvas, event)


def main() -> None:
    app = QApplication(["prw-placement-revision"])
    window = WorkbenchWindow()
    window.resize(900, 700)
    window.show()
    app.processEvents()
    fragment_id = uuid.uuid4()
    local = CoordinateFrame.fragment_local_mm(
        owner_id=uuid.uuid4(),
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=((0.0, 0.0), (2.0, 0.0), (0.0, 2.0)),
    )
    page_frame = CoordinateFrame.page_global_mm(owner_id=uuid.uuid4())
    pose = placement_pose(
        from_frame=local,
        to_frame=page_frame,
        rotation_radians=0.0,
        translation_x=3.0,
        translation_y=4.0,
        provenance_id=uuid.uuid4(),
    )
    assembly = AssemblyContent.create(
        page_frame_id=uuid.uuid4(),
        producer="machine",
        placements=(
            Placement(
                fragment_id=fragment_id,
                outline_revision_id=uuid.uuid4(),
                transform_id=pose.id,
            ),
        ),
        provenance_id=pose.provenance_id,
    )
    before = assembly.content_bytes()
    polygon = ((0.0, 0.0), (20.0, 0.0), (0.0, 20.0))
    row = AssemblyRow(
        rank=1,
        assembly_id=assembly.id,
        score=1.0,
        epistemic_class="hypothesis",
        channel="physical",
        hypothesis_type="assembly",
        producer="machine",
        join_ids=(),
        unplaced_labels=(),
        placements=(
            PagePlacement(
                fragment_id=fragment_id,
                label="piece-a",
                polygon=polygon,
            ),
        ),
    )
    page = PageBounds(
        min_width_mm=0.0,
        max_width_mm=100.0,
        min_height_mm=0.0,
        max_height_mm=100.0,
    )
    window.assemblies_dock._show_rows(
        AssembleJob(event="result", rows=(row,), page=page, records=(assembly, pose))
    )
    app.processEvents()
    canvas = window.canvas
    edit_default = canvas.edit_placements()
    checkbox = window.assemblies_dock.edit_placements.isChecked()
    center_before = canvas.center()
    outside = canvas.world_to_screen((30.0, 30.0))
    send(
        canvas,
        QEvent.Type.MouseButtonPress,
        outside.x(),
        outside.y(),
        Qt.MouseButton.LeftButton,
    )
    send(
        canvas,
        QEvent.Type.MouseMove,
        outside.x() + 24.0,
        outside.y(),
        Qt.MouseButton.LeftButton,
    )
    send(
        canvas,
        QEvent.Type.MouseButtonRelease,
        outside.x() + 24.0,
        outside.y(),
        Qt.MouseButton.NoButton,
    )
    app.processEvents()
    center_after_pan = canvas.center()
    revisions_after_pan = len(window.assemblies_dock.placement_revisions())
    window.assemblies_dock.edit_placements.setChecked(True)
    app.processEvents()
    inside = canvas.world_to_screen((4.0, 4.0))
    send(
        canvas,
        QEvent.Type.MouseButtonPress,
        inside.x(),
        inside.y(),
        Qt.MouseButton.LeftButton,
    )
    send(
        canvas,
        QEvent.Type.MouseMove,
        inside.x() + 30.0,
        inside.y(),
        Qt.MouseButton.LeftButton,
    )
    send(
        canvas,
        QEvent.Type.MouseButtonRelease,
        inside.x() + 30.0,
        inside.y(),
        Qt.MouseButton.NoButton,
    )
    app.processEvents()
    revisions = window.assemblies_dock.placement_revisions()
    revision = None if not revisions else revisions[-1]
    shown = canvas.page_frame()
    report = {
        "buttons": [
            "Rank joins",
            "Reject hypothesis",
            "Keep as hypothesis",
            "Defer",
        ],
        "button_texts": [
            button.text() for button in window.findChildren(QPushButton)
        ],
        "center_after_pan": [center_after_pan[0], center_after_pan[1]],
        "center_before": [center_before[0], center_before[1]],
        "checkbox": checkbox,
        "class": None if revision is None else revision.epistemic_class,
        "docks_visible": [
            window.fragments_dock.isVisible(),
            window.joins_dock.isVisible(),
            window.inspector_dock.isVisible(),
        ],
        "edit_after": canvas.edit_placements(),
        "edit_default": edit_default,
        "line": window.assemblies_dock.hypotheses.item(0).text(),
        "old_unchanged": assembly.content_bytes() == before,
        "operator": None if revision is None else revision.operator_id,
        "producer": None if revision is None else revision.producer,
        "revisions_after_pan": revisions_after_pan,
        "run_id": None if revision is None else revision.run_id,
        "session": None if revision is None else revision.session_id,
        "session_window": window.session_id,
        "shown_x": None
        if shown is None
        else shown.placements[0].polygon[0][0],
        "status": window.assemblies_dock.status.text(),
        "supersedes": None if revision is None else str(revision.supersedes_id),
        "earlier": str(assembly.id),
        "translation_x": None
        if revision is None
        else window.assemblies_dock._poses[
            revision.placements[0].transform_id
        ].translation_x,
        "zoom": canvas.zoom(),
    }
    print(json.dumps(report), flush=True)
    os._exit(0)


main()
"""


def test_edit_placements_is_off_until_checked_and_a_drag_writes_a_revision(
    tmp_path: Path,
) -> None:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", _OFFSCREEN],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["edit_default"] is False
    assert report["checkbox"] is False
    assert report["center_before"] != report["center_after_pan"]
    assert report["revisions_after_pan"] == 0
    assert report["edit_after"] is True
    assert report["old_unchanged"] is True
    assert report["producer"] == "human"
    assert report["class"] == "hypothesis"
    assert report["run_id"] is None
    assert report["operator"] == LOCAL_OPERATOR
    assert report["session"] == report["session_window"]
    assert report["supersedes"] == report["earlier"]
    assert report["translation_x"] == pytest.approx(3.0 + 30.0 / report["zoom"])
    assert report["shown_x"] == pytest.approx(30.0 / report["zoom"])
    assert report["line"].startswith("Rank 1 assembly hypothesis")
    assert "producer machine" in report["line"]
    assert "the page" not in report["line"]
    assert "human assembly hypothesis" in report["status"]
    assert "earlier assembly stays" in report["status"]
    assert "Rank 1 is not the page." in report["status"]
    assert report["docks_visible"] == [True, True, True]
    for label in report["buttons"]:
        assert label in report["button_texts"]
