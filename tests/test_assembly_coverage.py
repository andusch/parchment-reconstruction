"""Assembly coverage at a predeclared N against the frozen synthetic page."""

import inspect
import json
import uuid
from pathlib import Path

from prw.assembly_coverage import write_assembly_coverage
from prw.identity import ABSENT, hash_value
from prw.provenance import AssemblyContent, Placement, ProvenanceEnvelope
from prw.synthetic_tear import generate_synthetic_leaf

_CODE = "test-code"


def _envelope() -> ProvenanceEnvelope:
    return ProvenanceEnvelope.create(
        source_hashes=(hash_value(b"fixture-source"),),
        parameters={
            "page_origin": "minimum_corner",
            "score": "join_score_sum_minus_range_penalty",
        },
        algorithm_name="rigid_assembly_search",
        algorithm_version="3",
        code_version=_CODE,
        decoder_name="tiff",
        decoder_version="1",
    )


def _assembly(
    envelope: ProvenanceEnvelope,
    page_frame_id: uuid.UUID,
    placed: tuple[uuid.UUID, ...],
    unplaced: tuple[uuid.UUID, ...] = (),
) -> AssemblyContent:
    return AssemblyContent.create(
        page_frame_id=page_frame_id,
        producer="machine",
        placements=tuple(
            Placement(
                fragment_id=fragment_id,
                outline_revision_id=uuid.uuid4(),
                transform_id=uuid.uuid4(),
            )
            for fragment_id in placed
        ),
        unplaced_fragment_ids=unplaced,
        provenance_id=envelope.id,
    )


def test_assembly_coverage_reports_distribution_across_top_n(
    tmp_path: Path,
) -> None:
    benchmarks = tmp_path / "benchmarks"
    images = tmp_path / "images"
    leaf = generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0.0,
        edge_erosion=0.1,
        rotation=0.2,
        lighting_variation=0.0,
        random_seed=7,
        code_version=_CODE,
    )
    labels = (benchmarks / "labels.json").read_bytes()
    provenance = (benchmarks / "provenance.json").read_bytes()
    fixture_ids = [fragment.id for fragment in leaf.fragments]
    assert len(fixture_ids) == 4
    envelope = _envelope()
    page_frame_id = leaf.page_frame.id
    project_a, project_b, project_c, project_d = (uuid.uuid4() for _ in range(4))
    correspondence = {
        project_a: fixture_ids[0],
        project_b: fixture_ids[1],
        project_c: fixture_ids[2],
        project_d: fixture_ids[3],
    }
    assembly_1 = _assembly(
        envelope,
        page_frame_id,
        placed=(project_a, project_b),
        unplaced=(project_c, project_d),
    )
    assembly_2 = _assembly(
        envelope,
        page_frame_id,
        placed=(project_a,),
        unplaced=(project_b, project_c, project_d),
    )
    assembly_3 = _assembly(envelope, page_frame_id, placed=(), unplaced=())
    report = write_assembly_coverage(
        benchmarks,
        envelope=envelope,
        ranked_assemblies=(assembly_1, assembly_2, assembly_3),
        n=2,
        correspondence=correspondence,
    )
    body = json.loads(report.read_bytes())
    assert body["metric"] == "assembly_coverage"
    assert body["n"] == 2
    assert body["algorithm_name"] == "rigid_assembly_search"
    assert body["parameter_hash"] == envelope.parameter_hash
    assert body["code_version"] == envelope.code_version
    assert body["model_hash"] == ABSENT
    assert body["random_seed"] == ABSENT
    assert body["label_file_hash"] == hash_value(labels)
    assert body["reference"] == "frozen kind: page row"
    assert body["fixture_fragment_count"] == 4
    assert body["does_not_measure"] == "real-manuscript coverage"
    assert body["limiting_questions"] == ["Q-SCI-15"]
    assert len(body["assembly_list"]) == 2
    first, second = body["assembly_list"]
    assert first["rank"] == 1
    assert first["assembly_id"] == str(assembly_1.id)
    assert first["placed_count"] == 2
    assert first["unplaced_count"] == 2
    assert first["gap_count"] == 0
    assert first["coverage"] == 0.5
    assert second["rank"] == 2
    assert second["assembly_id"] == str(assembly_2.id)
    assert second["placed_count"] == 1
    assert second["unplaced_count"] == 3
    assert second["gap_count"] == 0
    assert second["coverage"] == 0.25
    assert len(body["unscored_assemblies"]) == 1
    assert body["unscored_assemblies"][0]["assembly_id"] == str(assembly_3.id)
    assert body["unscored_assemblies"][0]["status"] == "unscored"
    assert body["previous_report"] == ABSENT
    assert body["previous_report_statement"] == (
        "No previous assembly-coverage report exists."
    )
    assert "best" not in body
    assert "threshold" not in body
    assert (benchmarks / "labels.json").read_bytes() == labels
    assert (benchmarks / "provenance.json").read_bytes() == provenance


