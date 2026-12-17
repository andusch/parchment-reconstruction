"""Human readings: producer, text status, ids, and an append-only decision."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unicodedata
import uuid
from pathlib import Path

import pytest

from prw.identity import canonical_json_bytes, content_id
from prw.provenance import StatusEvent
from prw.readings import (
    GraphemeHypothesis,
    ReadingHypothesis,
    human_reading,
    require_grapheme_status,
)
from prw.readings_view import READING_NOTE, UNRANKED, reading_row
from prw.review import LOCAL_OPERATOR
from prw.store import init_project, open_project
from prw.validation import ValidationLog

_WHEN = "2026-12-17T12:00:00Z"
_LATER = "2026-12-17T12:00:01Z"
_REGION = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0))
_INK = "0,0;1,0;1,1"
_ANCHOR = uuid.UUID("00000000-0000-4000-8000-000000000010")
_FRAME = uuid.UUID("00000000-0000-4000-8000-000000000011")
_LINE = uuid.UUID("00000000-0000-4000-8000-000000000012")
_SESSION = "session-1"
_SYNC_NAMES = (
    "PRW_SYNC_ROOTS",
    "OneDrive",
    "OneDriveConsumer",
    "OneDriveCommercial",
)


def _human(
    text: str = "\u03b1",
    status: str = "human_read",
    *,
    session_id: str = _SESSION,
    supersedes_id: uuid.UUID | None = None,
    text_line_id: uuid.UUID | None = None,
) -> tuple[ReadingHypothesis, tuple[GraphemeHypothesis, ...]]:
    return human_reading(
        anchor_id=_ANCHOR,
        script="Grek",
        language="grc",
        operator_id=LOCAL_OPERATOR,
        session_id=session_id,
        frame_id=_FRAME,
        graphemes=((text, status, _REGION),),
        supersedes_id=supersedes_id,
        text_line_id=text_line_id,
    )


def _event(target_id: uuid.UUID) -> StatusEvent:
    return StatusEvent(
        id=uuid.uuid4(),
        target_id=target_id,
        status="proposed",
        recorded_at=_WHEN,
        actor=LOCAL_OPERATOR,
    )


@pytest.mark.parametrize(
    ("producer", "status"),
    [
        ("machine", "ocr_inferred"),
        ("human", "human_read"),
        ("human", "unclear"),
    ],
)
def test_producer_status_matrix_accepts_the_legal_pairs(
    producer: str, status: str
) -> None:
    assert require_grapheme_status(producer, status) == status


@pytest.mark.parametrize(
    ("producer", "status", "match"),
    [
        ("machine", "human_read", "ocr_inferred"),
        ("machine", "unclear", "ocr_inferred"),
        ("human", "ocr_inferred", "human_read or unclear"),
        ("imported", "ocr_inferred", "not created here"),
        ("imported", "human_read", "not created here"),
        ("machine", "missing", "missing is not a grapheme status"),
        ("human", "missing", "missing is not a grapheme status"),
        ("human", "htr_inferred", "ocr_inferred"),
        ("human", "human_validated", "validation decision"),
    ],
)
def test_producer_status_matrix_refuses_the_other_pairs(
    producer: str, status: str, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        require_grapheme_status(producer, status)


def test_human_reading_has_no_run_and_keeps_nfc_text() -> None:
    accented = "\u03ac"
    nfd = unicodedata.normalize("NFD", accented)
    assert nfd != accented
    final_sigma = "\u03c2"
    medial_sigma = "\u03c3"
    bare = "\u03b1"

    from_nfd, nfd_graphemes = _human(nfd)
    from_nfc, _nfc_graphemes = _human(accented)
    final, final_graphemes = _human(final_sigma)
    medial, _medial_graphemes = _human(medial_sigma)
    plain, _plain_graphemes = _human(bare)
    other_session, _other = _human(accented, session_id="session-2")

    assert from_nfd.run_id is None
    assert from_nfd.provenance_id is None
    assert from_nfd.producer == "human"
    assert from_nfd.epistemic_class == "interpretation"
    assert from_nfd.operator_id == LOCAL_OPERATOR
    assert from_nfd.texts == (accented,)
    assert from_nfd.id == from_nfc.id
    assert nfd_graphemes[0].text == accented
    assert nfd_graphemes[0].run_id is None
    assert nfd_graphemes[0].text_status == "human_read"
    assert from_nfd.id == content_id(from_nfd.content_mapping())
    assert "run_id" not in from_nfd.content_mapping()
    assert final_graphemes[0].text == final_sigma
    assert final.id != medial.id
    assert from_nfc.id != plain.id
    assert from_nfc.id != other_session.id
    assert from_nfd.content_bytes() == canonical_json_bytes(from_nfd.id_inputs())


def test_unclear_and_a_line_link_change_the_id_without_a_migration() -> None:
    clear, _clear_graphemes = _human("\u03b2", "human_read")
    unclear, unclear_graphemes = _human("\u03b2", "unclear")
    linked, _linked_graphemes = _human("\u03b2", text_line_id=_LINE)
    assert unclear.id != clear.id
    assert unclear_graphemes[0].text_status == "unclear"
    assert linked.text_line_id == _LINE
    assert linked.id != clear.id
    assert "text_line_id" in linked.content_mapping()
    assert "text_line_id" not in clear.content_mapping()


def test_a_revision_is_a_new_row_and_the_earlier_bytes_stay() -> None:
    earlier, earlier_graphemes = _human("\u03b1")
    before = earlier.content_bytes()
    grapheme_before = earlier_graphemes[0].content_bytes()
    revised, revised_graphemes = _human("\u03b1\u03b2", supersedes_id=earlier.id)
    assert revised.id != earlier.id
    assert revised.supersedes_id == earlier.id
    assert revised.producer == "human"
    assert revised.run_id is None
    assert earlier.content_bytes() == before
    assert earlier_graphemes[0].content_bytes() == grapheme_before
    assert earlier_graphemes[0].text_status == "human_read"
    assert revised_graphemes[0].reading_id == revised.id


def test_accept_leaves_the_reading_bytes_and_text_status() -> None:
    reading, graphemes = _human("\u03b1", "unclear")
    before = reading.content_bytes()
    grapheme_before = graphemes[0].content_bytes()
    mapping_before = canonical_json_bytes(reading.content_mapping())
    log = ValidationLog.create(
        readings=(reading,),
        graphemes=graphemes,
        status_events=tuple(
            _event(item) for item in (reading.id, *(item.id for item in graphemes))
        ),
    )
    accepted = log.decide(
        reading.id,
        "accept",
        actor=LOCAL_OPERATOR,
        decided_at=_LATER,
        comment="keep the human reading",
    )
    assert accepted.decision.decision == "accept"
    assert accepted.epistemic_class == "interpretation"
    assert accepted.target_kind == "reading"
    assert accepted.status_events == ()
    assert reading.content_bytes() == before
    assert reading.producer == "human"
    assert reading.epistemic_class == "interpretation"
    assert graphemes[0].text_status == "unclear"
    assert graphemes[0].content_bytes() == grapheme_before
    assert log.content_bytes(reading.id) == mapping_before
    assert log.epistemic_class(reading.id) == "interpretation"


def test_machine_reading_id_still_omits_a_human_operator() -> None:
    run_id = uuid.uuid4()
    provenance_id = uuid.uuid4()
    draft = ReadingHypothesis.create(
        run_id=run_id,
        anchor_id=_ANCHOR,
        texts=("\u03b1",),
        grapheme_ids=(uuid.uuid4(),),
        script="Grek",
        language="grc",
        provenance_id=provenance_id,
    )
    grapheme = GraphemeHypothesis.create(
        reading_id=draft.id,
        text="\u03b1",
        frame_id=_FRAME,
        ink_region=_REGION,
        run_id=run_id,
        position=0,
    )
    reading = ReadingHypothesis.create(
        run_id=run_id,
        anchor_id=_ANCHOR,
        texts=("\u03b1",),
        grapheme_ids=(grapheme.id,),
        script="Grek",
        language="grc",
        provenance_id=provenance_id,
    )
    assert reading.producer == "machine"
    assert reading.run_id == run_id
    assert grapheme.text_status == "ocr_inferred"
    assert "operator_id" not in reading.content_mapping()
    assert "operator_id" not in grapheme.content_mapping()
    assert reading.id == content_id([run_id, reading.content_mapping()])
    assert grapheme.id == content_id(
        [run_id, grapheme.reading_id, grapheme.position, grapheme.content_mapping()]
    )


def test_reading_row_keeps_class_producer_status_and_validation() -> None:
    reading, graphemes = human_reading(
        anchor_id=_ANCHOR,
        script="Grek",
        language="grc",
        operator_id=LOCAL_OPERATOR,
        session_id=_SESSION,
        frame_id=_FRAME,
        graphemes=(
            ("\u03b1", "human_read", _REGION),
            ("\u03b2", "unclear", _REGION),
        ),
    )
    row = reading_row(
        reading_id=reading.id,
        anchor_id=reading.anchor_id,
        text_line_id=None,
        texts=reading.texts,
        producer=reading.producer,
        text_statuses=tuple(item.text_status for item in graphemes),
        validation="accept",
    )
    line = row.line()
    assert row.epistemic_class == "interpretation"
    assert "class interpretation" in line
    assert "producer human" in line
    assert "text status human_read unclear" in line
    assert "validation accept" in line
    assert line.index("text status") < line.index("validation")
    assert READING_NOTE.startswith("Machine reading, interpretation, not validated.")
    assert "No accuracy claim on real manuscripts." in READING_NOTE
    assert UNRANKED == "unranked: no `htr` score"
    assert "htr" not in line


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    (home / "AppData" / "Local").mkdir(parents=True)
    return home


def _store_kwargs(home: Path) -> dict[str, object]:
    return {"home": home, "env": {}, "platform": "linux"}


def _env(home: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["LOCALAPPDATA"] = str(home / "AppData" / "Local")
    for name in _SYNC_NAMES:
        env.pop(name, None)
    return env


def _run(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "prw.cli", *args],
        capture_output=True,
        text=True,
        check=False,
        env=_env(home),
    )


def _add(home: Path, project: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return _run(
        home,
        "readings",
        "add",
        "--project",
        str(project),
        "--anchor",
        str(_ANCHOR),
        "--script",
        "Grek",
        "--language",
        "grc",
        "--session-id",
        _SESSION,
        "--frame-id",
        str(_FRAME),
        "--recorded-at",
        _WHEN,
        "--ink-region",
        _INK,
        *extra,
    )


def test_cli_adds_a_human_reading_and_lists_it_unranked(tmp_path: Path) -> None:
    home = _home(tmp_path)
    project = tmp_path / "project"
    store = init_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    store.close()
    added = _add(
        home,
        project,
        "--grapheme",
        "\u03b1=human_read",
        "--grapheme",
        "\u03b2=unclear",
        "--text-line",
        str(_LINE),
    )
    assert added.returncode == 0, added.stderr
    assert "No known sync folder detected" in added.stderr
    payload = json.loads(added.stdout)
    assert payload["record"] == "ReadingHypothesis"
    assert payload["banner"] == READING_NOTE
    assert payload["ranking"] == UNRANKED
    assert payload["producer"] == "human"
    assert payload["epistemic_class"] == "interpretation"
    assert payload["operator_id"] == "local-operator"
    assert payload["text"] == "\u03b1\u03b2"
    assert payload["text_line_id"] == str(_LINE)
    assert "run_id" not in payload
    assert '"scores"' not in added.stdout
    assert "channel" not in added.stdout
    assert [item["text_status"] for item in payload["graphemes"]] == [
        "human_read",
        "unclear",
    ]
    assert [item["status"] for item in payload["status_events"]] == [
        "proposed",
        "proposed",
        "proposed",
    ]
    assert "class interpretation" in payload["line"]
    assert "producer human" in payload["line"]
    assert "text status human_read unclear" in payload["line"]
    reading_id = payload["id"]

    listed = _run(home, "readings", "list", "--project", str(project))
    assert listed.returncode == 0, listed.stderr
    listing = json.loads(listed.stdout)
    assert listing["record"] == "ReadingList"
    assert listing["ranking"] == UNRANKED
    assert listing["readings"][0]["id"] == reading_id
    assert listing["readings"][0]["text_status"] == ["human_read", "unclear"]
    assert "validation" not in listing["readings"][0]
    assert "class interpretation" in listing["readings"][0]["line"]

    opened = open_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    try:
        stored = opened.fetch("reading_hypothesis", reading_id)
        assert stored is not None
        assert "run_id" not in stored
        assert stored["producer"] == "human"
        assert stored["epistemic_class"] == "interpretation"
        assert stored["text_line_id"] == str(_LINE)
        grapheme = opened.fetch(
            "grapheme_hypothesis", str(payload["graphemes"][0]["id"])
        )
        assert grapheme is not None
        assert grapheme["text_status"] == "human_read"
        assert "run_id" not in grapheme
        count = opened.connection.execute(
            'SELECT COUNT(*) FROM "scholarly_restoration"'
        ).fetchone()
        assert count is not None
        assert int(count[0]) == 0
    finally:
        opened.close()


def test_cli_accept_does_not_rewrite_the_reading_and_a_revision_is_new(
    tmp_path: Path,
) -> None:
    home = _home(tmp_path)
    project = tmp_path / "project"
    store = init_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    store.close()
    added = _add(home, project, "--grapheme", "\u03c2=human_read")
    assert added.returncode == 0, added.stderr
    payload = json.loads(added.stdout)
    reading_id = payload["id"]
    assert payload["text"] == "\u03c2"
    opened = open_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    before = opened.fetch("reading_hypothesis", reading_id)
    grapheme_id = str(payload["graphemes"][0]["id"])
    before_grapheme = opened.fetch("grapheme_hypothesis", grapheme_id)
    opened.close()

    accepted = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        reading_id,
        "--decision",
        "accept",
        "--comment",
        "keep the human reading",
    )
    assert accepted.returncode == 0, accepted.stderr
    decision = json.loads(accepted.stdout)
    assert decision["decision"] == "accept"
    assert decision["epistemic_class"] == "interpretation"
    assert decision["status_events"] == []

    listed = _run(
        home,
        "readings",
        "list",
        "--project",
        str(project),
        "--anchor",
        str(_ANCHOR),
    )
    assert listed.returncode == 0, listed.stderr
    row = json.loads(listed.stdout)["readings"][0]
    assert row["validation"] == "accept"
    assert row["text_status"] == ["human_read"]
    assert "class interpretation" in row["line"]
    assert "producer human" in row["line"]
    assert "validation accept" in row["line"]
    assert row["line"].index("text status") < row["line"].index("validation")

    revised = _add(
        home,
        project,
        "--grapheme",
        "\u03b1=unclear",
        "--supersedes",
        reading_id,
        "--session-id",
        "session-2",
    )
    assert revised.returncode == 0, revised.stderr
    revision = json.loads(revised.stdout)
    assert revision["id"] != reading_id
    assert revision["supersedes_id"] == reading_id
    assert revision["producer"] == "human"
    assert "run_id" not in revision

    duplicate = _add(home, project, "--grapheme", "\u03c2=human_read")
    assert duplicate.returncode == 2
    assert duplicate.stdout == ""
    assert "inserted once" in duplicate.stderr

    refused = _add(home, project, "--grapheme", "\u03b1=missing", "--session-id", "s3")
    assert refused.returncode == 2
    assert refused.stdout == ""
    assert "missing is not a grapheme status" in refused.stderr

    machine_status = _add(
        home, project, "--grapheme", "\u03b1=ocr_inferred", "--session-id", "s4"
    )
    assert machine_status.returncode == 2
    assert "human_read or unclear" in machine_status.stderr

    checked = open_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    try:
        assert checked.fetch("reading_hypothesis", reading_id) == before
        assert checked.fetch("grapheme_hypothesis", grapheme_id) == before_grapheme
        assert before_grapheme is not None
        assert before_grapheme["text_status"] == "human_read"
        count = checked.connection.execute(
            'SELECT COUNT(*) FROM "reading_hypothesis"'
        ).fetchone()
        assert count is not None
        assert int(count[0]) == 2
    finally:
        checked.close()


def test_cli_refuses_a_bad_anchor(tmp_path: Path) -> None:
    home = _home(tmp_path)
    project = tmp_path / "project"
    assert _run(home, "project", "init", str(project)).returncode == 0
    refused = _run(
        home,
        "readings",
        "add",
        "--project",
        str(project),
        "--anchor",
        "not-a-uuid",
        "--script",
        "Grek",
        "--language",
        "grc",
        "--session-id",
        _SESSION,
        "--frame-id",
        str(_FRAME),
        "--ink-region",
        _INK,
        "--grapheme",
        "a=human_read",
    )
    assert refused.returncode == 2
    assert refused.stdout == ""
    assert "anchor is a UUID." in refused.stderr
