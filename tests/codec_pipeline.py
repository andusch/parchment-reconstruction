"""Records produced by the real pipeline on a synthetic leaf, for codec checks.

``harvest`` writes a synthetic leaf, then runs the same in-process steps the
``prw rank`` and ``prw assemble`` commands run: segment, scale, trace chords,
propose joins, search assemblies, record decisions, and store a line reading.
It returns every record those steps produced. Gap regions and scholarly
restorations are built in memory for the codec round trip. They are not
written to a project.

Run it as a script for the demonstration::

    uv run python tests/codec_pipeline.py
"""

from __future__ import annotations

import sys
import tempfile
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from prw.assembly_search import (
    AssemblySearch,
    AssemblySearchLog,
    FailedAssemblySearch,
    FragmentOutline,
)
from prw.codec import (
    RECORD_KINDS,
    Record,
    decode,
    encode,
    hashed_bytes,
    kind_of,
)
from prw.edge_chord import ChordEdges, EdgeChordLog
from prw.frames import CoordinateFrame, PageFrame
from prw.gaps import GapRegion
from prw.identity import URL_NAMESPACE, content_id, hash_value
from prw.ingest import IntegrityFailure, VerifiedBytes, ingest_bytes
from prw.pairwise_join import FragmentChords, PairwiseJoinLog, PairwiseJoins
from prw.provenance import StatusStream
from prw.recognize import LineRecognitionLog, PreparedLine, prepare_line_image
from prw.reconstructions import (
    WorkingReconstruction,
    renamed_working_reconstruction,
)
from prw.restorations import ScholarlyRestoration
from prw.review import (
    PoolImage,
    RankRequest,
    ReviewSession,
    load_ranked_joins,
)
from prw.scale import CallerScale, ScaledOutline, ScaleLog
from prw.segment import SegmentationLog, SegmentedOutline, pool_project_id
from prw.synthetic_tear import _uncompressed_grayscale_tiff, generate_synthetic_leaf
from prw.text_lines import TextLineHypothesis, TextLineOrder

RECORDED = "2026-11-09T00:00:00Z"
LATER = "2026-11-09T00:00:01Z"
CODE_VERSION = "codec-demo"


@dataclass(frozen=True, slots=True)
class Harvest:
    records: tuple[Record, ...]
    session: ReviewSession
    joins: PairwiseJoins
    search: AssemblySearch
    line_text: str


