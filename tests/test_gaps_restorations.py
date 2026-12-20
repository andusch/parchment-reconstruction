"""In-memory GapRegion and ScholarlyRestoration records for the codec.

These tests do not write a gap row or a restoration row. Empty tables stay
empty. Supplied text lives only on a scholarly restoration. ``missing`` is
not a grapheme status.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from prw.codec import decode, encode, hashed_bytes
from prw.gaps import GapRegion, gap_region_id
from prw.identity import content_id
from prw.restorations import ScholarlyRestoration, scholarly_restoration_id
from prw.store import init_project

_ASSEMBLY = uuid.UUID("00000000-0000-4000-8000-000000000011")
_FRAME = uuid.UUID("00000000-0000-4000-8000-000000000012")
_RUN = uuid.UUID("00000000-0000-4000-8000-000000000013")
_GAP = uuid.UUID("00000000-0000-4000-8000-000000000014")
_GRAPHEME = uuid.UUID("00000000-0000-4000-8000-000000000015")
_CREATED = "2026-11-09T00:00:00Z"


def _human_gap() -> GapRegion:
    return GapRegion.create(
        assembly_id=_ASSEMBLY,
        geometry=((0.0, 0.0), (1.0, 0.0), (1.0, 1.0)),
        extent=((0.0, 0.0), (1.0, 1.0)),
        uncertainty=0.25,
        frame_id=_FRAME,
        producer="human",
    )


def _restoration() -> ScholarlyRestoration:
    return ScholarlyRestoration.create(
        supplied_content="\u03b1",
        gap_region_ids=(_GAP,),
        grapheme_ids=(_GRAPHEME,),
        cited_hypothesis_ids=(_ASSEMBLY,),
        producer="human",
        actor="local-operator",
        created_at=_CREATED,
    )


def test_gap_region_id_follows_the_data_model() -> None:
    human = _human_gap()
    assert human.id == gap_region_id(
        run_id=None,
        assembly_id=_ASSEMBLY,
        geometry=human.geometry,
        extent=human.extent,
        uncertainty=human.uncertainty,
        frame_id=_FRAME,
        producer="human",
    )
    assert human.id == content_id([_ASSEMBLY, human.gap_content()])
    machine = GapRegion.create(
        assembly_id=_ASSEMBLY,
        geometry=human.geometry,
        extent=human.extent,
        uncertainty=human.uncertainty,
        frame_id=_FRAME,
        producer="machine",
        run_id=_RUN,
    )
    assert machine.id == content_id([_RUN, _ASSEMBLY, machine.gap_content()])
    assert machine.id != human.id
    assert human.epistemic_class == "hypothesis"
    restored = decode("gap_region", encode(human))
    assert restored == human
    hashed = hashed_bytes(human)
    assert hashed is not None
    assert content_id(human.id_inputs()) == human.id


def test_scholarly_restoration_id_omits_created_at() -> None:
    row = _restoration()
    assert row.id == scholarly_restoration_id(
        supplied_content=row.supplied_content,
        editorial_convention="leiden",
        gap_region_ids=row.gap_region_ids,
        grapheme_ids=row.grapheme_ids,
        cited_hypothesis_ids=row.cited_hypothesis_ids,
        producer="human",
        actor=row.actor,
        created_at=_CREATED,
    )
    assert row.id == content_id(row.content_mapping())
    assert "created_at" not in row.content_mapping()
    later = ScholarlyRestoration.create(
        supplied_content=row.supplied_content,
        gap_region_ids=row.gap_region_ids,
        grapheme_ids=row.grapheme_ids,
        cited_hypothesis_ids=row.cited_hypothesis_ids,
        producer="human",
        actor=row.actor,
        created_at="2026-11-09T00:00:01Z",
    )
    assert later.id == row.id
    restored = decode("scholarly_restoration", encode(row))
    assert restored == row
    assert row.epistemic_class == "hypothesis"
    assert row.editorial_convention == "leiden"


def test_restoration_refuses_machine_nfd_and_missing_status() -> None:
    with pytest.raises(ValueError, match="machine is not a producer"):
        ScholarlyRestoration.create(
            supplied_content="\u03b1",
            gap_region_ids=(),
            grapheme_ids=(),
            cited_hypothesis_ids=(),
            producer="machine",  # type: ignore[arg-type]
            actor="local-operator",
            created_at=_CREATED,
        )
    with pytest.raises(ValueError, match="Unicode NFC"):
        ScholarlyRestoration.create(
            supplied_content="\u03b1\u0301",
            gap_region_ids=(),
            grapheme_ids=(),
            cited_hypothesis_ids=(),
            producer="human",
            actor="local-operator",
            created_at=_CREATED,
        )
    with pytest.raises(ValueError, match="leiden"):
        ScholarlyRestoration.create(
            supplied_content="\u03b1",
            gap_region_ids=(),
            grapheme_ids=(),
            cited_hypothesis_ids=(),
            producer="imported",
            actor="local-operator",
            created_at=_CREATED,
            editorial_convention="other",
        )


def test_human_gap_refuses_a_run_and_machine_gap_requires_one() -> None:
    with pytest.raises(ValueError, match="human gap has no run"):
        GapRegion.create(
            assembly_id=_ASSEMBLY,
            geometry=[],
            extent=[],
            uncertainty=0.0,
            frame_id=_FRAME,
            producer="human",
            run_id=_RUN,
        )
    with pytest.raises(ValueError, match="machine gap has a run"):
        GapRegion.create(
            assembly_id=_ASSEMBLY,
            geometry=[],
            extent=[],
            uncertainty=0.0,
            frame_id=_FRAME,
            producer="machine",
        )


def test_empty_gap_and_restoration_tables_stay_empty(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    project = init_project(tmp_path / "project", home=home, env={}, platform="linux")
    try:
        gaps = project.connection.execute(
            'SELECT COUNT(*) FROM "gap_region"'
        ).fetchone()
        restorations = project.connection.execute(
            'SELECT COUNT(*) FROM "scholarly_restoration"'
        ).fetchone()
        assert gaps is not None and int(gaps[0]) == 0
        assert restorations is not None and int(restorations[0]) == 0
    finally:
        project.close()
