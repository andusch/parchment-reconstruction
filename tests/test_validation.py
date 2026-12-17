"""Validation decisions: blocked assembly accept, contested assemblies."""

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from prw.identity import canonical_json_bytes
from prw.joins import JoinHypothesis
from prw.provenance import AssemblyContent, HypothesisStatus, Score, StatusEvent
from prw.readings import GraphemeHypothesis, ReadingHypothesis
from prw.review import LOCAL_OPERATOR
from prw.store import ProjectStore, init_project, open_project
from prw.validation import (
    ACCEPT_BLOCKED,
    HYPOTHESIS_BANNER,
    AssemblyAcceptanceBlocked,
    ValidationLog,
    commit_validation,
    load_validation_log,
)

_WHEN = "2026-12-17T12:00:00Z"
_LATER = "2026-12-17T12:00:01Z"
_SYNC_NAMES = (
    "PRW_SYNC_ROOTS",
    "OneDrive",
    "OneDriveConsumer",
    "OneDriveCommercial",
)


def _join() -> JoinHypothesis:
    run_id = uuid.uuid4()
    return JoinHypothesis.create(
        run_id=run_id,
        fragment_a_id=uuid.uuid4(),
        edge_a_id=uuid.uuid4(),
        fragment_b_id=uuid.uuid4(),
        edge_b_id=uuid.uuid4(),
        transform_id=uuid.uuid4(),
        scores=(
            Score(
                value=1.0,
                run_id=run_id,
                channel="physical",
                hypothesis_type="join",
            ),
        ),
        provenance_id=uuid.uuid4(),
    )


def _assembly(*joins: JoinHypothesis) -> AssemblyContent:
    run_id = uuid.uuid4()
    return AssemblyContent.create(
        page_frame_id=uuid.uuid4(),
        producer="machine",
        join_ids=tuple(item.id for item in joins),
        scores=(
            Score(
                value=2.0,
                run_id=run_id,
                channel="physical",
                hypothesis_type="assembly",
            ),
        ),
        run_id=run_id,
    )