def harvest(workdir: Path) -> Harvest:
    """Run rank and assemble on a synthetic leaf and collect every record."""
    collected: list[Record] = []

    def keep(*records: Record) -> None:
        collected.extend(records)

    images = workdir / "images"
    generate_synthetic_leaf(
        workdir / "benchmarks",
        images_dir=images,
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=3,
        code_version=CODE_VERSION,
    )
    found = tuple(sorted(images.glob("fragment-*.tif")))
    pool = ((found[0], "piece-a"), (found[2], "piece-b"))

    chords: list[FragmentChords] = []
    outlines: list[FragmentOutline] = []
    text_line_kept = False
    for path, label in pool:
        presented = path.read_bytes()
        verified = ingest_bytes(presented)
        if not isinstance(verified, VerifiedBytes):
            raise AssertionError("A synthetic fragment is a TIFF.")
        failure = ingest_bytes(presented, expected_hash=hash_value(b"other bytes"))
        if not isinstance(failure, IntegrityFailure):
            raise AssertionError("A wrong expected hash is an IntegrityFailure.")
        keep(verified, failure)
        segmented = SegmentationLog().segment(
            presented,
            project_id=pool_project_id(label),
            label=label,
            foreground_threshold=1,
            code_version=CODE_VERSION,
            recorded_at=RECORDED,
        )
        if not isinstance(segmented, SegmentedOutline):
            raise AssertionError("A synthetic fragment segments.")
        keep(
            segmented.run.provenance,
            segmented.run,
            segmented.fragment,
            segmented.frame,
            segmented.outline,
            segmented.proposed,
        )
        scaled = ScaleLog().apply(
            segmented.outline,
            segmented.frame,
            CallerScale(pixels_per_mm=10.0, uncertainty=0.1, producer="human"),
            source_hashes=segmented.run.provenance.source_hashes,
            code_version=segmented.run.provenance.code_version,
            decoder_name=segmented.run.provenance.decoder_name,
            decoder_version=segmented.run.provenance.decoder_version,
            recorded_at=RECORDED,
        )
        if not isinstance(scaled, ScaledOutline):
            raise AssertionError("A supplied scale stores a millimetre outline.")
        keep(
            scaled.run.provenance,
            scaled.run,
            scaled.pixel_outline,
            scaled.outline,
            scaled.frame,
            scaled.observation,
            scaled.transform,
            scaled.proposed,
        )
        if not text_line_kept:
            text_line_kept = True
            supplied_line = TextLineHypothesis.create_human(
                fragment_id=scaled.outline.fragment_id,
                outline_revision_id=scaled.outline.id,
                frame_id=scaled.frame.id,
                baseline=(scaled.outline.polygon[0], scaled.outline.polygon[1]),
                region=scaled.outline.polygon,
                operator_id="local-operator",
                session_id="session-1",
            )
            supplied_order = TextLineOrder.create_human(
                fragment_id=scaled.outline.fragment_id,
                order_alternatives=((supplied_line.id,),),
                operator_id="local-operator",
                session_id="session-1",
            )
            keep(supplied_line, supplied_order)
        traced = EdgeChordLog().build(
            scaled.outline,
            scaled.frame,
            scaled.run.provenance,
            minimum_edge_length_mm=6.0,
            code_version=CODE_VERSION,
            recorded_at=RECORDED,
        )
        if not isinstance(traced, ChordEdges):
            raise AssertionError("A synthetic fragment has chords.")
        keep(
            traced.run.provenance,
            traced.run,
            traced.frame,
            *traced.edges,
            *traced.proposed,
        )
        fragment = segmented.fragment.confirm()
        keep(fragment)
        chords.append(
            FragmentChords(
                fragment=fragment,
                frame=traced.frame,
                edges=traced.edges,
                envelope=traced.run.provenance,
                observation=scaled.observation,
                transform=scaled.transform,
                outline=scaled.outline.polygon,
            )
        )
        outlines.append(
            FragmentOutline(
                fragment=fragment,
                frame=scaled.frame,
                outline=scaled.outline,
                observation=scaled.observation,
            )
        )
        keep(
            scaled.outline.correct(
                scaled.outline.polygon,
                operator_id="local-operator",
                session_id="session-1",
            )
        )

    proposed = PairwiseJoinLog().propose(
        chords, code_version=CODE_VERSION, recorded_at=RECORDED
    )
    if not isinstance(proposed, PairwiseJoins):
        raise AssertionError("A synthetic pair proposes joins.")
    keep(
        proposed.run.provenance,
        proposed.run,
        *proposed.joins,
        *proposed.transforms,
        *proposed.proposed,
    )

    bounds = (0.0, 1000.0, 0.0, 1000.0)
    page_frame = CoordinateFrame.page_global_mm(
        owner_id=content_id({"kind": "codec-demo-page", "bounds": bounds})
    )
    page = PageFrame.create(
        page_frame,
        min_width_mm=bounds[0],
        max_width_mm=bounds[1],
        min_height_mm=bounds[2],
        max_height_mm=bounds[3],
    )
    search = AssemblySearchLog().search(
        proposed.joins,
        proposed.transforms,
        (proposed.run,),
        proposed.proposed,
        tuple(outlines),
        page,
        page_frame,
        n=2,
        translation_tolerance_mm=1.0,
        rotation_tolerance_radians=1.0,
        code_version=CODE_VERSION,
        recorded_at=RECORDED,
    )
    if not isinstance(search, AssemblySearch):
        raise AssertionError("A synthetic pair assembles.")
    keep(
        page_frame,
        page,
        search.run.provenance,
        search.run,
        *search.assemblies,
        *search.poses,
        *search.screening,
        *search.proposed,
        *search.contested,
    )
    failed = AssemblySearchLog().search(
        (),
        (),
        (),
        (),
        (),
        None,
        None,
        n=2,
        translation_tolerance_mm=1.0,
        rotation_tolerance_radians=1.0,
        code_version=CODE_VERSION,
        recorded_at=RECORDED,
    )
    if not isinstance(failed, FailedAssemblySearch):
        raise AssertionError("A missing page frame fails the search.")
    keep(failed.run.provenance, failed.run)

    stream = StatusStream()
    for event in proposed.proposed:
        stream.replay(event)
    stream.append(
        target_id=proposed.joins[0].id,
        status="invalidated",
        recorded_at=LATER,
        actor="local-operator",
    )
    stream.append(
        target_id=search.assemblies[0].id,
        status="proposed",
        recorded_at=RECORDED,
        actor="local-operator",
    )
    stream.append(
        target_id=search.assemblies[0].id,
        status="contested",
        recorded_at=LATER,
        actor="local-operator",
    )
    keep(*stream.events[len(proposed.proposed) :])

    session = load_ranked_joins(
        RankRequest(
            images=tuple(PoolImage(label=label, path=path) for path, label in pool),
            foreground_threshold=1,
            pixels_per_mm=10.0,
            uncertainty=0.1,
            minimum_edge_length_mm=0.0,
            code_version=CODE_VERSION,
            recorded_at=RECORDED,
        )
    )
    if not isinstance(session, ReviewSession):
        raise AssertionError("A synthetic pair ranks.")
    target = session.hypothesis_ids()[0]
    keep(
        session.decide(target, "accept", actor="local-operator", decided_at=LATER),
        session.decide(
            target,
            "defer",
            actor="local-operator",
            decided_at=LATER,
            comment="Check the second edge.",
        ),
        session.decide(target, "reject", actor="local-operator", decided_at=LATER),
    )
    keep(
        session._run.provenance,
        session._run,
        *session._joins,
        *session._transforms.values(),
        *session._frames.values(),
        *session._status.events,
    )

    line_text = "\u03b8\u03b5\u03bf\u0301\u03c2"
    prepared = prepare_line_image(_uncompressed_grayscale_tiff(2, 2, bytes(range(4))))
    if not isinstance(prepared, PreparedLine):
        raise AssertionError("A synthetic line image decodes.")
    log = LineRecognitionLog()
    stored = log.store(
        prepared,
        weight_bytes=b"synthetic-local-weights",
        prediction=line_text,
        label="line-1",
        script="Grek",
        language="grc",
        code_version=CODE_VERSION,
        runtime_version="7.1.0",
        recorded_at=RECORDED,
    )
    refused = log.fail(
        prepared,
        weight_bytes=None,
        label="line-1",
        script="Grek",
        language="grc",
        code_version=CODE_VERSION,
        runtime_version="7.1.0",
        recorded_at=RECORDED,
        detail="runtime refused the line",
    )
    keep(
        stored.run.provenance,
        stored.run,
        stored.fragment,
        stored.frame,
        stored.reading,
        *stored.graphemes,
        *stored.proposed,
        refused.run.provenance,
        refused.run,
    )
    named = WorkingReconstruction.create(
        name="fol-12 trial B",
        assembly_id=search.assemblies[0].id,
        chosen_reading_ids=None,
        operator_id="local-operator",
        session_id="session-1",
        supersedes_id=None,
        created_at=RECORDED,
    )
    keep(
        named,
        renamed_working_reconstruction(
            named,
            name="fol-12 trial C",
            created_at=LATER,
            operator_id="local-operator",
            session_id="session-1",
        ),
        WorkingReconstruction.create(
            name="fol-12 trial B",
            assembly_id=search.assemblies[0].id,
            chosen_reading_ids=(stored.reading.id,),
            operator_id="local-operator",
            session_id="session-1",
            supersedes_id=None,
            created_at=RECORDED,
        ),
        WorkingReconstruction.create(
            name="fol-12 trial B",
            assembly_id=search.assemblies[0].id,
            chosen_reading_ids=(),
            operator_id="local-operator",
            session_id="session-1",
            supersedes_id=None,
            created_at=RECORDED,
        ),
    )
    assembly = search.assemblies[0]
    human_gap = GapRegion.create(
        assembly_id=assembly.id,
        geometry=((0.0, 0.0), (4.0, 0.0), (4.0, 3.0), (0.0, 3.0)),
        extent=((0.0, 0.0), (4.0, 3.0)),
        uncertainty=0.2,
        frame_id=page_frame.id,
        producer="human",
    )
    machine_gap = GapRegion.create(
        assembly_id=assembly.id,
        geometry=((1.0, 1.0), (2.0, 1.0), (2.0, 2.0)),
        extent={"width": 1.0, "height": 1.0},
        uncertainty=0.1,
        frame_id=page_frame.id,
        producer="machine",
        run_id=search.run.id,
    )
    keep(
        human_gap,
        machine_gap,
        ScholarlyRestoration.create(
            supplied_content="\u03b1",
            gap_region_ids=(human_gap.id,),
            grapheme_ids=(stored.graphemes[0].id,),
            cited_hypothesis_ids=(assembly.id,),
            producer="human",
            actor="local-operator",
            created_at=RECORDED,
        ),
        ScholarlyRestoration.create(
            supplied_content="\u03b2",
            gap_region_ids=(),
            grapheme_ids=(),
            cited_hypothesis_ids=(),
            producer="imported",
            actor="local-operator",
            created_at=LATER,
        ),
    )
    return Harvest(
        records=_unique(collected),
        session=session,
        joins=proposed,
        search=search,
        line_text=stored.reading.text,
    )