def test_assembly_coverage_records_gap_counts(tmp_path: Path) -> None:
    benchmarks = tmp_path / "benchmarks"
    images = tmp_path / "images"
    leaf = generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0.0,
        edge_erosion=0.1,
        rotation=0.2,
        lighting_variation=0.0,
        random_seed=7,
        code_version=_CODE,
    )
    fixture_ids = [fragment.id for fragment in leaf.fragments]
    envelope = _envelope()
    project_a, project_b = uuid.uuid4(), uuid.uuid4()
    correspondence = {project_a: fixture_ids[0], project_b: fixture_ids[1]}
    assembly = _assembly(
        envelope,
        leaf.page_frame.id,
        placed=(project_a,),
        unplaced=(project_b,),
    )
    report = write_assembly_coverage(
        benchmarks,
        envelope=envelope,
        ranked_assemblies=(assembly,),
        n=1,
        correspondence=correspondence,
        gap_counts={assembly.id: 2},
    )
    body = json.loads(report.read_bytes())
    assert len(body["assembly_list"]) == 1
    entry = body["assembly_list"][0]
    assert entry["gap_count"] == 2
    assert entry["placed_count"] == 1
    assert entry["unplaced_count"] == 1
    assert entry["coverage"] == 0.25


def test_assembly_coverage_with_no_assemblies_scores_empty_list(
    tmp_path: Path,
) -> None:
    benchmarks = tmp_path / "benchmarks"
    images = tmp_path / "images"
    generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0.0,
        edge_erosion=0.1,
        rotation=0.2,
        lighting_variation=0.0,
        random_seed=7,
        code_version=_CODE,
    )
    labels = (benchmarks / "labels.json").read_bytes()
    envelope = _envelope()
    report = write_assembly_coverage(
        benchmarks,
        envelope=envelope,
        ranked_assemblies=(),
        n=2,
        correspondence={},
    )
    body = json.loads(report.read_bytes())
    assert body["assembly_list"] == []
    assert body["unscored_assemblies"] == []
    assert body["fixture_fragment_count"] == 4
    assert (benchmarks / "labels.json").read_bytes() == labels


