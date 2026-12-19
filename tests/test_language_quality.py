"""Language-score quality on the frozen synthetic reading pair."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

import prw.language
from prw.identity import hash_value
from prw.language import LanguageScoreLog, load_language_input
from prw.language_quality import known_reading_ranks_above, write_language_quality
from prw.synthetic_language_quality import (
    KNOWN_READING,
    SOURCE_BYTES,
    SOURCE_HASH,
    STATED_ALTERNATIVE,
    generate_language_quality,
)

_KNOWN = "\u03bb\u03bf\u03b3\u03bf\u03c2"
_ALTERNATIVE = "\u03bb\u03bf\u03b3\u03bf"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "prw.cli", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _fixture(tmp_path: Path) -> Path:
    benchmarks = tmp_path / "benchmarks"
    generate_language_quality(benchmarks, code_version="test-code")
    return benchmarks


def test_known_reading_and_alternative_are_the_approved_strings() -> None:
    assert KNOWN_READING == _KNOWN
    assert STATED_ALTERNATIVE == _ALTERNATIVE
    assert len(KNOWN_READING) == 5
    assert len(STATED_ALTERNATIVE) == 4
    assert hash_value(SOURCE_BYTES) == SOURCE_HASH
    assert SOURCE_BYTES == b"synthetic-language-source"


def test_a_tie_counts_as_a_miss() -> None:
    assert known_reading_ranks_above(5, 4) is True
    assert known_reading_ranks_above(5, 5) is False
    assert known_reading_ranks_above(4, 5) is False
    assert known_reading_ranks_above(None, 4) is False
    assert known_reading_ranks_above(5, None) is False


def test_language_scorer_does_not_read_labels() -> None:
    source = Path(prw.language.__file__).read_text(encoding="utf-8")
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
        "prw.character_error",
    )
    for name in banned:
        assert name not in imported
    assert "labels.json" not in source


def test_fixture_writes_once_and_writes_no_tiff(tmp_path: Path) -> None:
    benchmarks = tmp_path / "benchmarks"
    fixture = generate_language_quality(benchmarks, code_version="test-code")
    provenance = json.loads(
        (benchmarks / "provenance.json").read_text(encoding="utf-8")
    )
    labels = json.loads((benchmarks / "labels.json").read_text(encoding="utf-8"))
    assert fixture.envelope.algorithm_name == "synthetic_language_quality"
    assert fixture.envelope.algorithm_version == "1"
    assert fixture.envelope.model_hash == "absent"
    assert fixture.envelope.decoder_name == "absent"
    assert fixture.envelope.decoder_version == "absent"
    assert fixture.envelope.random_seed is None
    assert "random_seed" not in provenance
    assert provenance["source_hashes"] == [SOURCE_HASH]
    assert (benchmarks / "source.txt").read_bytes() == SOURCE_BYTES
    assert (benchmarks / "language_request.json").is_file()
    assert list(benchmarks.glob("*.tif")) == []
    assert list(benchmarks.glob("*.tiff")) == []
    assert not (benchmarks / "manifest.json").exists()
    assert not (tmp_path / "originals").exists()
    assert len(labels) == 1
    row = labels[0]
    assert row["kind"] == "language_reading_pair"
    assert row["known_reading"] == _KNOWN
    assert row["known_text"] == _KNOWN
    assert row["alternative_text"] == _ALTERNATIVE
    assert row["known_hypothesis_id"] == "00000000-0000-4000-8000-000000000011"
    assert row["alternative_hypothesis_id"] == "00000000-0000-4000-8000-000000000012"
    blob = json.loads(provenance["parameter_blob"])
    assert blob["known_reading"] == _KNOWN
    assert blob["stated_alternative"] == _ALTERNATIVE
    assert blob["scored_algorithm_name"] == "admitted_reading_language"
    with pytest.raises(ValueError, match="written once"):
        generate_language_quality(benchmarks, code_version="test-code")


def test_scorer_reads_the_request_and_not_the_labels(tmp_path: Path) -> None:
    benchmarks = _fixture(tmp_path)
    labels_before = (benchmarks / "labels.json").read_bytes()
    request = load_language_input(benchmarks / "language_request.json")
    scored = LanguageScoreLog().score(
        request,
        code_version="test-code",
        recorded_at="2020-01-01T00:00:00Z",
    )
    by_id = {str(item.hypothesis_id): item.score.value for item in scored.joins}
    assert by_id["00000000-0000-4000-8000-000000000011"] == 5
    assert by_id["00000000-0000-4000-8000-000000000012"] == 4
    assert (benchmarks / "labels.json").read_bytes() == labels_before


def test_frozen_fixture_report_is_one(tmp_path: Path) -> None:
    benchmarks = _fixture(tmp_path)
    labels_before = (benchmarks / "labels.json").read_bytes()
    provenance_before = (benchmarks / "provenance.json").read_bytes()
    first = write_language_quality(benchmarks, code_version="test-code")
    second = write_language_quality(benchmarks, code_version="test-code")
    report = json.loads(first.read_text(encoding="utf-8"))
    text = first.read_text(encoding="utf-8")
    assert report["metric"] == "language_score_quality"
    assert report["algorithm_name"] == "admitted_reading_language"
    assert report["algorithm_version"] == "1"
    assert report["model_hash"] == "absent"
    assert report["random_seed"] == "absent"
    assert report["decoder_name"] == "absent"
    assert report["claim"] == "synthetic-fixture result"
    assert report["evaluation_item_count"] == 1
    assert report["success_count"] == 1
    assert report["language_score_quality"] == 1
    assert report["score_name"] == "eligible_nfc_code_point_count"
    assert report["freeze_identifier"] == hash_value(labels_before)
    assert report["parameter_hash"] == hash_value(
        report["parameter_blob"].encode("utf-8")
    )
    assert report["source_hashes"] == [SOURCE_HASH]
    assert report["fixture_name"] == "synthetic_language_quality"
    assert report["fixture_version"] == "1"
    assert report["pass_threshold"] == "absent"
    assert report["limiting_questions"] == ["Q-SCI-15"]
    assert report["previous_report"] == "absent"
    assert "character_error_rate" not in report
    assert "edit_distance" not in report
    assert "perplexity" not in report
    assert "7.21" not in text
    assert "correct_join" not in text
    item = report["item_list"][0]
    assert item["known_reading"] == _KNOWN
    assert item["alternative_text"] == _ALTERNATIVE
    assert item["known_language_score"] == 5
    assert item["alternative_language_score"] == 4
    assert item["known_ranks_above"] is True
    later = json.loads(second.read_text(encoding="utf-8"))
    assert later["previous_report"] == first.name
    assert later["previous_item_list"] == report["item_list"]
    assert (benchmarks / "labels.json").read_bytes() == labels_before
    assert (benchmarks / "provenance.json").read_bytes() == provenance_before
    assert first.name == "language-quality-0001.json"
    assert second.name == "language-quality-0002.json"


def test_cli_writes_the_synthetic_report(tmp_path: Path) -> None:
    benchmarks = tmp_path / "benchmarks"
    generated = _run(
        "language-quality",
        "--generate-fixture",
        "--benchmarks",
        str(benchmarks),
        "--code-version",
        "test-code",
    )
    assert generated.returncode == 0, generated.stderr
    payload = json.loads(generated.stdout)
    assert payload["provenance"]["algorithm_name"] == "synthetic_language_quality"
    assert "random_seed" not in payload["provenance"]
    labels = (benchmarks / "labels.json").read_bytes()
    scored = _run(
        "language-quality",
        "--benchmarks",
        str(benchmarks),
        "--code-version",
        "test-code",
    )
    assert scored.returncode == 0, scored.stderr
    report = json.loads(scored.stdout)
    assert report["language_score_quality"] == 1
    assert report["claim"] == "synthetic-fixture result"
    assert (benchmarks / "language_quality" / "language-quality-0001.json").is_file()
    assert (benchmarks / "labels.json").read_bytes() == labels
    again = _run(
        "language-quality",
        "--generate-fixture",
        "--benchmarks",
        str(benchmarks),
        "--code-version",
        "test-code",
    )
    assert again.returncode == 2
    assert "written once" in again.stderr


def test_report_refuses_a_missing_fixture(tmp_path: Path) -> None:
    missing = _run(
        "language-quality",
        "--benchmarks",
        str(tmp_path / "benchmarks"),
        "--code-version",
        "test-code",
    )
    assert missing.returncode == 2
    assert missing.stdout == ""
