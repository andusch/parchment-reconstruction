"""Headless console for ingest, frames, provenance, and fixture generation.

The use cases are ``prw.ingest``, ``prw.frames``, ``prw.provenance``,
``prw.synthetic_tear``, ``prw.segment``, ``prw.scale``,
``prw.outline_agreement``, ``prw.edge_chord``, ``prw.pairwise_join``,
``prw.join_rank``, ``prw.join_recall``, ``prw.assembly_run``,
``prw.assembly_search``, ``prw.assembly_rank``, ``prw.placement_error``,
``prw.assembly_join_presence``, ``prw.recognize``, ``prw.htr_lines``,
``prw.synthetic_line``, ``prw.synthetic_line_geometry``, ``prw.character_error``,
``prw.line_detect``, ``prw.line_detection_report``, ``prw.language``,
``prw.synthetic_language_quality``, ``prw.language_quality``,
``prw.declared_weighted_sum``, ``prw.declared_sum_comparison``,
``prw.syncroot``, ``prw.store``, ``prw.validation``, ``prw.export``,
``prw.sheet_split``, and ``prw.model_cache``.
Command names and flags are unfrozen. They are not a stable interface.
The project format is ADR-0007 option 3. ``project init`` writes
``manifest.json``, content-addressed ``originals/``, and ``records.sqlite``.
``rank --project`` writes that rank and its validation decisions into an
existing project. ``rank --sheet`` ranks one multi-fragment sheet directly
from its split outlines, without re-segmenting bounding-box crops; see
docs/adr/0028-rank-sheet-admission.md. ``decide`` records accept, reject, or
defer on a hypothesis already stored in that project. ``readings add`` appends a
human reading in that project, and ``readings list`` prints the readings
it stores. ``project restriction`` prints the current free-text restriction
note, or appends one row. ``export`` writes a metadata-only bundle
labeled non-auditable, or an audit bundle with master bytes, or lists
that bundle on ``--dry-run``. ``export-verify`` recomputes every hash
recorded in ``bundle_manifest.json``.
Without ``--project``, rank and
the other commands stay in memory. This module does not import Qt and does
not start a worker. ``model fetch`` is the only command that opens a
network connection.
A pool image is one repeated flag with a label and an existing path. A
missing path is an error that lists the fragment names in the sibling
``image_manifest.json``. The recognizer reads one operator-supplied line
image and a local ``medium.safetensors`` file. It does not download
weights. ``recognize-lines`` crops each supplied line from a source
image into a hashed derivative and recognizes that derivative. It does
not download weights and it does not detect lines. ``character-error``
reports character error rate for a line fixture. It does not download
weights. The synthetic reader uses no model. ``detect-lines`` writes a
synthetic page of lines and scores region intersection-over-union with
the segmenter bundled in Kraken 7.1.1. It does not download that file
and it does not call HTR.
``language`` scores hypotheses a physical gate already admitted. It does
not download weights and it does not create a join. ``language-quality``
writes the language-score quality report on the frozen synthetic reading
pair. It does not write character error rate. ``declared-sum`` prints
the declared weighted sum of the ``physical`` and ``language`` channels.
It writes no ``htr`` score. Rank joins stays on the physical channel.
``sync-check`` warns
when a path is under a known cloud-sync root (``prw.syncroot``). It reads
this machine's home directory and environment, never refuses, and writes
nothing. ``model status`` reads the weight cache and does not fetch.
``model fetch`` is the one user-initiated GET of the pinned file. No other
command opens a network connection.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast

from prw.assembly_coverage import write_assembly_coverage
from prw.assembly_join_presence import AssemblyFixture, write_assembly_join_presence
from prw.assembly_run import (
    AssemblyInputs,
    AssemblyOutcome,
    AssemblyRequest,
    ordered_assemblies,
    run_assembly,
)
from prw.assembly_search import AssemblySearch, FailedAssemblySearch
from prw.character_error import write_character_error
from prw.declared_sum_comparison import write_declared_sum_comparison
from prw.declared_weighted_sum import (
    fused_record_payload,
    load_fused_input,
    run_declared_weighted_sum,
)
from prw.edge_chord import ChordEdges, EdgeChordLog, FailedEdgeChord
from prw.export import (
    ExportError,
    ExportRequest,
    ExportVerifyError,
    export_bundle,
    export_payload,
    verify_bundle,
    verify_payload,
)
from prw.false_join_rate import write_false_join_rate
from prw.fixture_tiff import FixtureSamples, read_fixture_tiff
from prw.frames import CoordinateFrame
from prw.htr_lines import (
    LineHtrBatch,
    LineHtrFailed,
    LineHtrRequest,
    LineHtrStopped,
    parse_line_geometry,
    recognize_lines,
)
from prw.identity import ABSENT, canonical_json, content_id, hash_value
from prw.ingest import (
    MAX_INPUT_BYTES,
    IntegrityFailure,
    UnsupportedMediaType,
    VerifiedBytes,
    content_hash_id,
    ingest_bytes,
    sniff_media_type,
)
from prw.join_rank import HUMAN_REVIEW_COUNT, physical_join_order, require_review_count
from prw.join_recall import write_join_recall
from prw.joins import JoinHypothesis, RigidTransform
from prw.language import (
    LanguageAnnotation,
    LanguageScoreLog,
    LanguageScoreRun,
    load_language_input,
    one_hypothesis_request,
)
from prw.language_quality import write_language_quality
from prw.line_detect import (
    LineDetection,
    LineDetectionFailed,
    LineDetectionUnavailable,
    detect_text_lines,
)
from prw.line_detection_report import write_line_detection
from prw.lossless_tiff import TiffDecodeFailure, read_tiff_header
from prw.model_cache import (
    PINNED_MODEL,
    ModelCacheStatus,
    cache_status,
    resolve_cache_dir,
)
from prw.outline_agreement import write_outline_agreement
from prw.outlines import Fragment, FragmentOutlineRevision, OutlineRevisionLog
from prw.pairwise_join import (
    ChordRecords,
    FailedPairwiseJoin,
    FragmentChords,
    PairwiseJoinLog,
)
from prw.pillow_raster import DECODER_NAME as PILLOW_DECODER_NAME
from prw.pillow_raster import DECODER_VERSION as PILLOW_DECODER_VERSION
from prw.pillow_raster import RasterDecodeFailure, read_pillow_header
from prw.placement_error import write_placement_error
from prw.provenance import (
    AlgorithmRun,
    AssemblyContent,
    ProvenanceEnvelope,
    StatusEvent,
    StatusStream,
)
from prw.rank_project import (
    apply_rank_decisions,
    read_decisions,
    read_join_ids,
    session_from_rank,
    write_review_session,
    write_sheet_split,
    write_source_images,
)
from prw.readings import (
    GraphemeHypothesis,
    ReadingHypothesis,
    ReadingLog,
    human_reading,
)
from prw.readings_view import READING_NOTE, UNRANKED, reading_row
from prw.recognize import (
    ALGORITHM_NAME as HTR_ALGORITHM_NAME,
)
from prw.recognize import (
    ALGORITHM_VERSION as HTR_ALGORITHM_VERSION,
)
from prw.recognize import (
    MINIMUM_RUNTIME,
    WEIGHT_FILE_NAME,
    FailedLineRecognition,
    HtrGroupMissing,
    LineRecognition,
    LineRecognitionLog,
    PreparedLine,
    model_hash_for_weights,
    predict_line_text,
    prepare_line_image,
    require_htr_group,
    require_weight_path,
    storage_text,
)
from prw.review import LOCAL_OPERATOR, ValidationDecision
from prw.scale import (
    CallerScale,
    ClaimedResolution,
    ScaledOutline,
    ScaleLog,
    record_claimed_resolution,
)
from prw.schema import ENTITY_TABLES, SCHEMA_VERSION, StoreError
from prw.segment import (
    FILL_WITHOUT_4_INTERIOR,
    FRAME_MODE_SUPPORT,
    NOT_ABOVE_FRAME_SPLIT,
    FailedSegmentation,
    SegmentationLog,
    SegmentedOutline,
    pool_project_id,
)
from prw.sheet_split import (
    DEFAULT_MIN_COMPONENT_AREA_PX,
    FailedSheetSplit,
    SheetSplit,
    SheetSplitInputFailure,
    split_sheet,
    write_fragment_crops,
)
from prw.store import (
    NO_RESTRICTION_NOTE,
    ProjectStore,
    SyncNotice,
    init_project,
    open_project,
)
from prw.syncroot import (
    NO_MATCH_MESSAGE,
    current_platform,
    detect,
    warning_message,
)
from prw.synthetic_language_quality import generate_language_quality
from prw.synthetic_line import (
    generate_synthetic_lines,
    load_image_manifest,
    read_synthetic_line,
    reader_envelope,
)
from prw.synthetic_line_geometry import (
    generate_line_geometry,
    load_fragment_outline,
)
from prw.synthetic_tear import generate_synthetic_leaf, require_fixture_destination
from prw.validation import (
    HYPOTHESIS_BANNER,
    ValidationResult,
    commit_validation,
    load_validation_log,
)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one unfrozen command and return a process status."""
    parser = _parser()
    args = parser.parse_args(None if argv is None else list(argv))
    try:
        return int(_COMMANDS[args.command](args))
    except (ValueError, RecursionError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prw",
        description=(
            "Headless calls for ingest, frames, provenance, the synthetic "
            "fixture generator, segmentation, caller-supplied scale, outline "
            "agreement, chord edges, pairwise joins, join recall, assembly "
            "search, assembly rank, placement error, end-to-end join "
            "presence, line recognition, recognition of supplied lines, "
            "character error, machine line detection, language "
            "scoring, language-score quality, the declared weighted "
            "sum, the sync-folder check, "
            "project init, info, verify, and restriction, "
            "metadata-only or audit export, export-verify, "
            "validation decisions on stored hypotheses, and the "
            "pinned model cache. "
            "Command names are unfrozen and are not a stable "
            "interface. The project format is ADR-0007 option 3. "
            "project writes manifest.json, originals/, and records.sqlite. "
            "rank --project writes that rank and its validation decisions "
            "into an existing project. decide records one decision on a "
            "hypothesis already in that project. Without --project, rank "
            "and the other commands stay in memory."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)

    verify = commands.add_parser(
        "verify",
        help=(
            "Hash a TIFF, PNG, or JPEG and print the content hash or an "
            "IntegrityFailure."
        ),
    )
    verify.add_argument("path", type=Path)
    verify.add_argument("--expected", default=None)

    frame = commands.add_parser(
        "frame",
        help="Print a fragment_local_mm frame for a polygon.",
    )
    frame.add_argument("--polygon", nargs="+", required=True, metavar="X,Y")

    provenance = commands.add_parser(
        "provenance",
        help="Print one provenance envelope. Omit --random-seed when deterministic.",
    )
    provenance.add_argument("--algorithm-name", required=True)
    provenance.add_argument("--algorithm-version", required=True)
    provenance.add_argument("--code-version", required=True)
    provenance.add_argument("--parameter", action="append", default=[])
    provenance.add_argument("--decoder-name", default=ABSENT)
    provenance.add_argument("--decoder-version", default=ABSENT)
    provenance.add_argument("--random-seed", type=int, default=None)

    generate = commands.add_parser(
        "generate",
        help="Write fixture images, the image manifest, and BenchmarkLabel rows.",
    )
    generate.add_argument("--benchmarks", type=Path, required=True)
    generate.add_argument("--images", type=Path, required=True)
    generate.add_argument("--missing-fragment-percentage", type=float, required=True)
    generate.add_argument("--edge-erosion", type=float, required=True)
    generate.add_argument("--rotation", type=float, required=True)
    generate.add_argument("--lighting-variation", type=float, required=True)
    generate.add_argument("--random-seed", type=int, required=True)
    generate.add_argument("--code-version", required=True)

    segment = commands.add_parser(
        "segment",
        help="Print one fragment outline. Unfrozen; not a stable interface.",
    )
    _add_segment_arguments(segment)
    _add_scale_arguments(segment)

    split_sheet_command = commands.add_parser(
        "split-sheet",
        help=(
            "Split one multi-fragment sheet scan into per-fragment outlines. "
            "Unfrozen; not a stable interface."
        ),
    )
    split_sheet_command.add_argument("path", type=Path)
    split_sheet_command.add_argument("--expected", default=None)
    split_sheet_command.add_argument(
        "--label-prefix",
        default=None,
        help="Fragment label prefix. Default: the image file stem.",
    )
    split_sheet_command.add_argument("--foreground-threshold", type=int, required=True)
    split_sheet_command.add_argument(
        "--foreground",
        choices=("dark", "light"),
        default="light",
        help=(
            "Which samples are fragment foreground: dark marks samples below "
            "the threshold (dark pieces on a light background), light marks "
            "samples at or above it, the segment convention. Default light."
        ),
    )
    split_sheet_command.add_argument(
        "--min-area-px",
        type=int,
        default=DEFAULT_MIN_COMPONENT_AREA_PX,
        help=(
            "Minimum component area in pixels. Smaller components are "
            "excluded and counted. Default %(default)s."
        ),
    )
    split_sheet_command.add_argument("--code-version", required=True)
    split_sheet_command.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help=(
            "Write per-fragment PNG crops and a manifest.json here for "
            "inspection or for piping into rank --image. Files are created "
            "exclusively; existing paths are refused."
        ),
    )
    split_sheet_command.add_argument(
        "--project",
        type=Path,
        default=None,
        help=(
            "Write the split, its outlines, and one group_scan source_image "
            "row into an existing project. Omit it and the split stays in "
            "memory."
        ),
    )

    agree = commands.add_parser(
        "agree",
        help=("Score the segmented outline against a caller polygon. Unfrozen."),
    )
    agree.add_argument("--benchmarks", type=Path, required=True)
    agree.add_argument(
        "--reference",
        action="append",
        required=True,
        metavar="X,Y",
        help="One vertex of the reference polygon. Repeat for each vertex.",
    )
    agree.add_argument("--frame", required=True)
    _add_segment_arguments(agree)

    edge = commands.add_parser(
        "edge",
        help="Print chord edges for one outline. Unfrozen; not a stable interface.",
    )
    _add_segment_arguments(edge)
    _add_scale_arguments(edge)
    edge.add_argument("--minimum-edge-length-mm", type=float, default=0.0)

    rank = commands.add_parser(
        "rank",
        help="Print the top join hypotheses in physical order. Unfrozen.",
    )
    # --sheet can replace the image pool on rank; the handler validates
    # which set applies, the same pattern _add_assemble_arguments uses.
    _add_pool_arguments(rank, require_image=False)
    rank.add_argument(
        "--n",
        type=int,
        default=HUMAN_REVIEW_COUNT,
        help=(
            "How many hypotheses to print from the start of the physical "
            "order. Default 10. This does not change the score."
        ),
    )
    rank.add_argument(
        "--project",
        type=Path,
        default=None,
        help=(
            "Write this rank and its validation decisions into an existing "
            "project. A schema version 1, 2, or 3 project is migrated to "
            "schema version 4 when opened. Omit it and the rank stays in "
            "memory."
        ),
    )
    rank.add_argument(
        "--decision",
        action="append",
        default=None,
        metavar="RANK=accept|reject|defer",
        help=(
            "Record a validation decision on that 1-based rank in the full "
            "physical order. Requires --project. Repeat for each decision. "
            "Stdout stays the physical join order."
        ),
    )
    rank.add_argument(
        "--outline",
        action="append",
        default=None,
        metavar="LABEL=POLYGON_FILE",
        help=(
            "Supply an operator polygon for one image label, in source "
            "pixels, as a JSON file with a polygon key. Requires "
            "--operator-id and --session-id. Repeat for each outline. "
            "The stored row has producer human and class interpretation."
        ),
    )
    rank.add_argument(
        "--operator-id",
        default=None,
        help="Operator id recorded on a human outline. Required by --outline.",
    )
    rank.add_argument(
        "--session-id",
        default=None,
        help="Session id recorded on a human outline. Required by --outline.",
    )
    rank.add_argument(
        "--skip-failed-mask",
        action="store_true",
        default=False,
        help=(
            "Skip a fragment whose mask fails segmentation and report each "
            "skipped fragment and its failure. Decode and integrity "
            "failures still stop the run. Without this flag, one failed "
            "mask stops the pool."
        ),
    )
    rank.add_argument(
        "--max-candidates-per-pair",
        type=int,
        default=None,
        metavar="K",
        help=(
            "Store at most K candidates per fragment pair, chosen by the "
            "existing v4 order and tie-break. Recorded in the parameter "
            "blob. Omit for unchanged output. Applies to --matcher v4 only; "
            "v5 and v6 keep their own bounded top-K per pair."
        ),
    )
    rank.add_argument(
        "--matcher",
        choices=("v4", "v5", "v6"),
        default="v4",
        help=(
            "Join matcher version. v4 is the original chord-alignment "
            "baseline. v5 is the least-squares contour fit. v6 is the "
            "vectorized coarse-to-fine matcher (NumPy/OpenCV). Default v4."
        ),
    )
    rank.add_argument(
        "--sheet",
        type=Path,
        default=None,
        metavar="IMAGE",
        help=(
            "Rank one multi-fragment sheet scan directly from its split "
            "outlines. The sheet is split in memory with sheet_split and "
            "each kept outer contour is traced and ranked without "
            "re-segmenting bounding-box crops, so specks inside a crop and "
            "enclosed ink cannot drop a kept piece. Cannot be combined "
            "with --image. With --project, the split, its group_scan "
            "source row, and this rank are written into the project. The "
            "rank traces in source pixels; scale flags are refused."
        ),
    )
    rank.add_argument(
        "--foreground",
        choices=("dark", "light"),
        default="light",
        help=(
            "Sheet split polarity for --sheet: dark marks samples below "
            "the threshold, light marks samples at or above it, the "
            "segment convention. Default light."
        ),
    )
    rank.add_argument(
        "--min-area-px",
        type=int,
        default=DEFAULT_MIN_COMPONENT_AREA_PX,
        help=(
            "Minimum split component area in pixels for --sheet. Smaller "
            "components are excluded and counted. Default %(default)s."
        ),
    )
    rank.add_argument(
        "--label-prefix",
        default=None,
        help="Fragment label prefix for --sheet. Default: the image file stem.",
    )
    rank.add_argument(
        "--expected",
        default=None,
        help="Expected hash of the --sheet source bytes, checked at ingest.",
    )

    recall = commands.add_parser(
        "recall",
        help="Write join recall at K. Unfrozen; not a stable interface.",
    )
    _add_pool_arguments(recall)
    recall.add_argument("--benchmarks", type=Path, required=True)
    recall.add_argument("--k", type=int, required=True)
    recall.add_argument("--correspondence", action="append", default=None)

    assemble = commands.add_parser(
        "assemble",
        help="Print rigid assembly search. Unfrozen; not a stable interface.",
    )
    _add_assemble_arguments(assemble)

    assembly_rank = commands.add_parser(
        "assembly-rank",
        help="Print assemblies in physical order. Unfrozen; not a stable interface.",
    )
    _add_assembly_arguments(assembly_rank)

    placement = commands.add_parser(
        "placement-error",
        help="Write a placement-error report. Unfrozen; not a stable interface.",
    )
    _add_assembly_arguments(placement)
    _add_report_arguments(placement)

    presence = commands.add_parser(
        "join-presence",
        help=(
            "Write an end-to-end join-presence report. "
            "Unfrozen; not a stable interface."
        ),
    )
    _add_assembly_arguments(presence)
    _add_report_arguments(presence)

    false_join = commands.add_parser(
        "false-join-rate",
        help="Write a false-join-rate report at K. Unfrozen; not a stable interface.",
    )
    _add_pool_arguments(false_join)
    false_join.add_argument("--benchmarks", type=Path, required=True)
    false_join.add_argument("--k", type=int, required=True)
    false_join.add_argument("--correspondence", action="append", default=None)

    coverage = commands.add_parser(
        "assembly-coverage",
        help=(
            "Write an assembly-coverage report at N. Unfrozen; not a stable interface."
        ),
    )
    _add_assembly_arguments(coverage)
    _add_report_arguments(coverage)

    recognize = commands.add_parser(
        "recognize",
        help=(
            "Recognize one operator-supplied line image. "
            "Unfrozen; not a stable interface."
        ),
    )
    recognize.add_argument("path", type=Path)
    recognize.add_argument("--model", type=Path, required=True)
    recognize.add_argument("--label", required=True)
    recognize.add_argument("--code-version", required=True)
    recognize.add_argument("--script", default="Grek")
    recognize.add_argument("--language", default="grc")
    recognize.add_argument("--expected", default=None)

    recognize_lines_command = commands.add_parser(
        "recognize-lines",
        help=(
            "Crop supplied lines from a source image and recognize each crop. "
            "A reading is an interpretation. Unfrozen; not a stable interface."
        ),
    )
    recognize_lines_command.add_argument("path", type=Path)
    recognize_lines_command.add_argument("--model", type=Path, required=True)
    recognize_lines_command.add_argument("--geometry", type=Path, required=True)
    recognize_lines_command.add_argument("--derivative-dir", type=Path, required=True)
    recognize_lines_command.add_argument("--label", required=True)
    recognize_lines_command.add_argument("--code-version", required=True)
    recognize_lines_command.add_argument(
        "--foreground-threshold", type=int, required=True
    )
    recognize_lines_command.add_argument("--pixels-per-mm", type=float, required=True)
    recognize_lines_command.add_argument("--uncertainty", type=float, required=True)
    recognize_lines_command.add_argument("--operator-id", required=True)
    recognize_lines_command.add_argument("--session-id", required=True)
    recognize_lines_command.add_argument("--script", default="Grek")
    recognize_lines_command.add_argument("--language", default="grc")
    recognize_lines_command.add_argument("--expected", default=None)

    character_error = commands.add_parser(
        "character-error",
        help=("Write a character-error report. Unfrozen; not a stable interface."),
    )
    character_error.add_argument("--benchmarks", type=Path, required=True)
    character_error.add_argument("--images", type=Path, required=True)
    character_error.add_argument("--code-version", required=True)
    character_error.add_argument(
        "--generate-fixture",
        action="store_true",
        help="Write the frozen synthetic line fixture and do not score it.",
    )
    character_error.add_argument(
        "--model",
        type=Path,
        default=None,
        help=(
            "Score greek_line_htr using a local medium.safetensors. "
            "Omit to score the synthetic line reader. Weights are not downloaded."
        ),
    )

    detect_lines = commands.add_parser(
        "detect-lines",
        help=(
            "Detect lines on a synthetic fragment and write region "
            "intersection-over-union. Unfrozen; not a stable interface."
        ),
    )
    detect_lines.add_argument("--benchmarks", type=Path, required=True)
    detect_lines.add_argument("--images", type=Path, required=True)
    detect_lines.add_argument("--code-version", required=True)
    detect_lines.add_argument(
        "--generate-fixture",
        action="store_true",
        help="Write the synthetic page-of-lines fixture and do not detect.",
    )
    detect_lines.add_argument("--expected", default=None)

    language = commands.add_parser(
        "language",
        help=(
            "Score the language channel on admitted hypotheses. "
            "Unfrozen; not a stable interface."
        ),
    )
    language.add_argument("--input", type=Path, default=None)
    language.add_argument("--code-version", required=True)
    language.add_argument("--recorded-at", required=True)
    language.add_argument("--source-hash", action="append", default=[])
    language.add_argument("--hypothesis-id", default=None)
    language.add_argument("--hypothesis-type", default=None)
    language.add_argument("--physical-run-id", default=None)
    language.add_argument("--physical-outcome", default=None)
    language.add_argument("--script", default=None)
    language.add_argument("--language", dest="language_tag", default=None)
    language.add_argument("--grapheme", action="append", default=[])
    language.add_argument("--supplied-text", default=None)
    language.add_argument("--supplied-label", default=None)
    language.add_argument("--supplied-treatment", default=None)

    language_quality = commands.add_parser(
        "language-quality",
        help=(
            "Write a language-score quality report. Unfrozen; not a stable interface."
        ),
    )
    language_quality.add_argument("--benchmarks", type=Path, required=True)
    language_quality.add_argument("--code-version", required=True)
    language_quality.add_argument(
        "--generate-fixture",
        action="store_true",
        help=(
            "Write the frozen synthetic language-quality fixture and do not score it."
        ),
    )

    declared_sum = commands.add_parser(
        "declared-sum",
        help=(
            "Print the declared weighted sum of physical and language. "
            "Unfrozen; not a stable interface."
        ),
    )
    declared_sum.add_argument("--input", type=Path, default=None)
    declared_sum.add_argument("--code-version", required=True)
    declared_sum.add_argument("--recorded-at", default=None)
    declared_sum.add_argument("--benchmarks", type=Path, default=None)
    declared_sum.add_argument("--ragged-benchmarks", type=Path, default=None)

    decide = commands.add_parser(
        "decide",
        help=(
            "Record accept, reject, or defer on one stored hypothesis. "
            f"{HYPOTHESIS_BANNER} Unfrozen; not a stable interface."
        ),
    )
    decide.add_argument(
        "--project",
        type=Path,
        required=True,
        help=(
            "Existing project that already stores the hypothesis. "
            "A schema version 1, 2, or 3 project is migrated to schema "
            "version 4 when opened."
        ),
    )
    decide.add_argument("--target", required=True, help="Hypothesis id.")
    decide.add_argument(
        "--decision",
        required=True,
        choices=("accept", "reject", "defer"),
        help="accept, reject, or defer. Accept does not re-type the target.",
    )
    decide.add_argument("--comment", default=None)

    readings = commands.add_parser(
        "readings",
        help=(
            "Record or list readings. A reading is an interpretation. "
            "Unfrozen; not a stable interface."
        ),
    )
    readings_commands = readings.add_subparsers(dest="readings_command", required=True)
    readings_add = readings_commands.add_parser(
        "add",
        help=(
            "Append a human reading. Producer is human. There is no run. "
            "Text status is human_read or unclear. "
            "Unfrozen; not a stable interface."
        ),
    )
    readings_list = readings_commands.add_parser(
        "list",
        help=(f"{READING_NOTE} {UNRANKED} Unfrozen; not a stable interface."),
    )
    for readings_command in (readings_add, readings_list):
        readings_command.add_argument(
            "--project",
            type=Path,
            required=True,
            help=(
                "Existing project. A schema version 1, 2, or 3 project is "
                "migrated to schema version 4 when opened."
            ),
        )
    readings_add.add_argument(
        "--anchor", required=True, help="Fragment or assembly id."
    )
    readings_add.add_argument("--script", required=True)
    readings_add.add_argument("--language", dest="language_tag", required=True)
    readings_add.add_argument(
        "--session-id",
        required=True,
        help="Session id. The operator is local-operator.",
    )
    readings_add.add_argument("--frame-id", required=True, help="Ink-region frame id.")
    readings_add.add_argument(
        "--grapheme",
        action="append",
        default=[],
        help="text=human_read or text=unclear. Repeat for each grapheme.",
    )
    readings_add.add_argument(
        "--ink-region",
        action="append",
        default=[],
        help="Vertices x,y;x,y;x,y. One region applies to every grapheme.",
    )
    readings_add.add_argument(
        "--supersedes",
        default=None,
        help="Earlier reading this row corrects. That row is not rewritten.",
    )
    readings_add.add_argument(
        "--text-line",
        default=None,
        help="Optional line id. Omitted from the content id when absent.",
    )
    readings_add.add_argument("--recorded-at", default=None)
    readings_list.add_argument(
        "--anchor",
        default=None,
        help="List readings for this fragment or assembly id.",
    )

    export_command = commands.add_parser(
        "export",
        help=(
            "Write a metadata-only bundle labeled non-auditable, or an "
            "audit bundle with master bytes, or list that bundle on "
            "--dry-run. Every join is a hypothesis. Rank 1 is not a mate. "
            "Unfrozen; not a stable interface."
        ),
    )
    export_command.add_argument(
        "--project",
        type=Path,
        required=True,
        help=(
            "Existing project. A schema version 1, 2, or 3 project is "
            "migrated to schema version 4."
        ),
    )
    export_command.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Bundle destination directory. A non-empty destination is refused.",
    )
    export_command.add_argument(
        "--type",
        dest="export_type",
        choices=("metadata-only", "audit"),
        default="metadata-only",
        help="metadata-only, or audit with master bytes from originals/.",
    )
    export_command.add_argument(
        "--coverage",
        choices=("all", "top-n"),
        default="all",
        help="every hypothesis, or a top-N cut of one type and channel.",
    )
    export_command.add_argument(
        "--hypothesis-type",
        choices=("join", "assembly", "reading"),
        default=None,
        help="Required when coverage is top-n.",
    )
    export_command.add_argument(
        "--channel",
        choices=("physical", "htr", "language"),
        default=None,
        help="Required when coverage is top-n.",
    )
    export_command.add_argument(
        "--top-n",
        type=int,
        default=None,
        help="Positive integer. Required when coverage is top-n.",
    )
    export_command.add_argument(
        "--include-actor-strings",
        action="store_true",
        help="Copy stored actor, operator_id, session_id, and recorded_by.",
    )
    export_command.add_argument(
        "--dry-run",
        action="store_true",
        help="List every file, byte count, and hash. Write nothing.",
    )

    export_verify = commands.add_parser(
        "export-verify",
        help=(
            "Recompute every hash recorded in bundle_manifest.json. "
            "A mismatch names the file. Unfrozen; not a stable interface."
        ),
        description=(
            "Recompute every hash recorded in bundle_manifest.json. "
            "The manifest does not hash itself. A mismatch names the file. "
            "Unfrozen; not a stable interface."
        ),
    )
    export_verify.add_argument(
        "bundle",
        type=Path,
        help="Written bundle directory.",
    )

    render_assembly = commands.add_parser(
        "render-assembly",
        help=(
            "Render a stored assembly to a composite PNG preview. "
            "Unfrozen; not a stable interface."
        ),
        description=(
            "Load the original fragment images and warp each placed fragment "
            "onto a clean canvas at its assembled pose. Reads only stored "
            "hypotheses and source bytes; never draws ground truth."
        ),
    )
    render_assembly.add_argument(
        "--project",
        type=Path,
        required=True,
        help="Project directory with a stored assembly.",
    )
    render_assembly.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output PNG path for the composite preview.",
    )
    render_assembly.add_argument(
        "--assembly-id",
        default=None,
        help="Assembly UUID to render. Default: the top-scoring assembly.",
    )

    sync_check = commands.add_parser(
        "sync-check",
        help=(
            "Warn when a path is under a known cloud-sync folder. "
            "Unfrozen; not a stable interface."
        ),
    )
    sync_check.add_argument("path", type=Path)

    model = commands.add_parser(
        "model",
        help=(
            "Show or fetch the pinned PP-OCRv6 medium weights. "
            "Unfrozen; not a stable interface."
        ),
    )
    model_commands = model.add_subparsers(dest="model_command", required=True)
    model_status = model_commands.add_parser(
        "status",
        help=("Hash the cache file. Does not fetch. Unfrozen; not a stable interface."),
    )
    model_fetch = model_commands.add_parser(
        "fetch",
        help=("GET the pinned file from zenodo.org. Unfrozen; not a stable interface."),
    )
    for model_command in (model_status, model_fetch):
        model_command.add_argument(
            "--cache",
            type=Path,
            default=None,
            help=(
                "Cache directory. Overrides PRW_MODEL_CACHE. "
                "The default is the platform user-data directory."
            ),
        )
    model_fetch.add_argument(
        "--code-version",
        required=True,
        help="Code version recorded on the fetch sidecar.",
    )

    project = commands.add_parser(
        "project",
        help=(
            "Create, describe, check, or note a project directory. "
            "Unfrozen; not a stable interface."
        ),
    )
    project_commands = project.add_subparsers(dest="project_command", required=True)
    project_init = project_commands.add_parser(
        "init",
        help="Create manifest.json, originals/, and records.sqlite.",
    )
    project_info = project_commands.add_parser(
        "info",
        help="Print the project id and schema version.",
    )
    project_verify = project_commands.add_parser(
        "verify",
        help="Check the manifest, the schema, and original bytes.",
    )
    project_restriction = project_commands.add_parser(
        "restriction",
        help=(
            "Print the current restriction note, or append one. "
            "An empty --note is refused. Clearing a note is out of scope."
        ),
    )
    for subcommand in (
        project_init,
        project_info,
        project_verify,
        project_restriction,
    ):
        subcommand.add_argument("path", type=Path)
        subcommand.add_argument("--export-dir", type=Path, default=None)
        subcommand.add_argument("--model-cache", type=Path, default=None)
    project_restriction.add_argument(
        "--note",
        default=None,
        help=(
            "Append this free-text restriction note. Omit it to print the current note."
        ),
    )
    project_init.add_argument("--project-id", default=None)
    project_info.add_argument(
        "--decisions",
        action="store_true",
        help="Also print stored join ids and validation decisions.",
    )
    return parser


