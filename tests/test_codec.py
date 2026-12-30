"""Canonical-JSON round trip for the records the pipeline already builds.

The fixtures come from ``codec_pipeline.harvest``: a synthetic leaf, then the
same in-process segment, scale, chord, join, assembly, decision, and reading
steps the commands use. No record is a hand-written dict.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import json
import pkgutil
import subprocess
import sys
import uuid
from modulefinder import ModuleFinder
from pathlib import Path

import pytest

import prw
from prw.codec import (
    RECORD_KINDS,
    RECORD_TYPES,
    MalformedRecordError,
    UnknownKindError,
    decode,
    decode_as,
    encode,
    hashed_bytes,
    kind_of,
)
from prw.gaps import GapRegion
from prw.identity import URL_NAMESPACE, canonical_json_bytes, content_id
from prw.ingest import IntegrityFailure, VerifiedBytes
from prw.outlines import FragmentOutlineRevision
from prw.provenance import AlgorithmRun, ProvenanceEnvelope, StatusEvent, run_id_inputs
from prw.readings import GraphemeHypothesis, ReadingHypothesis
from prw.restorations import ScholarlyRestoration
from prw.review import ValidationDecision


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


_UNHASHED = (StatusEvent, ValidationDecision, IntegrityFailure)
_SKIPPED_MODULES = (
    "prw.codec",
    "prw.synthetic_line",
    "prw.synthetic_tear",
    "prw.synthetic_tear_v2",
    "prw.pose_aware_metrics",
    "prw.benchmark_svg",
    "prw.benchmark_pairwise_v5",
)


def _harvest() -> object:
    path = Path(__file__).with_name("codec_pipeline.py")
    spec = importlib.util.spec_from_file_location("codec_pipeline", path)
    if spec is None or spec.loader is None:
        raise AssertionError("tests/codec_pipeline.py did not load.")
    module = importlib.util.module_from_spec(spec)
    sys.modules["codec_pipeline"] = module
    spec.loader.exec_module(module)
    return module.harvest


@pytest.fixture(scope="module")
def records(tmp_path_factory: pytest.TempPathFactory) -> tuple[object, ...]:
    """Every record from one synthetic rank and assemble."""
    found = _harvest()(tmp_path_factory.mktemp("codec"))
    assert found.records
    return found.records


def test_pipeline_round_trip_recomputes_every_content_id(
    records: tuple[object, ...],
) -> None:
    seen = {kind_of(record) for record in records}
    assert seen == set(RECORD_KINDS)
    for record in records:
        kind = kind_of(record)
        data = encode(record)
        assert isinstance(data, bytes)
        restored = decode(kind, data)
        assert restored == record
        assert encode(restored) == data
        assert restored.id == record.id
        hashed = hashed_bytes(record)
        assert hashed == hashed_bytes(restored)
        expected = _id_name(record)
        if expected is None:
            assert hashed is None
            assert isinstance(record, _UNHASHED)
            continue
        assert hashed == canonical_json_bytes(expected)
        assert uuid.uuid5(URL_NAMESPACE, hashed.decode("utf-8")) == record.id
        if not isinstance(expected, str):
            assert content_id(expected) == record.id


def test_timestamps_round_trip_outside_the_hash(records: tuple[object, ...]) -> None:
    run = next(
        record
        for record in records
        if isinstance(record, AlgorithmRun) and record.status == "completed"
    )
    hashed = hashed_bytes(run)
    assert hashed is not None
    assert run.started_at.encode("utf-8") in encode(run)
    assert run.started_at.encode("utf-8") not in hashed
    shifted = _with(run, "started_at", "2021-06-01T00:00:00Z")
    assert shifted.id == run.id
    assert shifted.started_at == "2021-06-01T00:00:00Z"
    assert hashed_bytes(shifted) == hashed
    assert encode(shifted) != encode(run)

    decision = next(
        record for record in records if isinstance(record, ValidationDecision)
    )
    assert hashed_bytes(decision) is None
    moved = _with(decision, "decided_at", "2021-06-01T00:00:01Z")
    assert moved.id == decision.id
    assert moved.decided_at == "2021-06-01T00:00:01Z"
    assert b"2021-06-01T00:00:01Z" in encode(moved)

    restoration = next(
        record for record in records if isinstance(record, ScholarlyRestoration)
    )
    hashed = hashed_bytes(restoration)
    assert hashed is not None
    assert restoration.created_at.encode("utf-8") in encode(restoration)
    assert restoration.created_at.encode("utf-8") not in hashed
    shifted_restoration = _with_restoration(
        restoration, "created_at", "2021-06-01T00:00:00Z"
    )
    assert shifted_restoration.id == restoration.id
    assert shifted_restoration.created_at == "2021-06-01T00:00:00Z"
    assert hashed_bytes(shifted_restoration) == hashed
    assert encode(shifted_restoration) != encode(restoration)


def test_omitted_fields_stay_absent(records: tuple[object, ...]) -> None:
    human = next(
        record
        for record in records
        if isinstance(record, FragmentOutlineRevision) and record.producer == "human"
    )
    payload = json.loads(encode(human))
    assert "run_id" not in payload
    assert "provenance_id" not in payload
    assert payload["operator_id"] == "local-operator"
    assert payload["session_id"] == "session-1"
    envelope = next(
        record
        for record in records
        if isinstance(record, ProvenanceEnvelope) and record.random_seed is None
    )
    assert "random_seed" not in json.loads(encode(envelope))
    completed = next(
        record
        for record in records
        if isinstance(record, AlgorithmRun) and record.status == "completed"
    )
    failed = next(
        record
        for record in records
        if isinstance(record, AlgorithmRun) and record.status == "failed"
    )
    assert "attempt_id" not in json.loads(encode(completed))
    assert "attempt_id" in json.loads(encode(failed))
    human_gap = next(
        record
        for record in records
        if isinstance(record, GapRegion) and record.producer == "human"
    )
    assert "run_id" not in json.loads(encode(human_gap))
    machine_gap = next(
        record
        for record in records
        if isinstance(record, GapRegion) and record.producer == "machine"
    )
    assert "run_id" in json.loads(encode(machine_gap))


def test_unknown_or_malformed_input_is_refused(records: tuple[object, ...]) -> None:
    record = next(item for item in records if isinstance(item, ProvenanceEnvelope))
    data = encode(record)
    kind = kind_of(record)
    with pytest.raises(UnknownKindError):
        decode("not_a_record", data)
    with pytest.raises(UnknownKindError):
        decode_as(Path, data)  # type: ignore[type-var]
    with pytest.raises(MalformedRecordError):
        decode(kind, b"")
    with pytest.raises(MalformedRecordError):
        decode(kind, b"\xff")
    with pytest.raises(MalformedRecordError):
        decode(kind, b"[]")
    with pytest.raises(MalformedRecordError):
        decode(kind, data + b" ")
    with pytest.raises(MalformedRecordError):
        decode(kind, data.replace(b"{", b"{ ", 1))
    parsed = json.loads(data)
    parsed["not_a_field"] = "extra"
    with pytest.raises(MalformedRecordError):
        decode(kind, canonical_json_bytes(parsed))
    del parsed["not_a_field"]
    del parsed["algorithm_name"]
    with pytest.raises(MalformedRecordError):
        decode(kind, canonical_json_bytes(parsed))
    duplicated = data.replace(b"{", b'{"algorithm_name":"x",', 1)
    with pytest.raises(MalformedRecordError):
        decode(kind, duplicated)
    nulled = data[: data.rfind(b"}")] + b',"random_seed":null}'
    with pytest.raises(MalformedRecordError):
        decode(kind, nulled)


def test_every_stored_record_type_has_a_codec_entry() -> None:
    """A new dataclass with an ``id`` fails until the codec lists it.

    Benchmark-label modules and the Qt widgets are not project records.
    """
    found: set[type] = set()
    for module_info in pkgutil.walk_packages(prw.__path__, prefix="prw."):
        name = module_info.name
        if (
            name in _SKIPPED_MODULES
            or name.startswith("prw.ui")
            or name.endswith("_qt")
        ):
            continue
        module = importlib.import_module(name)
        for value in vars(module).values():
            if not isinstance(value, type) or not dataclasses.is_dataclass(value):
                continue
            if any(item.name == "id" for item in dataclasses.fields(value)):
                found.add(value)
    assert found == set(RECORD_TYPES)
    assert len(RECORD_KINDS) == len(RECORD_TYPES)


def test_codec_imports_no_qt_and_no_benchmark_generator() -> None:
    finder = _Finder()
    finder.import_hook("prw.codec")
    names = set(finder.modules)
    assert "prw.synthetic_tear" not in names
    assert "prw.synthetic_line" not in names
    assert "sqlite3" not in names
    source = Path(prw.codec.__file__).read_text(encoding="utf-8")
    assert "sqlite3" not in source
    assert "PySide6" not in source
    # Qt is banned from the running process, not from third-party sources.
    # Pillow's own TYPE_CHECKING import of PIL.ImageQt never executes, so
    # the static walk reaches PySide6 through site-packages; the runtime
    # check below is the gate, and the walk above still guards prw's edges.
    completed = subprocess.run(
        [sys.executable, "-c", _RUNTIME_NO_QT, "prw.codec"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == []


def _id_name(record: object) -> object | None:
    """The value whose canonical JSON is the record's content id, if it has one."""
    if isinstance(record, VerifiedBytes):
        return record.content_hash
    if isinstance(record, AlgorithmRun):
        return run_id_inputs(record.provenance, record.status, record.attempt_id)
    if isinstance(record, ReadingHypothesis):
        return [record.run_id, record.content_mapping()]
    if isinstance(record, GraphemeHypothesis):
        return [
            record.run_id,
            record.reading_id,
            record.position,
            record.content_mapping(),
        ]
    if isinstance(record, _UNHASHED):
        return None
    if hasattr(record, "id_inputs"):
        inputs = record.id_inputs()
        if content_id(inputs) == record.id:
            return inputs
    if hasattr(record, "content_mapping"):
        mapping = record.content_mapping()
        if content_id(mapping) == record.id:
            return mapping
    raise AssertionError(f"{type(record).__name__} has no content-id name.")


def _with(record: AlgorithmRun | ValidationDecision, name: str, value: str) -> object:
    payload = json.loads(encode(record))
    payload[name] = value
    return decode(kind_of(record), canonical_json_bytes(payload))


def _with_restoration(
    record: ScholarlyRestoration, name: str, value: str
) -> ScholarlyRestoration:
    payload = json.loads(encode(record))
    payload[name] = value
    restored = decode(kind_of(record), canonical_json_bytes(payload))
    assert isinstance(restored, ScholarlyRestoration)
    return restored
