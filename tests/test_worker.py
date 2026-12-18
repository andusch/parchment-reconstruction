"""Worker process: protocol, rank parity, cancel, and hard kill.

Synthetic fixtures only. The default workbench executor stays ``thread``.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import pytest

from prw.outlines import Fragment
from prw.provenance import AlgorithmRun
from prw.review import (
    PoolImage,
    RankCancelled,
    RankRequest,
    ReviewSession,
    load_ranked_joins,
)
from prw.synthetic_tear import generate_synthetic_leaf
from prw.ui.qt_exit import install_hard_exit
from prw.worker.protocol import (
    WORKER_TERMINATED,
    ProtocolError,
    dumps,
    loads,
    stderr_is_ids_and_hashes,
    stderr_line,
)
from prw.worker_client import WorkerClient, worker_command

_RECORDED = "2026-11-09T00:00:00Z"

_IMPORT_PROBE = """
import json
import sys

import prw.worker.__main__
import prw.worker.jobs
import prw.worker_client

banned = sorted(
    name
    for name in sys.modules
    if name == "PySide6"
    or name.startswith("PySide6.")
    or name == "kraken"
    or name.startswith("kraken.")
    or name == "torch"
    or name.startswith("torch.")
)
print(json.dumps(banned))
"""

_PROCESS_RANK = """
import json
import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from prw.synthetic_tear import generate_synthetic_leaf
from prw.workbench_qt import WorkbenchWindow