def _add_scale_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--pixels-per-mm", type=float, default=None)
    parser.add_argument("--uncertainty", type=float, default=None)
    parser.add_argument(
        "--claimed-ppi",
        type=float,
        default=None,
        help=(
            "Operator-supplied claimed resolution in pixels per inch. "
            "Not a measured pixels_per_mm, and not read from the file header."
        ),
    )


def _add_assembly_arguments(parser: argparse.ArgumentParser) -> None:
    _add_pool_arguments(parser)
    parser.add_argument("--n", type=int, default=None)
    parser.add_argument("--translation-tolerance-mm", type=float, default=None)
    parser.add_argument("--rotation-tolerance-radians", type=float, default=None)
    parser.add_argument("--min-width-mm", type=float, default=None)
    parser.add_argument("--max-width-mm", type=float, default=None)
    parser.add_argument("--min-height-mm", type=float, default=None)
    parser.add_argument("--max-height-mm", type=float, default=None)


def _add_assemble_arguments(parser: argparse.ArgumentParser) -> None:
    """Assembly arguments where --project replaces the image pool.

    Without --project the image-pool flags are required, as before. With
    --project the joins, outlines, and scale come from the project store;
    the assembly search parameters and --code-version are still supplied.
    The command handler validates which set applies.
    """
    parser.add_argument(
        "--image",
        action="append",
        nargs=2,
        default=None,
        metavar=("LABEL", "PATH"),
        dest="images",
        help=("One pool image: a label and an existing path. Repeat for each image."),
    )
    parser.add_argument("--foreground-threshold", type=int, default=None)
    parser.add_argument("--code-version", required=True)
    _add_enclosed_background_argument(parser)
    _add_border_mount_argument(parser)
    _add_scale_arguments(parser)
    parser.add_argument("--minimum-edge-length-mm", type=float, default=0.0)
    parser.add_argument("--n", type=int, default=None)
    parser.add_argument("--translation-tolerance-mm", type=float, default=None)
    parser.add_argument("--rotation-tolerance-radians", type=float, default=None)
    parser.add_argument("--min-width-mm", type=float, default=None)
    parser.add_argument("--max-width-mm", type=float, default=None)
    parser.add_argument("--min-height-mm", type=float, default=None)
    parser.add_argument("--max-height-mm", type=float, default=None)
    parser.add_argument(
        "--project",
        type=Path,
        default=None,
        help=(
            "Assemble from the joins, outlines, scale, and decisions this "
            "project already stores, instead of recomputing joins from "
            "images. Rejected and invalidated joins are excluded. The "
            "assembly run, assemblies, poses, screening events, and a "
            "proposed status event per assembly are persisted. Without "
            "--project, assemble behaves as before."
        ),
    )
    parser.add_argument(
        "--pixel-space",
        action="store_true",
        default=False,
        help=(
            "Assemble in source_pixels when the project has no measured "
            "pixels_per_mm calibration. Never invents a millimetre scale: "
            "the page frame is source_pixels (unit px), the parameter blob "
            "records length_unit px and calibration absent, and overlap "
            "limits are enforced in square pixels. Requires --project. "
            "Without this flag, assemble --project still reports "
            "MissingScale when no calibration exists."
        ),
    )
    parser.add_argument(
        "--min-width-px",
        type=float,
        default=None,
        help="Pixel-space page minimum width in px. Required by --pixel-space.",
    )
    parser.add_argument(
        "--max-width-px",
        type=float,
        default=None,
        help="Pixel-space page maximum width in px. Required by --pixel-space.",
    )
    parser.add_argument(
        "--min-height-px",
        type=float,
        default=None,
        help="Pixel-space page minimum height in px. Required by --pixel-space.",
    )
    parser.add_argument(
        "--max-height-px",
        type=float,
        default=None,
        help="Pixel-space page maximum height in px. Required by --pixel-space.",
    )
    parser.add_argument(
        "--overlap-tolerance-px2",
        type=float,
        default=1.0,
        help=(
            "Maximum allowed pairwise overlap in square pixels for "
            "--pixel-space. Default %(default)s."
        ),
    )


