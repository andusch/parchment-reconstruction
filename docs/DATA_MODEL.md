# Data model

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Schema version: `4` (described; stored in `manifest.json` when a project exists)
- Open-question index: [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)

A stored project writes `schema_version: 4` and `project_id` in `manifest.json`. Records live in `records.sqlite` through the standard-library `sqlite3` module, one table per entity below. `originals/` stores the authoritative bytes. The file name is the lowercase SHA-256 hex digest, and the path does not encode a join, a page, or a reading. `observations/`, `runs/`, `validations/`, and `exports/` are directories in the accepted layout. Schema version 1 does not write records into them. `migrate_0_to_1` creates the tables on an empty database: SQLite `user_version` 0 and no application tables. Triggers reject UPDATE and DELETE on the hypothesis tables and on the other evidence tables. A later change is a migration from version `1`, with migration tests. The project format is [ADR-0007](adr/0007-project-persistence.md) option 3, which closes [Q-ENG-01](ARCHITECTURE.md#q-eng-01). Schema version 1 does not add `supersedes_id` or `text_line_id` on readings, operator or session columns on assemblies, or a working-reconstruction table. `migrate_1_to_2` is the one migration from that frozen version 1 DDL to schema version 2. It adds those optional reading fields, optional `supersedes_id`, `operator_id`, and `session_id` on assemblies, and a `WorkingReconstruction` table. Schema version 2 does not add a `restriction_note` table. `migrate_2_to_3` adds that append-only table. Each row stores a random UUID, the free-text note, and `recorded_at` in UTC ISO-8601. Triggers reject UPDATE and DELETE. The current note is the latest row by `recorded_at`, then by id. A project with no row has no stored note. `manifest.json` keeps exactly `project_id` and `schema_version`. A new project runs `migrate_0_to_1`, `migrate_1_to_2`, `migrate_2_to_3`, and `migrate_3_to_4`, and `manifest.json` records `schema_version: 4`. Opening a schema version 1 project runs `migrate_1_to_2`, `migrate_2_to_3`, and then `migrate_3_to_4` and rewrites `schema_version` to `4`. Opening a schema version 2 project runs `migrate_2_to_3` and then `migrate_3_to_4` and rewrites `schema_version` to `4`. Opening a schema version 3 project runs `migrate_3_to_4` and rewrites `schema_version` to `4`. `migrate_3_to_4` rebuilds the `source_image` table because SQLite cannot alter a CHECK constraint, widening the `media_type` vocabulary to `image/tiff`, `image/png`, and `image/jpeg`. Rows are copied unchanged, the UPDATE and DELETE reject triggers are recreated, a `schema_migration` row `(4, 'migrate_3_to_4')` is recorded, and `user_version` becomes `4`. Version 1 rows stay. Their new columns are absent. An absent field is omitted from a content id. It is not stored as null in that id. Triggers reject UPDATE and DELETE on `working_reconstruction` the same way they do on the other hypothesis tables. A later interface that names the row says `Working reconstruction (hypothesis): NAME`.

`fragment.project_id`, `coordinate_frame.origin`, and `grapheme_hypothesis.position` are stored because those id rules already use them. `position` is a zero-based grapheme index, not a line-order index. After ingest, the `originals/` copy is the authoritative byte source.

Every timestamp is UTC ISO-8601. Timestamps are metadata. They are never an input to an id. A hash value is `sha256:` followed by lowercase hexadecimal. The prefix is the algorithm identifier. Where a hash does not apply, the stored token is `absent`. An empty string is not a hash value.

Every content-derived id is a UUIDv5 as in RFC 4122. The namespace is the URL namespace `6ba7b811-9dad-11d1-80b4-00c04fd430c8`. The name is canonical JSON, UTF-8, with sorted object keys and no insignificant whitespace. When the id field names an ordered list of inputs, the JSON value is that array, in the order written there. When the id field says canonical content, the JSON value is the object of that row's stored fields except `id`. An omitted field is absent from that object. It is not stored as null. Timestamps are not inputs to either form.

A completed `AlgorithmRun.id` is that UUIDv5 over this array: `completed`, `algorithm_name`, `algorithm_version`, `code_version`, `parameter_hash`, `model_hash`, the source hashes sorted lexicographically, and the seed or the token `absent`. `model_hash` in that array is `sha256:` plus lowercase hexadecimal, or `absent`. A cancelled or failed run uses the same array with its status word in place of `completed`, and with `attempt_id` inserted after the status word. `attempt_id` is a random UUID stored only on that non-completed run. It is not part of the reproducibility key. A later completed run of the same inputs has a different id, and the failed row stays stored. A second completed execution of the same inputs reproduces the completed id and does not insert another row. Timestamps are not in the array. The row is written once with its final status. Status is not rewritten.

A derived row whose id includes a run stores that `run_id` on the row. A derived row with no run omits the run id from its id input. Random UUIDs are only for sessions, validation decisions, status events, protocol events, restriction notes, and the `attempt_id` of a non-completed run. They are never the id of a derived artifact.

A value that is a position, a length, or a polygon names its `CoordinateFrame`. Frames are never mixed in one field. Frames name coordinate systems. They do not store transforms. Transforms live on placements and on calibrations.

Hypothesis content rows are immutable. See [ADR-0006](adr/0006-append-only-hypotheses.md). A revision creates a new id and a `supersedes_id` link. Existing rows stay. A canvas edit of a placement is that kind of revision: a new row that cites the earlier placement. The stored pose is not replaced in place ([ADR-0017](adr/0017-canvas-placement-revisions.md), which closes [Q-PRD-09](PRD.md#q-prd-09)). Status is an append-only `StatusEvent` stream. The current status is the latest event. It is not a column on the hypothesis row.

## Glossary

This is the only glossary in the repository. Other documents use these terms and link here.

- **Source image.** The immutable scan bytes, addressed by their SHA-256.
- **Derivative.** A new file produced from a source image. It cites the source hash and does not replace the source.
- **Fragment.** The identity of one physical piece in a project. A label on a fragment does not encode a reconstruction. A fragment is not ranked.
- **Outline revision.** A polygon for a fragment boundary in a named frame. The stored type is `FragmentOutlineRevision`.
- **Edge arc.** A stable edge on one outline revision. Geometry is in `fragment_local_mm` when the outline is calibrated, and in `source_pixels` when a rank has no millimetre calibration. A pixel edge is not a millimetre measurement.
- **Join hypothesis.** A proposed contact between two edge arcs, with a rigid pose and score channels. The stored type is `JoinHypothesis`.
- **Assembly hypothesis.** A proposed placement of several fragments in the one shared page frame.
- **Working reconstruction.** A named hypothesis that cites one assembly and, optionally, chosen readings. The label is `Working reconstruction (hypothesis): NAME`. A rename is a new row.
- **Reading.** A sequence of graphemes attached to a fragment or an assembly. The stored type is `ReadingHypothesis`. The epistemic class is `interpretation`.
- **Text line.** A detected baseline and region. The stored type is `TextLineHypothesis`. The epistemic class is `interpretation`.
- **Epistemic class.** One of `observed`, `interpretation`, or `hypothesis`.
- **Text status.** One of `human_read`, `unclear`, and `ocr_inferred`. This vocabulary is not the epistemic class. The decision name `human_validated` is not a text status. `missing` is not a grapheme status. Supplied text is not a grapheme status.
- **Validation decision.** An accept, reject, or defer recorded against a hypothesis id.
- **Provenance envelope.** Source hashes, the full parameter blob and its SHA-256, algorithm name and version, model hash, random seed when the algorithm is not deterministic, code version, and decoder name and version.
- **Coordinate frame.** `source_pixels`, `fragment_local_mm`, or `page_global_mm`, with the origin, axes, and unit fixed by [ADR-0011](adr/0011-frame-conventions.md).
- **Score channel.** One of `physical`, `htr`, or `language`. A channel is an uncalibrated ranking feature unless a later evaluation shows otherwise.
- **Working assumption.** A labeled premise the documents use so they stay coherent. It is not a decision.
- **Open question.** A product, scientific, privacy, or engineering choice that is still unresolved.

### Epistemic classes

- **Observed.** Physical measurements bound to source bytes: pixels, calibration, and fragment extent. Never a reading. Never a placement.
- **Interpretation.** Readings and measurements derived from observation: OCR readings, human letter readings, detected outlines, and detected lines. Producer is a separate field.
- **Hypothesis.** Reconstruction proposals: joins, assemblies, placements, restorations, and working reconstructions. A human placing a fragment produces a hypothesis with `producer: human`.

```mermaid
flowchart TD
  source[ImmutableSourceImage]
  source --> observed[Observed]
  observed --> interpretation[Interpretation]
  interpretation --> hypothesis[Hypothesis]
  interpretation --> review[HumanReview]
  hypothesis --> review
  review --> decision[ValidationDecision]
  review --> restoration[ScholarlyRestoration]
```

### Text status and epistemic class

| Text status | Where it sits |
| --- | --- |
| `human_read` | A human letter reading. Epistemic class `interpretation`. |
| `unclear` | Interpretation. The reading is not secure. |
| `ocr_inferred` | Interpretation. This stored name covers HTR output. Renaming it to `htr_inferred` is an evidence-semantics change and is not made here. |
| `human_validated` | A decision record, not an epistemic class. Acceptance does not re-type the reading. |

`human_validated` stays part of the required vocabulary. The stored grapheme keeps its underlying text status and its class `interpretation`. A `ValidationDecision` points at that grapheme or at a larger hypothesis. The UI may show that a decision exists. Replacing `ocr_inferred` with `human_validated` would drop the underlying status, so the stored schema does not do that. Accepting a machine reading does not change its class or its text status.

### Greek text storage

Storage is unchanged. [Q-SCI-04](ALGORITHM.md#q-sci-04) is closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md).

A reading carries `script` and `language` tags. Grapheme text and supplied restoration text are stored in Unicode NFC. Comparison and matching may strip accents and normalize final sigma. Storage never does. Nomina sacra, abbreviations, and mixed-script pages are recorded under their own `script` or `language` tag and left unscored. They are not forced through a Greek-only reading. Character error rate uses [Q-SCI-16](EVALUATION.md#q-sci-16), closed by [P5-03](../tasks/P5-03.md). Lines the operator tags as a nomen sacrum, an abbreviation, or mixed-script stay unscored and are excluded from that set. The tag tokens are `nomen-sacrum`, `abbreviation`, and `mixed-script`, on `script` or `language`. Every other scored line is compared as written. Abbreviations are not expanded. The comparison rule above is unchanged. This record does not change storage. [P5-04](../tasks/P5-04.md) reports the rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card.

PP-OCRv6 medium emits Unicode NFD. The recognizer in [P5-02](../tasks/P5-02.md) normalizes that output to NFC before storage. That normalization is the adapter step in [ADR-0010](adr/0010-local-greek-htr-runtime.md). It does not change this storage rule.

## Score channels

A scored join, assembly, or reading stores every channel its run computed:

- `physical` for geometric join and assembly features
- `htr` for the recognition model's ranking feature
- `language` for the language-scoring feature

Each stored score is a number plus `score_context`:

| Field | Required content |
| --- | --- |
| `value` | The ranking feature |
| `run_id` | The run that computed it |
| `channel` | `physical`, `htr`, or `language` |
| `hypothesis_type` | `join`, `assembly`, or `reading` |

Scores are incomparable across runs, across algorithms, and across hypothesis types. Rank exists only inside one triple `(run, hypothesis_type, channel)`. A single run never ranks mixed types in one order. The UI never displays a cross-type total order. Fragments have identification status and have no rank.

Rank is not a stored column. It is derived when a list is read. Inside one triple, consider only hypotheses that have a score in that channel, that either have no run or whose run status is `completed`, and whose current status is not `invalidated`. A higher score ranks first. Equal scores are ordered by the content-derived hypothesis id, ascending bytewise. A contested assembly stays in that order. An invalidated row is omitted. Filling a rank never writes the hypothesis row, and rank is not an input to its id.

[P6-01](../tasks/P6-01.md) closed [Q-SCI-09](ALGORITHM.md#q-sci-09) and accepted [ADR-0009](adr/0009-separate-score-channels.md) option 2: a declared weighted sum in the parameter blob, with the channels still stored separately. This close-out does not implement the sum and does not add schema fields. [P6-04](../tasks/P6-04.md) propagates stored calibration uncertainty into `physical` scores. On a calibrated run, `r_i = uncertainty_i / pixels_per_mm_i` and `r = max(r_i)` over the cited source images. A negative geometric score becomes `s_raw * (1 + r)`. A zero score stays `0`. The score stays an uncalibrated ranking feature. It is not a probability. Pixel-space rank stays unchanged when calibration is absent. A claimed resolution does not populate calibration. No schema field is added. A join id includes its `physical` score, so a changed score mints a new id. Existing rows stay. [P6-02](../tasks/P6-02.md) writes the `language` channel in memory. The `Score` cites the language run and the existing join or assembly id. The join row is not rewritten, because that row's id includes its `physical` score. The language-score quality report writes a local file under `benchmarks/`. Ground truth for that report stays in the BenchmarkLabel store. [P6-05](../tasks/P6-05.md) writes the fused sort key in memory. The join row keeps its stored `physical` score. The join id still hashes that physical score. No schema field is added. Rank joins stays on the `physical` channel.

## Forbidden fields

No entity in the project evidence database defines a field named `truth`, `correct_join`, `original_text`, or unlabeled `confidence`. Benchmark labels are the exception, and they live only in the `BenchmarkLabel` store under `benchmarks/`, never in the project database. Solver code paths never read that store. See [EVALUATION.md](EVALUATION.md#benchmarklabel).

## Entities

### SourceImage

Observed evidence. Pixels are immutable. The product rule is a lossless TIFF master. Ingest also accepts PNG and JPEG bytes, and a JPEG is lossy and is not claimed as a lossless master. `prw verify` accepts three magics: the 4-byte classic TIFF magic `II*\x00` or `MM\x00*` recorded as `image/tiff`, the 8-byte PNG signature `89 50 4E 47 0D 0A 1A 0A` recorded as `image/png`, and the 3-byte JPEG marker `FF D8 FF` recorded as `image/jpeg`. Any other prefix, including BigTIFF, GIF, and WebP, is rejected. It hashes bytes and does not decode pixels. Pixel commands read the synthetic uncompressed grayscale layout with decoder `synthetic_uncompressed_tiff` version `1`, other classic lossless TIFF masters with `lossless_tiff` version `1` ([ADR-0014](adr/0014-stdlib-lossless-tiff.md)), and PNG and JPEG with decoder `pillow` at the installed Pillow version ([ADR-0026](adr/0026-png-jpeg-ingest.md)). After ingest, the bytes in `originals/` are the authoritative source. Later reads use that copy. Header resolution is never `pixels_per_mm`, for any format.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the content hash |
| `content_hash` | `sha256:` and the hexadecimal digest of the immutable bytes |
| `byte_length` | Length of those bytes |
| `media_type` | One of `image/tiff`, `image/png`, or `image/jpeg`. `prw verify` enforces the classic TIFF magic, the PNG signature, or the JPEG marker. Pixel commands decode TIFF layouts per [ADR-0014](adr/0014-stdlib-lossless-tiff.md) and PNG and JPEG per [ADR-0026](adr/0026-png-jpeg-ingest.md) |
| `pixel_width`, `pixel_height` | Dimensions in pixels |
| `fragment_id` | Fragment this capture belongs to. Two captures of one fragment are two rows, linked by this id and `face`. A group-scan row written by `split-sheet` cites the first kept fragment in scan order as a documented placeholder, because schema version 4 has no capture-to-fragments link; [Q-PRD-04](OPEN_QUESTIONS.md#q-prd-04) stays open |
| `claimed_resolution_ppi` | Header or operator claim. The importer warns and leaves calibration null. It never populates calibration |
| `face` | `recto`, `verso`, or `unknown`. This is the face of this capture |
| `group_scan` | True when more than one fragment is in the frame. A fact about the capture. Not a confidence value, and not a second epistemic class. A `split-sheet` row sets it when the split keeps more than one fragment |
| `color_space` | Color space label from the file or the sidecar |
| `color_profile_ref` | Reference to the color-profile sidecar, when one exists |
| `protocol_version` | Scan-protocol version the capture claims to follow |
| `storage_path` | Location of the authoritative bytes inside `originals/` |

`claimed_resolution_ppi` is not a measurement. When it is the only scale information, the importer warns and leaves `CalibrationObservation` null. The warning is a `ProtocolException`. It does not create a scale row. The headless path `claimed_resolution_scale` records an operator-supplied claim and still does not write `CalibrationObservation` or `pixels_per_mm`. A file-header resolution does not populate that record.

### ProtocolException

A protocol event that a capture deviated from the [scan protocol](SCAN_PROTOCOL.md). It does not modify the source image. It does not enter the evidence pool. A checksum mismatch is an `IntegrityFailure`, which is also a protocol event and also stays out of the evidence pool.

| Field | Required content |
| --- | --- |
| `id` | Random UUID |
| `source_image_id` | Source the exception qualifies |
| `rule_id` | Protocol rule that failed or was waived |
| `description` | What was observed about the deviation |
| `recorded_by` | Actor. Export omits this field by default ([ADR-0021](adr/0021-export-omits-actor-strings.md)) |
| `recorded_at` | UTC ISO-8601 timestamp |

### IntegrityFailure

A protocol event for a checksum mismatch. It is not observed evidence, and it never enters the evidence pool. Same rule as `ProtocolException`: a protocol event, not an evidence row.

| Field | Required content |
| --- | --- |
| `id` | Random UUID |
| `source_image_id` | Source image the failure qualifies |
| `presented_hash` | `sha256:` digest of the bytes that were presented |
| `expected_hash` | `sha256:` digest that was recorded for that source |
| `timestamp` | UTC ISO-8601 timestamp of the mismatch |

### CalibrationObservation

Scale evidence for one source image: pixels per millimetre, an uncertainty, and the producer of the measurement. Calibration is `observed`. The class stays `observed` for `human`, `machine`, and `imported`. Producer does not re-type the row.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the canonical content of this record |
| `source_image_id` | Source the scale applies to |
| `producer` | `human`, `machine`, or `imported` |
| `epistemic_class` | `observed` |
| `pixels_per_mm` | Scale value. Never copied from `claimed_resolution_ppi` |
| `uncertainty` | Stated uncertainty, in the same scale units. A calibrated `physical` score uses `uncertainty / pixels_per_mm` |
| `evidence_description` | Which target or measurement the value comes from |
| `frame_id` | The `source_pixels` frame the pixels refer to |
| `transform_id` | The `CalibrationTransform` for this source image |
| `provenance_id` | Envelope when the producer is `machine` |

### CalibrationTransform

A similarity for one source image only: rotation, translation, and one uniform scale, from `source_pixels` into millimetres. Placements do not carry this scale.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the canonical content of this record |
| `source_image_id` | The only image this transform applies to |
| `from_frame_id` | The `source_pixels` frame |
| `to_frame_id` | The `fragment_local_mm` frame |
| `rotation_radians` | Rotation |
| `translation_x`, `translation_y` | Translation in millimetres |
| `uniform_scale` | Pixels per millimetre, one scale for both axes |
| `producer` | `human`, `machine`, or `imported` |
| `epistemic_class` | `observed` |

### DiagnosticRecord

A free affine fit. It is stored so the fit can be audited. It is never used for placement, and it never enters the ranking pool.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id when `run_id` is set, then the source image id and the coefficients. When `run_id` is null, over the source image id and the coefficients |
| `source_image_id` | Image the fit was computed on |
| `coefficients` | The affine coefficients |
| `producer` | `human`, `machine`, or `imported` |
| `run_id` | Null when `producer` is `human`. Set when a run produced the row. When it is set, the id includes it |
| `operator_id` | Set when `producer` is `human` |
| `session_id` | Set when `producer` is `human` |
| `epistemic_class` | `interpretation` |
| `provenance_id` | Envelope when a machine produced it |

### CoordinateFrame

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the canonical content of this record |
| `kind` | `source_pixels`, `fragment_local_mm`, or `page_global_mm` |
| `origin_description` | The origin from [ADR-0011](adr/0011-frame-conventions.md). Top-left pixel, first-outline centroid, or minimum page corner |
| `axis_x_direction`, `axis_y_direction` | `+x` right, `+y` down, for all three kinds |
| `unit` | `px` for `source_pixels`, `mm` for the millimetre frames |
| `owner_id` | Source image, fragment, or the project page frame |
| `establishing_outline_revision_id` | Set only for `fragment_local_mm`. The outline revision whose polygon centroid is the origin. Not updated when that revision is superseded |
| `origin` | The origin coordinate the id already includes. `(0, 0)` for `source_pixels` and `page_global_mm`. The establishing polygon's centroid for `fragment_local_mm` |

`source_pixels` is owned by one source image. Its origin is the top-left pixel. `fragment_local_mm` is owned by one fragment, and it does not exist until the establishing outline revision exists. Its origin is the area centroid of the polygon cited by `establishing_outline_revision_id`. A repeated closing vertex is not a second vertex. That citation does not change. The mask is that polygon. It is not a `FragmentExtent`. `page_global_mm` is owned by the project, through the one `PageFrame`. Its origin is the corner with the smallest x and the smallest y, at coordinate (0, 0). Width and height ranges are measured from that origin. An assembly does not own a page frame. Origin and axes are [ADR-0011](adr/0011-frame-conventions.md). The fields on this row repeat that decision. They do not choose a different origin. [Q-SCI-11](OPEN_QUESTIONS.md#q-sci-11) and [Q-SCI-12](OPEN_QUESTIONS.md#q-sci-12) are closed.

### PageFrame

One shared page frame per project. Every assembly places fragments in this frame, so hypotheses are comparable. Width and height are ranges, not point values.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the canonical content of this record |
| `frame_id` | The project's `page_global_mm` frame |
| `min_width_mm`, `max_width_mm` | Inclusive width range |
| `min_height_mm`, `max_height_mm` | Inclusive height range |

The origin is the corner with the smallest x and the smallest y, and that corner is coordinate (0, 0), under [ADR-0011](adr/0011-frame-conventions.md). The width and height ranges are measured from that origin and do not move it. How the numbers in the ranges are chosen remains [Q-SCI-02](ALGORITHM.md#q-sci-02). Replacing the ranges writes a new `PageFrame`. Assemblies keep the id they were scored against.

### RigidTransform

A rigid pose: rotation and translation only. Every placement uses this type. Uniform scale is not a field of a placement. It lives on `CalibrationTransform`. A join pose uses two frames of one kind. A pose between two `source_pixels` frames is translated in pixels.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the canonical content of this record |
| `from_frame_id`, `to_frame_id` | Frames. The destination of a placement is the shared page frame |
| `rotation_radians` | Rotation |
| `translation_x`, `translation_y` | Translation in the destination unit |
| `producer` | `human`, `machine`, or `imported` |
| `epistemic_class` | `hypothesis`. A person who placed the fragment sets `producer` to `human` |
| `provenance_id` | Envelope for a machine pose |

### Fragment

Identity of a physical piece. The label is an inventory label, not a conclusion.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the project identity and the catalog label |
| `project_id` | The project identity the id already uses. The manifest stores the same id |
| `label` | Opaque label |
| `identification_status` | `catalogued` (from an owner inventory or manifest), `detected` (machine-proposed), or `confirmed` (human-reviewed detection) |

Only `catalogued` and `confirmed` fragments enter matching by default. A fragment has no `face` field. Face is the capture's face, on `SourceImage`. Two captures of one fragment are two `SourceImage` rows with the same `fragment_id` and their own `face`. Face constraints on assembly are [Q-PRD-03](PRD.md#q-prd-03).

`rank --sheet` is the recorded exception for reading matching eligibility back from stored rows. It proposes joins on confirmed in-memory copies of a split's `detected` fragments and stores the rows as `detected`, because no human reviewed the detection ([ADR-0028](adr/0028-rank-sheet-admission.md)). A stored sheet rank is therefore re-derived from the source image by re-running `rank --sheet`, not from the stored fragment rows alone. `rank --image` stores machine-segmented fragments as `confirmed` (pre-existing convention); aligning the two paths is an open evidence-semantics question.

### FragmentExtent

Observed extent of a physical piece, bound to source bytes. A detector polygon is not this row.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the canonical content of this record |
| `fragment_id` | Fragment |
| `source_image_id` | Bytes the extent is bound to |
| `frame_id` | Frame of the geometry |
| `geometry` | The measured extent |
| `producer` | `human`, `machine`, or `imported` |
| `epistemic_class` | `observed` |
| `provenance_id` | Envelope when the producer is `machine` |

A human correction of a detector outline is not this row. It is a new `FragmentOutlineRevision` ([ADR-0013](adr/0013-human-outline-correction.md)).

### FragmentOutlineRevision

A polygon in a named frame, with its producer and epistemic class. A detector outline is `interpretation` with `producer: machine`. A human correction of that outline is a new row in class `interpretation` with `producer: human`, a null `run_id`, and `operator_id` and `session_id` set. `supersedes_id` cites the machine revision. That revision stays. The correction is not a `FragmentExtent` ([ADR-0013](adr/0013-human-outline-correction.md)). Each row is one revision. Superseding writes a new row and a `supersedes_id` link. The previous row stays. The outline revision cited as `establishing_outline_revision_id` on that fragment's `fragment_local_mm` frame fixes the origin. Later revisions do not move the origin. Their polygons are stored in the existing frame.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id and the polygon when `run_id` is set. When `run_id` is null, over `fragment_id`, `supersedes_id`, `operator_id`, `session_id`, and the polygon |
| `fragment_id` | Fragment |
| `frame_id` | Frame of the polygon |
| `polygon` | Ordered vertices in that frame |
| `producer` | `human`, `machine`, or `imported` |
| `run_id` | Null when `producer` is `human`. Set when a run produced the row. When it is set, the id includes it |
| `operator_id` | Set when `producer` is `human` |
| `session_id` | Set when `producer` is `human` |
| `epistemic_class` | `interpretation` |
| `provenance_id` | Envelope when a machine produced it |
| `supersedes_id` | Previous revision id, when this row is a revision |

Superseding a revision appends a `StatusEvent` of `invalidated` on its `EdgeArc` rows and on the join candidates that cite those edges. The content rows are not rewritten and are not deleted. Invalidated rows drop out of ranking.

### EdgeArc

A first-class edge. The id is stable for one `FragmentOutlineRevision`. Geometry is in the outline's frame: `fragment_local_mm` after calibration, or `source_pixels` when calibration is absent. Pixel geometry is not stored as millimetres.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id when `run_id` is set, then the outline revision id and the edge geometry. When `run_id` is null, over the outline revision id and the edge geometry |
| `outline_revision_id` | The revision that owns this edge |
| `frame_id` | The outline's frame: `fragment_local_mm`, or `source_pixels` for an uncalibrated pixel rank |
| `geometry` | The edge geometry in that frame |
| `producer` | `human`, `machine`, or `imported` |
| `run_id` | Null when `producer` is `human`. Set when a run produced the row. When it is set, the id includes it |
| `operator_id` | Set when `producer` is `human` |
| `session_id` | Set when `producer` is `human` |
| `epistemic_class` | `interpretation` |
| `provenance_id` | Envelope when a machine produced it |

### JoinHypothesis

A join candidate: a proposed contact between two edge arcs. The pose is a `RigidTransform`. The epistemic class is `hypothesis`.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id and the hypothesis content when `run_id` is set. A human proposal with no run uses the row content alone |
| `run_id` | Null for a human proposal. Set when a run produced the row. When it is set, the id includes it |
| `fragment_a_id`, `edge_a_id` | First edge arc |
| `fragment_b_id`, `edge_b_id` | Second edge arc |
| `transform_id` | Relative rigid pose |
| `producer` | `human`, `machine`, or `imported` |
| `scores` | Score values with `score_context` |
| `provenance_id` | Envelope |

The row has no status column. Whether a hypothesis may name three fragments at once is [Q-SCI-07](ALGORITHM.md#q-sci-07). This schema describes pairwise joins.

### AssemblyHypothesis

Placements of fragments in the project's one `page_global_mm` frame. The epistemic class is `hypothesis`.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id and the hypothesis content when `run_id` is set. Otherwise over the row content |
| `run_id` | Null for a human assembly. Set when a run produced the row. When it is set, the id includes it |
| `page_frame_id` | The project `PageFrame`. Every assembly in the project cites this same id |
| `join_ids` | The join candidates this assembly contains |
| `placements` | Fragment id, outline revision id, and rigid transform id for each placed fragment |
| `unplaced_fragment_ids` | Fragments in the search that this assembly did not place |
| `producer` | `human`, `machine`, or `imported` |
| `scores` | Score values with `score_context` |
| `provenance_id` | Envelope |
| `supersedes_id` | Schema version 2. Previous assembly id when this row is a human revision. Omitted from the content id when absent |
| `operator_id` | Schema version 2. Set with `session_id` and `supersedes_id` on a human revision. No run |
| `session_id` | Schema version 2. Set with `operator_id` and `supersedes_id` on a human revision |

A human revision has `producer: human`, no `run_id`, and all three of `supersedes_id`, `operator_id`, and `session_id`. The earlier assembly stays. `contested` is a `StatusEvent`, appended when a contained join's current status is `rejected` or `rejected-via-ValidationDecision`. The assembly row is not rewritten. A contested assembly stays in its rank list. Page size is the project frame's dimension ranges, not a point value on the assembly, until [Q-SCI-02](ALGORITHM.md#q-sci-02) says how those ranges are chosen. A rigid rank penalty for mismatch to those ranges is a known limitation of this model. Anisotropic shrinkage and cockling are deferred with [Q-SCI-03](ALGORITHM.md#q-sci-03) and [Q-SCI-20](ALGORITHM.md#q-sci-20).

### GapRegion

A gap on a page hypothesis. Geometry, extent, and uncertainty. This is not a grapheme status. The epistemic class is `hypothesis`. When a run produced the gap, `run_id` is stored, and the id includes it. The stored schema stores no separate label for absent support, absent ink, or an editorial lacuna ([Q-SCI-13](#q-sci-13) stays open for that storage question). When export includes a stored `GapRegion`, it emits an unlabeled gap marker ([ADR-0023](adr/0023-unlabeled-gap-markers.md)).

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id, the assembly id, and the gap content when `run_id` is set. Otherwise over the assembly id and the gap content |
| `run_id` | Null for a human gap. Set when a run produced the row. When it is set, the id includes it |
| `assembly_id` | Page hypothesis this gap belongs to |
| `geometry` | Geometry of the gap |
| `extent` | Extent of the gap |
| `uncertainty` | Stated uncertainty of the extent |
| `frame_id` | The shared page frame |
| `producer` | `human`, `machine`, or `imported` |
| `epistemic_class` | `hypothesis` |

### TextLineHypothesis

A detected line. The baseline polyline and the region are in `fragment_local_mm`. This row stores no order index. The epistemic class is `interpretation`.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id and the line geometry when `run_id` is set. Otherwise over the geometry |
| `run_id` | Null when `producer` is `human`. Set when a run produced the row. When it is set, the id includes it |
| `operator_id` | Set when `producer` is `human` |
| `session_id` | Set when `producer` is `human` |
| `fragment_id` | Fragment |
| `outline_revision_id` | Outline the line was detected on |
| `frame_id` | The `fragment_local_mm` frame |
| `baseline` | Polyline in that frame |
| `region` | Region in that frame |
| `producer` | `human`, `machine`, or `imported` |
| `epistemic_class` | `interpretation` |
| `provenance_id` | Envelope when a machine produced it |

The line row stores no order index.

### TextLineOrder

The order of lines on one fragment. Order is a ranked list of alternative sequences of `TextLineHypothesis` ids. The line rows are created first, so this id does not define the line ids it cites. The epistemic class is `interpretation`.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id when `run_id` is set, then the cited line ids and the alternative sequences. When `run_id` is null, over the cited line ids and the alternative sequences |
| `fragment_id` | Fragment |
| `order_alternatives` | Ranked sequences of line ids. There is no single order index |
| `producer` | `human`, `machine`, or `imported` |
| `run_id` | Null when `producer` is `human`. Set when a run produced the row. When it is set, the id includes it |
| `operator_id` | Set when `producer` is `human` |
| `session_id` | Set when `producer` is `human` |
| `epistemic_class` | `interpretation` |
| `provenance_id` | Envelope when a machine produced it |

### ReadingHypothesis

A token sequence of grapheme ids, attached to a fragment or an assembly, with `htr` and `language` channels when those stages ran. The reading is `interpretation`. A scholar's reading has `producer: human`, a null `run_id`, and `operator_id` plus `session_id`.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id and the reading content when `run_id` is set. Otherwise over the reading content |
| `run_id` | Null when `producer` is `human`. Set when a run produced the row. When it is set, the id includes it |
| `operator_id` | Set when `producer` is `human` |
| `session_id` | Set when `producer` is `human` |
| `anchor_id` | Fragment id or assembly id |
| `grapheme_ids` | Ordered sequence |
| `script` | Script tag |
| `language` | Language tag |
| `producer` | `human`, `machine`, or `imported` |
| `epistemic_class` | `interpretation` |
| `scores` | Score values with `score_context`. Absent for a human reading that was not scored |
| `provenance_id` | Envelope when a machine produced it |
| `supersedes_id` | Schema version 2. The reading this row corrects. A revision has `producer: human` and no run. Omitted from the content id when absent |
| `text_line_id` | Schema version 2. The line this reading reads. Omitted from the content id when absent |

### GraphemeHypothesis

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id when `run_id` is set, then the parent reading id and the grapheme content. When `run_id` is null, over the parent reading id and the grapheme content |
| `reading_id` | Parent reading |
| `text` | The grapheme, stored in Unicode NFC, or an empty reading |
| `text_status` | `human_read`, `unclear`, or `ocr_inferred` |
| `epistemic_class` | `interpretation` |
| `ink_region_frame_id` | Frame of the ink region |
| `ink_region` | Geometry of the region in that frame |
| `producer` | `human`, `machine`, or `imported` |
| `run_id` | Null when `producer` is `human`. Set when a run produced the row. When it is set, the id includes it |
| `operator_id` | Set when `producer` is `human` |
| `session_id` | Set when `producer` is `human` |
| `position` | Zero-based index in the parent reading. It keeps a repeated letter a distinct row. It is not a line-order index |

`missing` is not a grapheme status. A gap is a [GapRegion](#gapregion) on a page hypothesis. Show-through is [Q-SCI-06](#q-sci-06).

The reading id includes grapheme ids, and the grapheme id includes the reading id, so the two sentences cite each other. The in-memory records hash the reading id from the run id and the reading fields other than `grapheme_ids`, plus the ordered NFC texts. Each grapheme id hashes the run id, that reading id, the zero-based position, and the grapheme content. The position keeps a repeated letter a distinct row. It is not a line-order index. The stored row includes `position`. Schema version 1 creates that column. It does not add `supersedes_id` or `text_line_id` on the reading. Schema version 2 adds both as optional columns. A row migrated from version 1 leaves them absent, so the version 1 content id does not change.

### ValidationDecision

Append-only under [ADR-0006](adr/0006-append-only-hypotheses.md). Recording a decision does not delete other hypotheses and does not rewrite their stored fields.

| Field | Required content |
| --- | --- |
| `id` | Random UUID |
| `target_hypothesis_id` | Hypothesis or grapheme the actor judged |
| `actor` | Who decided |
| `decided_at` | UTC ISO-8601 timestamp. Not hashed |
| `decision` | `accept`, `reject`, or `defer` |
| `comment` | Optional note |

An `accept` decision is what the vocabulary calls `human_validated`. The target keeps its epistemic class and its underlying text status. Accepting a machine reading does not re-type it.

These rules are application-service invariants. A `reject` decision appends a `StatusEvent` of `rejected-via-ValidationDecision` on the target. It does not rewrite the target. Accepting an assembly is blocked if any contained join's current status is `rejected` or `rejected-via-ValidationDecision`. Rejecting a join appends `contested` on every assembly whose `join_ids` contain it. A scholarly restoration cites only hypotheses whose current status is not rejected and not contested.

### StatusEvent

Append-only. Hypothesis content rows do not store status. Every `JoinHypothesis`, `AssemblyHypothesis`, `ReadingHypothesis`, `GraphemeHypothesis`, `FragmentOutlineRevision`, and `EdgeArc` is inserted with one `StatusEvent` in the same write. That event is `proposed`, unless the same write is a machine rejection, in which case the event is `rejected`. The current status is the `status` on the latest event for `target_id`. A row of those types with no event is not valid.

| Field | Required content |
| --- | --- |
| `id` | Random UUID. The timestamp is not hashed |
| `target_id` | Hypothesis the event qualifies |
| `status` | `proposed`, `rejected`, `rejected-via-ValidationDecision`, `contested`, or `invalidated` |
| `recorded_at` | UTC ISO-8601 timestamp |
| `actor` | The operator, or the run that appended the event |

### ScholarlyRestoration

Supplied content lives only here. It may reference `GapRegion` ids and existing grapheme ids. It has no `run_id` and is not an `AlgorithmRun` output. The epistemic class is `hypothesis`. The editorial convention is Leiden-style markers. The convention name is stored now. The marker text is filled at export time. Export types are [ADR-0012](adr/0012-export-types.md). P8 v1 does not author a scholarly restoration ([ADR-0024](adr/0024-restoration-authoring-out-of-p8-v1.md)). No code on this checkout writes a `ScholarlyRestoration`.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the restoration content |
| `supplied_content` | The restoration text or structured supply, stored in Unicode NFC |
| `editorial_convention` | `leiden`. The marker text is filled at export time |
| `gap_region_ids` | Gap regions this supply references |
| `grapheme_ids` | Existing grapheme ids this supply references |
| `cited_hypothesis_ids` | Hypotheses the restoration prefers. Each one must be non-rejected and not contested |
| `producer` | `human` or `imported`. `machine` is not a producer of this record |
| `epistemic_class` | `hypothesis` |
| `actor` | Author |
| `created_at` | UTC ISO-8601 timestamp |

### WorkingReconstruction

A named hypothesis. It cites one assembly id, the head of a revision chain, and optionally the readings preferred with that assembly. The epistemic class is `hypothesis`. The producer is `human`. There is no run. A rename writes a new row with `supersedes_id` and leaves the earlier row. The label any interface shows is `Working reconstruction (hypothesis): NAME`.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the row content. `created_at` is not an input. An omitted `chosen_reading_ids` or `supersedes_id` is absent from that content |
| `name` | One line of text |
| `assembly_id` | One assembly id |
| `chosen_reading_ids` | Optional list of reading ids. An empty list is present. An omitted list is absent |
| `producer` | `human` |
| `operator_id` | Operator id. There is no operator name field |
| `session_id` | Session id |
| `epistemic_class` | `hypothesis` |
| `supersedes_id` | Previous working reconstruction, when this row renames or replaces that choice |
| `created_at` | UTC ISO-8601 timestamp. Not hashed |

Status goes through `StatusEvent`. This record does not decide whether the cited assembly may be `contested`.

### RestrictionNote

A free-text restriction note stored on the project ([ADR-0022](adr/0022-free-text-restriction-note.md)). The note does not block export. There is no blocking flag. A change appends a new row. Clearing a note is a later decision. The current note is the latest row by `recorded_at`, then by `id`. No row means no stored note.

| Field | Required content |
| --- | --- |
| `id` | Random UUID |
| `note` | Free text |
| `recorded_at` | UTC ISO-8601 timestamp |

### ScreeningEvent

A record that a hypothesis was admitted or excluded before a score existed. Exclusion is then distinguishable from a hypothesis that was never offered to the gate.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the run id, the hypothesis id, the gate, and the outcome |
| `hypothesis_id` | The hypothesis the gate saw |
| `gate` | `physical`, `language`, or `human` |
| `outcome` | `admitted` or `excluded` |
| `run_id` | The run that applied the gate |

### ProvenanceEnvelope

Required on every derived artifact once a stored schema exists. This document defines the fields.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the canonical content of this record |
| `source_hashes` | `sha256:` digest of each source image the artifact depends on |
| `parameter_blob` | Canonical JSON: sorted keys, UTF-8, no insignificant whitespace |
| `parameter_hash` | `sha256:` digest of `parameter_blob` |
| `algorithm_name` | Name of the algorithm |
| `algorithm_version` | Version of that algorithm |
| `model_hash` | `sha256:` digest of model weights, or the token `absent` when the run used no model. Never empty, and never omitted |
| `random_seed` | A JSON integer when the algorithm used randomness. Omitted when the algorithm is deterministic. The run-id array uses that integer, or the token `absent` |
| `code_version` | Git commit SHA of the producing code |
| `decoder_name` | Name of the image decoder that read the source image: `synthetic_uncompressed_tiff`, `lossless_tiff`, or `pillow` |
| `decoder_version` | Version of that decoder |

The same algorithm name, source hashes, parameter hash, algorithm version, code version, model hash, and seed (including a matching absence of seed) produce the same ranked hypothesis content. That claim applies only to a run whose status is `completed`. A non-completed run of those same inputs is a different row.

### AlgorithmRun

The grouping of hypotheses produced together. Partial hypotheses from a `cancelled` or `failed` run stay stored under that run's own id. They are excluded from the reproducibility claim and from ranking. The run id does not include `started_at`. A completed run and a non-completed run of the same inputs are two rows.

| Field | Required content |
| --- | --- |
| `id` | UUIDv5 over the array in the introduction. A completed run has no `attempt_id` in that array. A cancelled or failed run includes `attempt_id`. Timestamps are not hashed |
| `attempt_id` | Random UUID. Present only when `status` is `cancelled` or `failed`. Absent when `status` is `completed`. Not part of the reproducibility key |
| `provenance_id` | Envelope for the run |
| `join_ids` | Join ids produced. Their ranks are a separate order |
| `assembly_ids` | Assembly ids produced. Their ranks are a separate order |
| `reading_ids` | Reading ids produced. Their ranks are a separate order |
| `line_ids` | Text-line ids produced. Lines are not ranked with joins, assemblies, or readings |
| `line_order_ids` | `TextLineOrder` ids produced |
| `status` | `completed`, `cancelled`, or `failed` |
| `started_at` | UTC ISO-8601 timestamp. Metadata. Not part of the id |

## Open questions

### Q-SCI-06

How are bleed-through and show-through represented?

Ink from the opposite face can be segmented as text. The representation decides whether that ink is a reading on this face, a link to the other face, or a flagged region with no reading.

- Options: ignore show-through in the first reading model and treat it as a known failure; store a region flagged as possible show-through without a reading; register the two faces and attribute the ink to one of them.
- Blocks: the P5 reading model for opposite-face ink. The first algorithm contract names bleed-through as a failure mode and does not represent it as a reading.

### Q-SCI-13

What does a `GapRegion` denote: absent support, absent ink, or an editorial lacuna?

`missing` is not a grapheme status. A gap is a `GapRegion` on a page hypothesis, with geometry, extent, and uncertainty. These three situations remain different, and the stored schema does not store a separate status for each.

- **Absent support.** The parchment is physically missing.
- **Absent ink.** Support is present and no ink is visible.
- **Editorial lacuna.** An inference that text once stood in a gap. Supplied text for that gap lives on a `ScholarlyRestoration`, which may reference the `GapRegion`.

- Options: leave the `GapRegion` unlabeled as to which of the three it denotes; store that distinction on the `GapRegion`.
- Blocks: storing the distinction. [ADR-0023](adr/0023-unlabeled-gap-markers.md) lifts the P8 block on emitting lacunae as a distinct label for unlabeled markers only. Emitting lacunae as a distinct label still needs this question closed. P5 and P8 do not emit a grapheme status `missing`. This question stays open.
