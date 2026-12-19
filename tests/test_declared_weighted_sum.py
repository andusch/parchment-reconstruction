"""Declared weighted sum of physical and language scores."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

import prw.declared_weighted_sum
from prw.declared_sum_comparison import (
    COMPARISON_PHYSICAL_SCORE,
    write_declared_sum_comparison,
)
from prw.declared_weighted_sum import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    WEIGHT_LANGUAGE,
    WEIGHT_PHYSICAL,
    FusedHypothesis,
    FusedRequest,
    fused_rows,
    fused_value,
    load_fused_input,
    run_declared_weighted_sum,
)
from prw.synthetic_language_quality import (
    ALTERNATIVE_HYPOTHESIS_ID,
    KNOWN_HYPOTHESIS_ID,
    PHYSICAL_RUN_ID,
    SOURCE_HASH,
    generate_language_quality,
)
from prw.synthetic_tear import generate_synthetic_leaf

_RUN = uuid.UUID("00000000-0000-4000-8000-000000000002")
_JOIN_A = uuid.UUID("00000000-0000-4000-8000-000000000011")
_JOIN_B = uuid.UUID("00000000-0000-4000-8000-000000000012")
_JOIN_C = uuid.UUID("00000000-0000-4000-8000-000000000013")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "prw.cli", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _request(
    hypotheses: tuple[FusedHypothesis, ...],
    *,
    hypothesis_type: str = "join",
) -> FusedRequest:
    return FusedRequest(
        source_hashes=(SOURCE_HASH,),
        run_id=_RUN,
        hypothesis_type=hypothesis_type,  # type: ignore[arg-type]
        hypotheses=hypotheses,
    )


def test_weights_are_the_approved_values() -> None:
    assert ALGORITHM_NAME == "declared_weighted_sum"
    assert ALGORITHM_VERSION == "1"
    assert WEIGHT_PHYSICAL == 1.0
    assert WEIGHT_LANGUAGE == 0.25


def test_fused_formula_uses_identity_and_l_max() -> None:
    n_physical, n_language, fused = fused_value(-1.0, 4, 5)
    assert n_physical == -1.0
    assert n_language == 0.8
    assert fused == pytest.approx(-1.0 + 0.25 * 0.8)
    _n_physical, zero_language, zero_fused = fused_value(-0.5, 3, 0)
    assert zero_language == 0.0
    assert zero_fused == -0.5


def test_fused_list_keeps_only_rows_with_both_channels() -> None:
    request = _request(
        (
            FusedHypothesis(_JOIN_A, -1.0, 5, "admitted"),
            FusedHypothesis(_JOIN_B, -0.5, None, "admitted"),
            FusedHypothesis(_JOIN_C, -0.2, 4, "excluded"),
        )
    )
    l_max, rows = fused_rows(request)
    assert l_max == 5
    assert [row.hypothesis_id for row in rows] == [_JOIN_A]
    assert rows[0].physical_score == -1.0
    assert rows[0].language_score == 5


def test_language_can_reorder_a_close_physical_pair() -> None:
    request = _request(
        (
            FusedHypothesis(_JOIN_A, -0.10, 5, "admitted"),
            FusedHypothesis(_JOIN_B, -0.00, 1, "admitted"),
        )
    )
    _l_max, rows = fused_rows(request)
    assert rows[0].hypothesis_id == _JOIN_A
    assert rows[1].hypothesis_id == _JOIN_B
    assert rows[0].fused > rows[1].fused


def test_physical_gap_larger_than_language_keeps_geometry_first() -> None:
    request = _request(
        (
            FusedHypothesis(_JOIN_A, -1.0, 5, "admitted"),
            FusedHypothesis(_JOIN_B, 0.0, 1, "admitted"),
        )
    )
    _l_max, rows = fused_rows(request)
    assert rows[0].hypothesis_id == _JOIN_B
    assert rows[1].hypothesis_id == _JOIN_A


def test_assemblies_stay_in_a_separate_list() -> None:
    result = run_declared_weighted_sum(
        _request(
            (FusedHypothesis(_JOIN_A, -0.2, 3, "admitted"),),
            hypothesis_type="assembly",
        ),
        code_version="test-code",
        recorded_at="2020-01-01T00:00:00Z",
    )
    assert result.joins == ()
    assert len(result.assemblies) == 1
    assert result.assemblies[0].hypothesis_type == "assembly"


def test_readings_stay_unranked() -> None:
    with pytest.raises(ValueError, match="Readings stay unranked"):
        FusedRequest(
            source_hashes=(SOURCE_HASH,),
            run_id=_RUN,
            hypothesis_type="reading",  # type: ignore[arg-type]
            hypotheses=(),
        )


def test_htr_score_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "fused.json"
    path.write_text(
        json.dumps(
            {
                "source_hashes": [SOURCE_HASH],
                "run_id": str(_RUN),
                "hypothesis_type": "join",
                "hypotheses": [
                    {
                        "hypothesis_id": str(_JOIN_A),
                        "physical_score": 0.0,
                        "language_score": 5,
                        "htr_score": 0.9,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="htr score"):
        load_fused_input(path)


def test_fused_sort_does_not_read_labels() -> None:
    source = Path(prw.declared_weighted_sum.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    banned = (
        "prw.synthetic_language_quality",
        "prw.language_quality",
        "prw.synthetic_tear",
        "prw.declared_sum_comparison",
        "prw.join_recall",
    )
    for name in banned:
        assert name not in imported
    path_reads = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and node.value == "labels.json"
    ]
    assert path_reads
    assert "does not read labels.json" in source


def test_cli_prints_the_fused_sort(tmp_path: Path) -> None:
    path = tmp_path / "fused.json"
    path.write_text(
        json.dumps(
            {
                "source_hashes": [SOURCE_HASH],
                "run_id": str(PHYSICAL_RUN_ID),
                "hypothesis_type": "join",
                "hypotheses": [
                    {
                        "hypothesis_id": str(KNOWN_HYPOTHESIS_ID),
                        "physical_score": 0.0,
                        "language_score": 5,
                    },
                    {
                        "hypothesis_id": str(ALTERNATIVE_HYPOTHESIS_ID),
                        "physical_score": 0.0,
                        "language_score": 4,
                    },
                    {
                        "hypothesis_id": str(_JOIN_C),
                        "physical_score": -0.4,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    completed = _run(
        "declared-sum",
        "--input",
        str(path),
        "--code-version",
        "test-code",
        "--recorded-at",
        "2020-01-01T00:00:00Z",
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["record"] == "declared_weighted_sum"
    assert payload["l_max"] == 5
    assert payload["envelope"]["algorithm_name"] == "declared_weighted_sum"
    assert payload["envelope"]["algorithm_version"] == "1"
    assert "random_seed" not in payload["envelope"]
    blob = json.loads(payload["envelope"]["parameter_blob"])
    assert blob["weight_physical"] == 1.0
    assert blob["weight_language"] == 0.25
    assert "htr" not in blob
    assert "weight_htr" not in blob
    assert [row["hypothesis_id"] for row in payload["joins"]] == [
        str(KNOWN_HYPOTHESIS_ID),
        str(ALTERNATIVE_HYPOTHESIS_ID),
    ]
    assert payload["joins"][0]["physical_score"] == 0.0
    assert payload["assemblies"] == []


def _ragged(tmp_path: Path) -> Path:
    benchmarks = tmp_path / "ragged" / "benchmarks"
    images = tmp_path / "ragged" / "images"
    generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0,
        edge_erosion=0.15,
        rotation=0.3,
        lighting_variation=0.25,
        random_seed=3,
        code_version="test-code",
    )
    return benchmarks


def test_comparison_writes_the_frozen_fixture_report(tmp_path: Path) -> None:
    quality = tmp_path / "quality"
    generate_language_quality(quality, code_version="test-code")
    ragged = _ragged(tmp_path)
    quality_labels = (quality / "labels.json").read_bytes()
    ragged_labels = (ragged / "labels.json").read_bytes()
    first = write_declared_sum_comparison(quality, ragged, code_version="test-code")
    second = write_declared_sum_comparison(quality, ragged, code_version="test-code")
    report = json.loads(first.read_text(encoding="utf-8"))
    assert first.name == "declared-sum-0001.json"
    assert second.name == "declared-sum-0002.json"
    assert report["algorithm_name"] == "declared_weighted_sum"
    assert report["algorithm_version"] == "1"
    assert report["weight_physical"] == 1.0
    assert report["weight_language"] == 0.25
    assert report["comparison_physical_score"] == COMPARISON_PHYSICAL_SCORE
    assert report["l_max"] == 5
    assert report["fused_order"] == [
        str(KNOWN_HYPOTHESIS_ID),
        str(ALTERNATIVE_HYPOTHESIS_ID),
    ]
    assert report["rank_joins_channel"] == "physical"
    assert report["claim"] == "synthetic-fixture result"
    assert report["previous_report"] == "absent"
    later = json.loads(second.read_text(encoding="utf-8"))
    assert later["previous_report"] == "declared-sum-0001.json"
    assert (quality / "labels.json").read_bytes() == quality_labels
    assert (ragged / "labels.json").read_bytes() == ragged_labels


def test_cli_writes_the_comparison(tmp_path: Path) -> None:
    quality = tmp_path / "quality"
    generate_language_quality(quality, code_version="test-code")
    ragged = _ragged(tmp_path)
    completed = _run(
        "declared-sum",
        "--benchmarks",
        str(quality),
        "--ragged-benchmarks",
        str(ragged),
        "--code-version",
        "test-code",
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["metric"] == "declared_weighted_sum_order"
    assert payload["previous_report"] == "absent"
    assert (quality / "declared_sum" / "declared-sum-0001.json").is_file()
