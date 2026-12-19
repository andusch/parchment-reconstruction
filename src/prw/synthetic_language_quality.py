"""Frozen synthetic language-quality fixture.

Generator ``synthetic_language_quality`` version ``1``. The fixture is
separate from ``synthetic_line_fixture`` version ``1`` and from
``synthetic_tear`` version ``1``. It writes once, outside the checkout,
into a caller-supplied benchmarks directory. It writes no TIFF and reads
no real manuscript. It uses no randomness, so the provenance envelope
omits ``random_seed``. ``model_hash`` is ``absent``. Decoder name and
version are ``absent``, because this fixture writes no image.

The known reading is ``λογος``. The stated alternative is ``λογο``. Each
string sits on one join hypothesis that a physical ``ScreeningEvent``
already admitted. Ground truth is ``kind: language_reading_pair`` in the
BenchmarkLabel store. ``language_request.json`` is the scoring input. It
is not a label row. The language scorer reads that request and does not
open ``labels.json``.

A later change to a string, an id, or the metric is a new fixture.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prw.identity import (
    ABSENT,
    canonical_json_bytes,
    content_id,
    hash_value,
    write_new_file,
)
from prw.provenance import ProvenanceEnvelope
from prw.synthetic_tear import require_fixture_destination

ALGORITHM_NAME = "synthetic_language_quality"
ALGORITHM_VERSION = "1"
KNOWN_READING = "\u03bb\u03bf\u03b3\u03bf\u03c2"
STATED_ALTERNATIVE = "\u03bb\u03bf\u03b3\u03bf"
KNOWN_HYPOTHESIS_ID = uuid.UUID("00000000-0000-4000-8000-000000000011")
ALTERNATIVE_HYPOTHESIS_ID = uuid.UUID("00000000-0000-4000-8000-000000000012")
EVALUATION_ITEM_ID = uuid.UUID("00000000-0000-4000-8000-000000000010")
PHYSICAL_RUN_ID = uuid.UUID("00000000-0000-4000-8000-000000000002")
SOURCE_BYTES = b"synthetic-language-source"
SOURCE_HASH = "sha256:4398e645c2b2c267bd45ffb7b311675733cad13046538fc0ee9e767ace05b51f"
SCRIPT = "Grek"
LANGUAGE = "grc"
TEXT_STATUS = "human_read"
HYPOTHESIS_TYPE = "join"
PHYSICAL_OUTCOME = "admitted"
LABEL_KIND = "language_reading_pair"
REQUEST_NAME = "language_request.json"
SOURCE_NAME = "source.txt"
SCORED_ALGORITHM_NAME = "admitted_reading_language"
SCORED_ALGORITHM_VERSION = "1"
SCORE_NAME = "eligible_nfc_code_point_count"
METRIC_UNIT = (
    "The fraction of evaluation items on which the language channel ranks "
    "a known reading above a stated alternative."
)
_FORBIDDEN_PATH_PARTS = frozenset({"data", "scans", "real_data"})


@dataclass(frozen=True, slots=True)
class SyntheticLanguageQualityFixture:
    """Labels, scoring input, and the generator envelope for the frozen pair."""

    envelope: ProvenanceEnvelope
    label_ids: tuple[uuid.UUID, ...]
    source_hash: str


def language_request_mapping() -> dict[str, Any]:
    """Return the frozen scoring input. This object is not a BenchmarkLabel."""
    return {
        "hypotheses": [
            _hypothesis_mapping(KNOWN_HYPOTHESIS_ID, KNOWN_READING),
            _hypothesis_mapping(ALTERNATIVE_HYPOTHESIS_ID, STATED_ALTERNATIVE),
        ],
        "physical_events": [
            _event_mapping(KNOWN_HYPOTHESIS_ID),
            _event_mapping(ALTERNATIVE_HYPOTHESIS_ID),
        ],
        "source_hashes": [SOURCE_HASH],
    }


def generate_language_quality(
    benchmarks_dir: Path,
    *,
    code_version: str,
) -> SyntheticLanguageQualityFixture:
    """Write the frozen language-quality fixture once.

    The same call writes the same bytes. There is no seed. A destination
    that already holds ``labels.json`` is refused, so a later call cannot
    edit the frozen pair.
    """
    destination = _destination(benchmarks_dir)
    if not isinstance(code_version, str) or code_version == "":
        raise ValueError("code_version is required.")
    if hash_value(SOURCE_BYTES) != SOURCE_HASH:
        raise ValueError("The frozen source hash does not match the source bytes.")
    labels = (_label_row(),)
    request = language_request_mapping()
    _require_absent(destination)
    envelope = ProvenanceEnvelope.create(
        source_hashes=(SOURCE_HASH,),
        parameters=_generator_parameters(),
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=ABSENT,
        decoder_version=ABSENT,
        model_hash=ABSENT,
    )
    destination.mkdir(parents=True, exist_ok=True)
    write_new_file(destination / SOURCE_NAME, SOURCE_BYTES)
    write_new_file(destination / REQUEST_NAME, canonical_json_bytes(request))
    write_new_file(destination / "labels.json", canonical_json_bytes(list(labels)))
    provenance = envelope.content_mapping()
    provenance["id"] = envelope.id
    write_new_file(destination / "provenance.json", canonical_json_bytes(provenance))
    return SyntheticLanguageQualityFixture(
        envelope=envelope,
        label_ids=tuple(uuid.UUID(str(row["id"])) for row in labels),
        source_hash=SOURCE_HASH,
    )


def load_language_quality_request(benchmarks_dir: Path) -> dict[str, Any]:
    """Read the frozen scoring input. This function does not open labels."""
    destination = _destination(benchmarks_dir)
    path = destination / REQUEST_NAME
    try:
        loaded = json.loads(path.read_bytes())
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("The language-quality scoring input is JSON.") from exc
    if not isinstance(loaded, dict):
        raise ValueError("The language-quality scoring input is a JSON object.")
    expected = language_request_mapping()
    if loaded != expected:
        raise ValueError("The language-quality scoring input is the frozen pair.")
    source_path = destination / SOURCE_NAME
    try:
        source_bytes = source_path.read_bytes()
    except OSError as exc:
        raise ValueError("The language-quality source bytes are missing.") from exc
    if source_bytes != SOURCE_BYTES or hash_value(source_bytes) != SOURCE_HASH:
        raise ValueError("The language-quality source bytes do not match the freeze.")
    return expected


def _generator_parameters() -> dict[str, Any]:
    return {
        "alternative_hypothesis_id": str(ALTERNATIVE_HYPOTHESIS_ID),
        "alternative_language": LANGUAGE,
        "alternative_script": SCRIPT,
        "alternative_text": STATED_ALTERNATIVE,
        "alternative_text_status": TEXT_STATUS,
        "evaluation_item_count": 1,
        "evaluation_item_id": str(EVALUATION_ITEM_ID),
        "fixture": ALGORITHM_NAME,
        "hypothesis_type": HYPOTHESIS_TYPE,
        "known_hypothesis_id": str(KNOWN_HYPOTHESIS_ID),
        "known_language": LANGUAGE,
        "known_reading": KNOWN_READING,
        "known_script": SCRIPT,
        "known_text_status": TEXT_STATUS,
        "label_kind": LABEL_KIND,
        "metric_unit": METRIC_UNIT,
        "physical_outcome": PHYSICAL_OUTCOME,
        "physical_run_id": str(PHYSICAL_RUN_ID),
        "score": SCORE_NAME,
        "scored_algorithm_name": SCORED_ALGORITHM_NAME,
        "scored_algorithm_version": SCORED_ALGORITHM_VERSION,
        "source_hash": SOURCE_HASH,
        "stated_alternative": STATED_ALTERNATIVE,
    }


def _hypothesis_mapping(hypothesis_id: uuid.UUID, text: str) -> dict[str, Any]:
    return {
        "hypothesis_id": str(hypothesis_id),
        "hypothesis_type": HYPOTHESIS_TYPE,
        "readings": [
            {
                "graphemes": [{"text": text, "text_status": TEXT_STATUS}],
                "language": LANGUAGE,
                "script": SCRIPT,
            }
        ],
    }


def _event_mapping(hypothesis_id: uuid.UUID) -> dict[str, Any]:
    return {
        "hypothesis_id": str(hypothesis_id),
        "outcome": PHYSICAL_OUTCOME,
        "run_id": str(PHYSICAL_RUN_ID),
    }


def _label_row() -> dict[str, Any]:
    body: dict[str, Any] = {
        "alternative_hypothesis_id": str(ALTERNATIVE_HYPOTHESIS_ID),
        "alternative_language": LANGUAGE,
        "alternative_script": SCRIPT,
        "alternative_text": STATED_ALTERNATIVE,
        "alternative_text_status": TEXT_STATUS,
        "evaluation_item_id": str(EVALUATION_ITEM_ID),
        "kind": LABEL_KIND,
        "known_hypothesis_id": str(KNOWN_HYPOTHESIS_ID),
        "known_language": LANGUAGE,
        "known_reading": KNOWN_READING,
        "known_script": SCRIPT,
        "known_text": KNOWN_READING,
        "known_text_status": TEXT_STATUS,
    }
    row = dict(body)
    row["id"] = str(content_id(body))
    return row


def _destination(path: Path) -> Path:
    if not isinstance(path, Path):
        raise TypeError("A fixture destination is a path.")
    if any(part in _FORBIDDEN_PATH_PARTS for part in path.parts):
        raise ValueError("A language-quality fixture does not use a real-corpus path.")
    destination = require_fixture_destination(path)
    if destination.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    return destination


def _require_absent(benchmarks_dir: Path) -> None:
    names = ("labels.json", "provenance.json", REQUEST_NAME, SOURCE_NAME)
    for name in names:
        if (benchmarks_dir / name).exists():
            raise ValueError("A synthetic language-quality fixture is written once.")
    if benchmarks_dir.is_dir():
        for child in benchmarks_dir.iterdir():
            if child.suffix.lower() in {".tif", ".tiff"}:
                raise ValueError(
                    "A synthetic language-quality fixture is written once."
                )


def require_label_row(record: Mapping[str, Any]) -> dict[str, Any]:
    """Return one frozen ``language_reading_pair`` row, or refuse it."""
    expected = _label_row()
    stored: dict[str, Any] = {}
    for key, item in record.items():
        if not isinstance(key, str):
            raise ValueError("A language-quality label is a JSON object.")
        stored[key] = item
    if stored != expected:
        raise ValueError("A language-quality label is the frozen reading pair.")
    return stored


def require_label_rows(rows: Sequence[object]) -> tuple[dict[str, Any], ...]:
    """Return the frozen label list. Extra kinds are refused."""
    if len(rows) != 1:
        raise ValueError("A language-quality fixture stores one evaluation item.")
    item = rows[0]
    if not isinstance(item, dict):
        raise ValueError("A language-quality label is a JSON object.")
    return (require_label_row(item),)
