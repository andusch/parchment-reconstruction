"""Working reconstruction ids omit absent fields and ignore created_at."""

import uuid

import pytest

from prw.reconstructions import working_reconstruction_id, working_reconstruction_label

_ASSEMBLY = uuid.UUID("00000000-0000-4000-8000-000000000010")
_READING = uuid.UUID("00000000-0000-4000-8000-000000000011")
_EARLIER = uuid.UUID("00000000-0000-4000-8000-000000000012")


def _id(
    *,
    name: str = "fol-12 trial B",
    chosen_reading_ids: tuple[uuid.UUID, ...] | None = None,
    supersedes_id: uuid.UUID | None = None,
    created_at: str = "2020-01-01T00:00:00+00:00",
) -> uuid.UUID:
    return working_reconstruction_id(
        name=name,
        assembly_id=_ASSEMBLY,
        chosen_reading_ids=chosen_reading_ids,
        operator_id="local-operator",
        session_id="session-1",
        supersedes_id=supersedes_id,
        created_at=created_at,
    )


def test_label_names_a_hypothesis() -> None:
    assert (
        working_reconstruction_label("fol-12 trial B")
        == "Working reconstruction (hypothesis): fol-12 trial B"
    )


def test_id_omits_absent_fields_and_ignores_created_at() -> None:
    first = _id()
    assert first == _id(created_at="2024-05-01T12:00:00+00:00")
    assert first != _id(chosen_reading_ids=())
    assert first != _id(chosen_reading_ids=(_READING,))
    renamed = _id(name="fol-12 trial C", supersedes_id=_EARLIER)
    assert renamed != first
    assert renamed == _id(name="fol-12 trial C", supersedes_id=_EARLIER)


def test_name_and_timestamp_are_checked() -> None:
    with pytest.raises(ValueError, match="one line"):
        working_reconstruction_label("  spaced")
    with pytest.raises(ValueError, match="UTC ISO-8601"):
        _id(created_at="2020-01-01T00:00:00")
