"""Large-census review speed, and hypothesis rows that fit the list column.

13 824 is the join census of the three-cutting live demo. Selecting a row
or recording a validation decision used to scan that census once per join.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from prw.frames import CoordinateFrame
from prw.identity import hash_value
from prw.joins import JoinHypothesis, RigidTransform
from prw.provenance import (
    AlgorithmRun,
    HypothesisStatus,
    ProvenanceEnvelope,
    Score,
    StatusEvent,
)
from prw.review import (
    LOCAL_OPERATOR,
    DecisionWord,
    ReviewEdge,
    ReviewFragment,
    ReviewJoinRow,
    ReviewSession,
    row_line,
)

_RECORDED = "2026-11-09T00:00:00Z"
_LATER = "2026-11-09T00:00:01Z"
CENSUS = 13824
_CLICK_BUDGET_S = 0.1
_MATERIALIZE_BUDGET_S = 1.0
_ROOT = Path(__file__).resolve().parents[1]


def _session(count: int) -> ReviewSession:
    envelope = ProvenanceEnvelope.create(
        source_hashes=(hash_value(b"large-census"),),
        parameters={"clearance": 0.2},
        algorithm_name="joins",
        algorithm_version="1",
        code_version="test-code",
        decoder_name="tiff",
        decoder_version="1",
    )
    run = AlgorithmRun.create(
        envelope,
        status="completed",
        started_at=_RECORDED,
    )
    fragment_a = uuid.uuid4()
    fragment_b = uuid.uuid4()
    edge_a = uuid.uuid4()
    edge_b = uuid.uuid4()
    frame_a = CoordinateFrame.source_pixels(owner_id=fragment_a)
    frame_b = CoordinateFrame.source_pixels(owner_id=fragment_b)
    transform = RigidTransform.create(
        from_frame=frame_a,
        to_frame=frame_b,
        rotation_radians=0.0,
        translation_x=1.0,
        translation_y=2.0,
        provenance_id=envelope.id,
    )
    polygon = ((0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0))
    chord = ((0.0, 0.0), (10.0, 0.0))
    fragments = (
        ReviewFragment(
            label="1999.137.2",
            fragment_id=fragment_a,
            polygon=polygon,
            epistemic_class="interpretation",
            producer="machine",
        ),
        ReviewFragment(
            label="1999.137.3",
            fragment_id=fragment_b,
            polygon=polygon,
            epistemic_class="interpretation",
            producer="machine",
        ),
    )
    edges = (
        ReviewEdge(
            edge_id=edge_a,
            fragment_id=fragment_a,
            geometry=chord,
            epistemic_class="interpretation",
        ),
        ReviewEdge(
            edge_id=edge_b,
            fragment_id=fragment_b,
            geometry=chord,
            epistemic_class="interpretation",
        ),
    )
    joins: list[JoinHypothesis] = []
    proposed: list[StatusEvent] = []
    for index in range(count):
        join = JoinHypothesis.create(
            run_id=run.id,
            fragment_a_id=fragment_a,
            edge_a_id=edge_a,
            fragment_b_id=fragment_b,
            edge_b_id=edge_b,
            transform_id=transform.id,
            scores=(
                Score(
                    value=-(index + 1),
                    run_id=run.id,
                    channel="physical",
                    hypothesis_type="join",
                ),
            ),
            provenance_id=envelope.id,
        )
        joins.append(join)
        proposed.append(
            StatusEvent(
                id=uuid.uuid4(),
                target_id=join.id,
                status="proposed",
                recorded_at=_RECORDED,
                actor="large-census",
            )
        )
    return ReviewSession(
        fragments=fragments,
        edges=edges,
        joins=tuple(joins),
        transforms=(transform,),
        frames=(frame_a, frame_b),
        run=run,
        proposed=tuple(proposed),
    )


def test_large_census_selection_and_decisions_stay_fast() -> None:
    session = _session(CENSUS)
    started = time.perf_counter()
    rows = session.rows()
    materialize_s = time.perf_counter() - started
    assert materialize_s < _MATERIALIZE_BUDGET_S, materialize_s
    assert len(rows) == CENSUS
    assert [row.rank for row in rows] == list(range(1, CENSUS + 1))
    assert [row.score for row in rows] == [
        float(-(index + 1)) for index in range(CENSUS)
    ]
    assert all(row.status == "proposed" and row.decision is None for row in rows)
    assert {row.epistemic_class for row in rows} == {"hypothesis"}
    assert {row.channel for row in rows} == {"physical"}
    before_ids = tuple(row.join_id for row in rows)
    stored_ids = session.hypothesis_ids()
    assert len(stored_ids) == CENSUS
    picked_indexes = (0, 1, 2, CENSUS // 2, CENSUS - 1)
    started = time.perf_counter()
    picked = [session.row(before_ids[index]) for index in picked_indexes]
    select_s = time.perf_counter() - started
    assert select_s < _CLICK_BUDGET_S, select_s
    assert [row.rank for row in picked] == [index + 1 for index in picked_indexes]
    assert [row.join_id for row in picked] == [
        before_ids[index] for index in picked_indexes
    ]
    with pytest.raises(ValueError, match="No join hypothesis"):
        session.row(uuid.uuid4())

    contents = {join_id: session.content_bytes(join_id) for join_id in before_ids[:3]}
    reject_s = _decide(session, before_ids[0], "reject")
    accept_s = _decide(session, before_ids[1], "accept")
    defer_s = _decide(session, before_ids[2], "defer")
    assert reject_s < _CLICK_BUDGET_S, reject_s
    assert accept_s < _CLICK_BUDGET_S, accept_s
    assert defer_s < _CLICK_BUDGET_S, defer_s
    started = time.perf_counter()
    after = session.rows()
    reread_s = time.perf_counter() - started
    assert reread_s < _CLICK_BUDGET_S, reread_s

    assert tuple(row.join_id for row in after) == before_ids
    assert [row.score for row in after] == [row.score for row in rows]
    assert [row.rank for row in after] == list(range(1, CENSUS + 1))
    assert session.hypothesis_ids() == stored_ids
    assert {row.epistemic_class for row in after} == {"hypothesis"}
    assert after[0].status == "rejected-via-ValidationDecision"
    assert after[0].decision == "reject"
    assert after[1].status == "proposed"
    assert after[1].decision == "accept"
    assert after[2].status == "proposed"
    assert after[2].decision == "defer"
    assert all(row.status == "proposed" and row.decision is None for row in after[3:])
    assert session.row(before_ids[0]).status == "rejected-via-ValidationDecision"
    assert session.row(before_ids[1]).decision == "accept"
    assert session.row(before_ids[2]).decision == "defer"
    for join_id, content in contents.items():
        assert session.content_bytes(join_id) == content
    assert row_line(after[0]).startswith("Rank 1 hypothesis")
    assert "rejected-via-ValidationDecision" in row_line(after[0])
    assert "validation reject" in row_line(after[0])
    assert "hypothesis" in row_line(after[1])
    assert "status proposed" in row_line(after[1])
    assert "validation accept" in row_line(after[1])
    assert "status proposed" in row_line(after[2])
    assert "validation defer" in row_line(after[2])
    assert "physical score" in row_line(after[0])

    follow_s = _decide(session, before_ids[0], "accept")
    assert follow_s < _CLICK_BUDGET_S, follow_s
    followed = session.row(before_ids[0])
    assert followed.status == "rejected-via-ValidationDecision"
    assert followed.decision == "accept"
    assert followed.epistemic_class == "hypothesis"
    assert followed.rank == 1
    assert tuple(row.join_id for row in session.rows()) == before_ids
    sketch = session.placement(before_ids[0])
    assert sketch.epistemic_class == "hypothesis"
    assert sketch.moved_label == "1999.137.2"
    assert sketch.anchor_label == "1999.137.3"


def _decide(
    session: ReviewSession,
    join_id: uuid.UUID,
    decision: DecisionWord,
) -> float:
    started = time.perf_counter()
    session.decide(
        join_id,
        decision,
        actor=LOCAL_OPERATOR,
        decided_at=_LATER,
    )
    return time.perf_counter() - started


def _sample_lines() -> tuple[str, ...]:
    def one(
        rank: int,
        status: HypothesisStatus,
        decision: DecisionWord | None,
        score: float,
    ) -> str:
        return row_line(
            ReviewJoinRow(
                rank=rank,
                join_id=uuid.uuid4(),
                epistemic_class="hypothesis",
                fragment_a_label="1999.137.2",
                fragment_b_label="1999.137.3",
                score=score,
                channel="physical",
                status=status,
                decision=decision,
            )
        )

    return (
        one(10, "proposed", None, -43.14311016192286),
        one(10, "rejected-via-ValidationDecision", "reject", -43.14311016192286),
        one(2, "proposed", "accept", -43.193041191600315),
        one(3, "proposed", "defer", -43.208942599968889),
    )


def test_ranked_join_rows_fit_the_workbench_column() -> None:
    report = _run("layout")
    for name in ("w1280", "w1600"):
        pane = _mapping(report[name])
        assert _int(pane["viewport"]) >= 280, pane
        assert _int(pane["scroll_max"]) == 0, pane
        assert pane["policy_off"] is True
        column = _int(pane["column"])
        assert _int(pane["max_advance"]) <= column, pane
        stored = _strings(pane["stored"])
        display = pane["display"]
        assert isinstance(display, list)
        assert stored == list(_sample_lines())
        assert len(display) == len(stored)
        for original, lines in zip(stored, display, strict=True):
            assert isinstance(lines, list)
            painted = [line for line in lines if isinstance(line, str)]
            assert [line for line in lines] == painted
            words = [word for line in painted for word in line.split()]
            assert original.split() == words
            assert any(
                line.startswith("Rank ") and "hypothesis" in line for line in painted
            )
            assert any("physical score" in line for line in painted)
            for phrase in (
                "status proposed",
                "status rejected-via-ValidationDecision",
                "validation accept",
                "validation reject",
                "validation defer",
            ):
                if phrase in original:
                    assert any(phrase in line for line in painted), (phrase, painted)


def test_workbench_selection_and_decisions_stay_fast_on_the_large_census() -> None:
    report = _run("select")
    assert _int(report["count"]) == CENSUS
    assert report["heading"] == f"Showing 10 of {CENSUS} hypotheses."
    assert _number(report["show_s"]) < _MATERIALIZE_BUDGET_S, report["show_s"]
    selects = _floats(report["select_s"])
    assert selects
    assert max(selects) < _CLICK_BUDGET_S, selects
    for key in ("reject_s", "accept_s", "defer_s"):
        assert _number(report[key]) < _CLICK_BUDGET_S, (key, report[key])
    assert report["order_same"] is True
    assert report["all_hypothesis"] is True
    assert report["rank1_status"] == "rejected-via-ValidationDecision"
    assert report["rank1_decision"] == "reject"
    assert report["rank2_status"] == "proposed"
    assert report["rank2_decision"] == "accept"
    assert report["rank3_status"] == "proposed"
    assert report["rank3_decision"] == "defer"
    assert report["unchanged_status"] == "proposed"
    assert report["unchanged_decision"] is None
    lines = _strings(report["lines"])
    assert len(lines) == 10
    assert lines[0].startswith("Rank 1 hypothesis")
    assert "rejected-via-ValidationDecision" in lines[0]
    assert "validation reject" in lines[0]
    assert "hypothesis" in lines[1]
    assert "status proposed" in lines[1]
    assert "validation accept" in lines[1]
    assert "status proposed" in lines[2]
    assert "validation defer" in lines[2]
    assert all("hypothesis" in line for line in lines)
    assert "Rank 2" in str(report["detail"])
    assert "validation accept" in str(report["detail"])
    assert "hypothesis" in str(report["legend"])


def _run(mode: str) -> dict[str, object]:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, str(Path(__file__)), mode],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=_ROOT,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    loaded = json.loads(completed.stdout)
    if not isinstance(loaded, dict):
        raise AssertionError(completed.stdout)
    return loaded


def _mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise AssertionError(value)
    return value


def _strings(value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise AssertionError(value)
    return value


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AssertionError(value)
    return value


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise AssertionError(value)
    return float(value)


def _floats(value: object) -> list[float]:
    if not isinstance(value, list):
        raise AssertionError(value)
    found: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int | float):
            raise AssertionError(value)
        found.append(float(item))
    return found


def _drive_layout() -> dict[str, object]:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from prw.workbench_qt import WorkbenchWindow

    app = QApplication(["prw-list-layout"])
    lines = _sample_lines()
    panes: dict[str, object] = {}
    for name, width, height in (("w1280", 1280, 800), ("w1600", 1600, 900)):
        window = WorkbenchWindow()
        window.resize(width, height)
        window.show()
        app.processEvents()
        window._fill(lines, ())
        app.processEvents()
        hypotheses = window.hypotheses
        column = hypotheses.text_column_width()
        metrics = hypotheses.fontMetrics()
        display = [list(hypotheses.display_lines(line)) for line in lines]
        advances = [
            max(metrics.horizontalAdvance(part) for part in parts) for parts in display
        ]
        stored = [hypotheses.item(index).text() for index in range(hypotheses.count())]
        panes[name] = {
            "viewport": hypotheses.viewport().width(),
            "column": column,
            "scroll_max": hypotheses.horizontalScrollBar().maximum(),
            "policy_off": (
                hypotheses.horizontalScrollBarPolicy()
                == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            ),
            "max_advance": max(advances),
            "advances": advances,
            "stored": stored,
            "display": display,
        }
        window.close()
    return panes


def _drive_select() -> dict[str, object]:
    from PySide6.QtWidgets import QApplication

    from prw.workbench_qt import WorkbenchWindow

    session = _session(CENSUS)
    app = QApplication(["prw-large-select"])
    window = WorkbenchWindow()
    window.resize(1440, 900)
    window.show()
    app.processEvents()
    started = time.perf_counter()
    window._show_session(session)
    app.processEvents()
    show_s = time.perf_counter() - started
    shown = window._session
    if shown is None:
        raise AssertionError("The workbench dropped the session.")
    before_ids = tuple(row.join_id for row in shown.rows())
    select_s: list[float] = []
    for index in (0, 1, 2, 9, 0):
        started = time.perf_counter()
        window.hypotheses.setCurrentRow(index)
        app.processEvents()
        select_s.append(time.perf_counter() - started)
    window.hypotheses.setCurrentRow(0)
    reject_s = _click(window, "Reject hypothesis")
    window.hypotheses.setCurrentRow(1)
    accept_s = _click(window, "Keep as hypothesis")
    detail_after_keep = window.selection_detail.text()
    legend = window.legend.text()
    window.hypotheses.setCurrentRow(2)
    defer_s = _click(window, "Defer")
    app.processEvents()
    after = shown.rows()
    lines = [
        window.hypotheses.item(index).text()
        for index in range(window.hypotheses.count())
    ]
    return {
        "show_s": show_s,
        "select_s": select_s,
        "reject_s": reject_s,
        "accept_s": accept_s,
        "defer_s": defer_s,
        "count": len(after),
        "heading": window.list_heading.text(),
        "order_same": tuple(row.join_id for row in after) == before_ids,
        "all_hypothesis": all(row.epistemic_class == "hypothesis" for row in after),
        "rank1_status": after[0].status,
        "rank1_decision": after[0].decision,
        "rank2_status": after[1].status,
        "rank2_decision": after[1].decision,
        "rank3_status": after[2].status,
        "rank3_decision": after[2].decision,
        "unchanged_status": after[3].status,
        "unchanged_decision": after[3].decision,
        "lines": lines,
        "detail": detail_after_keep,
        "legend": legend,
    }


def _click(window: object, text: str) -> float:
    from PySide6.QtWidgets import QPushButton, QWidget

    if not isinstance(window, QWidget):
        raise AssertionError(text)
    matches = [
        button for button in window.findChildren(QPushButton) if button.text() == text
    ]
    if len(matches) != 1:
        raise AssertionError(text)
    started = time.perf_counter()
    matches[0].click()
    return time.perf_counter() - started


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "layout":
        payload: dict[str, object] = _drive_layout()
    elif mode == "select":
        payload = _drive_select()
    else:
        raise SystemExit(2)
    print(json.dumps(payload), flush=True)
    sys.stdout.flush()
    os._exit(0)