def _reading() -> tuple[ReadingHypothesis, GraphemeHypothesis]:
    run_id = uuid.uuid4()
    provenance_id = uuid.uuid4()
    anchor_id = uuid.uuid4()
    draft = ReadingHypothesis.create(
        run_id=run_id,
        anchor_id=anchor_id,
        texts=("\u03b1",),
        grapheme_ids=(uuid.uuid4(),),
        script="Grek",
        language="grc",
        provenance_id=provenance_id,
    )
    grapheme = GraphemeHypothesis.create(
        reading_id=draft.id,
        text="\u03b1",
        frame_id=uuid.uuid4(),
        ink_region=((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
        run_id=run_id,
        position=0,
    )
    reading = ReadingHypothesis.create(
        run_id=run_id,
        anchor_id=anchor_id,
        texts=("\u03b1",),
        grapheme_ids=(grapheme.id,),
        script="Grek",
        language="grc",
        provenance_id=provenance_id,
    )
    assert reading.id == draft.id
    return reading, grapheme


def _event(
    target_id: uuid.UUID,
    status: HypothesisStatus,
    recorded_at: str = _WHEN,
) -> StatusEvent:
    return StatusEvent(
        id=uuid.uuid4(),
        target_id=target_id,
        status=status,
        recorded_at=recorded_at,
        actor=LOCAL_OPERATOR,
    )


def _log_for(
    join: JoinHypothesis,
    *assemblies: AssemblyContent,
    join_status: HypothesisStatus = "proposed",
    readings: tuple[ReadingHypothesis, ...] = (),
    graphemes: tuple[GraphemeHypothesis, ...] = (),
) -> ValidationLog:
    events = [_event(join.id, "proposed")]
    if join_status != "proposed":
        events.append(_event(join.id, join_status, _LATER))
    for assembly in assemblies:
        events.append(_event(assembly.id, "proposed"))
    for reading in readings:
        events.append(_event(reading.id, "proposed"))
    for grapheme in graphemes:
        events.append(_event(grapheme.id, "proposed"))
    return ValidationLog.create(
        joins=(join,),
        assemblies=assemblies,
        readings=readings,
        graphemes=graphemes,
        status_events=tuple(events),
    )


def _decide(
    log: ValidationLog,
    target_id: uuid.UUID,
    decision: str,
    comment: str | None = None,
) -> object:
    return log.decide(
        target_id,
        decision,
        actor=LOCAL_OPERATOR,
        decided_at=_LATER,
        comment=comment,
    )


def test_rejecting_a_join_marks_containing_assemblies_contested() -> None:
    join = _join()
    other = _join()
    contained = _assembly(join)
    also = _assembly(join, other)
    outside = _assembly(other)
    before = {
        item.id: item.content_bytes()
        for item in (join, other, contained, also, outside)
    }
    log = ValidationLog.create(
        joins=(join, other),
        assemblies=(contained, also, outside),
        status_events=tuple(
            _event(item, "proposed")
            for item in (
                join.id,
                other.id,
                contained.id,
                also.id,
                outside.id,
            )
        ),
    )
    result = _decide(log, join.id, "reject")
    assert result.decision.decision == "reject"
    assert result.decision.actor == LOCAL_OPERATOR
    assert result.target_kind == "join"
    assert result.epistemic_class == "hypothesis"
    assert not hasattr(result, "rank")
    assert [event.status for event in result.status_events] == [
        "rejected-via-ValidationDecision",
        "contested",
        "contested",
    ]
    assert result.status_events[0].target_id == join.id
    expected = tuple(sorted((contained.id, also.id), key=lambda item: item.bytes))
    assert tuple(event.target_id for event in result.status_events[1:]) == expected
    assert log.current_status(join.id) == "rejected-via-ValidationDecision"
    assert log.current_status(contained.id) == "contested"
    assert log.current_status(also.id) == "contested"
    assert log.current_status(outside.id) == "proposed"
    assert log.epistemic_class(join.id) == "hypothesis"
    assert log.epistemic_class(contained.id) == "hypothesis"
    for item_id, payload in before.items():
        assert log.content_bytes(item_id) == payload
    again = _decide(log, join.id, "reject")
    assert [item.decision for item in log.decisions()] == ["reject", "reject"]
    assert again.decision.id != result.decision.id
    assert log.current_status(contained.id) == "contested"


def test_accepting_an_assembly_is_blocked_when_a_contained_join_is_rejected() -> None:
    join = _join()
    assembly = _assembly(join)
    for status in ("rejected", "rejected-via-ValidationDecision"):
        log = _log_for(join, assembly, join_status=status)  # type: ignore[arg-type]
        before_decisions = log.decisions()
        before_events = log.status_events()
        try:
            _decide(log, assembly.id, "accept")
        except AssemblyAcceptanceBlocked as exc:
            assert str(exc) == ACCEPT_BLOCKED
        else:
            raise AssertionError("accept should be blocked")
        assert log.decisions() == before_decisions
        assert log.status_events() == before_events
        assert log.current_status(assembly.id) == "proposed"
        assert log.epistemic_class(assembly.id) == "hypothesis"


def test_accept_defer_and_an_invalidated_join_leave_status_unchanged() -> None:
    join = _join()
    assembly = _assembly(join)
    clear = _log_for(join, assembly)
    accepted = _decide(clear, assembly.id, "accept", comment="")
    assert accepted.decision.decision == "accept"
    assert accepted.decision.comment is None
    assert accepted.status_events == ()
    assert clear.current_status(assembly.id) == "proposed"
    deferred = _decide(clear, join.id, "defer", comment="later")
    assert deferred.decision.comment == "later"
    assert deferred.status_events == ()
    assert clear.current_status(join.id) == "proposed"

    blocked = _log_for(join, assembly, join_status="invalidated")
    allowed = _decide(blocked, assembly.id, "accept")
    assert allowed.decision.decision == "accept"
    assert allowed.status_events == ()
    assert blocked.current_status(join.id) == "invalidated"
    assert blocked.current_status(assembly.id) == "proposed"


def test_accepting_a_reading_does_not_retype_it() -> None:
    join = _join()
    reading, grapheme = _reading()
    reading_bytes = canonical_json_bytes(reading.content_mapping())
    grapheme_bytes = canonical_json_bytes(grapheme.content_mapping())
    log = _log_for(join, readings=(reading,), graphemes=(grapheme,))
    accepted = _decide(log, reading.id, "accept")
    rejected = _decide(log, grapheme.id, "reject")
    assert accepted.target_kind == "reading"
    assert accepted.epistemic_class == "interpretation"
    assert accepted.status_events == ()
    assert reading.epistemic_class == "interpretation"
    assert reading.producer == "machine"
    assert grapheme.text_status == "ocr_inferred"
    assert grapheme.epistemic_class == "interpretation"
    assert canonical_json_bytes(reading.content_mapping()) == reading_bytes
    assert canonical_json_bytes(grapheme.content_mapping()) == grapheme_bytes
    assert log.content_bytes(reading.id) == reading_bytes
    assert log.content_bytes(grapheme.id) == grapheme_bytes
    assert rejected.status_events[0].status == "rejected-via-ValidationDecision"
    assert rejected.status_events[0].target_id == grapheme.id
    assert grapheme.text_status == "ocr_inferred"
    assert log.epistemic_class(reading.id) == "interpretation"


def test_rejecting_an_assembly_does_not_rewrite_it_or_mark_a_join() -> None:
    join = _join()
    assembly = _assembly(join)
    payload = assembly.content_bytes()
    log = _log_for(join, assembly)
    result = _decide(log, assembly.id, "reject")
    assert [event.status for event in result.status_events] == [
        "rejected-via-ValidationDecision"
    ]
    assert result.status_events[0].target_id == assembly.id
    assert log.current_status(join.id) == "proposed"
    assert log.content_bytes(assembly.id) == payload
    assert "contested" not in [event.status for event in result.status_events]


def test_a_missing_target_or_contained_join_writes_nothing() -> None:
    join = _join()
    assembly = _assembly(join)
    log = _log_for(join, assembly)
    missing = uuid.uuid4()
    try:
        _decide(log, missing, "reject")
    except ValueError as exc:
        assert str(exc) == "No hypothesis has that id."
    else:
        raise AssertionError("missing target")
    assert log.decisions() == ()

    stranger = _assembly(_join())
    orphan = ValidationLog.create(
        joins=(join,),
        assemblies=(stranger,),
        status_events=(
            _event(join.id, "proposed"),
            _event(stranger.id, "proposed"),
        ),
    )
    # stranger cites a join that was not given to this log
    assert stranger.join_ids != (join.id,)
    try:
        _decide(orphan, stranger.id, "accept")
    except ValueError as exc:
        assert str(exc) == "A contained join is not in this validation log."
    else:
        raise AssertionError("unknown contained join")
    assert orphan.decisions() == ()


def test_validation_module_leaves_the_review_session_alone() -> None:
    source = Path("src/prw/validation.py").read_text(encoding="utf-8")
    assert "ReviewSession" not in source
    assert "PySide" not in source
    assert "PyQt" not in source
    assert "synthetic_tear" not in source
    assert HYPOTHESIS_BANNER == "Every join is a hypothesis. Rank 1 is not a mate."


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


def _insert_join(store: ProjectStore, join: JoinHypothesis) -> None:
    store.insert(
        "join_hypothesis",
        {
            "id": join.id,
            "run_id": join.run_id,
            "fragment_a_id": join.fragment_a_id,
            "edge_a_id": join.edge_a_id,
            "fragment_b_id": join.fragment_b_id,
            "edge_b_id": join.edge_b_id,
            "transform_id": join.transform_id,
            "producer": join.producer,
            "scores": [
                {
                    "value": item.value,
                    "run_id": item.run_id,
                    "channel": item.channel,
                    "hypothesis_type": item.hypothesis_type,
                }
                for item in join.scores
            ],
            "provenance_id": join.provenance_id,
        },
    )


def _insert_assembly(store: ProjectStore, assembly: AssemblyContent) -> None:
    row: dict[str, object] = {
        "id": assembly.id,
        "page_frame_id": assembly.page_frame_id,
        "join_ids": list(assembly.join_ids),
        "placements": [],
        "unplaced_fragment_ids": list(assembly.unplaced_fragment_ids),
        "producer": assembly.producer,
        "scores": [
            {
                "value": item.value,
                "run_id": item.run_id,
                "channel": item.channel,
                "hypothesis_type": item.hypothesis_type,
            }
            for item in assembly.scores
        ],
    }
    if assembly.run_id is not None:
        row["run_id"] = assembly.run_id
    if assembly.provenance_id is not None:
        row["provenance_id"] = assembly.provenance_id
    store.insert("assembly_hypothesis", row)


def _insert_reading(store: ProjectStore, reading: ReadingHypothesis) -> None:
    store.insert(
        "reading_hypothesis",
        {
            "id": reading.id,
            "run_id": reading.run_id,
            "anchor_id": reading.anchor_id,
            "grapheme_ids": list(reading.grapheme_ids),
            "script": reading.script,
            "language": reading.language,
            "producer": reading.producer,
            "epistemic_class": reading.epistemic_class,
            "provenance_id": reading.provenance_id,
        },
    )


def _insert_grapheme(store: ProjectStore, grapheme: GraphemeHypothesis) -> None:
    store.insert(
        "grapheme_hypothesis",
        {
            "id": grapheme.id,
            "reading_id": grapheme.reading_id,
            "text": grapheme.text,
            "text_status": grapheme.text_status,
            "epistemic_class": grapheme.epistemic_class,
            "ink_region_frame_id": grapheme.ink_region_frame_id,
            "ink_region": [list(point) for point in grapheme.ink_region],
            "producer": grapheme.producer,
            "run_id": grapheme.run_id,
            "position": grapheme.position,
        },
    )


def _insert_status(store: ProjectStore, event: StatusEvent) -> None:
    store.insert(
        "status_event",
        {
            "id": event.id,
            "target_id": event.target_id,
            "status": event.status,
            "recorded_at": event.recorded_at,
            "actor": event.actor,
        },
    )


def _count(store: ProjectStore, table: str) -> int:
    row = store.connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
    assert row is not None
    return int(row[0])


def test_cli_reject_marks_a_stored_assembly_contested_and_accept_is_blocked(
    tmp_path: Path,
) -> None:
    home = _home(tmp_path)
    project = tmp_path / "project"
    store = init_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    join = _join()
    assembly = _assembly(join)
    reading, grapheme = _reading()
    _insert_join(store, join)
    _insert_assembly(store, assembly)
    _insert_reading(store, reading)
    _insert_grapheme(store, grapheme)
    for target in (join.id, assembly.id, reading.id, grapheme.id):
        _insert_status(store, _event(target, "proposed"))
    before_join = store.fetch("join_hypothesis", str(join.id))
    before_assembly = store.fetch("assembly_hypothesis", str(assembly.id))
    before_reading = store.fetch("reading_hypothesis", str(reading.id))
    before_grapheme = store.fetch("grapheme_hypothesis", str(grapheme.id))
    store.close()

    rejected = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        str(join.id),
        "--decision",
        "reject",
    )
    assert rejected.returncode == 0, rejected.stderr
    assert "No known sync folder detected" in rejected.stderr
    payload = json.loads(rejected.stdout)
    assert payload["record"] == "ValidationDecision"
    assert payload["banner"] == HYPOTHESIS_BANNER
    assert payload["decision"] == "reject"
    assert payload["actor"] == "local-operator"
    assert payload["target_kind"] == "join"
    assert payload["epistemic_class"] == "hypothesis"
    assert payload["target_hypothesis_id"] == str(join.id)
    assert [item["status"] for item in payload["status_events"]] == [
        "rejected-via-ValidationDecision",
        "contested",
    ]
    assert payload["status_events"][1]["target_id"] == str(assembly.id)
    assert "correct_join" not in rejected.stdout
    assert "is a mate" not in rejected.stdout

    blocked = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        str(assembly.id),
        "--decision",
        "accept",
    )
    assert blocked.returncode == 2
    assert blocked.stdout == ""
    assert ACCEPT_BLOCKED in blocked.stderr

    accepted = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        str(reading.id),
        "--decision",
        "accept",
        "--comment",
        "keep the machine reading",
    )
    assert accepted.returncode == 0, accepted.stderr
    reading_payload = json.loads(accepted.stdout)
    assert reading_payload["decision"] == "accept"
    assert reading_payload["epistemic_class"] == "interpretation"
    assert reading_payload["target_kind"] == "reading"
    assert reading_payload["status_events"] == []
    assert reading_payload["comment"] == "keep the machine reading"
    assert reading_payload["banner"] == HYPOTHESIS_BANNER

    opened = open_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    try:
        assert opened.fetch("join_hypothesis", str(join.id)) == before_join
        assert opened.fetch("assembly_hypothesis", str(assembly.id)) == before_assembly
        assert opened.fetch("reading_hypothesis", str(reading.id)) == before_reading
        assert opened.fetch("grapheme_hypothesis", str(grapheme.id)) == before_grapheme
        assert before_grapheme is not None
        assert before_grapheme["text_status"] == "ocr_inferred"
        assert before_reading is not None
        assert before_reading["epistemic_class"] == "interpretation"
        loaded = load_validation_log(opened)
        assert loaded.current_status(join.id) == "rejected-via-ValidationDecision"
        assert loaded.current_status(assembly.id) == "contested"
        assert loaded.current_status(reading.id) == "proposed"
        assert [item.decision for item in loaded.decisions()] == ["reject", "accept"]
        assert _count(opened, "assembly_hypothesis") == 1
        assert _count(opened, "validation_decision") == 2
    finally:
        opened.close()


