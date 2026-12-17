"""Working reconstruction ids omit absent fields and ignore created_at.

A recorded row is append-only. A rename inserts a new row and leaves the
earlier name in place.
"""

import sqlite3
import uuid
from pathlib import Path

import pytest

from prw.reconstruction_log import (
    commit_working_reconstruction,
    load_working_reconstructions,
)
from prw.reconstructions import (
    WorkingReconstruction,
    renamed_working_reconstruction,
    working_reconstruction_id,
    working_reconstruction_label,
)
from prw.review import LOCAL_OPERATOR
from prw.schema import StoreError
from prw.store import init_project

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


def _row(
    *,
    name: str = "fol-12 trial B",
    chosen_reading_ids: tuple[uuid.UUID, ...] | None = None,
    supersedes_id: uuid.UUID | None = None,
    created_at: str = "2020-01-01T00:00:00+00:00",
    session_id: str = "session-1",
) -> WorkingReconstruction:
    return WorkingReconstruction.create(
        name=name,
        assembly_id=_ASSEMBLY,
        chosen_reading_ids=chosen_reading_ids,
        operator_id=LOCAL_OPERATOR,
        session_id=session_id,
        supersedes_id=supersedes_id,
        created_at=created_at,
    )


def _project(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    return init_project(
        tmp_path / "project",
        home=home,
        env={},
        platform="linux",
    )


def test_record_appends_a_proposed_row_and_does_not_rewrite_it(tmp_path: Path) -> None:
    project = _project(tmp_path)
    try:
        first = _row()
        event = commit_working_reconstruction(project, first, actor=LOCAL_OPERATOR)
        assert event.status == "proposed"
        assert event.target_id == first.id
        assert event.actor == LOCAL_OPERATOR
        assert event.recorded_at == first.created_at
        again = commit_working_reconstruction(project, first, actor=LOCAL_OPERATOR)
        assert again.id == event.id
        stored = project.fetch("working_reconstruction", str(first.id))
        assert stored is not None
        assert stored["name"] == "fol-12 trial B"
        assert stored["epistemic_class"] == "hypothesis"
        assert stored["producer"] == "human"
        assert "chosen_reading_ids" not in stored
        assert "supersedes_id" not in stored
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            project.connection.execute(
                'UPDATE "working_reconstruction" SET "name" = \'other\''
            )
        assert project.fetch("working_reconstruction", str(first.id))["name"] == (
            "fol-12 trial B"
        )
        later = _row(created_at="2024-05-01T12:00:00+00:00")
        assert later.id == first.id
        with pytest.raises(StoreError, match="earlier row stays"):
            commit_working_reconstruction(project, later, actor=LOCAL_OPERATOR)
        assert (
            project.fetch("working_reconstruction", str(first.id))["created_at"]
            == first.created_at
        )
    finally:
        project.close()


def test_rename_inserts_a_new_row_and_keeps_the_earlier_name(tmp_path: Path) -> None:
    project = _project(tmp_path)
    try:
        first = _row(chosen_reading_ids=(_READING,))
        commit_working_reconstruction(project, first, actor=LOCAL_OPERATOR)
        renamed = renamed_working_reconstruction(
            first,
            name="fol-12 trial C",
            created_at="2020-01-02T00:00:00+00:00",
            operator_id=LOCAL_OPERATOR,
            session_id="session-1",
        )
        assert renamed.id != first.id
        assert renamed.supersedes_id == first.id
        assert renamed.assembly_id == first.assembly_id
        assert renamed.chosen_reading_ids == (_READING,)
        assert renamed.epistemic_class == "hypothesis"
        commit_working_reconstruction(project, renamed, actor=LOCAL_OPERATOR)
        loaded = load_working_reconstructions(project)
        assert [item.id for item in loaded] == [first.id, renamed.id]
        assert loaded[0].name == "fol-12 trial B"
        assert loaded[1].name == "fol-12 trial C"
        assert (
            working_reconstruction_label(loaded[1].name)
            == "Working reconstruction (hypothesis): fol-12 trial C"
        )
        with pytest.raises(ValueError, match="new name"):
            renamed_working_reconstruction(
                first,
                name=first.name,
                created_at="2020-01-03T00:00:00+00:00",
                operator_id=LOCAL_OPERATOR,
                session_id="session-1",
            )
    finally:
        project.close()
