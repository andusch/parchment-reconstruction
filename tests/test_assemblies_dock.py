"""Assemblies dock: hidden by default, ranked hypotheses, page frame.

Synthetic fixtures only. Assembly accept, reject, and defer use the
validation log. Rank joins, Reject hypothesis, Keep as hypothesis, and
Defer stay on the joins dock.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from prw.assembly_run import (
    AssemblyRequest,
    ordered_assemblies,
    page_frame_for_request,
    run_assembly,
)
from prw.assembly_search import AssemblySearch
from prw.assembly_view import (
    ASSEMBLY_ACCEPTED,
    ASSEMBLY_DEFERRED,
    ASSEMBLY_REJECTED,
    ASSEMBLY_REMINDER,
    CONTAINED_JOIN_REJECTED,
    PAGE_PRIOR,
    AssemblyRow,
    PageBounds,
    PagePlacement,
    assembly_detail_text,
    assembly_row_text,
    detail_text,
    rows_from_view,
    view_from_rows,
)
from prw.review import LOCAL_OPERATOR
from prw.synthetic_tear import generate_synthetic_leaf
from prw.validation import (
    ACCEPT_BLOCKED,
    AssemblyAcceptanceBlocked,
    validation_log_from_records,
)
from prw.worker.jobs import (
    assembly_request_from_params,
    execute_assemble,
    params_from_assembly,
)
from prw.worker_client import WorkerClient

_RECORDED_CODE = "test-code"


def _row() -> AssemblyRow:
    return AssemblyRow(
        rank=1,
        assembly_id=uuid.uuid4(),
        score=1.5,
        epistemic_class="hypothesis",
        channel="physical",
        hypothesis_type="assembly",
        producer="machine",
        join_ids=(uuid.uuid4(),),
        unplaced_labels=("piece-c",),
        placements=(
            PagePlacement(
                fragment_id=uuid.uuid4(),
                label="piece-a",
                polygon=((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)),
            ),
        ),
    )


def test_rank_1_is_an_assembly_hypothesis_and_not_the_page() -> None:
    row = _row()
    line = row.line()
    assert line.startswith("Rank 1 assembly hypothesis")
    assert "the page" not in line
    assert "producer machine" in line
    assert "physical score" in line
    page = PageBounds(
        min_width_mm=0,
        max_width_mm=1000,
        min_height_mm=0,
        max_height_mm=1000,
    )
    detail = detail_text(row, page)
    assert ASSEMBLY_REMINDER in detail
    assert "page_global_mm" in detail
    assert PAGE_PRIOR in detail
    assert "piece-c" in detail
    assert "Unplaced fragments" in detail
    assert "Contained join hypotheses" in detail
    again = rows_from_view(view_from_rows((row,), page))
    assert again[0].line() == line
    broken = view_from_rows((row,), page)
    broken["rows"][0]["epistemic_class"] = "observed"
    try:
        rows_from_view(broken)
    except ValueError as exc:
        assert "hypothesis" in str(exc)
    else:
        raise AssertionError("an observed assembly row was accepted")


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    generate_synthetic_leaf(
        tmp_path / "benchmarks",
        images_dir=tmp_path / "images",
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=3,
        code_version=_RECORDED_CODE,
    )
    found = sorted((tmp_path / "images").glob("fragment-*.tif"))
    assert len(found) >= 3
    return found[0], found[2]


def _request(paths: tuple[Path, Path]) -> AssemblyRequest:
    return AssemblyRequest(
        images=((paths[0], "piece-a"), (paths[1], "piece-b")),
        refuse_message="A BenchmarkLabel join file is not an assembly-search path.",
        foreground_threshold=1,
        code_version=_RECORDED_CODE,
        pixels_per_mm=10,
        uncertainty=0.1,
        claimed_ppi=None,
        minimum_edge_length_mm=6,
        enclosed_background_treatment=None,
        border_mount_treatment=None,
        n=2,
        translation_tolerance_mm=1,
        rotation_tolerance_radians=1,
        min_width_mm=0,
        max_width_mm=1000,
        min_height_mm=0,
        max_height_mm=1000,
    )


def test_execute_assemble_ranks_hypotheses_in_page_global_mm(tmp_path: Path) -> None:
    request = assembly_request_from_params(
        params_from_assembly(_request(_pair(tmp_path)))
    )
    job = execute_assemble(params_from_assembly(request))
    assert job.event == "result"
    assert job.rows
    assert job.page is not None
    framed = page_frame_for_request(request)
    assert framed is not None
    outcome = run_assembly(request)
    assert isinstance(outcome.search, AssemblySearch)
    ordered = ordered_assemblies(
        outcome.search.assemblies,
        (outcome.search.run,),
        outcome.search.proposed,
    )
    assert tuple(row.assembly_id for row in job.rows) == tuple(
        item.id for item in ordered
    )
    for row in job.rows:
        assert row.line().startswith(f"Rank {row.rank} assembly hypothesis")
        assert "the page" not in row.line()
        assert row.epistemic_class == "hypothesis"
        assert row.channel == "physical"
    assert job.rows[0].placements
    assert all(len(item.polygon) >= 3 for item in job.rows[0].placements)
    detail = detail_text(job.rows[0], job.page)
    assert "page_global_mm" in detail
    assert "Unplaced fragments" in detail
    assert "Contained join hypotheses" in detail


def test_worker_assemble_matches_the_in_process_ids(tmp_path: Path) -> None:
    params = params_from_assembly(_request(_pair(tmp_path)))
    local = execute_assemble(params)
    remote = WorkerClient().run_assemble(params)
    assert remote.event == "result"
    assert remote.assembly_ids() == local.assembly_ids()
    assert tuple(row.line() for row in remote.rows) == tuple(
        row.line() for row in local.rows
    )
    remote_log = validation_log_from_records(remote.records)
    local_log = validation_log_from_records(local.records)
    assert remote_log.current_status(remote.rows[0].assembly_id) == (
        local_log.current_status(local.rows[0].assembly_id)
    )
    accepted = remote_log.decide(
        remote.rows[0].assembly_id,
        "accept",
        actor=LOCAL_OPERATOR,
        decided_at="2020-01-02T00:00:00Z",
    )
    assert accepted.decision.actor == LOCAL_OPERATOR
    assert accepted.epistemic_class == "hypothesis"


_OFFSCREEN = r"""
import json
import os
import sys
import threading
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from prw.synthetic_tear import generate_synthetic_leaf
from prw.workbench_qt import WorkbenchWindow