def test_cli_decide_on_a_ranked_join_keeps_the_hypothesis(tmp_path: Path) -> None:
    from prw.synthetic_tear import generate_synthetic_leaf

    home = _home(tmp_path)
    generate_synthetic_leaf(
        tmp_path / "benchmarks",
        images_dir=tmp_path / "images",
        missing_fragment_percentage=0.0,
        edge_erosion=0.0,
        rotation=0.0,
        lighting_variation=0.0,
        random_seed=3,
        code_version="test-code",
    )
    fragments = sorted((tmp_path / "images").glob("fragment-*.tif"))
    assert len(fragments) >= 3
    project = tmp_path / "project"
    assert _run(home, "project", "init", str(project)).returncode == 0
    ranked = _run(
        home,
        "rank",
        "--project",
        str(project),
        "--image",
        "piece-a",
        str(fragments[0]),
        "--image",
        "piece-b",
        str(fragments[2]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--pixels-per-mm",
        "10",
        "--uncertainty",
        "0.1",
    )
    assert ranked.returncode == 0, ranked.stderr
    printed = json.loads(ranked.stdout)
    assert printed["joins"][0]["epistemic_class"] == "hypothesis"
    target = printed["joins"][0]["id"]
    opened = open_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    before = opened.fetch("join_hypothesis", target)
    opened.close()

    decided = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        target,
        "--decision",
        "reject",
    )
    assert decided.returncode == 0, decided.stderr
    payload = json.loads(decided.stdout)
    assert payload["banner"] == "Every join is a hypothesis. Rank 1 is not a mate."
    assert payload["decision"] == "reject"
    assert payload["epistemic_class"] == "hypothesis"
    assert payload["target_kind"] == "join"
    assert payload["status_events"][0]["status"] == "rejected-via-ValidationDecision"
    assert payload["status_events"][0]["target_id"] == target
    assert len(payload["status_events"]) == 1

    reread = json.loads(
        _run(home, "project", "info", str(project), "--decisions").stdout
    )
    assert reread["decisions"][0]["decision"] == "reject"
    assert reread["decisions"][0]["target_hypothesis_id"] == target
    assert reread["decisions"][0]["actor"] == "local-operator"
    checked = open_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    try:
        assert checked.fetch("join_hypothesis", target) == before
    finally:
        checked.close()


def test_commit_appends_and_a_later_open_reads_the_same_rows(
    tmp_path: Path,
) -> None:
    home = _home(tmp_path)
    project = tmp_path / "project"
    store = init_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    join = _join()
    assembly = _assembly(join)
    _insert_join(store, join)
    _insert_assembly(store, assembly)
    _insert_status(store, _event(join.id, "proposed"))
    _insert_status(store, _event(assembly.id, "proposed"))
    log = load_validation_log(store)
    result = log.decide(
        join.id,
        "defer",
        actor=LOCAL_OPERATOR,
        decided_at=_WHEN,
    )
    commit_validation(store, result)
    store.close()

    again = open_project(project, **_store_kwargs(home))  # type: ignore[arg-type]
    try:
        loaded = load_validation_log(again)
        assert loaded.decisions()[0].decision == "defer"
        assert loaded.current_status(join.id) == "proposed"
        assert loaded.current_status(assembly.id) == "proposed"
        refused = _run(
            home,
            "decide",
            "--project",
            str(project),
            "--target",
            "not-a-uuid",
            "--decision",
            "accept",
        )
        assert refused.returncode == 2
        assert refused.stdout == ""
        assert "target is a UUID." in refused.stderr
    finally:
        again.close()