def _add_report_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--benchmarks", type=Path, required=True)
    parser.add_argument("--correspondence", action="append", default=None)


def _add_pool_arguments(
    parser: argparse.ArgumentParser, *, require_image: bool = True
) -> None:
    parser.add_argument(
        "--image",
        action="append",
        nargs=2,
        required=require_image,
        metavar=("LABEL", "PATH"),
        dest="images",
        help=("One pool image: a label and an existing path. Repeat for each image."),
    )
    parser.add_argument("--foreground-threshold", type=int, required=True)
    parser.add_argument("--code-version", required=True)
    _add_enclosed_background_argument(parser)
    _add_border_mount_argument(parser)
    _add_scale_arguments(parser)
    parser.add_argument("--minimum-edge-length-mm", type=float, default=0.0)


def _add_border_mount_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--border-mount-treatment",
        default=None,
        choices=(NOT_ABOVE_FRAME_SPLIT, FRAME_MODE_SUPPORT),
        help=(
            "Reclassify a mounted border as background. "
            "not_above_frame_split uses the frame Otsu split. "
            "frame_mode_support uses the frame mode plus its recorded "
            "offset and drops shallow residue. Omit to leave the threshold "
            "mask unchanged."
        ),
    )


def _add_enclosed_background_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--enclosed-background-treatment",
        default=None,
        choices=(FILL_WITHOUT_4_INTERIOR,),
        help=(
            "Fill enclosed background that does not contain a 4-interior "
            "pixel. Omit to leave the hole check unchanged."
        ),
    )


def _add_segment_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("path", type=Path)
    parser.add_argument("--expected", default=None)
    parser.add_argument("--label", required=True)
    parser.add_argument("--foreground-threshold", type=int, required=True)
    parser.add_argument("--code-version", required=True)
    _add_enclosed_background_argument(parser)
    _add_border_mount_argument(parser)


def _presented_bytes(path: Path) -> bytes:
    """Read one fixture image that exists on disk.

    A missing path is an error that lists the fragment names in the sibling
    image manifest. This reader does not open a BenchmarkLabel file.
    """
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        raise ValueError(_missing_image_message(path)) from exc
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError(
            f"The image path exceeds the {MAX_INPUT_BYTES}-byte input cap."
        )
    return data


def _manifest_fragment_names(path: Path) -> list[str]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("An image manifest is JSON.") from exc
    images = loaded.get("images") if isinstance(loaded, dict) else None
    if not isinstance(images, list):
        raise ValueError("An image manifest lists images.")
    names: list[str] = []
    for entry in images:
        if not isinstance(entry, dict):
            raise ValueError("An image manifest lists images.")
        if entry.get("role") != "fragment":
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not _is_fragment_file_name(name):
            raise ValueError("An image manifest names each fragment file.")
        names.append(name)
    return names


def _is_fragment_file_name(name: str) -> bool:
    return (
        name == Path(name).name
        and name.startswith("fragment-")
        and name.endswith(".tif")
        and name != "fragment-.tif"
    )


def _fragment_names(directory: Path) -> list[str]:
    manifest_path = directory / "image_manifest.json"
    if manifest_path.is_file():
        return _manifest_fragment_names(manifest_path)
    if not directory.is_dir():
        return []
    return sorted(
        path.name
        for path in directory.iterdir()
        if path.is_file() and _is_fragment_file_name(path.name)
    )


def _missing_image_message(path: Path, names: Sequence[str] | None = None) -> str:
    present = list(names) if names is not None else _fragment_names(path.parent)
    if not present:
        return f"{path} is not a fixture image."
    listed = ", ".join(present)
    return f"{path} is not a fixture image. Fragment files: {listed}."


def _cmd_character_error(args: argparse.Namespace) -> int:
    require_fixture_destination(args.benchmarks)
    require_fixture_destination(args.images)
    if args.generate_fixture:
        if args.model is not None:
            raise ValueError("The fixture writer does not run a model.")
        fixture = generate_synthetic_lines(
            args.benchmarks,
            images_dir=args.images,
            code_version=args.code_version,
        )
        provenance = fixture.envelope.content_mapping()
        provenance["id"] = fixture.envelope.id
        _print_record(
            {
                "provenance": provenance,
                "images": [
                    {
                        "name": image.name,
                        "role": "line",
                        "content_hash": image.content_hash,
                        "byte_length": image.byte_length,
                    }
                    for image in fixture.images
                ],
            }
        )
        return 0
    manifest = load_image_manifest(args.images / "image_manifest.json")
    if args.model is None:
        hypotheses, envelope = _slot_hypotheses(
            args.images, manifest, args.code_version
        )
    else:
        recognized = _model_hypotheses(
            args.benchmarks,
            args.images,
            manifest,
            args.model,
            args.code_version,
        )
        if isinstance(recognized, int):
            return recognized
        hypotheses, envelope = recognized
    report = write_character_error(
        args.benchmarks,
        images_dir=args.images,
        envelope=envelope,
        hypotheses=hypotheses,
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _cmd_detect_lines(args: argparse.Namespace) -> int:
    require_fixture_destination(args.benchmarks)
    require_fixture_destination(args.images)
    if args.generate_fixture:
        fixture = generate_line_geometry(
            args.benchmarks,
            images_dir=args.images,
            code_version=args.code_version,
        )
        provenance = fixture.envelope.content_mapping()
        provenance["id"] = fixture.envelope.id
        _print_record(
            {
                "provenance": provenance,
                "images": [
                    {
                        "name": image.name,
                        "role": image.role,
                        "content_hash": image.content_hash,
                        "byte_length": image.byte_length,
                    }
                    for image in fixture.images
                ],
            }
        )
        return 0
    outline = load_fragment_outline(args.images / "fragment_outline.json")
    image_path = args.images / outline.image_name
    try:
        presented = image_path.read_bytes()
    except OSError as exc:
        raise ValueError("The fragment image is missing.") from exc
    if len(presented) > MAX_INPUT_BYTES:
        raise ValueError(
            f"The image path exceeds the {MAX_INPUT_BYTES}-byte input cap."
        )
    try:
        detected = detect_text_lines(
            presented,
            outline_source_pixels=outline.polygon,
            fragment_id=outline.fragment_id,
            outline_revision_id=outline.outline_revision_id,
            pixels_per_mm=outline.pixels_per_mm,
            uncertainty=outline.uncertainty,
            code_version=args.code_version,
            recorded_at=_utc_now(),
            expected_hash=args.expected,
        )
    except LineDetectionUnavailable as exc:
        raise ValueError(str(exc)) from exc
    if isinstance(detected, LineDetectionFailed):
        print(detected.detail, file=sys.stderr)
        return 1
    if not isinstance(detected, LineDetection):
        raise ValueError("detect-lines did not finish.")
    report = write_line_detection(
        args.benchmarks,
        images_dir=args.images,
        envelope=detected.envelope,
        predicted_regions=tuple(line.region for line in detected.lines),
        frame="fragment_local_mm",
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _slot_hypotheses(
    images_dir: Path,
    manifest: Sequence[dict[str, Any]],
    code_version: str,
) -> tuple[dict[str, str], ProvenanceEnvelope]:
    hypotheses: dict[str, str] = {}
    hashes: list[str] = []
    for entry in manifest:
        payload = _line_payload(images_dir, entry)
        hypotheses[str(entry["name"])] = read_synthetic_line(payload)
        hashes.append(hash_value(payload))
    return hypotheses, reader_envelope(source_hashes=hashes, code_version=code_version)


def _model_hypotheses(
    benchmarks_dir: Path,
    images_dir: Path,
    manifest: Sequence[dict[str, Any]],
    model: Path,
    code_version: str,
) -> tuple[dict[str, str], ProvenanceEnvelope] | int:
    weight_path = require_weight_path(model)
    try:
        runtime_version = require_htr_group()
    except HtrGroupMissing as exc:
        raise ValueError(str(exc)) from exc
    weight_bytes = weight_path.read_bytes()
    tags = _line_tags(benchmarks_dir / "labels.json")
    hypotheses: dict[str, str] = {}
    hashes: list[str] = []
    lines: list[dict[str, str]] = []
    decoder_name = ""
    decoder_version = ""
    for entry in manifest:
        name = str(entry["name"])
        payload = _line_payload(images_dir, entry)
        prepared = prepare_line_image(payload, expected_hash=str(entry["content_hash"]))
        if not isinstance(prepared, PreparedLine):
            _print_failure(prepared)
            return 1
        if decoder_name == "":
            decoder_name = prepared.decoder_name
            decoder_version = prepared.decoder_version
        elif (
            prepared.decoder_name != decoder_name
            or prepared.decoder_version != decoder_version
        ):
            raise ValueError("A line fixture uses one decoder.")
        try:
            prediction = predict_line_text(payload, weight_path)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"{type(exc).__name__}: {exc}") from exc
        hypotheses[name] = storage_text(prediction)
        hashes.append(prepared.content_hash)
        pair = tags.get(name)
        if pair is None:
            raise ValueError("A character-error report lists every line.")
        script, language = pair
        lines.append({"image_name": name, "language": language, "script": script})
    envelope = ProvenanceEnvelope.create(
        source_hashes=hashes,
        parameters={
            "bidi_reordering": True,
            "line_input": "operator_supplied",
            "lines": lines,
            "minimum_runtime_version": MINIMUM_RUNTIME,
            "model_file": WEIGHT_FILE_NAME,
            "num_line_workers": 0,
            "padding": 16,
            "reader": HTR_ALGORITHM_NAME,
            "runtime": "kraken",
            "runtime_version": runtime_version,
            "scored": True,
            "segmentation": "none",
            "temperature": 1.0,
            "text_direction": "horizontal-tb",
            "unicode_normalization": "NFC",
        },
        algorithm_name=HTR_ALGORITHM_NAME,
        algorithm_version=HTR_ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
        model_hash=model_hash_for_weights(weight_bytes),
    )
    return hypotheses, envelope


def _line_payload(images_dir: Path, entry: Mapping[str, Any]) -> bytes:
    name = entry["name"]
    if not isinstance(name, str):
        raise ValueError("An image manifest lists line images.")
    path = images_dir / name
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"{path} is not a line image.") from exc
    if hash_value(payload) != entry["content_hash"]:
        raise ValueError("A line image does not match the fixture manifest.")
    if len(payload) != entry["byte_length"]:
        raise ValueError("A line image does not match the fixture manifest.")
    return payload


def _line_tags(path: Path) -> dict[str, tuple[str, str]]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("A label file with no line row is refused.") from exc
    if not isinstance(loaded, list):
        raise ValueError("A label file with no line row is refused.")
    tags: dict[str, tuple[str, str]] = {}
    for item in loaded:
        if not isinstance(item, dict) or item.get("kind") != "line":
            continue
        name = item.get("image_name")
        script = item.get("script")
        language = item.get("language")
        if (
            not isinstance(name, str)
            or not isinstance(script, str)
            or not isinstance(language, str)
        ):
            raise ValueError("A line label cites an image, a text, and tags.")
        tags[name] = (script, language)
    if not tags:
        raise ValueError("A label file with no line row is refused.")
    return tags


def _cmd_recognize(args: argparse.Namespace) -> int:
    weight_path = require_weight_path(args.model)
    try:
        runtime_version = require_htr_group()
    except HtrGroupMissing as exc:
        raise ValueError(str(exc)) from exc
    presented = _line_image_bytes(args.path)
    prepared = prepare_line_image(presented, expected_hash=args.expected)
    if not isinstance(prepared, PreparedLine):
        _print_failure(prepared)
        return 1
    weight_bytes = weight_path.read_bytes()
    try:
        prediction = predict_line_text(presented, weight_path)
    except Exception as exc:
        failed = LineRecognitionLog().fail(
            prepared,
            weight_bytes=weight_bytes,
            label=args.label,
            script=args.script,
            language=args.language,
            code_version=args.code_version,
            runtime_version=runtime_version,
            recorded_at=_utc_now(),
            detail=f"{type(exc).__name__}: {exc}",
        )
        _print_failed_recognition(failed)
        return 1
    stored = LineRecognitionLog().store(
        prepared,
        weight_bytes=weight_bytes,
        prediction=prediction,
        label=args.label,
        script=args.script,
        language=args.language,
        code_version=args.code_version,
        runtime_version=runtime_version,
        recorded_at=_utc_now(),
    )
    _print_recognition(stored)
    return 0