def lines(window: WorkbenchWindow) -> list[str]:
    return [
        window.hypotheses.item(index).text()
        for index in range(window.hypotheses.count())
    ]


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
app = QApplication(["prw-workbench-worker"])
window = WorkbenchWindow(executor="process")
window.set_parameters(
    foreground_threshold=1,
    pixels_per_mm=10,
    uncertainty=0.1,
    minimum_edge_length_mm=0,
    code_version="test-code",
)
window.add_pool_image("piece-a", found[0])
window.add_pool_image("piece-b", found[2])
window.show()
loop = QEventLoop()
window.settled.connect(loop.quit)
QTimer.singleShot(60000, loop.quit)
window.rank()
loop.exec()
buttons = sorted(
    button.text() for button in window.findChildren(QPushButton)
)
report = {
    "buttons": buttons,
    "lines": lines(window),
    "reminder": window.hypothesis_label.text(),
    "status": window.status_label.text(),
    "thread_id": window.last_load_thread_id,
    "ui_thread_id": threading.get_ident(),
}
print(json.dumps(report), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def _request(paths: tuple[Path, Path]) -> RankRequest:
    return RankRequest(
        images=(
            PoolImage(label="piece-a", path=paths[0]),
            PoolImage(label="piece-b", path=paths[1]),
        ),
        foreground_threshold=1,
        pixels_per_mm=10,
        uncertainty=0.1,
        minimum_edge_length_mm=0,
        code_version="test-code",
        recorded_at=_RECORDED,
    )


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    generate_synthetic_leaf(
        tmp_path / "benchmarks",
        images_dir=tmp_path / "images",
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=3,
        code_version="test-code",
    )
    found = sorted((tmp_path / "images").glob("fragment-*.tif"))
    assert len(found) >= 3
    return found[0], found[2]


def test_windows_hard_exit_replaces_os_exit_only_on_windows() -> None:
    original = os._exit
    install_hard_exit()
    if os.name == "nt":
        assert os._exit is not original
    else:
        assert os._exit is original


def test_protocol_round_trip_is_canonical() -> None:
    job_id = str(uuid.uuid4())
    message = {
        "id": job_id,
        "job": "rank",
        "params": {"code_version": "0.0.0"},
        "v": 1,
    }
    line = dumps(message)
    assert loads(line) == message
    assert loads(dumps({"cancel": job_id})) == {"cancel": job_id}
    assert loads(dumps(message) + "\r\n") == message
    with pytest.raises(ProtocolError):
        loads('{"v": 1, "id": "x"}')
    assert stderr_line(job_id) == job_id
    digest = "sha256:" + "ab" * 32
    assert stderr_is_ids_and_hashes(f"{job_id}\n{job_id} {digest}\n")
    assert stderr_is_ids_and_hashes("not a job id\n") is False


def test_cancel_between_stages_keeps_partial_rows(tmp_path: Path) -> None:
    request = _request(_pair(tmp_path))
    calls = {"n": 0}

    def should_cancel() -> bool:
        calls["n"] += 1
        return calls["n"] >= 2

    outcome = load_ranked_joins(request, should_cancel=should_cancel)
    assert isinstance(outcome, RankCancelled)
    assert outcome.stage == "scale"
    assert outcome.run.status == "cancelled"
    assert outcome.run.attempt_id is not None
    assert outcome.run.join_ids == ()
    assert outcome.run in outcome.records
    assert any(isinstance(item, Fragment) for item in outcome.records)
    blob = json.loads(outcome.run.provenance.parameter_blob)
    assert blob["job"] == "rank"
    assert "reason" not in blob


def test_unstopped_rank_matches_the_plain_call(tmp_path: Path) -> None:
    request = _request(_pair(tmp_path))
    plain = load_ranked_joins(request)
    watched = load_ranked_joins(
        request, should_cancel=lambda: False, on_stage=lambda _stage: None
    )
    assert isinstance(plain, ReviewSession)
    assert isinstance(watched, ReviewSession)
    assert watched.hypothesis_ids() == plain.hypothesis_ids()


def test_worker_process_rank_matches_in_process_join_ids(tmp_path: Path) -> None:
    request = _request(_pair(tmp_path))
    plain = load_ranked_joins(request)
    assert isinstance(plain, ReviewSession)
    result = WorkerClient().run_rank(request, timeout=60)
    assert result.event == "result"
    assert result.session is not None
    assert result.join_ids() == plain.hypothesis_ids()
    assert result.session.hypothesis_ids() == plain.hypothesis_ids()
    assert stderr_is_ids_and_hashes(result.stderr)
    assert result.stderr != ""


def test_worker_cancel_keeps_partial_rows(tmp_path: Path) -> None:
    request = _request(_pair(tmp_path))
    result = WorkerClient().run_rank(request, cancel_on_stage="scale", timeout=60)
    assert result.event == "cancelled"
    assert result.stage == "scale"
    assert result.run is not None
    assert result.run.status == "cancelled"
    assert any(isinstance(item, Fragment) for item in result.records)
    assert isinstance(result.run, AlgorithmRun)
    assert stderr_is_ids_and_hashes(result.stderr)


def test_hard_kill_records_worker_terminated(tmp_path: Path) -> None:
    request = _request(_pair(tmp_path))
    result = WorkerClient(grace_period=0).run_rank(
        request, kill_on_stage="segment", timeout=60
    )
    assert result.event == "failure"
    assert result.reason == WORKER_TERMINATED
    assert result.run is not None
    assert result.run.status == "failed"
    assert result.run.attempt_id is not None
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["reason"] == "worker_terminated"
    assert stderr_is_ids_and_hashes(result.stderr)


def test_deadline_kills_the_child(tmp_path: Path) -> None:
    request = _request(_pair(tmp_path))
    result = WorkerClient().run_rank(request, timeout=0)
    assert result.event == "failure"
    assert result.reason == WORKER_TERMINATED
    assert result.run is not None
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["reason"] == "worker_terminated"


def test_one_job_at_a_time(tmp_path: Path) -> None:
    image = tmp_path / "blocked.tif"
    image.write_bytes(b"not-a-tiff")
    first = str(uuid.uuid4())
    second = str(uuid.uuid4())
    params = {
        "code_version": "test-code",
        "foreground_threshold": 1,
        "images": [{"label": "piece-a", "path": str(image)}],
        "minimum_edge_length_mm": 0.0,
        "recorded_at": _RECORDED,
    }
    process = subprocess.Popen(
        worker_command(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    try:
        assert process.stdin is not None
        assert process.stdout is not None
        process.stdin.write(
            dumps({"id": first, "job": "rank", "params": params, "v": 1}) + "\n"
        )
        process.stdin.write(
            dumps({"id": second, "job": "rank", "params": params, "v": 1}) + "\n"
        )
        process.stdin.flush()
        incoming: queue.Queue[str] = queue.Queue()

        def _read_stdout() -> None:
            assert process.stdout is not None
            while True:
                line = process.stdout.readline()
                if line == "":
                    incoming.put("")
                    return
                incoming.put(line)

        threading.Thread(target=_read_stdout, daemon=True).start()
        seen: list[dict[str, object]] = []
        for _ in range(8):
            try:
                line = incoming.get(timeout=10)
            except queue.Empty:
                break
            if line == "":
                break
            seen.append(loads(line))
            if any(item.get("reason") == "one job at a time" for item in seen):
                break
        assert any(
            item.get("id") == second and item.get("reason") == "one job at a time"
            for item in seen
        ), seen
    finally:
        process.kill()
        process.wait(timeout=2)


def test_worker_imports_no_pyside_kraken_or_torch() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", _IMPORT_PROBE],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == []


def test_process_executor_ranks_off_the_ui_thread(tmp_path: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-c", _PROCESS_RANK, str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["status"] == "Ranked hypotheses."
    assert report["reminder"] == "Every join is a hypothesis. Rank 1 is not a mate."
    assert report["lines"]
    assert report["lines"][0].startswith("Rank 1 hypothesis")
    assert "Reject hypothesis" in report["buttons"]
    assert "Keep as hypothesis" in report["buttons"]
    assert "Defer" in report["buttons"]
    assert report["thread_id"] not in {0, report["ui_thread_id"]}