def _unique(records: list[Record]) -> tuple[Record, ...]:
    seen: set[tuple[str, uuid.UUID]] = set()
    kept: list[Record] = []
    for record in records:
        key = (kind_of(record), record.id)
        if key not in seen:
            seen.add(key)
            kept.append(record)
    return tuple(kept)


def demonstrate() -> int:
    """Encode every record, decode it, and print the id comparison."""
    with tempfile.TemporaryDirectory() as raw:
        result = harvest(Path(raw))
    print("codec demonstration on the in-process rank and assemble pipeline")
    print(f"records harvested: {len(result.records)}")
    counts = Counter(kind_of(record) for record in result.records)
    missing = [kind for kind in RECORD_KINDS if kind not in counts]
    for kind in RECORD_KINDS:
        print(f"  {kind:27s} {counts[kind]:3d}")
    failures = 0
    total_bytes = 0
    for record in result.records:
        kind = kind_of(record)
        data = encode(record)
        total_bytes += len(data)
        back = decode(kind, data)
        again = encode(back)
        hashed = hashed_bytes(record)
        same_hashed = hashed == hashed_bytes(back)
        recomputed = (
            None
            if hashed is None
            else uuid.uuid5(URL_NAMESPACE, hashed.decode("utf-8"))
        )
        ok = (
            back == record
            and again == data
            and back.id == record.id
            and same_hashed
            and (recomputed is None or recomputed == record.id)
        )
        if not ok:
            failures += 1
            print(f"MISMATCH {kind} {record.id}")
    print(f"encoded bytes total: {total_bytes}")
    print(f"kinds not produced by this pipeline run: {missing or 'none'}")
    print(f"mismatches: {failures}")
    print(f"rank hypotheses: {len(result.session.hypothesis_ids())}")
    print(f"assemble joins: {len(result.joins.joins)}")
    print(f"assemblies kept: {len(result.search.assemblies)}")
    print(f"stored reading: {result.line_text}")
    return 1 if failures or missing else 0


if __name__ == "__main__":
    sys.exit(demonstrate())