def lines(dock):
    return [dock.hypotheses.item(i).text() for i in range(dock.hypotheses.count())]


root = Path(sys.argv[1])
generate_synthetic_leaf(
    root / "benchmarks",
    images_dir=root / "images",
    missing_fragment_percentage=0,
    edge_erosion=0,
    rotation=0,
    lighting_variation=0,
    random_seed=3,
    code_version="test-code",
)
found = sorted((root / "images").glob("fragment-*.tif"))
app = QApplication(["prw-assemblies-dock"])
window = WorkbenchWindow()
window.add_pool_image("piece-a", found[0])
window.add_pool_image("piece-b", found[2])
window.set_parameters(
    foreground_threshold=1,
    pixels_per_mm=10,
    uncertainty=0.1,
    minimum_edge_length_mm=6,
    code_version="test-code",
)
window.show()
app.processEvents()
visible_before = window.assemblies_dock.isVisible()
window.assemblies_dock.set_search(
    pixels_per_mm=10,
    uncertainty=0.1,
    min_width_mm=0,
    max_width_mm=1000,
    min_height_mm=0,
    max_height_mm=1000,
    n=2,
)
listed = False
for action in window.menuBar().actions():
    menu = action.menu()
    if menu is not None and menu.title().replace("&", "") == "View":
        listed = any(item.text() == "Assemblies" for item in menu.actions())
