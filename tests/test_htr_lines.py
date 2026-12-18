"""Supplied-line crops and greek_line_htr version 1 on those crops.

The predictor is a stub. No weight file is downloaded. The source image
is a synthetic fixture.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from prw.cli import _print_line_htr
from prw.fixture_tiff import write_fixture_tiff
from prw.htr_lines import (
    LineHtrBatch,
    LineHtrCancelled,
    LineHtrFailed,
    LineHtrRequest,
    SuppliedLine,
    recognize_lines,
)
from prw.identity import hash_value
from prw.model_cache import (
    LABEL_NOT_PINNED,
    PINNED_SHA256,
    cache_status,
    resolve_cache_dir,
)
from prw.readings_view import READING_NOTE, UNRANKED
from prw.recognize import ALGORITHM_NAME, ALGORITHM_VERSION, recognition_parameters
from prw.review import ValidationDecision
from prw.worker.jobs import execute_recognize
from prw.worker.protocol import dumps, loads
from prw.worker_client import worker_command

_RECORDED = "2026-11-09T00:00:00Z"
_V1_KEYS = {
    "bidi_reordering",
    "language",
    "line_input",
    "minimum_runtime_version",
    "model_file",
    "num_line_workers",
    "padding",
    "runtime",
    "runtime_version",
    "scored",
    "script",
    "segmentation",
    "temperature",
    "text_direction",
    "unicode_normalization",
}


def _image() -> bytes:
    width = 12
    height = 8
    samples = bytearray(width * height)
    for y_coord in range(1, 7):
        for x_coord in range(1, 11):
            samples[y_coord * width + x_coord] = 255
    return write_fixture_tiff(width, height, bytes(samples))


def _lines() -> tuple[SuppliedLine, ...]:
    return (
        SuppliedLine(
            baseline=((2.0, 3.0), (6.0, 3.0)),
            region=((2.0, 2.0), (6.0, 2.0), (6.0, 4.0), (2.0, 4.0)),
        ),
        SuppliedLine(
            baseline=((6.0, 3.0), (10.0, 3.0)),
            region=((6.0, 2.0), (10.0, 2.0), (10.0, 4.0), (6.0, 4.0)),
        ),
    )


def _request(tmp_path: Path, presented: bytes | None = None) -> LineHtrRequest:
    weights = tmp_path / "medium.safetensors"
    weights.write_bytes(b"weights-for-the-test")
    return LineHtrRequest(
        presented=_image() if presented is None else presented,
        label="shelf-4",
        lines=_lines(),
        foreground_threshold=1,
        pixels_per_mm=4.0,
        uncertainty=0.2,
        operator_id="local-operator",
        session_id="session-1",
        weight_bytes=weights.read_bytes(),
        model_path=weights,
        code_version="test-code",
        runtime_version="7.1.1",
        recorded_at=_RECORDED,
        derivative_dir=tmp_path / "derivatives",
    )


def _predict(seen: list[bytes]):
    def predict(presented: bytes, model_path: Path) -> str:
        seen.append(presented)
        assert model_path.name == "medium.safetensors"
        return "\u0391\u0301\u03c2"

    return predict


def test_v1_parameter_keys_are_unchanged() -> None:
    blob = recognition_parameters("Grek", "grc", "7.1.1")
    assert set(blob) == _V1_KEYS
    assert "segmenter_version" not in blob
    assert "random_seed" not in blob


def test_crop_is_a_derivative_and_the_reading_is_a_machine_interpretation(
    tmp_path: Path,
) -> None:
    presented = _image()
    source_before = presented
    seen: list[bytes] = []
    result = recognize_lines(_request(tmp_path, presented), _predict(seen))
    assert isinstance(result, LineHtrBatch)
    assert source_before == _image()
    assert result.model_label == LABEL_NOT_PINNED
    assert len(result.order.order_alternatives) == 1
    assert result.order.order_alternatives[0] == tuple(line.id for line in result.lines)
    assert result.order.producer == "human"
    assert result.order.epistemic_class == "interpretation"
    assert len(result.readings) == 2
    assert len(seen) == 2
    for item, crop in zip(result.readings, seen, strict=True):
        assert item.line.producer == "human"
        assert item.line.epistemic_class == "interpretation"
        assert item.line.frame_id == result.frame.id
        assert result.frame.kind == "fragment_local_mm"
        assert item.reading.producer == "machine"
        assert item.reading.epistemic_class == "interpretation"
        assert item.reading.text_line_id == item.line.id
        assert item.reading.text == "\u0386\u03c2"
        assert item.derivative.source_hash == hash_value(presented)
        assert item.derivative.output_hash == hash_value(crop)
        assert item.derivative.output_hash != item.derivative.source_hash
        assert item.derivative.model_hash == "absent"
        assert item.derivative.path.read_bytes() == crop
        assert item.derivative.path != Path("unused")
        parameters = json.loads(item.derivative.parameter_blob)
        assert parameters["segmenter_version"] == "none"
        assert parameters["runtime_version"] == "7.1.1"
        assert "random_seed" not in parameters
        envelope = json.loads(item.run.provenance.parameter_blob)
        assert set(envelope) == _V1_KEYS | {"segmenter_version"}
        assert envelope["segmenter_version"] == "none"
        for key in _V1_KEYS:
            assert envelope[key] == recognition_parameters("Grek", "grc", "7.1.1")[key]
        assert item.run.provenance.algorithm_name == ALGORITHM_NAME
        assert item.run.provenance.algorithm_version == ALGORITHM_VERSION
        assert item.run.provenance.random_seed is None
        assert item.run.provenance.model_hash == hash_value(b"weights-for-the-test")
        assert item.run.line_ids == ()
        assert all(
            grapheme.text_status == "ocr_inferred" for grapheme in item.graphemes
        )
        assert all(grapheme.producer == "machine" for grapheme in item.graphemes)
        assert "scores" not in item.reading.content_mapping()
        before = item.reading.content_bytes()
        decision = ValidationDecision(
            id=uuid.uuid4(),
            target_hypothesis_id=item.reading.id,
            actor="local-operator",
            decided_at=_RECORDED,
            decision="accept",
        )
        assert decision.decision == "accept"
        assert item.reading.epistemic_class == "interpretation"
        assert item.reading.producer == "machine"
        assert item.reading.content_bytes() == before
        assert all(
            grapheme.text_status == "ocr_inferred" for grapheme in item.graphemes
        )


def test_the_same_inputs_keep_the_same_reading_id(tmp_path: Path) -> None:
    presented = _image()
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = recognize_lines(
        _request(tmp_path / "a", presented), lambda _presented, _path: "\u03b1"
    )
    second = recognize_lines(
        _request(tmp_path / "b", presented), lambda _presented, _path: "\u03b1"
    )
    assert isinstance(first, LineHtrBatch)
    assert isinstance(second, LineHtrBatch)
    assert [item.reading.id for item in first.readings] == [
        item.reading.id for item in second.readings
    ]
    assert [item.derivative.output_hash for item in first.readings] == [
        item.derivative.output_hash for item in second.readings
    ]


def test_a_region_outside_the_image_is_refused(tmp_path: Path) -> None:
    request = _request(tmp_path)
    outside = LineHtrRequest(
        presented=request.presented,
        label=request.label,
        lines=(
            SuppliedLine(
                baseline=((0.0, 0.0), (20.0, 0.0)),
                region=((0.0, 0.0), (20.0, 0.0), (20.0, 2.0), (0.0, 2.0)),
            ),
        ),
        foreground_threshold=request.foreground_threshold,
        pixels_per_mm=request.pixels_per_mm,
        uncertainty=request.uncertainty,
        operator_id=request.operator_id,
        session_id=request.session_id,
        weight_bytes=request.weight_bytes,
        model_path=request.model_path,
        code_version=request.code_version,
        runtime_version=request.runtime_version,
        recorded_at=request.recorded_at,
        derivative_dir=request.derivative_dir,
    )
    with pytest.raises(ValueError, match="outside the source image"):
        recognize_lines(outside, lambda _presented, _path: "\u03b1")


def test_cancel_before_prediction_writes_no_derivative(tmp_path: Path) -> None:
    request = _request(tmp_path)
    result = recognize_lines(
        request, lambda _presented, _path: "\u03b1", should_cancel=lambda: True
    )
    assert isinstance(result, LineHtrCancelled)
    assert result.stage == "crop"
    assert result.readings == ()
    assert not request.derivative_dir.exists()


def test_a_later_predictor_error_keeps_the_earlier_reading(tmp_path: Path) -> None:
    request = _request(tmp_path)
    calls = {"count": 0}

    def predict(presented: bytes, _path: Path) -> str:
        calls["count"] += 1
        if calls["count"] == 1:
            assert presented.startswith(b"II")
            return "line-text"
        raise RuntimeError("stub stopped")

    result = recognize_lines(request, predict)
    assert isinstance(result, LineHtrFailed)
    assert result.run.status == "failed"
    assert result.run.reading_ids == ()
    assert result.run.attempt_id is not None
    assert result.detail == "RuntimeError: stub stopped"
    assert len(result.readings) == 1
    assert result.readings[0].reading.producer == "machine"
    assert result.readings[0].reading.text == "line-text"
    assert len(list(request.derivative_dir.glob("*.tif"))) == 2
    assert request.presented == _image()


def test_modules_do_not_fetch_weights() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "prw"
    for name in ("htr_lines.py", "text_lines.py", "recognize.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "model_fetch" not in source
        assert "urllib" not in source
        assert "zenodo.org" not in source
        assert "huggingface" not in source


def test_worker_job_matches_the_in_process_reading(tmp_path: Path) -> None:
    image = tmp_path / "fragment.tif"
    payload = _image()
    image.write_bytes(payload)
    weights = tmp_path / "medium.safetensors"
    weights.write_bytes(b"weights-for-the-test")
    derivatives = tmp_path / "derivatives"
    params = {
        "code_version": "test-code",
        "derivative_dir": str(derivatives),
        "foreground_threshold": 1,
        "geometry": {
            "lines": [
                {
                    "baseline": [[2, 3], [6, 3]],
                    "region": [[2, 2], [6, 2], [6, 4], [2, 4]],
                }
            ]
        },
        "label": "shelf-4",
        "language": "grc",
        "model": str(weights),
        "operator_id": "local-operator",
        "path": str(image),
        "pixels_per_mm": 4.0,
        "recorded_at": _RECORDED,
        "script": "Grek",
        "session_id": "session-1",
        "uncertainty": 0.2,
    }
    direct = recognize_lines(
        LineHtrRequest(
            presented=payload,
            label="shelf-4",
            lines=(
                SuppliedLine(
                    baseline=((2.0, 3.0), (6.0, 3.0)),
                    region=((2.0, 2.0), (6.0, 2.0), (6.0, 4.0), (2.0, 4.0)),
                ),
            ),
            foreground_threshold=1,
            pixels_per_mm=4.0,
            uncertainty=0.2,
            operator_id="local-operator",
            session_id="session-1",
            weight_bytes=weights.read_bytes(),
            model_path=weights,
            code_version="test-code",
            runtime_version="7.1.1",
            recorded_at=_RECORDED,
            derivative_dir=tmp_path / "direct",
        ),
        lambda _presented, _path: "line-text",
    )
    job = execute_recognize(
        params,
        predict=lambda _presented, _path: "line-text",
        runtime_version="7.1.1",
    )
    assert isinstance(direct, LineHtrBatch)
    assert job.event == "result"
    assert job.view is not None
    assert job.view["banner"] == READING_NOTE
    assert job.view["ranking"] == UNRANKED
    assert job.view["model_label"] == LABEL_NOT_PINNED
    assert image.read_bytes() == payload
    assert job.run is not None
    assert job.run.reading_ids == (direct.readings[0].reading.id,)
    assert job.view["derivatives"][0]["output_hash"] == (
        direct.readings[0].derivative.output_hash
    )
    assert job.view["derivatives"][0]["source_hash"] == hash_value(payload)


def test_worker_process_accepts_the_recognize_job(tmp_path: Path) -> None:
    message = dumps(
        {
            "id": "00000000-0000-4000-8000-000000000001",
            "job": "recognize",
            "params": {},
            "v": 1,
        }
    )
    completed = subprocess.run(
        worker_command(),
        input=message + "\n",
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    event = loads(completed.stdout.splitlines()[-1])
    assert event["event"] == "failure"
    assert event["reason"] != "unknown job"
    assert "path" in str(event["reason"])


def test_cli_lists_recognize_lines_and_does_not_download(tmp_path: Path) -> None:
    help_text = subprocess.run(
        [sys.executable, "-m", "prw.cli", "recognize-lines", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_text.returncode == 0
    assert "recognize-lines" in help_text.stdout or "Crop supplied" in help_text.stdout
    assert "claimed" not in help_text.stdout
    missing = subprocess.run(
        [
            sys.executable,
            "-m",
            "prw.cli",
            "recognize-lines",
            str(tmp_path / "fragment.tif"),
            "--model",
            str(tmp_path / "missing.safetensors"),
            "--geometry",
            str(tmp_path / "lines.json"),
            "--derivative-dir",
            str(tmp_path / "derivatives"),
            "--label",
            "shelf-4",
            "--code-version",
            "test-code",
            "--foreground-threshold",
            "1",
            "--pixels-per-mm",
            "4",
            "--uncertainty",
            "0.2",
            "--operator-id",
            "local-operator",
            "--session-id",
            "session-1",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 2
    assert missing.stdout == ""
    assert "does not download weights" in missing.stderr
    assert "medium.safetensors" in missing.stderr


def test_cli_record_names_the_reading_as_an_interpretation(tmp_path: Path) -> None:
    result = recognize_lines(_request(tmp_path), lambda _presented, _path: "\u03b1")
    assert isinstance(result, LineHtrBatch)
    buffer = __import__("io").StringIO()
    with __import__("contextlib").redirect_stdout(buffer):
        _print_line_htr(result)
    payload = json.loads(buffer.getvalue())
    assert payload["record"] == "LineRecognitions"
    assert payload["banner"] == READING_NOTE
    assert payload["ranking"] == UNRANKED
    assert payload["readings"][0]["producer"] == "machine"
    assert payload["readings"][0]["epistemic_class"] == "interpretation"
    assert payload["readings"][0]["text_status"] == ["ocr_inferred"]
    assert "scores" not in payload["readings"][0]
    assert payload["readings"][0]["envelope"]["algorithm_name"] == ALGORITHM_NAME
    assert "random_seed" not in payload["readings"][0]["envelope"]


@pytest.mark.slow
def test_pinned_model_runs_with_sockets_blocked(tmp_path: Path) -> None:
    """Real cached weights, if present. This test does not fetch them."""
    platform = sys.platform
    if platform not in {"linux", "darwin", "win32"}:
        pytest.skip("no platform cache directory")
    status = cache_status(
        resolve_cache_dir(None, home=Path.home(), env=os.environ, platform=platform)
    )
    if not status.pinned or status.sha256 != "sha256:" + PINNED_SHA256:
        pytest.skip("pinned model cache is absent")
    import socket

    with pytest.raises(OSError):
        socket.create_connection(("8.8.8.8", 443), timeout=1)
    from prw.recognize import predict_line_text

    result = recognize_lines(
        LineHtrRequest(
            presented=_image(),
            label="shelf-4",
            lines=(_lines()[0],),
            foreground_threshold=1,
            pixels_per_mm=4.0,
            uncertainty=0.2,
            operator_id="local-operator",
            session_id="session-1",
            weight_bytes=status.path.read_bytes(),
            model_path=status.path,
            code_version="test-code",
            runtime_version="7.1.1",
            recorded_at=_RECORDED,
            derivative_dir=tmp_path / "derivatives",
        ),
        predict_line_text,
    )
    assert isinstance(result, LineHtrBatch)
    assert result.model_label != LABEL_NOT_PINNED
    assert result.readings[0].reading.epistemic_class == "interpretation"
    assert result.readings[0].reading.producer == "machine"