def test_assembly_coverage_previous_report_chains(tmp_path: Path) -> None:
    benchmarks = tmp_path / "benchmarks"
    images = tmp_path / "images"
    leaf = generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0.0,
        edge_erosion=0.1,
        rotation=0.2,
        lighting_variation=0.0,
        random_seed=7,
        code_version=_CODE,
    )
    labels = (benchmarks / "labels.json").read_bytes()
    fixture_ids = [fragment.id for fragment in leaf.fragments]
    envelope = _envelope()
    project_a = uuid.uuid4()
    correspondence = {project_a: fixture_ids[0]}
    assembly = _assembly(envelope, leaf.page_frame.id, placed=(project_a,), unplaced=())
    first = write_assembly_coverage(
        benchmarks,
        envelope=envelope,
        ranked_assemblies=(assembly,),
        n=1,
        correspondence=correspondence,
    )
    first_bytes = first.read_bytes()
    second = write_assembly_coverage(
        benchmarks,
        envelope=envelope,
        ranked_assemblies=(assembly,),
        n=1,
        correspondence=correspondence,
    )
    assert first.read_bytes() == first_bytes
    body = json.loads(second.read_bytes())
    assert body["previous_report"] == first.name
    assert body["previous_report_statement"] == (
        f"The previous assembly-coverage report is {first.name}."
    )
    assert "previous_assembly_list" in body
    assert (benchmarks / "labels.json").read_bytes() == labels
    assert sorted(
        path.name for path in (benchmarks / "assembly_coverage").iterdir()
    ) == [
        "assembly-coverage-0001.json",
        "assembly-coverage-0002.json",
    ]


def test_assembly_coverage_n_is_fixed_before_a_label_file_is_read(
    tmp_path: Path,
) -> None:
    benchmarks = tmp_path / "benchmarks"
    benchmarks.mkdir()
    envelope = _envelope()
    try:
        write_assembly_coverage(
            benchmarks,
            envelope=envelope,
            ranked_assemblies=(),
            n=0,
            correspondence={},
        )
    except ValueError as exc:
        assert "N is an integer" in str(exc)
        assert "no page row" not in str(exc)
    else:
        raise AssertionError("N is an integer greater than or equal to 1.")
    assert not (benchmarks / "assembly_coverage").exists()
    assert not (benchmarks / "labels.json").exists()


def test_assembly_coverage_label_file_with_no_page_row_is_refused(
    tmp_path: Path,
) -> None:
    benchmarks = tmp_path / "benchmarks"
    benchmarks.mkdir()
    labels = benchmarks / "labels.json"
    labels.write_text(
        json.dumps(
            [
                {
                    "kind": "join",
                    "id": str(uuid.uuid4()),
                    "fragment_ids": [str(uuid.uuid4()), str(uuid.uuid4())],
                },
            ]
        ),
        encoding="utf-8",
    )
    before = labels.read_bytes()
    envelope = _envelope()
    try:
        write_assembly_coverage(
            benchmarks,
            envelope=envelope,
            ranked_assemblies=(),
            n=1,
            correspondence={},
        )
    except ValueError as exc:
        assert "no page row" in str(exc)
    else:
        raise AssertionError("A label file with no page row is refused.")
    assert labels.read_bytes() == before
    assert not (benchmarks / "assembly_coverage").exists()


def test_assembly_coverage_overwriting_labels_json_is_refused(
    tmp_path: Path,
) -> None:
    benchmarks = tmp_path / "benchmarks"
    images = tmp_path / "images"
    generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0.0,
        edge_erosion=0.1,
        rotation=0.2,
        lighting_variation=0.0,
        random_seed=7,
        code_version=_CODE,
    )
    labels = benchmarks / "labels.json"
    before = labels.read_bytes()
    envelope = _envelope()
    try:
        write_assembly_coverage(
            labels,
            envelope=envelope,
            ranked_assemblies=(),
            n=1,
            correspondence={},
        )
    except ValueError as exc:
        assert "labels.json" in str(exc)
    else:
        raise AssertionError("Overwriting labels.json is refused.")
    assert labels.read_bytes() == before
    assert not (benchmarks / "assembly_coverage").exists()


def test_assembly_search_does_not_reference_the_label_path() -> None:
    import prw.assembly_coverage as assembly_coverage
    import prw.assembly_search as assembly_search

    source = Path(inspect.getfile(assembly_search)).read_text(encoding="utf-8")
    assert "labels.json" not in source
    assert "assembly_coverage" not in source
    public = [
        name
        for name, value in vars(assembly_coverage).items()
        if inspect.isfunction(value)
        and value.__module__ == assembly_coverage.__name__
        and not name.startswith("_")
    ]
    assert public == ["write_assembly_coverage"]