window.assemblies_dock.toggleViewAction().trigger()
loop = QEventLoop()
window.assemblies_dock.settled.connect(loop.quit)
QTimer.singleShot(120000, loop.quit)
window.assemblies_dock.search()
loop.exec()
page = window.canvas.page_frame()
window.canvas.home_view()
app.processEvents()
before = window.canvas.grab().toImage()
window.canvas.set_layer_visible("assemblies", False)
app.processEvents()
after = window.canvas.grab().toImage()
changed = 0
for y_coord in range(min(before.height(), after.height())):
    for x_coord in range(min(before.width(), after.width())):
        if before.pixel(x_coord, y_coord) != after.pixel(x_coord, y_coord):
            changed += 1
buttons = sorted(button.text() for button in window.findChildren(QPushButton))
shown = lines(window.assemblies_dock)
report = {
    "buttons": buttons,
    "changed": changed,
    "detail": window.assemblies_dock.detail.text(),
    "docks_visible": [
        window.fragments_dock.isVisible(),
        window.joins_dock.isVisible(),
        window.inspector_dock.isVisible(),
    ],
    "frame": None if page is None else page.frame,
    "heading": window.assemblies_dock.list_heading.text(),
    "lines": shown,
    "listed": listed,
    "placements": 0 if page is None else len(page.placements),
    "prior": window.assemblies_dock.prior.text(),
    "reminder": window.assemblies_dock.reminder.text(),
    "status": window.assemblies_dock.status.text(),
    "thread_id": window.assemblies_dock.last_thread_id,
    "ui_thread_id": threading.get_ident(),
    "visible_after": window.assemblies_dock.isVisible(),
    "visible_before": visible_before,
    "window_reminder": window.hypothesis_label.text(),
    "window_status": window.status_label.text(),
}
print(json.dumps(report), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def test_assemblies_dock_is_hidden_and_draws_page_global_mm(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", _OFFSCREEN, str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["visible_before"] is False
    assert report["listed"] is True
    assert report["visible_after"] is True
    assert report["docks_visible"] == [True, True, True]
    assert report["window_status"] == "Add images, then rank joins."
    assert report["window_reminder"] == (
        "Every join is a hypothesis. Rank 1 is not a mate."
    )
    for label in (
        "Rank joins",
        "Reject hypothesis",
        "Keep as hypothesis",
        "Defer",
        "Search assemblies",
        "Accept assembly hypothesis",
        "Reject assembly hypothesis",
        "Defer assembly hypothesis",
        "Reject contained join hypothesis",
    ):
        assert label in report["buttons"]
    detail = report["detail"]
    assert "Status proposed." in detail or "Status contested." in detail
    assert report["reminder"] == "Assembly hypothesis. Rank 1 is not the page."
    assert report["prior"] == "prior, not a historical page size"
    assert report["status"] == "Ranked assembly hypotheses."
    lines = report["lines"]
    assert isinstance(lines, list) and lines
    assert lines[0].startswith("Rank 1 assembly hypothesis")
    assert all("assembly hypothesis" in line for line in lines)
    assert all("the page" not in line for line in lines)
    assert report["frame"] == "page_global_mm"
    assert report["placements"] >= 1
    assert "page_global_mm" in report["detail"]
    assert "Unplaced fragments" in report["detail"]
    assert "Contained join hypotheses" in report["detail"]
    assert report["heading"].startswith("Showing ")
    assert report["thread_id"] not in (0, report["ui_thread_id"])
    assert report["changed"] > 0


def test_an_undecided_proposed_row_keeps_the_search_line() -> None:
    row = _row()
    assert assembly_row_text(row, status="proposed", decision=None) == row.line()
    assert "the page" not in assembly_row_text(row, status="proposed", decision=None)
    contested = assembly_row_text(row, status="contested", decision="accept")
    assert contested.startswith("Rank 1 assembly hypothesis")
    assert "status contested" in contested
    assert "validation accept" in contested
    assert "the page" not in contested
    page = PageBounds(
        min_width_mm=0,
        max_width_mm=10,
        min_height_mm=0,
        max_height_mm=10,
    )
    detail = assembly_detail_text(row, page, status="contested", decision=None)
    assert "Status contested." in detail
    assert "page_global_mm" in detail
    try:
        assembly_row_text(row, status="proposed", decision="mate")
    except ValueError as exc:
        assert "accept, reject, or defer" in str(exc)
    else:
        raise AssertionError("a decision word outside the vocabulary was accepted")


def test_accept_is_blocked_after_the_search_join_is_rejected(tmp_path: Path) -> None:
    job = execute_assemble(params_from_assembly(_request(_pair(tmp_path))))
    assert job.event == "result" and job.rows
    row = job.rows[0]
    assert row.join_ids
    log = validation_log_from_records(job.records)
    targets = (row.assembly_id, *row.join_ids)
    before = {item: log.content_bytes(item) for item in targets}
    accepted = log.decide(
        row.assembly_id,
        "accept",
        actor=LOCAL_OPERATOR,
        decided_at="2020-01-02T00:00:00Z",
    )
    assert accepted.decision.decision == "accept"
    assert accepted.decision.actor == LOCAL_OPERATOR
    assert accepted.status_events == ()
    assert log.current_status(row.assembly_id) == "proposed"
    assert log.epistemic_class(row.assembly_id) == "hypothesis"
    join_id = row.join_ids[0]
    rejected = log.decide(
        join_id,
        "reject",
        actor=LOCAL_OPERATOR,
        decided_at="2020-01-02T00:00:01Z",
    )
    assert rejected.epistemic_class == "hypothesis"
    assert any(
        event.status == "contested" and event.target_id == row.assembly_id
        for event in rejected.status_events
    )
    for other in job.rows:
        if join_id in other.join_ids:
            assert log.current_status(other.assembly_id) == "contested"
            assert log.epistemic_class(other.assembly_id) == "hypothesis"
    assert log.epistemic_class(join_id) == "hypothesis"
    try:
        log.decide(
            row.assembly_id,
            "accept",
            actor=LOCAL_OPERATOR,
            decided_at="2020-01-02T00:00:02Z",
        )
    except AssemblyAcceptanceBlocked as exc:
        assert str(exc) == ACCEPT_BLOCKED
    else:
        raise AssertionError("accept should be blocked")
    assert [item.decision for item in log.decisions()] == ["accept", "reject"]
    assert len({item.id for item in log.decisions()}) == 2
    for item, payload in before.items():
        assert log.content_bytes(item) == payload


_DECISIONS = r"""
import json
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from prw.synthetic_tear import generate_synthetic_leaf
from prw.workbench_qt import WorkbenchWindow


def lines(dock):
    return [dock.hypotheses.item(i).text() for i in range(dock.hypotheses.count())]


def click(window, text):
    matches = [
        button
        for button in window.findChildren(QPushButton)
        if button.text() == text
    ]
    if len(matches) != 1:
        raise SystemExit(f"expected one button {text!r}, found {len(matches)}")
    matches[0].click()


def hypothesis_ids(log):
    found = []
    for event in log.status_events():
        if event.target_id not in found:
            found.append(event.target_id)
    return found


def payloads(log):
    return {str(item): log.content_bytes(item).hex() for item in hypothesis_ids(log)}


root = Path(sys.argv[1])
generate_synthetic_leaf(
    root / "benchmarks",
    images_dir=root / "images",
    missing_fragment_percentage=0,
    edge_erosion=0,
    rotation=0,
    lighting_variation=0,
    random_seed=3,
    code_version="test-code",
)
found = sorted((root / "images").glob("fragment-*.tif"))
app = QApplication(["prw-assembly-decisions"])
window = WorkbenchWindow()
window.add_pool_image("piece-a", found[0])
window.add_pool_image("piece-b", found[2])
window.set_parameters(
    foreground_threshold=1,
    pixels_per_mm=10,
    uncertainty=0.1,
    minimum_edge_length_mm=6,
    code_version="test-code",
)
window.show()
app.processEvents()
visible_before = window.assemblies_dock.isVisible()
window.assemblies_dock.set_search(
    pixels_per_mm=10,
    uncertainty=0.1,
    min_width_mm=0,
    max_width_mm=1000,
    min_height_mm=0,
    max_height_mm=1000,
    n=2,
)
window.assemblies_dock.toggleViewAction().trigger()
loop = QEventLoop()
window.assemblies_dock.settled.connect(loop.quit)
QTimer.singleShot(120000, loop.quit)
window.assemblies_dock.search()
loop.exec()
dock = window.assemblies_dock
log = dock.validation_log()
if log is None:
    raise SystemExit("the search did not build a validation log")
before = payloads(log)
click(window, "Accept assembly hypothesis")
after_accept = lines(dock)
accept_status = dock.status.text()
accept_count = len(log.decisions())
accept_actor = log.decisions()[-1].actor
accept_class = log.epistemic_class(log.decisions()[-1].target_hypothesis_id)
click(window, "Reject contained join hypothesis")
after_reject_join = lines(dock)
join_status = dock.status.text()
join_detail = dock.detail.text()
join_count = len(log.decisions())
contested_ids = [
    str(item)
    for item in hypothesis_ids(log)
    if log.current_status(item) == "contested"
]
if dock.hypotheses.count() < 2:
    raise SystemExit("expected two assembly hypotheses")
click(window, "Accept assembly hypothesis")
blocked_status = dock.status.text()
blocked_count = len(log.decisions())
blocked_bytes = payloads(log)
dock.hypotheses.setCurrentRow(1)
click(window, "Defer assembly hypothesis")
defer_status = dock.status.text()
defer_line = lines(dock)[1]
click(window, "Reject assembly hypothesis")
reject_status = dock.status.text()
reject_line = lines(dock)[1]
rank1_after = lines(dock)[0]
report = {
    "accept_actor": accept_actor,
    "accept_class": accept_class,
    "accept_count": accept_count,
    "accept_line": after_accept[0],
    "accept_status": accept_status,
    "blocked_bytes": blocked_bytes,
    "blocked_count": blocked_count,
    "blocked_status": blocked_status,
    "before": before,
    "buttons": sorted(button.text() for button in window.findChildren(QPushButton)),
    "contested_ids": contested_ids,
    "decision_count": len(log.decisions()),
    "defer_line": defer_line,
    "defer_status": defer_status,
    "join_count": join_count,
    "join_detail": join_detail,
    "join_line": after_reject_join[0],
    "join_status": join_status,
    "rank1_after": rank1_after,
    "reject_line": reject_line,
    "reject_status": reject_status,
    "visible_before": visible_before,
    "window_reminder": window.hypothesis_label.text(),
    "window_status": window.status_label.text(),
}
print(json.dumps(report), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def test_assembly_decisions_show_contested_and_block_accept(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", _DECISIONS, str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["visible_before"] is False
    assert report["window_status"] == "Add images, then rank joins."
    assert report["window_reminder"] == (
        "Every join is a hypothesis. Rank 1 is not a mate."
    )
    for label in (
        "Rank joins",
        "Reject hypothesis",
        "Keep as hypothesis",
        "Defer",
    ):
        assert label in report["buttons"]
    assert report["accept_status"] == ASSEMBLY_ACCEPTED
    assert report["accept_actor"] == LOCAL_OPERATOR
    assert report["accept_class"] == "hypothesis"
    assert report["accept_count"] == 1
    assert report["accept_line"].startswith("Rank 1 assembly hypothesis")
    assert "validation accept" in report["accept_line"]
    assert "status proposed" in report["accept_line"]
    assert "the page" not in report["accept_line"]
    assert report["join_status"] == CONTAINED_JOIN_REJECTED
    assert "contested" in report["join_status"]
    assert "status contested" in report["join_line"]
    assert "Status contested." in report["join_detail"]
    assert report["contested_ids"]
    assert report["join_count"] == 2
    assert report["blocked_status"] == ACCEPT_BLOCKED
    assert report["blocked_count"] == 2
    assert report["blocked_bytes"] == report["before"]
    assert report["defer_status"] == ASSEMBLY_DEFERRED
    assert "validation defer" in report["defer_line"]
    assert report["reject_status"] == ASSEMBLY_REJECTED
    assert "rejected-via-ValidationDecision" in report["reject_line"]
    assert "status contested" in report["rank1_after"]
    assert report["decision_count"] == 4
    assert "the page" not in report["rank1_after"]
    assert "the page" not in report["reject_line"]
