"""Synthetic line geometry, machine detection, and region IoU."""

import ast
import importlib.util
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

import prw.line_detect as line_detect
from prw.fixture_tiff import DECODER_NAME, DECODER_VERSION
from prw.identity import canonical_json_bytes, content_id, hash_value
from prw.line_detect import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    SEGMENTER_FILENAME,
    SEGMENTER_LICENSE,
    LineDetection,
    PixelLine,
    PixelPageLines,
    _translation,
    bundled_segmenter,
    detect_text_lines,
)
from prw.line_detection_report import write_line_detection
from prw.outline_agreement import polygon_iou
from prw.provenance import ProvenanceEnvelope
from prw.synthetic_line_geometry import (
    LINE_COUNT,
    MILLIMETRES_PER_PIXEL,
    PAGE_HEIGHT_MM,
    PAGE_WIDTH_MM,
    PIXELS_PER_MM,
    SCALE_UNCERTAINTY,
    STROKE_WIDTH_MM,
    LineGeometryFixture,
    generate_line_geometry,
    load_fragment_outline,
)
from prw.synthetic_tear import PAGE_HEIGHT_MM as TEAR_HEIGHT
from prw.synthetic_tear import PAGE_WIDTH_MM as TEAR_WIDTH

RECORDED_AT = "2026-12-18T00:00:00Z"
_ROOT = Path(__file__).resolve().parents[1]
_BUNDLED_PROOF = (
    "import sys\n"
    "from tests.test_line_detect import prove_bundled_segmenter\n"
    "prove_bundled_segmenter(sys.argv[1])\n"
)


def test_fixture_is_deterministic_and_separate_from_the_tear(tmp_path: Path) -> None:
    images_a, benchmarks_a, first = _write(tmp_path / "a")
    images_b, benchmarks_b, second = _write(tmp_path / "b")
    assert first.envelope.algorithm_name == "synthetic_line_geometry"
    assert "random_seed" not in first.envelope.content_mapping()
    assert first.envelope.model_hash == "absent"
    assert second.envelope.parameter_hash == first.envelope.parameter_hash
    assert PAGE_WIDTH_MM != TEAR_WIDTH
    assert PAGE_HEIGHT_MM != TEAR_HEIGHT
    assert PIXELS_PER_MM == 4.0
    assert MILLIMETRES_PER_PIXEL == 0.25
    assert SCALE_UNCERTAINTY == 0.25
    assert LINE_COUNT == 3
    assert STROKE_WIDTH_MM == 1.5
    names = (
        "page.tif",
        "fragment.tif",
        "image_manifest.json",
        "fragment_outline.json",
    )
    for name in names:
        assert (images_a / name).read_bytes() == (images_b / name).read_bytes()
    assert (benchmarks_a / "labels.json").read_bytes() == (
        benchmarks_b / "labels.json"
    ).read_bytes()
    with pytest.raises(ValueError, match="written once"):
        generate_line_geometry(
            benchmarks_a, images_dir=images_a, code_version="test-code"
        )


def test_labels_are_line_geometry_without_a_transcription(tmp_path: Path) -> None:
    images, benchmarks, _fixture = _write(tmp_path)
    labels = json.loads((benchmarks / "labels.json").read_text(encoding="utf-8"))
    assert len(labels) == 3
    manifest = json.loads((images / "image_manifest.json").read_text(encoding="utf-8"))
    roles = {entry["role"] for entry in manifest["images"]}
    assert roles == {"page", "fragment"}
    for entry in manifest["images"]:
        payload = (images / entry["name"]).read_bytes()
        assert entry["content_hash"] == hash_value(payload)
        assert entry["byte_length"] == len(payload)
        assert "baseline" not in entry
    assert not (benchmarks / "manifest.json").exists()
    assert not (benchmarks / "originals").exists()
    outline = load_fragment_outline(images / "fragment_outline.json")
    for row in labels:
        assert row["kind"] == "line_geometry"
        assert row["frame"] == "fragment_local_mm"
        assert "text" not in row
        assert "order" not in row
        assert "order_index" not in row
        assert len(row["baseline"]) == 2
        assert len(row["region"]) == 4
        assert row["fragment_id"] == str(outline.fragment_id)
        assert row["outline_revision_id"] == str(outline.outline_revision_id)
        body = {key: row[key] for key in row if key != "id"}
        assert row["id"] == str(content_id(body))