def _cmd_recognize_lines(args: argparse.Namespace) -> int:
    """Crop supplied lines and recognize each derivative. No line detection."""
    weight_path = require_weight_path(args.model)
    try:
        runtime_version = require_htr_group()
    except HtrGroupMissing as exc:
        raise ValueError(str(exc)) from exc
    presented = _source_image_bytes(args.path)
    try:
        loaded = json.loads(args.geometry.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Line geometry is a JSON object.") from exc
    request = LineHtrRequest(
        presented=presented,
        label=str(args.label),
        lines=parse_line_geometry(loaded),
        foreground_threshold=args.foreground_threshold,
        pixels_per_mm=args.pixels_per_mm,
        uncertainty=args.uncertainty,
        operator_id=str(args.operator_id),
        session_id=str(args.session_id),
        weight_bytes=weight_path.read_bytes(),
        model_path=weight_path,
        code_version=str(args.code_version),
        runtime_version=runtime_version,
        recorded_at=_utc_now(),
        derivative_dir=args.derivative_dir,
        script=str(args.script),
        language=str(args.language),
        expected_hash=args.expected,
    )
    outcome = recognize_lines(request, predict_line_text)
    if isinstance(outcome, LineHtrStopped):
        _print_failure(outcome.stop)
        return 1
    if isinstance(outcome, LineHtrFailed):
        _print_failed_line_htr(outcome)
        return 1
    if not isinstance(outcome, LineHtrBatch):
        raise ValueError("recognize-lines did not finish.")
    _print_line_htr(outcome)
    return 0


def _source_image_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError(f"{path} is not a source image.") from exc


def _print_line_htr(result: LineHtrBatch) -> None:
    _print_record(
        {
            "record": "LineRecognitions",
            "banner": READING_NOTE,
            "ranking": UNRANKED,
            "model_label": result.model_label,
            "fragment_id": result.fragment_id,
            "epistemic_class": "interpretation",
            "lines": [
                {
                    "id": line.id,
                    "epistemic_class": line.epistemic_class,
                    "producer": line.producer,
                    "frame_id": line.frame_id,
                }
                for line in result.lines
            ],
            "order": {
                "id": result.order.id,
                "epistemic_class": result.order.epistemic_class,
                "producer": result.order.producer,
                "sequences": len(result.order.order_alternatives),
            },
            "derivatives": [
                {
                    "line_id": item.derivative.line_id,
                    "source_hash": item.derivative.source_hash,
                    "output_hash": item.derivative.output_hash,
                    "parameter_hash": item.derivative.parameter_hash,
                    "path": str(item.derivative.path),
                }
                for item in result.readings
            ],
            "readings": [
                {
                    "id": item.reading.id,
                    "epistemic_class": item.reading.epistemic_class,
                    "producer": item.reading.producer,
                    "text": item.reading.text,
                    "text_line_id": item.reading.text_line_id,
                    "text_status": [
                        grapheme.text_status for grapheme in item.graphemes
                    ],
                    "envelope": _envelope_payload(item.run.provenance),
                }
                for item in result.readings
            ],
        }
    )


def _print_failed_line_htr(result: LineHtrFailed) -> None:
    _print_record(
        {
            "record": "FailedLineRecognition",
            "status": "failed",
            "run_id": result.run.id,
            "detail": result.detail,
            "envelope": _envelope_payload(result.run.provenance),
        }
    )


def _line_image_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError(f"{path} is not a line image.") from exc


def _print_recognition(result: LineRecognition) -> None:
    _print_record(
        {
            "record": "ReadingHypothesis",
            "epistemic_class": result.reading.epistemic_class,
            "producer": result.reading.producer,
            "script": result.reading.script,
            "language": result.reading.language,
            "text": result.reading.text,
            "anchor_id": result.reading.anchor_id,
            "graphemes": [
                {
                    "text": item.text,
                    "text_status": item.text_status,
                    "epistemic_class": item.epistemic_class,
                    "producer": item.producer,
                }
                for item in result.graphemes
            ],
            "id": result.reading.id,
            "envelope": _envelope_payload(result.run.provenance),
        }
    )


def _print_failed_recognition(result: FailedLineRecognition) -> None:
    _print_record(
        {
            "record": "FailedLineRecognition",
            "status": "failed",
            "run_id": result.run.id,
            "detail": result.detail,
            "envelope": _envelope_payload(result.run.provenance),
        }
    )


def _cmd_verify(args: argparse.Namespace) -> int:
    presented = _presented_bytes(args.path)
    result = ingest_bytes(presented, expected_hash=args.expected)
    if isinstance(result, VerifiedBytes):
        _print_record(
            {
                "record": "VerifiedBytes",
                "content_hash": result.content_hash,
                "byte_length": result.byte_length,
                "media_type": result.media_type,
                "id": result.id,
            }
        )
        return 0
    if isinstance(result, IntegrityFailure):
        _print_record(
            {
                "record": "IntegrityFailure",
                "id": result.id,
                "source_image_id": result.source_image_id,
                "presented_hash": result.presented_hash,
                "expected_hash": result.expected_hash,
                "timestamp": result.timestamp,
            }
        )
        return 1
    if isinstance(result, UnsupportedMediaType):
        _print_record(
            {
                "record": "UnsupportedMediaType",
                "presented_hash": result.presented_hash,
                "byte_length": result.byte_length,
            }
        )
        return 1
    raise ValueError("Ingest returned an unknown record.")


def _cmd_frame(args: argparse.Namespace) -> int:
    polygon = tuple(_parse_point(item) for item in args.polygon)
    if len(polygon) < 3:
        raise ValueError("A fragment polygon has at least three vertices.")
    owner_id = content_id({"kind": "cli-fragment", "polygon": polygon})
    outline_id = content_id({"kind": "cli-outline", "polygon": polygon})
    frame = CoordinateFrame.fragment_local_mm(
        owner_id=owner_id,
        establishing_outline_revision_id=outline_id,
        polygon=polygon,
    )
    payload = frame.content_mapping()
    payload["id"] = frame.id
    _print_record(payload)
    return 0


def _cmd_provenance(args: argparse.Namespace) -> int:
    envelope = ProvenanceEnvelope.create(
        source_hashes=(),
        parameters=_parse_parameters(args.parameter),
        algorithm_name=args.algorithm_name,
        algorithm_version=args.algorithm_version,
        code_version=args.code_version,
        decoder_name=args.decoder_name,
        decoder_version=args.decoder_version,
        model_hash=ABSENT,
        random_seed=args.random_seed,
    )
    _print_envelope(envelope)
    return 0


def _cmd_segment(args: argparse.Namespace) -> int:
    _require_scale_choice(args)
    presented = _presented_bytes(args.path)
    segmented = _segment_presented(args, presented)
    if not isinstance(segmented, SegmentedOutline):
        _print_failure(segmented, args)
        return 1
    claim = _claim_for_provenance(args, segmented.run.provenance)
    if args.pixels_per_mm is None:
        _print_outline(
            segmented.outline,
            frame=segmented.frame.kind,
            envelope=segmented.run.provenance,
            claim=claim,
        )
        return 0
    scaled = _apply_scale(segmented, args)
    _print_outline(
        scaled.outline,
        frame=scaled.frame.kind,
        envelope=scaled.run.provenance,
    )
    return 0


def _cmd_split_sheet(args: argparse.Namespace) -> int:
    _refuse_join_label_path(
        args.path, "A BenchmarkLabel join file is not a split-sheet path."
    )
    presented = _presented_bytes(args.path)
    prefix = args.label_prefix if args.label_prefix else args.path.stem
    store: ProjectStore | None = None
    project_id: uuid.UUID | None = None
    if args.project is not None:
        try:
            store = open_project(args.project, **_rank_project_arguments())
        except StoreError as exc:
            _emit_sync_notices(_notices_from(exc))
            print(str(exc), file=sys.stderr)
            return 2
        project_id = uuid.UUID(store.project_id)
    try:
        result = split_sheet(
            presented,
            label_prefix=prefix,
            foreground_threshold=args.foreground_threshold,
            foreground=args.foreground,
            min_component_area_px=args.min_area_px,
            code_version=args.code_version,
            recorded_at=_utc_now(),
            project_id=project_id,
            expected_hash=args.expected,
        )
        if not isinstance(result, SheetSplit):
            _print_failure(result, args)
            return 1
        if store is not None:
            write_sheet_split(store, result, args.path)
            _emit_sync_notices(store.notices)
        manifest: dict[str, Any] | None = None
        if args.out_dir is not None:
            manifest = write_fragment_crops(result, args.out_dir)
        payload: dict[str, Any] = {
            "record": "SheetSplit",
            "algorithm_name": result.run.provenance.algorithm_name,
            "algorithm_version": result.run.provenance.algorithm_version,
            "run_id": str(result.run.id),
            "source_hash": result.content_hash,
            "media_type": result.media_type,
            "pixel_width": result.width,
            "pixel_height": result.height,
            "foreground": result.foreground,
            "foreground_threshold": result.foreground_threshold,
            "min_component_area_px": result.min_component_area_px,
            "group_scan": len(result.fragments) > 1,
            "fragment_count": len(result.fragments),
            "component_count": result.component_count,
            "excluded_below_min_area": result.excluded_below_min_area,
            "excluded_degenerate": result.excluded_degenerate,
            "enclosed_background_regions": result.enclosed_background_regions,
            "fragments": [
                {
                    "label": item.label,
                    "fragment_id": str(item.fragment.id),
                    "outline_id": str(item.outline.id),
                    "bounds_px": list(item.bounds_px),
                    "area_px": item.area_px,
                    "touches_frame": item.touches_frame,
                    "frame": result.frame.kind,
                    "epistemic_class": item.outline.epistemic_class,
                    "producer": item.outline.producer,
                    "polygon": item.outline.polygon,
                }
                for item in result.fragments
            ],
            "envelope": _envelope_payload(result.run.provenance),
        }
        if args.project is not None:
            payload["project"] = str(args.project)
        if manifest is not None:
            payload["out_dir"] = str(args.out_dir)
            payload["manifest"] = manifest
        _print_record(payload)
        return 0
    except StoreError as exc:
        if store is not None:
            _emit_sync_notices(store.notices)
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        if store is not None:
            store.close()


def _cmd_edge(args: argparse.Namespace) -> int:
    _require_scale_choice(args)
    presented = _presented_bytes(args.path)
    segmented = _segment_presented(args, presented)
    if not isinstance(segmented, SegmentedOutline):
        _print_failure(segmented, args)
        return 1
    claim = _claim_for_provenance(args, segmented.run.provenance)
    if args.pixels_per_mm is None:
        traced = _trace(
            segmented.outline,
            segmented.frame,
            segmented.run.provenance,
            args,
        )
    else:
        scaled = _apply_scale(segmented, args)
        traced = _trace(scaled.outline, scaled.frame, scaled.run.provenance, args)
    if isinstance(traced, FailedEdgeChord):
        _print_run_failure("FailedEdgeChord", traced.run.id, claim)
        return 1
    _print_edges(traced)
    return 0


class _JoinSuccessProtocol(Protocol):
    """Structural interface shared by all join success result types."""

    run: AlgorithmRun
    joins: tuple[JoinHypothesis, ...]
    transforms: tuple[RigidTransform, ...]
    proposed: tuple[StatusEvent, ...]


class _JoinFailureProtocol(Protocol):
    """Structural interface shared by all join failure result types."""

    run: AlgorithmRun


_JoinResult = _JoinSuccessProtocol | _JoinFailureProtocol


def _propose_with_matcher(
    matcher: str,
    pool: object,
    *,
    code_version: str,
    recorded_at: str,
    max_candidates_per_pair: int | None,
) -> _JoinResult:
    """Propose joins with the selected matcher, normalizing the signature."""
    if matcher == "v4":
        log_v4 = PairwiseJoinLog()
        result_v4 = log_v4.propose(
            pool,  # type: ignore[arg-type]
            code_version=code_version,
            recorded_at=recorded_at,
            max_candidates_per_pair=max_candidates_per_pair,
        )
        return cast(_JoinResult, result_v4)
    if max_candidates_per_pair is not None:
        raise ValueError(
            "--max-candidates-per-pair applies to --matcher v4 only; "
            "v5 and v6 keep their own bounded top-K per fragment pair."
        )
    if matcher == "v5":
        from prw.pairwise_join_v5 import PairwiseJoinLogV5

        result_v5 = PairwiseJoinLogV5().propose(
            pool,  # type: ignore[arg-type]
            code_version=code_version,
            recorded_at=recorded_at,
        )
        return cast(_JoinResult, result_v5)
    if matcher == "v6":
        from prw.pairwise_join_v6 import PairwiseJoinLogV6

        result_v6 = PairwiseJoinLogV6().propose(
            pool,  # type: ignore[arg-type]
            code_version=code_version,
            recorded_at=recorded_at,
        )
        return cast(_JoinResult, result_v6)
    raise ValueError(f"Unknown matcher version: {matcher}")


def _join_run_failed(result: _JoinResult) -> bool:
    """True when a join propose result is a failed run."""
    return result.run.status == "failed"


def _cmd_rank(args: argparse.Namespace) -> int:
    review_count = require_review_count(args.n)
    decisions = () if args.decision is None else tuple(args.decision)
    if decisions and args.project is None:
        raise ValueError("A validation decision is stored with --project.")
    max_candidates = getattr(args, "max_candidates_per_pair", None)
    if max_candidates is not None and max_candidates < 1:
        raise ValueError("max_candidates_per_pair is at least 1.")
    if getattr(args, "sheet", None) is not None:
        return _cmd_rank_sheet(
            args,
            review_count=review_count,
            decisions=decisions,
            max_candidates=max_candidates,
        )
    if not args.images:
        raise ValueError("A rank needs --image or --sheet.")
    if getattr(args, "expected", None) is not None:
        raise ValueError(
            "--expected applies only to --sheet; verify each pool image separately."
        )
    prepared = _pool(
        args,
        "A BenchmarkLabel join file is not a rank path.",
        allow_pixels=True,
    )
    if isinstance(prepared, int):
        return prepared
    result = _propose_with_matcher(
        getattr(args, "matcher", "v4"),
        prepared,
        code_version=args.code_version,
        recorded_at=_utc_now(),
        max_candidates_per_pair=max_candidates,
    )
    if _join_run_failed(result):
        _print_run_failure(
            "FailedPairwiseJoin",
            result.run.id,
            _claim_for_chords(args, prepared),
        )
        return 1
    success = cast(_JoinSuccessProtocol, result)
    ordered = physical_join_order(success.joins, (success.run,), success.proposed)
    claim = _claim_for_chords(args, prepared)
    if args.project is None:
        _print_ranked(success, ordered, claim, review_count=review_count)
        return 0
    try:
        store = open_project(args.project, **_rank_project_arguments())
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    try:
        session = session_from_rank(
            prepared,
            joins=success.joins,
            transforms=success.transforms,
            run=success.run,
            proposed=success.proposed,
        )
        if decisions:
            apply_rank_decisions(session, decisions, decided_at=_utc_now())
        # A fragment skipped by --skip-failed-mask cites no source hash, so
        # only the kept fragments' paths are stored. Passing a skipped path
        # would fail the cited-hash check in _store_cited_originals.
        kept_labels = {item.fragment.label for item in prepared}
        kept_pairs = tuple(
            (path, label)
            for path, label in _image_pairs(args.images)
            if label in kept_labels
        )
        write_review_session(store, session, tuple(path for path, _label in kept_pairs))
        write_source_images(store, session, kept_pairs)
        _emit_sync_notices(store.notices)
        _print_ranked(success, ordered, claim, review_count=review_count)
        return 0
    except StoreError as exc:
        _emit_sync_notices(store.notices)
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        store.close()


def _sheet_pool(
    split: SheetSplit, args: argparse.Namespace
) -> tuple[FragmentChords, ...] | int:
    """Build rank pool chords from a split's kept outlines, in source pixels.

    Each kept fragment's outer contour is traced by edge_chord directly.
    No bounding-box crop is re-segmented, so specks inside a crop and
    enclosed ink cannot drop a kept piece. The pool entries keep the
    split's deterministic fragment ids and its detected status. Matching
    admits only catalogued or confirmed fragments, so the caller proposes
    on confirmed in-memory copies; the stored fragment rows keep detected,
    which is the honest status for a machine proposal no human reviewed.
    Content-derived rows (fragments, outlines, frames, runs, the source
    row) stay byte-identical with a split-sheet --project write, so either
    command order works on one project; status events append with random
    ids. See docs/adr/0028-rank-sheet-admission.md.
    """
    pool: list[FragmentChords] = []
    for item in split.fragments:
        traced = EdgeChordLog().build_tractable(
            item.outline,
            split.frame,
            split.run.provenance,
            minimum_edge_length_px=0.0,
            code_version=args.code_version,
            recorded_at=_utc_now(),
        )
        if isinstance(traced, FailedEdgeChord):
            _print_run_failure("FailedEdgeChord", traced.run.id)
            return 1
        pool.append(
            FragmentChords(
                fragment=item.fragment,
                frame=traced.frame,
                edges=traced.edges,
                envelope=traced.run.provenance,
                outline=item.outline.polygon,
                records=ChordRecords(
                    edge_run=traced.run,
                    edge_status=traced.proposed,
                    ranked_outline=traced.outline,
                    ranked_outline_status=item.proposed,
                    source_frame=split.frame,
                    source_outline=item.outline,
                    source_outline_status=item.proposed,
                    source_run=split.run,
                ),
            )
        )
    return tuple(pool)


def _cmd_rank_sheet(
    args: argparse.Namespace,
    *,
    review_count: int,
    decisions: tuple[str, ...],
    max_candidates: int | None,
) -> int:
    """Rank one sheet's kept split outlines, without crop re-segmentation."""
    if args.images:
        raise ValueError("--sheet cannot be combined with --image.")
    if (
        getattr(args, "outline", None)
        or getattr(args, "operator_id", None)
        or getattr(args, "session_id", None)
    ):
        raise ValueError(
            "--outline is not used with --sheet; the split supplies the outlines."
        )
    if getattr(args, "skip_failed_mask", False):
        raise ValueError(
            "--skip-failed-mask does not apply to --sheet; every kept split "
            "fragment is ranked."
        )
    _require_scale_choice(args)
    if args.pixels_per_mm is not None or _claimed_ppi(args) is not None:
        raise ValueError(
            "A sheet rank traces in source pixels; scale flags are not "
            "accepted with --sheet."
        )
    if args.minimum_edge_length_mm != 0.0:
        raise ValueError(
            "minimum_edge_length_mm applies only when pixels_per_mm is measured."
        )
    if (
        getattr(args, "enclosed_background_treatment", None) is not None
        or getattr(args, "border_mount_treatment", None) is not None
    ):
        raise ValueError("Segmentation treatment flags do not apply to --sheet.")
    sheet = args.sheet
    _refuse_join_label_path(
        sheet, "A BenchmarkLabel join file is not a rank --sheet path."
    )
    presented = _presented_bytes(sheet)
    prefix = args.label_prefix if args.label_prefix else sheet.stem
    store: ProjectStore | None = None
    project_id: uuid.UUID | None = None
    if args.project is not None:
        try:
            store = open_project(args.project, **_rank_project_arguments())
        except StoreError as exc:
            _emit_sync_notices(_notices_from(exc))
            print(str(exc), file=sys.stderr)
            return 2
        project_id = uuid.UUID(store.project_id)
    try:
        split = split_sheet(
            presented,
            label_prefix=prefix,
            foreground_threshold=args.foreground_threshold,
            foreground=args.foreground,
            min_component_area_px=args.min_area_px,
            code_version=args.code_version,
            recorded_at=_utc_now(),
            project_id=project_id,
            expected_hash=args.expected,
        )
        if not isinstance(split, SheetSplit):
            _print_failure(split, args)
            return 1
        prepared = _sheet_pool(split, args)
        if isinstance(prepared, int):
            return prepared
        admitted = tuple(
            replace(item, fragment=item.fragment.confirm()) for item in prepared
        )
        result = _propose_with_matcher(
            getattr(args, "matcher", "v4"),
            admitted,
            code_version=args.code_version,
            recorded_at=_utc_now(),
            max_candidates_per_pair=max_candidates,
        )
        if _join_run_failed(result):
            _print_run_failure(
                "FailedPairwiseJoin",
                result.run.id,
                _claim_for_chords(args, prepared),
            )
            return 1
        success = cast(_JoinSuccessProtocol, result)
        ordered = physical_join_order(success.joins, (success.run,), success.proposed)
        claim = _claim_for_chords(args, prepared)
        if store is None:
            _print_ranked(success, ordered, claim, review_count=review_count)
            return 0
        session = session_from_rank(
            prepared,
            joins=success.joins,
            transforms=success.transforms,
            run=success.run,
            proposed=success.proposed,
        )
        if decisions:
            apply_rank_decisions(session, decisions, decided_at=_utc_now())
        write_sheet_split(store, split, sheet)
        write_review_session(store, session, (sheet,))
        _emit_sync_notices(store.notices)
        _print_ranked(success, ordered, claim, review_count=review_count)
        return 0
    except StoreError as exc:
        if store is not None:
            _emit_sync_notices(store.notices)
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        if store is not None:
            store.close()


def _cmd_recall(args: argparse.Namespace) -> int:
    _require_scale_choice(args)
    _refuse_claimed_calibration(args)
    prepared = _pool(args, "A BenchmarkLabel join file is not a recall path.")
    if isinstance(prepared, int):
        return prepared
    result = PairwiseJoinLog().propose(
        prepared,
        code_version=args.code_version,
        recorded_at=_utc_now(),
    )
    if isinstance(result, FailedPairwiseJoin):
        _print_run_failure("FailedPairwiseJoin", result.run.id)
        return 1
    ordered = physical_join_order(result.joins, (result.run,), result.proposed)
    report = write_join_recall(
        args.benchmarks,
        envelope=result.run.provenance,
        ranked_joins=ordered,
        k=args.k,
        correspondence=_correspondence_map(args.correspondence, prepared),
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _cmd_assemble(args: argparse.Namespace) -> int:
    if args.project is not None:
        return _cmd_assemble_project(args)
    if not args.images:
        raise ValueError("A pool image is one label and one existing path.")
    if args.foreground_threshold is None:
        raise ValueError("foreground_threshold is required without --project.")
    outcome = run_assembly(
        _assembly_request(
            args, "A BenchmarkLabel join file is not an assembly-search path."
        )
    )
    result = _finished_search(outcome, args)
    if isinstance(result, int):
        return result
    _print_assembly_search(result)
    return 0


def _cmd_assemble_project(args: argparse.Namespace) -> int:
    """Assemble from what the project stores. No image recompute."""
    from prw.assembly_project import MissingScaleError, run_stored_assembly

    if args.images:
        raise ValueError("--image is not used with --project.")
    pixel_space = getattr(args, "pixel_space", False)
    if pixel_space:
        return _cmd_assemble_project_pixel(args)
    try:
        store = open_project(args.project, **_rank_project_arguments())
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    try:
        _emit_sync_notices(store.notices)
        try:
            result = run_stored_assembly(
                store,
                n=args.n,
                translation_tolerance_mm=args.translation_tolerance_mm,
                rotation_tolerance_radians=args.rotation_tolerance_radians,
                min_width_mm=args.min_width_mm,
                max_width_mm=args.max_width_mm,
                min_height_mm=args.min_height_mm,
                max_height_mm=args.max_height_mm,
                code_version=args.code_version,
                recorded_at=_utc_now(),
            )
        except MissingScaleError as exc:
            _print_record(
                {
                    "record": "MissingScale",
                    "message": str(exc),
                    "status": "no_placement_stored",
                }
            )
            return 1
        if isinstance(result, FailedAssemblySearch):
            _print_run_failure("FailedAssemblySearch", result.run.id)
            return 1
        _print_assembly_search(result)
        return 0
    except StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        store.close()


def _cmd_assemble_project_pixel(args: argparse.Namespace) -> int:
    """Assemble in source_pixels from what the project stores.

    Never invents a millimetre scale. The page frame is source_pixels
    (unit px), the parameter blob records length_unit px and calibration
    absent, and overlap limits are enforced in square pixels.
    """
    from prw.assembly_project_pixel import (
        FailedPixelAssemblySearch,
        PixelAssemblySearch,
        run_stored_assembly_pixel,
    )

    bounds = (
        getattr(args, "min_width_px", None),
        getattr(args, "max_width_px", None),
        getattr(args, "min_height_px", None),
        getattr(args, "max_height_px", None),
    )
    if any(bound is None for bound in bounds):
        raise ValueError(
            "--pixel-space requires --min-width-px, --max-width-px, "
            "--min-height-px, and --max-height-px."
        )
    try:
        store = open_project(args.project, **_rank_project_arguments())
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    try:
        _emit_sync_notices(store.notices)
        result = run_stored_assembly_pixel(
            store,
            n=args.n,
            min_width_px=float(bounds[0]),  # type: ignore[arg-type]
            max_width_px=float(bounds[1]),  # type: ignore[arg-type]
            min_height_px=float(bounds[2]),  # type: ignore[arg-type]
            max_height_px=float(bounds[3]),  # type: ignore[arg-type]
            overlap_tolerance_px2=getattr(args, "overlap_tolerance_px2", 1.0),
            code_version=args.code_version,
            recorded_at=_utc_now(),
        )
        if isinstance(result, FailedPixelAssemblySearch):
            _print_run_failure("FailedPixelAssemblySearch", result.run.id)
            return 1
        if isinstance(result, PixelAssemblySearch):
            _print_record(
                {
                    "record": "pixel_assembly_order",
                    "algorithm": "rigid_assembly_search_pixel",
                    "algorithm_version": "1",
                    "length_unit": "px",
                    "calibration": "absent",
                    "assembly_count": len(result.assemblies),
                    "assemblies": [
                        {
                            "assembly_id": str(assembly.id),
                            "physical_score": assembly.scores[0].value,
                            "placed_count": len(assembly.placements),
                            "unplaced_count": len(assembly.unplaced_fragment_ids),
                            "join_count": len(assembly.join_ids),
                        }
                        for assembly in result.assemblies
                    ],
                }
            )
        return 0
    except StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        store.close()


def _cmd_assembly_rank(args: argparse.Namespace) -> int:
    outcome = run_assembly(
        _assembly_request(
            args, "A BenchmarkLabel join file is not an assembly-rank path."
        )
    )
    result = _finished_search(outcome, args)
    if isinstance(result, int):
        return result
    ordered = _ordered_assemblies(result.assemblies, (result.run,), result.proposed)
    _print_record(
        {
            "record": "physical_assembly_order",
            "assemblies": [_assembly_payload(assembly) for assembly in ordered],
            "envelope": _envelope_payload(result.run.provenance),
        }
    )
    return 0


def _ordered_assemblies(
    hypotheses: Sequence[object],
    runs: Sequence[AlgorithmRun],
    events: StatusStream | Sequence[StatusEvent],
) -> tuple[AssemblyContent, ...]:
    """Return the physical assembly order.

    A join in ``hypotheses`` is refused. Rank is not stored on the assembly.
    """
    return ordered_assemblies(hypotheses, runs, events)


def _cmd_placement_error(args: argparse.Namespace) -> int:
    outcome = run_assembly(
        _assembly_request(
            args, "A BenchmarkLabel join file is not a placement-error path."
        )
    )
    completed = _completed_search(outcome, args)
    if isinstance(completed, int):
        return completed
    result, inputs = completed
    if not isinstance(args.n, int) or isinstance(args.n, bool):
        raise ValueError("N is an integer greater than or equal to 1.")
    report = write_placement_error(
        args.benchmarks,
        envelope=result.run.provenance,
        ranked_assemblies=result.assemblies,
        poses=result.poses,
        polygons={item.fragment.id: item.outline.polygon for item in inputs.outlines},
        n=args.n,
        correspondence=_correspondence_map(args.correspondence, inputs.chords),
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _cmd_join_presence(args: argparse.Namespace) -> int:
    outcome = run_assembly(
        _assembly_request(
            args, "A BenchmarkLabel join file is not a join-presence path."
        )
    )
    completed = _completed_search(outcome, args)
    if isinstance(completed, int):
        return completed
    result, inputs = completed
    if not isinstance(args.n, int) or isinstance(args.n, bool):
        raise ValueError("N is an integer greater than or equal to 1.")
    report = write_assembly_join_presence(
        args.benchmarks,
        envelope=result.run.provenance,
        fixtures=(
            AssemblyFixture(
                label_file=args.benchmarks / "labels.json",
                assemblies=result.assemblies,
                joins=inputs.joins.joins,
                correspondence=_correspondence_map(args.correspondence, inputs.chords),
            ),
        ),
        n=args.n,
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _cmd_false_join_rate(args: argparse.Namespace) -> int:
    _require_scale_choice(args)
    _refuse_claimed_calibration(args)
    prepared = _pool(args, "A BenchmarkLabel join file is not a false-join-rate path.")
    if isinstance(prepared, int):
        return prepared
    result = PairwiseJoinLog().propose(
        prepared,
        code_version=args.code_version,
        recorded_at=_utc_now(),
    )
    if isinstance(result, FailedPairwiseJoin):
        _print_run_failure("FailedPairwiseJoin", result.run.id)
        return 1
    ordered = physical_join_order(result.joins, (result.run,), result.proposed)
    report = write_false_join_rate(
        args.benchmarks,
        envelope=result.run.provenance,
        ranked_joins=ordered,
        k=args.k,
        correspondence=_correspondence_map(args.correspondence, prepared),
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _cmd_assembly_coverage(args: argparse.Namespace) -> int:
    outcome = run_assembly(
        _assembly_request(
            args, "A BenchmarkLabel join file is not an assembly-coverage path."
        )
    )
    completed = _completed_search(outcome, args)
    if isinstance(completed, int):
        return completed
    result, inputs = completed
    if not isinstance(args.n, int) or isinstance(args.n, bool):
        raise ValueError("N is an integer greater than or equal to 1.")
    ordered = _ordered_assemblies(result.assemblies, (result.run,), result.proposed)
    report = write_assembly_coverage(
        args.benchmarks,
        envelope=result.run.provenance,
        ranked_assemblies=ordered,
        n=args.n,
        correspondence=_correspondence_map(args.correspondence, inputs.chords),
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _assembly_request(args: argparse.Namespace, refuse_message: str) -> AssemblyRequest:
    """Build the headless request for one assembly command."""
    return AssemblyRequest(
        images=_image_pairs(args.images),
        refuse_message=refuse_message,
        foreground_threshold=args.foreground_threshold,
        code_version=args.code_version,
        pixels_per_mm=args.pixels_per_mm,
        uncertainty=args.uncertainty,
        claimed_ppi=getattr(args, "claimed_ppi", None),
        minimum_edge_length_mm=args.minimum_edge_length_mm,
        enclosed_background_treatment=getattr(
            args, "enclosed_background_treatment", None
        ),
        border_mount_treatment=getattr(args, "border_mount_treatment", None),
        n=args.n,
        translation_tolerance_mm=args.translation_tolerance_mm,
        rotation_tolerance_radians=args.rotation_tolerance_radians,
        min_width_mm=args.min_width_mm,
        max_width_mm=args.max_width_mm,
        min_height_mm=args.min_height_mm,
        max_height_mm=args.max_height_mm,
    )


def _finished_search(
    outcome: AssemblyOutcome, args: argparse.Namespace
) -> AssemblySearch | int:
    if outcome.stop is not None:
        _print_assembly_stop(outcome.stop, args)
        return 1
    result = outcome.search
    if isinstance(result, FailedAssemblySearch):
        _print_run_failure("FailedAssemblySearch", result.run.id)
        return 1
    if not isinstance(result, AssemblySearch):
        raise ValueError("A missing page frame emits no placement.")
    return result


def _completed_search(
    outcome: AssemblyOutcome, args: argparse.Namespace
) -> tuple[AssemblySearch, AssemblyInputs] | int:
    result = _finished_search(outcome, args)
    if isinstance(result, int):
        return result
    inputs = outcome.inputs
    if inputs is None:
        raise ValueError("A completed assembly search cites its outlines.")
    return (result, inputs)


def _print_assembly_stop(stop: object, args: argparse.Namespace) -> None:
    if isinstance(stop, FailedEdgeChord):
        _print_run_failure("FailedEdgeChord", stop.run.id)
        return
    if isinstance(stop, FailedPairwiseJoin):
        _print_run_failure("FailedPairwiseJoin", stop.run.id)
        return
    _print_failure(stop, args)


def _print_assembly_search(result: AssemblySearch) -> None:
    _print_record(
        {
            "record": "AssemblySearch",
            "assemblies": [
                _assembly_payload(assembly) for assembly in result.assemblies
            ],
            "screening": [
                {
                    "hypothesis_id": event.hypothesis_id,
                    "gate": event.gate,
                    "outcome": event.outcome,
                }
                for event in result.screening
            ],
            "envelope": _envelope_payload(result.run.provenance),
        }
    )


def _assembly_payload(assembly: AssemblyContent) -> dict[str, Any]:
    score = next(
        item
        for item in assembly.scores
        if item.channel == "physical" and item.hypothesis_type == "assembly"
    )
    return {
        "id": assembly.id,
        "epistemic_class": assembly.epistemic_class,
        "join_ids": list(assembly.join_ids),
        "placements": [item.fragment_id for item in assembly.placements],
        "score": score.value,
        "channel": score.channel,
    }


def _cmd_agree(args: argparse.Namespace) -> int:
    _refuse_benchmark_label_join(args.benchmarks)
    presented = _presented_bytes(args.path)
    segmented = _segment_presented(args, presented)
    if not isinstance(segmented, SegmentedOutline):
        _print_failure(segmented, args)
        return 1
    if args.frame != segmented.frame.kind:
        raise ValueError("Outline agreement uses the segmented outline's frame.")
    report = write_outline_agreement(
        args.benchmarks,
        envelope=segmented.run.provenance,
        frame=segmented.frame.kind,
        pairs=[(segmented.outline.polygon, _polygon_arg(args.reference))],
        fixture_image_hashes=segmented.run.provenance.source_hashes,
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _segment_presented(
    args: argparse.Namespace,
    presented: bytes,
    label: str | None = None,
) -> Any:
    stored_label = args.label if label is None else label
    return SegmentationLog().segment(
        presented,
        project_id=pool_project_id(stored_label),
        label=stored_label,
        foreground_threshold=args.foreground_threshold,
        code_version=args.code_version,
        recorded_at=_utc_now(),
        expected_hash=getattr(args, "expected", None),
        enclosed_background_treatment=getattr(
            args, "enclosed_background_treatment", None
        ),
        border_mount_treatment=getattr(args, "border_mount_treatment", None),
    )


def _require_scale_pair(pixels_per_mm: float | None, uncertainty: float | None) -> None:
    if (pixels_per_mm is None) != (uncertainty is None):
        raise ValueError("pixels_per_mm and uncertainty are supplied together.")


def _claimed_ppi(args: argparse.Namespace) -> float | None:
    return getattr(args, "claimed_ppi", None)


def _require_scale_choice(args: argparse.Namespace) -> None:
    claimed = _claimed_ppi(args)
    if claimed is not None and (
        args.pixels_per_mm is not None or args.uncertainty is not None
    ):
        raise ValueError("claimed_resolution_ppi is not a measured pixels_per_mm.")
    _require_scale_pair(args.pixels_per_mm, args.uncertainty)


def _refuse_claimed_calibration(args: argparse.Namespace) -> None:
    if _claimed_ppi(args) is not None:
        raise ValueError("A claimed resolution does not populate calibration.")


def _claim_for_provenance(
    args: argparse.Namespace, provenance: ProvenanceEnvelope
) -> ClaimedResolution | None:
    claimed = _claimed_ppi(args)
    if claimed is None:
        return None
    return record_claimed_resolution(
        claimed,
        source_hashes=provenance.source_hashes,
        code_version=provenance.code_version,
        decoder_name=provenance.decoder_name,
        decoder_version=provenance.decoder_version,
        recorded_at=_utc_now(),
    )


def _claim_for_chords(
    args: argparse.Namespace, chords: Sequence[FragmentChords]
) -> ClaimedResolution | None:
    claimed = _claimed_ppi(args)
    if claimed is None:
        return None
    hashes = tuple(
        sorted({digest for item in chords for digest in item.envelope.source_hashes})
    )
    decoders = {
        (item.envelope.decoder_name, item.envelope.decoder_version) for item in chords
    }
    if len(decoders) == 1:
        decoder_name, decoder_version = next(iter(decoders))
    else:
        decoder_name, decoder_version = ABSENT, ABSENT
    return record_claimed_resolution(
        claimed,
        source_hashes=hashes,
        code_version=args.code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
        recorded_at=_utc_now(),
    )


def _claimed_payload(claim: ClaimedResolution) -> dict[str, Any]:
    return {
        "evidence_description": "claimed resolution",
        "claimed_resolution_ppi": claim.claimed_resolution_ppi,
        "calibration": ABSENT,
        "envelope": _envelope_payload(claim.run.provenance),
    }


def _apply_scale(
    segmented: SegmentedOutline, args: argparse.Namespace
) -> ScaledOutline:
    scaled = ScaleLog().apply(
        segmented.outline,
        segmented.frame,
        CallerScale(
            pixels_per_mm=args.pixels_per_mm,
            uncertainty=args.uncertainty,
            producer="human",
        ),
        source_hashes=segmented.run.provenance.source_hashes,
        code_version=segmented.run.provenance.code_version,
        decoder_name=segmented.run.provenance.decoder_name,
        decoder_version=segmented.run.provenance.decoder_version,
        recorded_at=_utc_now(),
    )
    if not isinstance(scaled, ScaledOutline):
        raise ValueError("A supplied scale stores a millimetre outline.")
    return scaled


def _trace(
    outline: FragmentOutlineRevision,
    frame: CoordinateFrame,
    envelope: ProvenanceEnvelope,
    args: argparse.Namespace,
    *,
    tractable: bool = False,
) -> ChordEdges | FailedEdgeChord:
    """Trace chords. ``tractable`` subsamples a contour that would not finish.

    ``prw edge`` and assembly search leave ``tractable`` false, so a zero
    millimetre minimum still lists every positive-length side. A
    ``source_pixels`` frame traces with a pixel minimum: the millimetre
    flag stays at its default and a nonzero value is refused, the same
    rule the rank pool applies.
    """
    recorded_at = _utc_now()
    if frame.kind == "source_pixels":
        if args.minimum_edge_length_mm != 0.0:
            raise ValueError(
                "minimum_edge_length_mm applies only when pixels_per_mm is measured."
            )
        minimum_mm: float | None = None
        minimum_px: float | None = 0.0
    else:
        minimum_mm = args.minimum_edge_length_mm
        minimum_px = None
    if tractable:
        return EdgeChordLog().build_tractable(
            outline,
            frame,
            envelope,
            minimum_edge_length_mm=minimum_mm,
            minimum_edge_length_px=minimum_px,
            code_version=args.code_version,
            recorded_at=recorded_at,
        )
    return EdgeChordLog().build(
        outline,
        frame,
        envelope,
        minimum_edge_length_mm=minimum_mm,
        minimum_edge_length_px=minimum_px,
        code_version=args.code_version,
        recorded_at=recorded_at,
    )


def _image_pairs(images: Sequence[Sequence[str]]) -> tuple[tuple[Path, str], ...]:
    """Return each repeated pool flag as a path and its label."""
    if not images:
        raise ValueError("A pool image is one label and one existing path.")
    pairs: list[tuple[Path, str]] = []
    for entry in images:
        if len(entry) != 2 or entry[0] == "" or entry[1] == "":
            raise ValueError("A pool image is one label and one existing path.")
        pairs.append((Path(entry[1]), entry[0]))
    return tuple(pairs)


def _parse_outline_specs(
    specs: Sequence[str] | None,
) -> dict[str, Path]:
    """Parse repeated ``--outline LABEL=POLYGON_FILE`` into a label map."""
    if not specs:
        return {}
    parsed: dict[str, Path] = {}
    for spec in specs:
        label, separator, raw = spec.partition("=")
        if separator != "=" or label == "" or raw == "":
            raise ValueError("An outline is LABEL=POLYGON_FILE.")
        if label in parsed:
            raise ValueError("An outline label is given once.")
        parsed[label] = Path(raw)
    return parsed


def _load_operator_polygon(path: Path) -> tuple[tuple[float, float], ...]:
    """Read an operator polygon from a JSON file with a ``polygon`` key."""
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{path} is not a readable JSON polygon file.") from exc
    if not isinstance(loaded, dict):
        raise ValueError("An operator polygon file is a JSON object.")
    raw = loaded.get("polygon")
    if not isinstance(raw, list):
        raise ValueError("An operator polygon file has a polygon array.")
    points: list[tuple[float, float]] = []
    for item in raw:
        if (
            not isinstance(item, list)
            or len(item) != 2
            or any(isinstance(coord, bool) for coord in item)
            or any(not isinstance(coord, int | float) for coord in item)
        ):
            raise ValueError("An operator polygon vertex is [x, y].")
        x_coord = float(item[0])
        y_coord = float(item[1])
        if not math.isfinite(x_coord) or not math.isfinite(y_coord):
            raise ValueError("An operator polygon coordinate is finite.")
        points.append((x_coord, y_coord))
    if len(points) < 3:
        raise ValueError("An operator polygon has at least three vertices.")
    return tuple(points)


def _pool(
    args: argparse.Namespace,
    refuse_message: str,
    *,
    allow_pixels: bool = False,
) -> tuple[FragmentChords, ...] | int:
    pairs = _image_pairs(args.images)
    for path, _label in pairs:
        _refuse_join_label_path(path, refuse_message)
    _require_scale_choice(args)
    outline_specs = _parse_outline_specs(getattr(args, "outline", None))
    raw_operator_id = getattr(args, "operator_id", None)
    raw_session_id = getattr(args, "session_id", None)
    operator_id = raw_operator_id if isinstance(raw_operator_id, str) else None
    session_id = raw_session_id if isinstance(raw_session_id, str) else None
    if outline_specs and (not operator_id or not session_id):
        raise ValueError("--outline requires --operator-id and --session-id.")
    labels = {label for _path, label in pairs}
    unknown = set(outline_specs) - labels
    if unknown:
        raise ValueError(
            f"An outline label is one of the pool labels: {sorted(unknown)}."
        )
    skip_failed = bool(getattr(args, "skip_failed_mask", False))
    pool: list[FragmentChords] = []
    for path, label in pairs:
        presented = _presented_bytes(path)
        if label in outline_specs:
            assert operator_id is not None and session_id is not None
            human_contribution = _human_outline_chords(
                args,
                presented,
                label,
                outline_specs[label],
                operator_id=operator_id,
                session_id=session_id,
                allow_pixels=allow_pixels,
            )
            if isinstance(human_contribution, int):
                return human_contribution
            pool.append(human_contribution)
            continue
        segmented = _segment_presented(args, presented, label)
        if not isinstance(segmented, SegmentedOutline):
            if skip_failed and isinstance(segmented, FailedSegmentation):
                _print_record(
                    {
                        "record": "SkippedFragment",
                        "label": label,
                        "failure": "FailedSegmentation",
                        "kind": segmented.kind,
                        "run_id": str(segmented.run.id),
                    }
                )
                continue
            _print_failure(segmented, args)
            return 1
        chord_contribution = _chords_for(segmented, args, allow_pixels=allow_pixels)
        if isinstance(chord_contribution, FailedEdgeChord):
            _print_run_failure("FailedEdgeChord", chord_contribution.run.id)
            return 1
        pool.append(chord_contribution)
    return tuple(pool)


def _human_outline_chords(
    args: argparse.Namespace,
    presented: bytes,
    label: str,
    polygon_path: Path,
    *,
    operator_id: str,
    session_id: str,
    allow_pixels: bool,
) -> FragmentChords | int:
    """Build pool chords from an operator-supplied polygon (ADR 0025).

    The polygon is in ``source_pixels``. When segmentation succeeds, the
    human outline supersedes the machine outline. When segmentation fails
    with ``FailedSegmentation``, the human outline is stored with no
    predecessor and the failed run is kept. Decode and integrity failures
    still stop the run.
    """
    polygon = _load_operator_polygon(polygon_path)
    source_hash = hash_value(presented)
    source_id = content_hash_id(source_hash)
    media_type = sniff_media_type(presented)
    if media_type == "image/tiff":
        header = read_tiff_header(presented)
        if isinstance(header, TiffDecodeFailure):
            _print_record({"record": "TiffDecodeFailure", "kind": header.kind})
            return 1
    elif media_type in ("image/png", "image/jpeg"):
        pillow_header = read_pillow_header(presented, media_type)
        if isinstance(pillow_header, RasterDecodeFailure):
            _print_record({"record": "RasterDecodeFailure", "kind": pillow_header.kind})
            return 1
    project_id = pool_project_id(label)
    fragment = Fragment.catalogued(project_id=project_id, label=label)
    frame = CoordinateFrame.source_pixels(owner_id=source_id)
    segmented = _segment_presented(args, presented, label)
    supersedes_id: uuid.UUID | None = None
    source_run = None
    source_outline = None
    source_outline_status = None
    if isinstance(segmented, SegmentedOutline):
        supersedes_id = segmented.outline.id
        source_run = segmented.run
        source_outline = segmented.outline
        source_outline_status = segmented.proposed
    elif isinstance(segmented, FailedSegmentation):
        # The failed run is kept; the human outline has no predecessor.
        source_run = segmented.run
    elif isinstance(
        segmented,
        IntegrityFailure
        | UnsupportedMediaType
        | TiffDecodeFailure
        | RasterDecodeFailure,
    ):
        _print_failure(segmented, args)
        return 1
    else:
        raise ValueError("Segmentation returned an unknown record.")
    human_outline = FragmentOutlineRevision.human(
        fragment_id=fragment.id,
        frame_id=frame.id,
        polygon=polygon,
        operator_id=operator_id,
        session_id=session_id,
        supersedes_id=supersedes_id,
    )
    recorded_at = _utc_now()
    outline_log = OutlineRevisionLog()
    status_stream = StatusStream()
    if source_outline is not None and source_outline_status is not None:
        outline_log.insert(
            status_stream,
            source_outline,
            recorded_at=recorded_at,
            actor=str(source_run.id) if source_run is not None else operator_id,
        )
    human_status = outline_log.insert(
        status_stream,
        human_outline,
        recorded_at=recorded_at,
        actor=operator_id,
    )
    if media_type == "image/tiff":
        decoder_name = "lossless_tiff"
        decoder_version = "1"
        fixture = read_fixture_tiff(presented)
        if isinstance(fixture, FixtureSamples):
            decoder_name = fixture.decoder_name
            decoder_version = fixture.decoder_version
    else:
        decoder_name = PILLOW_DECODER_NAME
        decoder_version = PILLOW_DECODER_VERSION
    if args.pixels_per_mm is None:
        if not allow_pixels:
            raise ValueError("A pixel rank requires the rank command.")
        if args.minimum_edge_length_mm != 0.0:
            raise ValueError(
                "minimum_edge_length_mm applies only when pixels_per_mm is measured."
            )
        traced = EdgeChordLog().build_tractable(
            human_outline,
            frame,
            None,
            minimum_edge_length_px=0.0,
            code_version=args.code_version,
            recorded_at=recorded_at,
            source_hashes=(source_hash,),
            decoder_name=decoder_name,
            decoder_version=decoder_version,
        )
        if isinstance(traced, FailedEdgeChord):
            _print_run_failure("FailedEdgeChord", traced.run.id)
            return 1
        return FragmentChords(
            fragment=fragment,
            frame=traced.frame,
            edges=traced.edges,
            envelope=traced.run.provenance,
            outline=human_outline.polygon,
            records=ChordRecords(
                edge_run=traced.run,
                edge_status=traced.proposed,
                ranked_outline=human_outline,
                ranked_outline_status=human_status,
                source_frame=frame,
                source_outline=source_outline,
                source_outline_status=source_outline_status,
                source_run=source_run,
            ),
        )
    scaled = ScaleLog().apply(
        human_outline,
        frame,
        CallerScale(
            pixels_per_mm=args.pixels_per_mm,
            uncertainty=args.uncertainty,
            producer="human",
        ),
        source_hashes=(source_hash,),
        code_version=args.code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
        recorded_at=recorded_at,
    )
    if not isinstance(scaled, ScaledOutline):
        raise ValueError("A supplied scale stores a millimetre outline.")
    traced = EdgeChordLog().build_tractable(
        scaled.outline,
        scaled.frame,
        scaled.run.provenance,
        minimum_edge_length_mm=args.minimum_edge_length_mm,
        code_version=args.code_version,
        recorded_at=recorded_at,
    )
    if isinstance(traced, FailedEdgeChord):
        _print_run_failure("FailedEdgeChord", traced.run.id)
        return 1
    return FragmentChords(
        fragment=fragment,
        frame=traced.frame,
        edges=traced.edges,
        envelope=traced.run.provenance,
        observation=scaled.observation,
        transform=scaled.transform,
        outline=scaled.outline.polygon,
        records=ChordRecords(
            edge_run=traced.run,
            edge_status=traced.proposed,
            ranked_outline=traced.outline,
            ranked_outline_status=scaled.proposed,
            scale_run=scaled.run,
            source_frame=frame,
            source_outline=human_outline,
            source_outline_status=human_status,
            source_run=source_run,
        ),
    )


def _chords_for(
    segmented: SegmentedOutline,
    args: argparse.Namespace,
    *,
    allow_pixels: bool = False,
) -> FragmentChords | FailedEdgeChord:
    fragment = segmented.fragment.confirm()
    if args.pixels_per_mm is None:
        if not allow_pixels:
            return FragmentChords(
                fragment=fragment,
                frame=segmented.frame,
                edges=(),
                envelope=segmented.run.provenance,
            )
        if args.minimum_edge_length_mm != 0.0:
            raise ValueError(
                "minimum_edge_length_mm applies only when pixels_per_mm is measured."
            )
        traced = EdgeChordLog().build_tractable(
            segmented.outline,
            segmented.frame,
            segmented.run.provenance,
            minimum_edge_length_px=0.0,
            code_version=args.code_version,
            recorded_at=_utc_now(),
        )
        if isinstance(traced, FailedEdgeChord):
            return traced
        return FragmentChords(
            fragment=fragment,
            frame=traced.frame,
            edges=traced.edges,
            envelope=traced.run.provenance,
            outline=segmented.outline.polygon,
            records=ChordRecords(
                edge_run=traced.run,
                edge_status=traced.proposed,
                ranked_outline=traced.outline,
                ranked_outline_status=segmented.proposed,
                source_frame=segmented.frame,
                source_outline=segmented.outline,
                source_outline_status=segmented.proposed,
                source_run=segmented.run,
            ),
        )
    scaled = _apply_scale(segmented, args)
    traced = _trace(
        scaled.outline,
        scaled.frame,
        scaled.run.provenance,
        args,
        tractable=True,
    )
    if isinstance(traced, FailedEdgeChord):
        return traced
    return FragmentChords(
        fragment=fragment,
        frame=traced.frame,
        edges=traced.edges,
        envelope=traced.run.provenance,
        observation=scaled.observation,
        transform=scaled.transform,
        outline=scaled.outline.polygon,
        records=ChordRecords(
            edge_run=traced.run,
            edge_status=traced.proposed,
            ranked_outline=traced.outline,
            ranked_outline_status=scaled.proposed,
            scale_run=scaled.run,
            source_frame=segmented.frame,
            source_outline=segmented.outline,
            source_outline_status=segmented.proposed,
            source_run=segmented.run,
        ),
    )


def _correspondence_map(
    pairs: Sequence[str] | None,
    pool: Sequence[FragmentChords],
) -> dict[uuid.UUID, uuid.UUID]:
    by_label = {item.fragment.label: item.fragment.id for item in pool}
    mapped: dict[uuid.UUID, uuid.UUID] = {}
    for pair in pairs or ():
        label, separator, raw = pair.partition("=")
        if separator != "=" or label == "" or raw == "":
            raise ValueError("A correspondence is label=fixture-fragment-id.")
        project_id = by_label.get(label)
        if project_id is None:
            raise ValueError("A correspondence label is one of the fragment labels.")
        if project_id in mapped:
            raise ValueError("A fragment label is given once.")
        try:
            fixture_id = uuid.UUID(raw)
        except ValueError as exc:
            raise ValueError("A fixture fragment id is a UUID.") from exc
        mapped[project_id] = fixture_id
    return mapped


def _print_edges(result: ChordEdges) -> None:
    _print_record(
        {
            "record": "ChordEdges",
            "edges": [
                {
                    "id": edge.id,
                    "epistemic_class": edge.epistemic_class,
                    "producer": edge.producer,
                    "geometry": edge.geometry,
                }
                for edge in result.edges
            ],
            "envelope": _envelope_payload(result.run.provenance),
        }
    )


def _print_ranked(
    result: _JoinSuccessProtocol,
    ordered: Sequence[JoinHypothesis],
    claim: ClaimedResolution | None = None,
    *,
    review_count: int,
) -> None:
    count = require_review_count(review_count)
    shown = tuple(ordered[:count])
    payload: dict[str, Any] = {
        "record": "physical_join_order",
        "slice": "top_n",
        "n": count,
        "hypothesis_count": len(ordered),
        "joins": [
            {
                "id": join.id,
                "epistemic_class": join.epistemic_class,
                "fragment_a_id": join.fragment_a_id,
                "fragment_b_id": join.fragment_b_id,
                "score": join.scores[0].value,
                "channel": join.scores[0].channel,
            }
            for join in shown
        ],
        "envelope": _envelope_payload(result.run.provenance),
    }
    parameters = json.loads(result.run.provenance.parameter_blob)
    if parameters.get("length_unit") == "px":
        payload["frame"] = "source_pixels"
        payload["length_unit"] = "px"
        payload["calibration"] = ABSENT
    if claim is not None:
        payload["claimed_resolution"] = _claimed_payload(claim)
    _print_record(payload)


def _print_run_failure(
    record: str,
    run_id: uuid.UUID,
    claim: ClaimedResolution | None = None,
) -> None:
    payload: dict[str, Any] = {"record": record, "run_id": run_id, "status": "failed"}
    if claim is not None:
        payload["claimed_resolution"] = _claimed_payload(claim)
    _print_record(payload)


def _refuse_join_label_path(path: Path, message: str) -> None:
    if not path.is_file():
        return
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return
    if _contains_join_label(loaded):
        raise ValueError(message)


def _print_outline(
    outline: FragmentOutlineRevision,
    *,
    frame: str,
    envelope: ProvenanceEnvelope,
    claim: ClaimedResolution | None = None,
) -> None:
    payload: dict[str, Any] = {
        "record": "FragmentOutlineRevision",
        "epistemic_class": outline.epistemic_class,
        "producer": outline.producer,
        "frame": frame,
        "polygon": outline.polygon,
        "id": outline.id,
        "envelope": _envelope_payload(envelope),
    }
    if claim is not None:
        payload["claimed_resolution"] = _claimed_payload(claim)
    _print_record(payload)


def _print_failure(result: object, args: argparse.Namespace | None = None) -> None:
    if isinstance(result, IntegrityFailure):
        _print_record(
            {
                "record": "IntegrityFailure",
                "id": result.id,
                "source_image_id": result.source_image_id,
                "presented_hash": result.presented_hash,
                "expected_hash": result.expected_hash,
                "timestamp": result.timestamp,
            }
        )
        return
    if isinstance(result, UnsupportedMediaType):
        payload: dict[str, Any] = {
            "record": "UnsupportedMediaType",
            "presented_hash": result.presented_hash,
            "byte_length": result.byte_length,
        }
        envelope = getattr(result, "provenance", None)
        if isinstance(envelope, ProvenanceEnvelope):
            payload["envelope"] = _envelope_payload(envelope)
        _print_record(payload)
        return
    if isinstance(result, TiffDecodeFailure):
        payload = {"record": "TiffDecodeFailure", "kind": result.kind}
        envelope = getattr(result, "provenance", None)
        if isinstance(envelope, ProvenanceEnvelope):
            payload["envelope"] = _envelope_payload(envelope)
        _print_record(payload)
        return
    if isinstance(result, RasterDecodeFailure):
        payload = {"record": "RasterDecodeFailure", "kind": result.kind}
        envelope = getattr(result, "provenance", None)
        if isinstance(envelope, ProvenanceEnvelope):
            payload["envelope"] = _envelope_payload(envelope)
        _print_record(payload)
        return
    if isinstance(result, FailedSegmentation):
        payload = {
            "record": "FailedSegmentation",
            "kind": result.kind,
            "run_id": result.run.id,
            "envelope": _envelope_payload(result.run.provenance),
        }
        if args is not None:
            claim = _claim_for_provenance(args, result.run.provenance)
            if claim is not None:
                payload["claimed_resolution"] = _claimed_payload(claim)
        _print_record(payload)
        return
    if isinstance(result, SheetSplitInputFailure):
        _print_record(
            {
                "record": "SheetSplitInputFailure",
                "stage": result.stage,
                "kind": result.kind,
                "presented_hash": result.presented_hash,
                "envelope": _envelope_payload(result.provenance),
            }
        )
        return
    if isinstance(result, FailedSheetSplit):
        _print_record(
            {
                "record": "FailedSheetSplit",
                "kind": result.kind,
                "run_id": result.run.id,
                "status": "failed",
                "envelope": _envelope_payload(result.run.provenance),
            }
        )
        return
    raise ValueError("Segmentation returned an unknown record.")


def _refuse_benchmark_label_join(path: Path) -> None:
    if not path.is_file():
        return
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "An outline-agreement path is a benchmarks directory."
        ) from exc
    if _contains_join_label(loaded):
        raise ValueError("A BenchmarkLabel join file is not an outline-agreement path.")
    raise ValueError("An outline-agreement path is a benchmarks directory.")


def _contains_join_label(value: object) -> bool:
    if isinstance(value, dict):
        return value.get("kind") == "join"
    if isinstance(value, list):
        return any(
            isinstance(item, dict) and item.get("kind") == "join" for item in value
        )
    return False


def _polygon_arg(values: Sequence[str]) -> tuple[tuple[float, float], ...]:
    polygon = tuple(_parse_point(item) for item in values)
    if len(polygon) < 3:
        raise ValueError("A polygon has at least three vertices.")
    return polygon


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cmd_generate(args: argparse.Namespace) -> int:
    leaf = generate_synthetic_leaf(
        args.benchmarks,
        images_dir=args.images,
        missing_fragment_percentage=args.missing_fragment_percentage,
        edge_erosion=args.edge_erosion,
        rotation=args.rotation,
        lighting_variation=args.lighting_variation,
        random_seed=args.random_seed,
        code_version=args.code_version,
    )
    provenance = leaf.envelope.content_mapping()
    provenance["id"] = leaf.envelope.id
    _print_record(
        {
            "provenance": provenance,
            "images": [
                {
                    "name": image.name,
                    "role": image.role,
                    "content_hash": image.content_hash,
                    "byte_length": image.byte_length,
                }
                for image in leaf.images
            ],
        }
    )
    return 0


def _print_envelope(envelope: ProvenanceEnvelope) -> None:
    _print_record(_envelope_payload(envelope))


def _envelope_payload(envelope: ProvenanceEnvelope) -> dict[str, Any]:
    payload = envelope.content_mapping()
    payload["id"] = envelope.id
    return payload


def _print_record(payload: dict[str, Any]) -> None:
    print(canonical_json(payload))


def _parse_parameters(pairs: Sequence[str]) -> dict[str, Any]:
    parameters: dict[str, Any] = {}
    for pair in pairs:
        name, separator, raw = pair.partition("=")
        if separator != "=" or name == "":
            raise ValueError("A parameter is name=json.")
        if name in parameters:
            raise ValueError("A parameter name is given once.")
        try:
            parameters[name] = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("A parameter value is JSON.") from exc
    return parameters


def _parse_point(text: str) -> tuple[float, float]:
    left, separator, right = text.partition(",")
    if separator != "," or left == "" or right == "":
        raise ValueError("A polygon vertex is x,y.")
    try:
        return (float(left), float(right))
    except ValueError as exc:
        raise ValueError("A polygon vertex is x,y.") from exc


def _cmd_declared_sum(args: argparse.Namespace) -> int:
    if args.benchmarks is not None or args.ragged_benchmarks is not None:
        if args.input is not None or args.recorded_at is not None:
            raise ValueError(
                "A declared-sum comparison uses benchmarks, not a fused-sort input."
            )
        if args.benchmarks is None or args.ragged_benchmarks is None:
            raise ValueError(
                "A declared-sum comparison cites the language-quality fixture "
                "and the ragged fixture."
            )
        report = write_declared_sum_comparison(
            args.benchmarks,
            args.ragged_benchmarks,
            code_version=args.code_version,
        )
        _print_record(json.loads(report.read_text(encoding="utf-8")))
        return 0
    if args.input is None:
        raise ValueError("The fused-sort input is a JSON file.")
    if args.recorded_at is None:
        raise ValueError("recorded_at is required.")
    request = load_fused_input(args.input)
    result = run_declared_weighted_sum(
        request,
        code_version=args.code_version,
        recorded_at=args.recorded_at,
    )
    _print_record(fused_record_payload(result))
    return 0


def _cmd_language_quality(args: argparse.Namespace) -> int:
    require_fixture_destination(args.benchmarks)
    if args.generate_fixture:
        fixture = generate_language_quality(
            args.benchmarks,
            code_version=args.code_version,
        )
        provenance = fixture.envelope.content_mapping()
        provenance["id"] = fixture.envelope.id
        _print_record({"provenance": provenance})
        return 0
    report = write_language_quality(
        args.benchmarks,
        code_version=args.code_version,
    )
    _print_record(json.loads(report.read_text(encoding="utf-8")))
    return 0


def _cmd_language(args: argparse.Namespace) -> int:
    if args.input is not None and _language_flags_present(args):
        raise ValueError("Language input is a JSON file or flags, not both.")
    if args.input is not None:
        request = load_language_input(args.input)
    else:
        hypothesis_id = _cli_uuid(args.hypothesis_id, "hypothesis_id")
        if hypothesis_id is None or args.hypothesis_type is None:
            raise ValueError("Language input is a JSON file or one hypothesis.")
        if args.script is None or args.language_tag is None:
            raise ValueError("script and language are non-empty tags.")
        request = one_hypothesis_request(
            source_hashes=tuple(args.source_hash),
            hypothesis_id=hypothesis_id,
            hypothesis_type=args.hypothesis_type,
            script=args.script,
            language=args.language_tag,
            graphemes=tuple(_parse_grapheme_flag(item) for item in args.grapheme),
            physical_run_id=_cli_uuid(args.physical_run_id, "physical_run_id"),
            physical_outcome=args.physical_outcome,
            supplied_text=args.supplied_text,
            supplied_label=args.supplied_label,
            supplied_treatment=args.supplied_treatment,
        )
    result = LanguageScoreLog().score(
        request,
        code_version=args.code_version,
        recorded_at=args.recorded_at,
    )
    _print_language(result)
    return 0


def _language_flags_present(args: argparse.Namespace) -> bool:
    return any(
        (
            args.hypothesis_id is not None,
            args.hypothesis_type is not None,
            args.physical_outcome is not None,
            args.physical_run_id is not None,
            bool(args.source_hash),
            bool(args.grapheme),
            args.script is not None,
            args.language_tag is not None,
            args.supplied_text is not None,
            args.supplied_label is not None,
            args.supplied_treatment is not None,
        )
    )


def _cli_uuid(value: str | None, label: str) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValueError(f"{label} is a UUID.") from exc


def _parse_grapheme_flag(token: str) -> tuple[str, str]:
    text, separator, status = token.rpartition("=")
    if separator != "=" or text == "" or status == "":
        raise ValueError("A grapheme is text=text_status.")
    return text, status


def _print_language(result: LanguageScoreRun) -> None:
    def annotation(item: LanguageAnnotation) -> dict[str, Any]:
        return {
            "hypothesis_id": item.hypothesis_id,
            "hypothesis_type": item.hypothesis_type,
            "score": {
                "value": item.score.value,
                "run_id": item.score.run_id,
                "channel": item.score.channel,
                "hypothesis_type": item.score.hypothesis_type,
            },
        }

    _print_record(
        {
            "record": "LanguageScores",
            "run_id": result.run.id,
            "status": result.run.status,
            "joins": [annotation(item) for item in result.joins],
            "assemblies": [annotation(item) for item in result.assemblies],
            "screening": [
                {
                    "id": event.id,
                    "hypothesis_id": event.hypothesis_id,
                    "gate": event.gate,
                    "outcome": event.outcome,
                    "run_id": event.run_id,
                }
                for event in result.screening
            ],
            "envelope": _envelope_payload(result.run.provenance),
        }
    )


def _cmd_decide(args: argparse.Namespace) -> int:
    """Append one validation decision. A blocked assembly accept writes nothing."""
    try:
        target = uuid.UUID(str(args.target))
    except ValueError as exc:
        raise ValueError("target is a UUID.") from exc
    try:
        store = open_project(args.project, **_rank_project_arguments())
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    try:
        _emit_sync_notices(store.notices)
        log = load_validation_log(store)
        result = log.decide(
            target,
            str(args.decision),
            actor=LOCAL_OPERATOR,
            decided_at=_utc_now(),
            comment=None if args.comment in (None, "") else str(args.comment),
        )
        commit_validation(store, result)
        _print_record(_validation_payload(result))
        return 0
    except StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        store.close()


def _validation_payload(result: ValidationResult) -> dict[str, Any]:
    decision = result.decision
    payload: dict[str, Any] = {
        "record": "ValidationDecision",
        "banner": HYPOTHESIS_BANNER,
        "id": decision.id,
        "target_hypothesis_id": decision.target_hypothesis_id,
        "target_kind": result.target_kind,
        "epistemic_class": result.epistemic_class,
        "actor": decision.actor,
        "decided_at": decision.decided_at,
        "decision": decision.decision,
        "status_events": [
            {
                "id": event.id,
                "target_id": event.target_id,
                "status": event.status,
                "recorded_at": event.recorded_at,
                "actor": event.actor,
            }
            for event in result.status_events
        ],
    }
    if decision.comment is not None:
        payload["comment"] = decision.comment
    return payload


def _cmd_readings(args: argparse.Namespace) -> int:
    """Append one human reading, or list the readings a project already stores."""
    if args.readings_command == "add":
        return _cmd_readings_add(args)
    return _cmd_readings_list(args)


def _cmd_readings_add(args: argparse.Namespace) -> int:
    anchor = _parse_uuid_arg(str(args.anchor), "anchor")
    frame_id = _parse_uuid_arg(str(args.frame_id), "frame-id")
    supersedes = (
        None
        if args.supersedes in (None, "")
        else _parse_uuid_arg(str(args.supersedes), "supersedes")
    )
    text_line = (
        None
        if args.text_line in (None, "")
        else _parse_uuid_arg(str(args.text_line), "text-line")
    )
    graphemes = tuple(_parse_grapheme_flag(item) for item in args.grapheme)
    if not graphemes:
        raise ValueError("A reading cites its graphemes.")
    regions = tuple(_parse_ink_region(item) for item in args.ink_region)
    if len(regions) == 1:
        regions = tuple(regions[0] for _ in graphemes)
    if len(regions) != len(graphemes):
        raise ValueError("An ink region is given once, or once per grapheme.")
    recorded_at = (
        _utc_now() if args.recorded_at in (None, "") else str(args.recorded_at)
    )
    try:
        store = open_project(args.project, **_rank_project_arguments())
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    try:
        _emit_sync_notices(store.notices)
        if (
            supersedes is not None
            and store.fetch("reading_hypothesis", str(supersedes)) is None
        ):
            raise ValueError("supersedes_id cites a previous reading.")
        reading, stored = human_reading(
            anchor_id=anchor,
            script=str(args.script),
            language=str(args.language_tag),
            operator_id=LOCAL_OPERATOR,
            session_id=str(args.session_id),
            frame_id=frame_id,
            graphemes=tuple(
                (text, status, region)
                for (text, status), region in zip(graphemes, regions, strict=True)
            ),
            supersedes_id=supersedes,
            text_line_id=text_line,
        )
        if store.fetch("reading_hypothesis", str(reading.id)) is not None:
            raise ValueError("A reading is inserted once, with its first status event.")
        stream = StatusStream()
        events = ReadingLog().insert(
            stream,
            reading,
            stored,
            recorded_at=recorded_at,
            actor=LOCAL_OPERATOR,
        )
        _insert_reading_record(store, reading)
        for grapheme in stored:
            _insert_grapheme_record(store, grapheme)
        for event in events:
            _insert_status_record(store, event)
        _print_record(_reading_add_payload(reading, stored, events))
        return 0
    except StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        store.close()


def _cmd_readings_list(args: argparse.Namespace) -> int:
    anchor = (
        None
        if args.anchor in (None, "")
        else _parse_uuid_arg(str(args.anchor), "anchor")
    )
    try:
        store = open_project(args.project, **_rank_project_arguments())
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    try:
        _emit_sync_notices(store.notices)
        decisions = read_decisions(store)
        rows = store.connection.execute(
            'SELECT "id" FROM "reading_hypothesis" ORDER BY rowid'
        ).fetchall()
        listed: list[dict[str, Any]] = []
        for (row_id,) in rows:
            record = store.fetch("reading_hypothesis", str(row_id))
            if record is None:
                raise ValueError("A listed reading row is missing.")
            stored_anchor = uuid.UUID(str(record["anchor_id"]))
            if anchor is not None and stored_anchor != anchor:
                continue
            grapheme_ids = record["grapheme_ids"]
            if isinstance(grapheme_ids, str) or not isinstance(grapheme_ids, list):
                raise ValueError("grapheme_ids is a JSON array of UUIDs.")
            texts: list[str] = []
            statuses: list[str] = []
            for grapheme_id in grapheme_ids:
                grapheme = store.fetch("grapheme_hypothesis", str(grapheme_id))
                if grapheme is None:
                    raise ValueError("A reading cites a stored grapheme.")
                texts.append(str(grapheme["text"]))
                statuses.append(str(grapheme["text_status"]))
            validation = _latest_decision(decisions, uuid.UUID(str(record["id"])))
            supersedes = record.get("supersedes_id")
            text_line = record.get("text_line_id")
            row = reading_row(
                reading_id=uuid.UUID(str(record["id"])),
                anchor_id=stored_anchor,
                text_line_id=None if text_line is None else uuid.UUID(str(text_line)),
                texts=texts,
                producer=str(record["producer"]),
                text_statuses=statuses,
                validation=validation,
                supersedes_id=None
                if supersedes is None
                else uuid.UUID(str(supersedes)),
            )
            listed.append(_reading_list_item(row))
        _print_record(
            {
                "record": "ReadingList",
                "banner": READING_NOTE,
                "ranking": UNRANKED,
                "readings": listed,
            }
        )
        return 0
    finally:
        store.close()


def _latest_decision(
    decisions: tuple[ValidationDecision, ...],
    target_id: uuid.UUID,
) -> str | None:
    found: str | None = None
    for decision in decisions:
        if decision.target_hypothesis_id == target_id:
            found = decision.decision
    return found


def _reading_add_payload(
    reading: ReadingHypothesis,
    graphemes: tuple[GraphemeHypothesis, ...],
    events: tuple[StatusEvent, ...],
) -> dict[str, Any]:
    row = reading_row(
        reading_id=reading.id,
        anchor_id=reading.anchor_id,
        text_line_id=reading.text_line_id,
        texts=reading.texts,
        producer=reading.producer,
        text_statuses=tuple(item.text_status for item in graphemes),
        validation=None,
        supersedes_id=reading.supersedes_id,
    )
    payload: dict[str, Any] = {
        "record": "ReadingHypothesis",
        "banner": READING_NOTE,
        "ranking": UNRANKED,
        "id": reading.id,
        "anchor_id": reading.anchor_id,
        "epistemic_class": reading.epistemic_class,
        "producer": reading.producer,
        "script": reading.script,
        "language": reading.language,
        "operator_id": reading.operator_id,
        "session_id": reading.session_id,
        "text": reading.text,
        "line": row.line(),
        "graphemes": [
            {
                "id": item.id,
                "position": item.position,
                "text": item.text,
                "text_status": item.text_status,
                "epistemic_class": item.epistemic_class,
                "producer": item.producer,
            }
            for item in graphemes
        ],
        "status_events": [
            {
                "id": event.id,
                "target_id": event.target_id,
                "status": event.status,
                "recorded_at": event.recorded_at,
                "actor": event.actor,
            }
            for event in events
        ],
    }
    if reading.supersedes_id is not None:
        payload["supersedes_id"] = reading.supersedes_id
    if reading.text_line_id is not None:
        payload["text_line_id"] = reading.text_line_id
    return payload


def _reading_list_item(row: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": row.reading_id,
        "anchor_id": row.anchor_id,
        "text": row.text,
        "epistemic_class": row.epistemic_class,
        "producer": row.producer,
        "text_status": list(row.text_statuses),
        "line": row.line(),
    }
    if row.text_line_id is not None:
        payload["text_line_id"] = row.text_line_id
    if row.validation is not None:
        payload["validation"] = row.validation
    if row.supersedes_id is not None:
        payload["supersedes_id"] = row.supersedes_id
    return payload


def _insert_reading_record(store: ProjectStore, reading: ReadingHypothesis) -> None:
    row: dict[str, Any] = {
        "id": reading.id,
        "anchor_id": reading.anchor_id,
        "grapheme_ids": list(reading.grapheme_ids),
        "script": reading.script,
        "language": reading.language,
        "producer": reading.producer,
        "epistemic_class": reading.epistemic_class,
        "operator_id": reading.operator_id,
        "session_id": reading.session_id,
    }
    if reading.supersedes_id is not None:
        row["supersedes_id"] = reading.supersedes_id
    if reading.text_line_id is not None:
        row["text_line_id"] = reading.text_line_id
    store.insert("reading_hypothesis", row)


def _insert_grapheme_record(store: ProjectStore, grapheme: GraphemeHypothesis) -> None:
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
            "operator_id": grapheme.operator_id,
            "session_id": grapheme.session_id,
            "position": grapheme.position,
        },
    )


def _insert_status_record(store: ProjectStore, event: StatusEvent) -> None:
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


def _parse_ink_region(token: str) -> tuple[tuple[float, float], ...]:
    if not isinstance(token, str) or token == "":
        raise ValueError("An ink region has at least three vertices.")
    points: list[tuple[float, float]] = []
    for part in token.split(";"):
        x_text, separator, y_text = part.partition(",")
        if separator != "," or x_text == "" or y_text == "":
            raise ValueError("An ink-region vertex is x,y.")
        try:
            x_coord = float(x_text)
            y_coord = float(y_text)
        except ValueError as exc:
            raise ValueError("An ink-region vertex is x,y.") from exc
        if not math.isfinite(x_coord) or not math.isfinite(y_coord):
            raise ValueError("An ink-region coordinate is a finite number.")
        points.append((x_coord, y_coord))
    if len(points) < 3:
        raise ValueError("An ink region has at least three vertices.")
    return tuple(points)


def _parse_uuid_arg(value: str, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValueError(f"{label} is a UUID.") from exc


def _cmd_project(args: argparse.Namespace) -> int:
    """Run ``project init``, ``info``, ``verify``, or ``restriction``.

    A sync warning does not refuse.
    """
    if args.project_command == "restriction" and args.note == "":
        print("An empty restriction note is refused.", file=sys.stderr)
        return 2
    try:
        if args.project_command == "init":
            store = init_project(
                args.path,
                project_id=_parse_project_id(args.project_id),
                **_project_check_arguments(args),
            )
            record = "ProjectInit"
        else:
            store = open_project(args.path, **_project_check_arguments(args))
            if args.project_command == "info":
                record = "ProjectInfo"
            elif args.project_command == "restriction":
                record = "ProjectRestriction"
            else:
                record = "ProjectVerify"
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    try:
        _emit_sync_notices(store.notices)
        if args.project_command == "restriction":
            return _print_restriction(store, args, record)
        if args.project_command == "verify":
            problems = store.verify()
            originals = store.root / "originals"
            original_count = sum(1 for path in originals.iterdir() if path.is_file())
            _print_record(
                {
                    "record": record,
                    "path": str(store.root),
                    "project_id": store.project_id,
                    "schema_version": SCHEMA_VERSION,
                    "ok": not problems,
                    "problems": list(problems),
                    "original_count": original_count,
                    "sync": _sync_payload(store.notices),
                }
            )
            return 0 if not problems else 1
        payload: dict[str, Any] = {
            "record": record,
            "path": str(store.root),
            "project_id": store.project_id,
            "schema_version": SCHEMA_VERSION,
            "sync": _sync_payload(store.notices),
        }
        if args.project_command == "init":
            payload["manifest"] = "manifest.json"
            payload["records"] = "records.sqlite"
            payload["originals"] = "originals"
        else:
            payload["table_count"] = len(ENTITY_TABLES)
            if args.project_command == "info" and args.decisions:
                payload["join_ids"] = [str(item) for item in read_join_ids(store)]
                payload["decisions"] = [
                    _decision_payload(item) for item in read_decisions(store)
                ]
        _print_record(payload)
        return 0
    finally:
        store.close()


def _print_restriction(
    store: ProjectStore, args: argparse.Namespace, record: str
) -> int:
    """Print the current restriction note, after appending ``--note`` when set."""
    try:
        if args.note is not None:
            store.append_restriction_note(args.note)
        current = store.current_restriction_note()
    except StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    payload: dict[str, Any] = {
        "record": record,
        "path": str(store.root),
        "project_id": store.project_id,
        "schema_version": SCHEMA_VERSION,
        "sync": _sync_payload(store.notices),
    }
    if current is None:
        payload["stored"] = False
        payload["message"] = NO_RESTRICTION_NOTE
    else:
        note = current["note"]
        if not isinstance(note, str):
            raise StoreError("restriction_note.note is text.")
        payload["stored"] = True
        payload["id"] = current["id"]
        payload["note"] = note
        payload["recorded_at"] = current["recorded_at"]
        payload["message"] = note
    _print_record(payload)
    return 0


def _rank_project_arguments() -> dict[str, Any]:
    return {
        "home": Path.home(),
        "env": os.environ,
        "platform": current_platform(),
    }


def _decision_payload(decision: ValidationDecision) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": decision.id,
        "target_hypothesis_id": decision.target_hypothesis_id,
        "actor": decision.actor,
        "decided_at": decision.decided_at,
        "decision": decision.decision,
    }
    if decision.comment is not None:
        payload["comment"] = decision.comment
    return payload


def _project_check_arguments(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "home": Path.home(),
        "env": os.environ,
        "platform": current_platform(),
        "export_dir": args.export_dir,
        "model_cache": args.model_cache,
    }


def _parse_project_id(text: str | None) -> uuid.UUID | None:
    if text is None:
        return None
    try:
        return uuid.UUID(text)
    except ValueError as exc:
        raise ValueError("project_id is a UUID.") from exc


def _notices_from(exc: StoreError) -> tuple[SyncNotice, ...]:
    return tuple(item for item in exc.notices if isinstance(item, SyncNotice))


def _emit_sync_notices(notices: tuple[SyncNotice, ...]) -> None:
    for notice in notices:
        print(notice.message, file=sys.stderr)


def _sync_payload(notices: tuple[SyncNotice, ...]) -> list[dict[str, Any]]:
    payload: list[dict[str, Any]] = []
    for notice in notices:
        item: dict[str, Any] = {
            "role": notice.role,
            "path": notice.path,
            "message": notice.message,
        }
        if notice.provider is not None:
            item["provider"] = notice.provider
        payload.append(item)
    return payload


def _cmd_export(args: argparse.Namespace) -> int:
    """Plan or write one bundle. A sync warning does not refuse."""
    request = ExportRequest(
        project=args.project,
        out=args.out,
        export_type=args.export_type,
        coverage=args.coverage,
        hypothesis_type=args.hypothesis_type,
        channel=args.channel,
        top_n=args.top_n,
        include_actor_strings=bool(args.include_actor_strings),
        dry_run=bool(args.dry_run),
    )
    try:
        result = export_bundle(
            request,
            home=Path.home(),
            env=os.environ,
            platform=current_platform(),
        )
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    except ExportError as exc:
        match = detect(
            args.out,
            home=Path.home(),
            env=os.environ,
            platform=current_platform(),
        )
        if match is None:
            print(NO_MATCH_MESSAGE, file=sys.stderr)
        else:
            print(warning_message(match), file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 2
    _emit_sync_notices(
        tuple(item for item in result.notices if isinstance(item, SyncNotice))
    )
    payload = export_payload(result)
    payload["sync"] = _sync_payload(
        tuple(item for item in result.notices if isinstance(item, SyncNotice))
    )
    _print_record(payload)
    return 0


def _cmd_export_verify(args: argparse.Namespace) -> int:
    """Recompute every recorded hash in one written bundle."""
    try:
        result = verify_bundle(args.bundle)
    except ExportVerifyError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _print_record(verify_payload(result))
    if result.ok:
        return 0
    for problem in result.problems:
        print(problem, file=sys.stderr)
    return 1


def _cmd_sync_check(args: argparse.Namespace) -> int:
    match = detect(
        args.path,
        home=Path.home(),
        env=os.environ,
        platform=current_platform(),
    )
    payload: dict[str, Any] = {
        "record": "SyncCheck",
        "path": str(args.path.resolve()),
    }
    if match is None:
        payload["message"] = NO_MATCH_MESSAGE
    else:
        payload["match"] = {
            "root": str(match.root),
            "provider": match.provider,
            "reason": match.reason,
        }
        payload["message"] = warning_message(match)
    _print_record(payload)
    return 0


def _cmd_render_assembly(args: argparse.Namespace) -> int:
    """Render a stored assembly to a composite PNG preview."""
    import uuid as _uuid

    from prw.render_assembly import render_assembly

    try:
        store = open_project(args.project, **_rank_project_arguments())
    except StoreError as exc:
        _emit_sync_notices(_notices_from(exc))
        print(str(exc), file=sys.stderr)
        return 2
    try:
        _emit_sync_notices(store.notices)
        assembly_id = (
            _uuid.UUID(args.assembly_id) if args.assembly_id is not None else None
        )
        record = render_assembly(store, args.out, assembly_id=assembly_id)
        _print_record(record)
        return 0
    except StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        store.close()


def _model_cache(args: argparse.Namespace) -> Path:
    return resolve_cache_dir(
        args.cache,
        home=Path.home(),
        env=os.environ,
        platform=current_platform(),
    )


def _model_sync_message(cache: Path) -> str:
    match = detect(
        cache,
        home=Path.home(),
        env=os.environ,
        platform=current_platform(),
    )
    if match is None:
        return NO_MATCH_MESSAGE
    return warning_message(match)


def _cmd_model(args: argparse.Namespace) -> int:
    cache = _model_cache(args)
    print(_model_sync_message(cache), file=sys.stderr)
    if args.model_command == "status":
        _print_model_status(cache_status(cache))
        return 0
    if args.model_command != "fetch":
        raise ValueError("model is status or fetch.")
    from prw.model_fetch import fetch_model

    result = fetch_model(cache, code_version=args.code_version)
    _print_record(
        {
            "record": "ModelFetch",
            "already_cached": result.already_cached,
            "path": str(result.path),
            "byte_length": result.byte_length,
            "sha256": result.sha256,
            "md5": result.md5,
            "label": "pinned model",
            "license": PINNED_MODEL.license,
            "zenodo_record": PINNED_MODEL.zenodo_record,
            "stated_size": PINNED_MODEL.stated_size,
            "url": PINNED_MODEL.url,
            "envelope": _envelope_payload(result.envelope),
        }
    )
    return 0


def _print_model_status(status: ModelCacheStatus) -> None:
    payload: dict[str, Any] = {
        "record": "ModelCacheStatus",
        "cache": str(status.cache),
        "path": str(status.path),
        "present": status.present,
        "pinned": status.pinned,
        "label": status.label,
        "sha256": status.sha256,
        "md5": status.md5,
        "expected_sha256": "sha256:" + PINNED_MODEL.sha256_hex,
        "expected_md5": PINNED_MODEL.md5_hex,
        "filename": PINNED_MODEL.filename,
        "license": PINNED_MODEL.license,
        "zenodo_record": PINNED_MODEL.zenodo_record,
        "stated_size": PINNED_MODEL.stated_size,
        "url": PINNED_MODEL.url,
    }
    if status.byte_length is not None:
        payload["byte_length"] = status.byte_length
    _print_record(payload)


_COMMANDS = {
    "verify": _cmd_verify,
    "frame": _cmd_frame,
    "provenance": _cmd_provenance,
    "generate": _cmd_generate,
    "segment": _cmd_segment,
    "split-sheet": _cmd_split_sheet,
    "agree": _cmd_agree,
    "edge": _cmd_edge,
    "rank": _cmd_rank,
    "recall": _cmd_recall,
    "assemble": _cmd_assemble,
    "assembly-rank": _cmd_assembly_rank,
    "placement-error": _cmd_placement_error,
    "join-presence": _cmd_join_presence,
    "false-join-rate": _cmd_false_join_rate,
    "assembly-coverage": _cmd_assembly_coverage,
    "recognize": _cmd_recognize,
    "recognize-lines": _cmd_recognize_lines,
    "character-error": _cmd_character_error,
    "language": _cmd_language,
    "language-quality": _cmd_language_quality,
    "declared-sum": _cmd_declared_sum,
    "model": _cmd_model,
    "project": _cmd_project,
    "export": _cmd_export,
    "export-verify": _cmd_export_verify,
    "render-assembly": _cmd_render_assembly,
    "sync-check": _cmd_sync_check,
    "decide": _cmd_decide,
    "detect-lines": _cmd_detect_lines,
    "readings": _cmd_readings,
}


if __name__ == "__main__":
    raise SystemExit(main())