def test_fixture_refuses_a_project_directory_and_real_scans(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="project evidence database"):
        generate_line_geometry(
            tmp_path / "originals",
            images_dir=tmp_path / "images",
            code_version="test-code",
        )
    with pytest.raises(ValueError, match="real_data"):
        generate_line_geometry(
            tmp_path / "benchmarks",
            images_dir=tmp_path / "real_data",
            code_version="test-code",
        )


def test_pixel_lines_land_on_the_generator_regions(tmp_path: Path) -> None:
    images, benchmarks, _fixture = _write(tmp_path)
    outline = load_fragment_outline(images / "fragment_outline.json")
    labels = json.loads((benchmarks / "labels.json").read_text(encoding="utf-8"))
    translation = _translation(outline.polygon, outline.pixels_per_mm)
    pixel_lines = tuple(
        PixelLine(
            baseline=_to_pixels(row["baseline"], translation, outline.pixels_per_mm),
            region=_to_pixels(row["region"], translation, outline.pixels_per_mm),
        )
        for row in labels
    )

    def _segment(_image: object) -> PixelPageLines:
        return PixelPageLines(lines=pixel_lines)

    detected = detect_text_lines(
        (images / outline.image_name).read_bytes(),
        outline_source_pixels=outline.polygon,
        fragment_id=outline.fragment_id,
        outline_revision_id=outline.outline_revision_id,
        pixels_per_mm=outline.pixels_per_mm,
        uncertainty=outline.uncertainty,
        code_version="test-code",
        recorded_at=RECORDED_AT,
        segmenter=_segment,
        model_hash=hash_value(b"segmenter"),
    )
    assert detected.htr_called is False
    assert detected.run.reading_ids == ()
    assert detected.run.join_ids == ()
    assert detected.run.assembly_ids == ()
    assert detected.order is not None
    assert len(detected.lines) == 3
    for line, row in zip(detected.lines, labels, strict=True):
        assert line.epistemic_class == "interpretation"
        assert line.producer == "machine"
        assert line.run_id == detected.run.id
        assert "order_index" not in line.content_mapping()
        assert (
            polygon_iou(
                line.region,
                row["region"],
                predicted_frame="fragment_local_mm",
                reference_frame="fragment_local_mm",
            )
            == 1.0
        )


def test_a_flat_boundary_is_omitted(tmp_path: Path) -> None:
    images, _benchmarks, _fixture = _write(tmp_path)
    outline = load_fragment_outline(images / "fragment_outline.json")
    labels = json.loads((_benchmarks / "labels.json").read_text(encoding="utf-8"))
    translation = _translation(outline.polygon, outline.pixels_per_mm)
    kept = PixelLine(
        baseline=_to_pixels(labels[0]["baseline"], translation, outline.pixels_per_mm),
        region=_to_pixels(labels[0]["region"], translation, outline.pixels_per_mm),
    )
    flat = PixelLine(
        baseline=((0.0, 0.0), (10.0, 0.0)),
        region=((0.0, 0.0), (10.0, 0.0), (5.0, 0.0)),
    )

    def _segment(_image: object) -> PixelPageLines:
        return PixelPageLines(lines=(flat, kept))

    detected = detect_text_lines(
        (images / outline.image_name).read_bytes(),
        outline_source_pixels=outline.polygon,
        fragment_id=outline.fragment_id,
        outline_revision_id=outline.outline_revision_id,
        pixels_per_mm=outline.pixels_per_mm,
        uncertainty=outline.uncertainty,
        code_version="test-code",
        recorded_at=RECORDED_AT,
        segmenter=_segment,
        model_hash=hash_value(b"segmenter"),
    )
    assert len(detected.lines) == 1
    stored = json.loads(detected.envelope.parameter_blob)
    assert stored["zero_area_boundary"] == "omitted"
    assert detected.order is not None


def test_no_line_does_not_call_htr(tmp_path: Path) -> None:
    images, _benchmarks, _fixture = _write(tmp_path)
    outline = load_fragment_outline(images / "fragment_outline.json")
    detected = detect_text_lines(
        (images / outline.image_name).read_bytes(),
        outline_source_pixels=outline.polygon,
        fragment_id=outline.fragment_id,
        outline_revision_id=outline.outline_revision_id,
        pixels_per_mm=outline.pixels_per_mm,
        uncertainty=outline.uncertainty,
        code_version="test-code",
        recorded_at=RECORDED_AT,
        segmenter=lambda _image: PixelPageLines(lines=()),
        model_hash=hash_value(b"segmenter"),
    )
    assert detected.lines == ()
    assert detected.order is None
    assert detected.htr_called is False
    assert detected.run.line_ids == ()
    assert detected.run.line_order_ids == ()
    assert detected.run.reading_ids == ()
    assert detected.envelope.random_seed is None


def test_segmenter_failure_is_not_an_empty_success(tmp_path: Path) -> None:
    images, _benchmarks, _fixture = _write(tmp_path)
    outline = load_fragment_outline(images / "fragment_outline.json")

    def _boom(_image: object) -> PixelPageLines:
        raise RuntimeError("segmenter stopped")

    detected = detect_text_lines(
        (images / outline.image_name).read_bytes(),
        outline_source_pixels=outline.polygon,
        fragment_id=outline.fragment_id,
        outline_revision_id=outline.outline_revision_id,
        pixels_per_mm=outline.pixels_per_mm,
        uncertainty=outline.uncertainty,
        code_version="test-code",
        recorded_at=RECORDED_AT,
        segmenter=_boom,
        model_hash=hash_value(b"segmenter"),
    )
    assert detected.run.status == "failed"
    assert detected.run.line_ids == ()
    assert detected.run.reading_ids == ()
    assert "RuntimeError" in detected.detail


def test_report_scores_every_region_without_a_threshold(tmp_path: Path) -> None:
    images, benchmarks, _fixture = _write(tmp_path)
    labels = json.loads((benchmarks / "labels.json").read_text(encoding="utf-8"))
    before = (benchmarks / "labels.json").read_bytes()
    envelope = _envelope(images)
    regions = [row["region"] for row in labels]
    extra = ((100.0, 100.0), (110.0, 100.0), (110.0, 110.0), (100.0, 110.0))
    first = write_line_detection(
        benchmarks,
        images_dir=images,
        envelope=envelope,
        predicted_regions=(*regions, extra),
        frame="fragment_local_mm",
    )
    payload = json.loads(first.read_text(encoding="utf-8"))
    assert payload["metric"] == "region_intersection_over_union"
    assert payload["frame"] == "fragment_local_mm"
    assert payload["claim"] == "synthetic-fixture result"
    assert payload["pass_threshold"] == "absent"
    assert payload["htr_called"] is False
    assert payload["random_seed"] == "absent"
    assert payload["limiting_questions"] == ["Q-SCI-15"]
    assert payload["previous_report"] == "absent"
    assert payload["previous_report_statement"] == (
        "No previous line-detection report exists."
    )
    assert payload["freeze_identifier"] == hash_value(before)
    assert "parameter_blob" in payload
    assert len(payload["reference_regions"]) == 3
    assert all(
        row["intersection_over_union"] == 1.0 for row in payload["reference_regions"]
    )
    assert len(payload["predicted_regions"]) == 4
    unmatched = [
        row for row in payload["predicted_regions"] if row["reference_id"] == "absent"
    ]
    assert len(unmatched) == 1
    assert unmatched[0]["intersection_over_union"] == 0.0
    assert (benchmarks / "labels.json").read_bytes() == before
    empty = write_line_detection(
        benchmarks,
        images_dir=images,
        envelope=envelope,
        predicted_regions=(),
        frame="fragment_local_mm",
    )
    second = json.loads(empty.read_text(encoding="utf-8"))
    assert second["previous_report"] == "line-detection-0001.json"
    assert (
        first.read_bytes() == (benchmarks / "line_detection" / first.name).read_bytes()
    )
    assert all(
        row["intersection_over_union"] == 0.0 for row in second["reference_regions"]
    )
    assert second["recognition"] == "No line yields no HTR call."
    assert "best" not in second
    with pytest.raises(ValueError, match="fragment_local_mm"):
        write_line_detection(
            benchmarks,
            images_dir=images,
            envelope=envelope,
            predicted_regions=regions,
            frame="source_pixels",
        )


def test_report_refuses_a_transcription_label(tmp_path: Path) -> None:
    images, benchmarks, _fixture = _write(tmp_path)
    path = benchmarks / "labels.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0]["kind"] = "line"
    path.write_bytes(canonical_json_bytes(rows))
    with pytest.raises(ValueError, match="line_geometry"):
        write_line_detection(
            benchmarks,
            images_dir=images,
            envelope=_envelope(images),
            predicted_regions=(),
            frame="fragment_local_mm",
        )


def test_detector_source_does_not_reach_the_benchmark_store() -> None:
    tree = ast.parse(Path(line_detect.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    banned = (
        "prw.synthetic_line_geometry",
        "prw.synthetic_tear",
        "prw.synthetic_line",
        "prw.line_detection_report",
        "prw.model_fetch",
        "prw.join_recall",
        "prw.character_error",
        "prw.htr_lines",
        "prw.recognize",
    )
    for name in banned:
        assert name not in imported
        assert not any(item.startswith(f"{name}.") for item in imported)


def test_detect_lines_command_writes_the_fixture(tmp_path: Path) -> None:
    images = tmp_path / "images"
    benchmarks = tmp_path / "benchmarks"
    completed = _run(
        "detect-lines",
        "--generate-fixture",
        "--benchmarks",
        str(benchmarks),
        "--images",
        str(images),
        "--code-version",
        "test-code",
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["provenance"]["algorithm_name"] == "synthetic_line_geometry"
    assert "random_seed" not in payload["provenance"]
    assert (images / "fragment.tif").is_file()
    assert not (benchmarks / "line_detection").exists()


def test_bundled_segmenter_report_when_kraken_is_installed(tmp_path: Path) -> None:
    if importlib.util.find_spec("kraken") is None:
        pytest.skip("The htr group is not installed.")
    completed = subprocess.run(
        [sys.executable, "-c", _BUNDLED_PROOF, str(tmp_path)],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "kraken" not in sys.modules
    assert "torch" not in sys.modules


def test_score_without_kraken_exits_2(tmp_path: Path) -> None:
    if importlib.util.find_spec("kraken") is not None:
        pytest.skip("Kraken is installed, so the missing-group refusal is hidden.")
    images, benchmarks, _fixture = _write(tmp_path)
    completed = _run(
        "detect-lines",
        "--benchmarks",
        str(benchmarks),
        "--images",
        str(images),
        "--code-version",
        "test-code",
    )
    assert completed.returncode == 2
    assert completed.stdout == ""
    assert "uv sync --group htr" in completed.stderr
    assert not (benchmarks / "line_detection").exists()


def prove_bundled_segmenter(root: str) -> None:
    """Run in a child process so the suite does not import Kraken."""
    identity = bundled_segmenter()
    if identity.filename != SEGMENTER_FILENAME:
        raise SystemExit(f"filename {identity.filename}")
    if identity.license != SEGMENTER_LICENSE:
        raise SystemExit(f"license {identity.license}")
    if identity.runtime_version != "7.1.1":
        raise SystemExit(f"runtime {identity.runtime_version}")
    expected_hash = (
        "sha256:77a638a83c9e535620827a09e410ed36391e9e8e8126d5796a0f15b978186056"
    )
    if identity.model_hash != expected_hash:
        raise SystemExit(f"model_hash {identity.model_hash}")
    images, benchmarks, _fixture = _write(Path(root))
    outline = load_fragment_outline(images / "fragment_outline.json")
    label_bytes = (benchmarks / "labels.json").read_bytes()
    presented = (images / outline.image_name).read_bytes()
    kwargs = {
        "outline_source_pixels": outline.polygon,
        "fragment_id": outline.fragment_id,
        "outline_revision_id": outline.outline_revision_id,
        "pixels_per_mm": outline.pixels_per_mm,
        "uncertainty": outline.uncertainty,
        "code_version": "test-code",
        "recorded_at": RECORDED_AT,
    }
    first = detect_text_lines(presented, **kwargs)
    second = detect_text_lines(presented, **kwargs)
    if not isinstance(first, LineDetection) or not isinstance(second, LineDetection):
        raise SystemExit("detection failed")
    if first.envelope.model_hash != identity.model_hash:
        raise SystemExit("envelope model_hash")
    if first.envelope.random_seed is not None:
        raise SystemExit("random_seed")
    if first.envelope.algorithm_name != ALGORITHM_NAME:
        raise SystemExit("algorithm_name")
    if first.envelope.algorithm_version != ALGORITHM_VERSION:
        raise SystemExit("algorithm_version")
    if first.htr_called or first.run.reading_ids:
        raise SystemExit("htr")
    if [line.region for line in first.lines] != [line.region for line in second.lines]:
        raise SystemExit("regions differ")
    if [line.baseline for line in first.lines] != [
        line.baseline for line in second.lines
    ]:
        raise SystemExit("baselines differ")
    report = write_line_detection(
        benchmarks,
        images_dir=images,
        envelope=first.envelope,
        predicted_regions=tuple(line.region for line in first.lines),
        frame="fragment_local_mm",
    )
    if report.name != "line-detection-0001.json":
        raise SystemExit(report.name)
    payload = json.loads(report.read_text(encoding="utf-8"))
    if payload["previous_report"] != "absent":
        raise SystemExit("previous_report")
    if payload["claim"] != "synthetic-fixture result":
        raise SystemExit("claim")
    if payload["pass_threshold"] != "absent":
        raise SystemExit("pass_threshold")
    if len(payload["reference_regions"]) != 3:
        raise SystemExit("reference count")
    if (benchmarks / "labels.json").read_bytes() != label_bytes:
        raise SystemExit("labels changed")
    completed = _run(
        "detect-lines",
        "--benchmarks",
        str(benchmarks),
        "--images",
        str(images),
        "--code-version",
        "test-code",
    )
    if completed.returncode != 0:
        raise SystemExit(completed.stderr)
    printed = json.loads(completed.stdout)
    if printed["previous_report"] != "line-detection-0001.json":
        raise SystemExit("second report")
    if (benchmarks / "labels.json").read_bytes() != label_bytes:
        raise SystemExit("labels changed after the command")


def _write(root: Path) -> tuple[Path, Path, LineGeometryFixture]:
    images = root / "images"
    benchmarks = root / "benchmarks"
    fixture = generate_line_geometry(
        benchmarks, images_dir=images, code_version="test-code"
    )
    return images, benchmarks, fixture


def _envelope(images: Path) -> ProvenanceEnvelope:
    fragment = (images / "fragment.tif").read_bytes()
    return ProvenanceEnvelope.create(
        source_hashes=(hash_value(fragment),),
        parameters={"device": "cpu"},
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version="test-code",
        decoder_name=DECODER_NAME,
        decoder_version=DECODER_VERSION,
        model_hash=hash_value(b"blla.mlmodel"),
    )


def _to_pixels(
    points: list[list[float]],
    translation: tuple[float, float],
    pixels_per_mm: float,
) -> tuple[tuple[float, float], ...]:
    shift_x, shift_y = translation
    return tuple(
        (
            (x_coord - shift_x) * pixels_per_mm - 0.5,
            (y_coord - shift_y) * pixels_per_mm - 0.5,
        )
        for x_coord, y_coord in points
    )


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "prw.cli", *args],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_outline_ids_are_uuids(tmp_path: Path) -> None:
    images, _benchmarks, fixture = _write(tmp_path)
    outline = load_fragment_outline(images / "fragment_outline.json")
    assert isinstance(outline.fragment_id, uuid.UUID)
    assert fixture.outline.fragment_id == outline.fragment_id
