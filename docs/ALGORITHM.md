# Algorithms

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)
- Geometry proposal: [ADR-0008](adr/0008-rigid-rectangular-page.md)
- Score channels: [ADR-0009](adr/0009-separate-score-channels.md), accepted as option 2 by [P6-01](../tasks/P6-01.md)

This document states inputs, outputs, invariants, and failure behavior. The tree implements the stages through the `language` channel, the language-score quality report, calibration-uncertainty propagation into `physical` scores, and the declared weighted sum `declared_weighted_sum` version `1`. The fused value is a presentation sort key. Rank joins stays on the `physical` channel.

The rigid rectangular leaf is the proposal in ADR-0008. It is not an accepted geometric model. Rolls, warps, and anisotropic shrinkage sit outside that proposal. See [Q-SCI-01](#q-sci-01), [Q-SCI-03](#q-sci-03), and [Q-SCI-20](#q-sci-20).

## Stages

Stages run in order. A later stage consumes the records the earlier stage actually wrote. It does not invent missing inputs.

### 1. Verify bytes

- **Inputs.** A source path and the stored SHA-256 and byte length, when a previous ingest stored them.
- **Outputs.** A verified `SourceImage`, or an `IntegrityFailure`. No hypothesis.
- **Failure.** On mismatch or unreadable bytes, stop for that file. Do not emit outlines, joins, or readings. The failure is an `IntegrityFailure`, not observed evidence. The bytes are not repaired in place. `prw verify` accepts three magics and records the media type: classic TIFF `II*\x00` or `MM\x00*` as `image/tiff`, the PNG signature `89 50 4E 47 0D 0A 1A 0A` as `image/png`, and the JPEG marker `FF D8 FF` as `image/jpeg`. A pixel command still refuses a TIFF compression that is not lossless, and that refusal is not an outline. PNG decodes losslessly, and JPEG is decoded as stored, which is lossy. After ingest, the `originals/` copy is the byte source the later stages read. The decoder name and version go into the provenance envelope.



### 2. Estimate scale

- **Inputs.** A verified source image and a scale target or a human measurement.
- **Outputs.** A `CalibrationObservation` in `source_pixels`, with uncertainty, epistemic class `observed`, and a `CalibrationTransform` for that image only. Producer is `human`, `machine`, or `imported`, and the class stays `observed`.
- **Failure.** When no scale evidence exists, do not emit millimetre placements. A claimed resolution in the file header never becomes `pixels_per_mm`. The importer warns and leaves calibration absent. An operator may pass that claim on `claimed_resolution_scale`. The envelope records `claimed_resolution_ppi`, evidence description `claimed resolution`, and `populates_calibration: false`. It does not write `CalibrationObservation` or `pixels_per_mm`, and it does not read the file header. Pixel-space observations may still be recorded in `source_pixels`.

The target type and the acceptable scale error are [Q-SCI-10](SCAN_PROTOCOL.md#q-sci-10).

### 3. Segment fragments

- **Inputs.** A verified source image. The optional parameter `enclosed_background_treatment` is omitted, or `fill_without_4_interior`. The optional parameter `border_mount_treatment` is omitted, `not_above_frame_split`, or `frame_mode_support`.
- **Outputs.** One `FragmentOutlineRevision` for a single 4-connected foreground component, epistemic class `interpretation`, producer `machine`, grouped by an `AlgorithmRun`. The implemented segmenter fails when it finds more than one component. When a treatment is omitted, that step leaves the mask unchanged. `not_above_frame_split` reclassifies as background each sample that is 4-connected to the one-pixel image frame through samples at or below the frame's Otsu split. The split is the maximum luminance of the darker class. A frame of one luminance uses that value. Samples above the split stop the flood. `frame_mode_support` uses a different ceiling: the frame's modal luminance plus 32, with ties kept at the lower luminance. Samples at or below that ceiling that are 4-connected to the frame are mat. A dark sample the flood does not reach stays in the cutting, including a sample below `foreground_threshold`. A foreground component is then reclassified as mat when its chebyshev distance to background is at most 1, or when no pixel is farther from the frame than one tenth of the shorter side. The parameter blob records `mat_mode_offset` 32, `support_inradius` 1, and `frame_inset_divisor` 10. A second component that contains a 3 by 3 block and reaches past that tenth still fails. A dark opening that does not connect to the frame is part of the cutting under this rule. The mount reclassification runs before the enclosed-background fill, and neither treatment implies the other. `fill_without_4_interior` fills an enclosed 4-connected background component that does not contain the radius-1 structuring element (a pixel and its four edge neighbors). It does not dilate the outer boundary and it does not merge foreground components. The parameter blob names each treatment when it is used. The implemented algorithm is `fragment_outline` version `2`. Its `segmentation_analysis` object records connected-component candidates, candidate outer outlines when tracing succeeds, enclosed background regions, and boundary errors. A treatment that changes the mask also records the raw-mask analysis and `treatment_effect` `caller_requested`. Ragged boundaries and frame contact record uncertainty and review alternatives. The analysis does not merge components, fill holes, or invent support, ink, or pixels.
- **Failure.** When segmentation fails, record the failed run under its own id, not the id a later completed run of the same inputs would take. Do not invent an outline or insert a candidate as a stored outline. No foreground, multiple components, holes, and degenerate boundaries keep their structured failure kinds. Candidate regions and preserved damage regions remain in the failure envelope for review. A component that contains the structuring element stays background, and the hole check still fails. A bright sample in the mount that is not 4-connected to the cutting stays a second component. Unsupported and corrupt inputs return a visible structured failure with source hashes, the full parameter blob and its hash, algorithm and code versions, and decoder identifiers. A checksum mismatch returns `IntegrityFailure` before a segmentation run exists. A group scan is `SourceImage.group_scan` from the [scan protocol](SCAN_PROTOCOL.md). It is not a confidence value, and it is not treated as metrologically equivalent to a one-fragment frame. A raster that holds several pieces is split by the `sheet_split` algorithm version `1` ([ADR-0027](adr/0027-opencv-sheet-split-fast-segment.md)) into one outline per 4-connected component at or above a minimum area, with an explicit foreground polarity; `fragment_outline` itself still fails with `multiple_components`. Rasters above 262,144 pixels are analyzed by a vectorized implementation that returns byte-identical masks, regions, outlines, and run ids, pinned by `tests/test_segment_fast.py`.



### 4. Build edge descriptors

- **Inputs.** An outline and, when scale exists, the transform into `fragment_local_mm`.
- **Outputs.** `EdgeArc` rows scoped to that outline revision, and the descriptors the join stage will consume. Descriptors are epistemic class `interpretation`, producer `machine`, and travel inside the run's provenance. The implemented algorithm `edge_chord` version `1` records descriptor `chord`. A `fragment_local_mm` outline records `minimum_edge_length_mm`. Passing that millimetre minimum with another frame is a failed run, and an outline with no usable side is a completed run with no edges. A `source_pixels` outline records `length_unit` `px` and `minimum_edge_length_px`. Those lengths are pixels. They are not millimetres, and the trace does not write a `CalibrationObservation`. When a rank trace keeps more than 48 chords, it traces again with `contour_vertex_budget` 48. That trace samples the closed ring at equal arc length, keeps at most 48 original vertices, and records `contour_spacing` in the outline's unit. `prw edge` does not apply the budget.
- **Failure.** An outline with no usable edge yields no join that names that outline. The outline itself remains. Superseding the outline revision invalidates its edge arcs and the join candidates that cite them. Those rows stay stored and leave the rank list.

Descriptor choice and numeric parameters are part of the parameter blob. This contract does not pick one descriptor for every later algorithm.

### 5. Propose pairwise rigid joins

- **Inputs.** Edge descriptors for a fragment pool, and the calibration observations those edges depend on.
- **Outputs.** `JoinHypothesis` rows with a rigid relative pose and a `physical` score. Rank follows the `physical` channel.
- **Failure.** When millimetre calibration is missing, do not emit a millimetre pose. A pool whose frames are all `source_pixels`, and that has no calibration observation, is ranked in that one pixel space. The parameter blob records `length_unit` `px`. The pose translation is in pixels. A claimed resolution stays a claim: it does not populate calibration and it is not copied into `pixels_per_mm`. Mixed frames, or a millimetre frame without calibration, fail the run and emit no pose.

The implemented algorithm `pairwise_rigid_join` version `4` scores each candidate by `negative_multiscale_contour_residual`. Each edge uses its observed outline path between the chord endpoints. When that path is unavailable, the score uses the two observed chord endpoints and records `edge_endpoints_only` or `edge_endpoints_outline_unmatched`. It does not invent contour vertices. The contour is resampled at 4, 8, and 16 equal arc-length fractions. Each scale contributes symmetric nearest-sample distance, normalized by the longer contour and its recorded residual threshold, plus tangent/normal disagreement. Relative length coverage contributes separately. The parameter blob records the scale weights, residual thresholds, normal weight, and coverage weight. The raw score is `-log1p(total / calibrated_candidate_threshold)`. The threshold normalizes the score; it is not a candidate cutoff. The residual values `0.05`, `0.10`, and `0.20`, and the candidate normalizer `1.0`, are synthetic prototype development values labeled `mangalia_synthetic_development_v1`. They are not a validated calibration on an approved Mangalia development/evaluation split. `candidate_policy` is `retain_all_candidates`, and `candidate_count` records the full census. These are sampled residuals, not exact point-to-segment distances, probabilities, or proof that edges meet. The stored score is rounded to 12 decimal places after uncertainty propagation and the blob records `score_quantization` `decimal_places_12`. This removes the observed platform libm last-bit difference before content ids are computed. Values that straddle a decimal rounding boundary can still differ. Quantization can create exact ties, which keep the content-derived id tie-break.

The two endpoint poses remain candidate hypotheses. Minimum-area rectangle geometry still supplies the exterior-seat compatibility pose and its overlap check, but rectangle overlap and chord-length gap do not contribute to the physical score. Each retained pose is scored independently by the contour evidence. Texture, ink, and photometric evidence are `unavailable` from the current inputs. `deformation_model` is `rigid_only`, and `warp_shrinkage_limitation` is `no_validated_deformation_model`.

On a calibrated run the raw result is `s_raw`. Each cited source image contributes `r_i = uncertainty_i / pixels_per_mm_i`. The join uses `r = max(r_i)` over its two fragments. The stored `physical` score is `s_raw * (1 + r)` when `s_raw` is negative, and `0` when `s_raw` is `0`. The parameter blob records `uncertainty_propagation` `relative_scale_penalty`, each cited `pixels_per_mm`, each cited `uncertainty`, and `r`. An uncalibrated pixel pool uses the raw score in pixels before the same decimal quantization. `--claimed-ppi 400` does not populate calibration. A calibrated millimetre run does not record `length_unit`. When every cited uncertainty is `0`, `r` is `0` and the score equals `s_raw` before quantization. Version `2` is the previous master record for the benchmark comparison. Version `3` was the intermediate development record; Ubuntu exposed a one-ULP score difference that changed downstream ids. Version `4` records decimal quantization and keeps the version `2` and `3` records for comparison.

Joins in this contract are pairwise. Three fragments meeting at a point are [Q-SCI-07](#q-sci-07). Hair side and flesh side are [Q-SCI-19](#q-sci-19).

`rank --sheet` feeds a sheet split's kept outer contours into this stage directly, without re-segmenting bounding-box crops, so specks inside a crop and enclosed ink cannot drop a kept piece. The proposal runs on confirmed in-memory copies of the split's `detected` fragments while the stored rows keep `detected`; the admission rule and its consequences are recorded in [ADR-0028](adr/0028-rank-sheet-admission.md).

### 6. Search top-N assemblies

- **Inputs.** Join hypotheses and fragment outlines admitted by the physical stage, plus the project's `PageFrame`. A `ScreeningEvent` with gate `physical` records each admission or exclusion.
- **Outputs.** Up to N `AssemblyHypothesis` rows. Placements are rigid transforms into the project's one `page_global_mm` frame. Each assembly records `join_ids` and `unplaced_fragment_ids`. Fragments do not overlap. Scores include the `physical` channel and its `score_context`. N is a recorded parameter. A rigid penalty against the page frame's dimension ranges is a known limitation.
- **Failure.** When the search finds no non-overlapping placement, the run completes with an empty hypothesis list and an explicit empty result. It does not fabricate a placement.

The implemented algorithm `rigid_assembly_search` version `3` scores each kept assembly by `join_score_sum_minus_range_penalty` from the member joins' stored `physical` scores. Those join scores have already taken the calibration-uncertainty formula. That geometric result is `s_raw`. The assembly uses `r = max(r_i)` over the fragments it cites. The stored score is `s_raw * (1 + r)` when `s_raw` is negative, and `0` when `s_raw` is `0`. The parameter blob records `uncertainty_propagation` `relative_scale_penalty`, each cited `pixels_per_mm`, each cited `uncertainty`, and `r`. The range penalty is a known limitation of the rigid model, and the score does not recover a historical page size. Version `2` is the previous record for the benchmark comparison.

Version `4` (predeclared before scoring on the frozen fixture) replaces the score with `signed_join_contribution_sum_minus_range_penalty`. Each member join's stored `physical` score `s` maps to a signed contribution `c(s) = s - break_even_score`. The break-even score is `-ln(2)`, derived from the `pairwise_rigid_join` version `4` calibrated candidate threshold `T = 1.0` (label `mangalia_synthetic_development_v1`): the join score is `s = -log1p(total / T)`, so a join whose residual total equals `T` scores exactly `-log1p(T/T) = -ln(2)`. A join scoring above the break-even has below-threshold residual and adds a positive contribution; a join scoring below it subtracts. The break-even is a synthetic development value, not a validated acceptance cutoff. The assembly raw score is `sum(c(s_j)) - range_penalty(width, height, page)`. Uncertainty propagation, the range penalty, overlap rejection, cycle consistency, unplaced records, and contested handling are unchanged from version `3`. The branch-and-bound upper bound sums member contributions plus the positive contributions of all remaining joins in the component, so it stays admissible. Stored pairwise join scores are unchanged. Versions `2` and `3` remain readable for benchmark comparison.

Version `3` replaces the version `2` exhaustive enumeration of all `2^n - 1` nonempty join subsets with a component-decomposed depth-first branch-and-bound. Admitted joins form a graph whose nodes are fragments and whose edges are joins. Joins in different connected components can never co-occur in a valid assembly, because pose propagation from one anchor cannot reach across components. Within each component a rooted depth-first search enumerates every connected join subset exactly once, in a deterministic order (physical score descending, then join id bytes ascending). An admissible upper bound on the stored score prunes whole subtrees once the current Nth-best score is known. The bound sums the member joins' scores plus the positive scores of all remaining joins in the component, applies the run-constant uncertainty propagation, and pads by a float-safety margin. Pruning is strict: a subtree whose bound equals the threshold is still explored, so score ties reach the unchanged id-ascending tie-break. A deterministic node budget (`search_node_budget`, default `2^21` evaluations) fails the run loudly rather than returning an incomplete top-N. Every evaluated subset passes through the unchanged placement, overlap, and scoring pipeline in join-id byte order, so a completed run produces the same assemblies as exhaustive enumeration. The parameter blob records `search_strategy` `connected_component_branch_and_bound` and `search_node_budget`.

Page size is [Q-SCI-02](#q-sci-02). Gaps, shrinkage, and cockling are [Q-SCI-03](#q-sci-03). Distinctness inside top-N is [Q-SCI-08](#q-sci-08). Until Q-SCI-08 closes, the stage does not drop assemblies as near-duplicates. Top-N means the N highest `physical` scores among assemblies. It is not an order mixed with joins or readings. Equal scores break ties by content-derived id, ascending.

### 7. Detect text lines

- **Inputs.** A verified image and a fragment outline.
- **Outputs.** `TextLineHypothesis` rows: a baseline and a region in `fragment_local_mm`, epistemic class `interpretation`, producer `machine`. Order is a `TextLineOrder`: a ranked list of alternative sequences of those line ids. A line row has no order index.
- **Failure.** No line yields no HTR call for that fragment. The physical hypotheses remain.

The implemented algorithm `bundled_kraken_segmenter` version `1` calls the segmenter file `blla.mlmodel` shipped inside Kraken 7.1.1. The envelope's `model_hash` is the SHA-256 of that file. The file is not downloaded. `random_seed` is omitted. Kraken's container ids are discarded and are not stored. A boundary with no area is omitted, because a stored region is a polygon. A completed run with no line stores no `TextLineOrder` and does not call `greek_line_htr`. The first comparison is region intersection-over-union in `fragment_local_mm` on the synthetic page-of-lines fixture, written by `detect-lines`. The claim is a synthetic-fixture result. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript. The command adds no dock.



### 8. Local Ancient Greek HTR

- **Inputs.** A line image derived for the recognizer, the line geometry, and a local model identified by hash.
- **Outputs.** `ReadingHypothesis` and `GraphemeHypothesis` rows with text status `ocr_inferred`, epistemic class `interpretation`, producer `machine`, script and language tags, text stored in Unicode NFC, and an `htr` score channel.
- **Failure.** A missing model, a license block, or a runtime error fails the HTR stage for that run. Physical hypotheses remain. The stage does not call a network.

Script and abbreviation scope are [Q-SCI-04](#q-sci-04), closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md). The model, its license, the published checksum, and the download rule are [Q-SCI-14](#q-sci-14), closed by the same ADR. The runtime is [Q-ENG-03](ARCHITECTURE.md#q-eng-03). [P5-02](../tasks/P5-02.md) implements `greek_line_htr` version `1` for one operator-supplied line image and a local `medium.safetensors`. It does not detect lines. The named model emits Unicode NFD. The recognizer normalizes that output to NFC before storage. That step is an adapter. It does not change the storage rule. Kraken confidences are not stored and are not an `htr` score. No `language` score is written. Show-through is [Q-SCI-06](DATA_MODEL.md#q-sci-06). [Q-SCI-16](EVALUATION.md#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). The abbreviation policy is frozen. [P5-04](../tasks/P5-04.md) reports character error rate with the unfrozen `character-error` command. The first number scores `synthetic_line_slots` version `1` on a frozen synthetic line fixture. That reader decodes code-point slots, uses no model, and is not handwriting recognition. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only and are not compared with this figure. P5's official exit criteria are met. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit.

### 9. Score language

- **Inputs.** Reading hypotheses whose graphemes are `human_read`, `unclear`, or `ocr_inferred`, and the assemblies or joins those readings sit on.
- **Outputs.** A `language` score channel on hypotheses the physical search already admitted, plus a `ScreeningEvent` for each gate outcome (`admitted` or `excluded`).
- **Failure.** When the stage has no eligible graphemes, it writes no language score. It does not fill the gap with generated letters. An exclusion is a `ScreeningEvent`, not a missing row that looks like a hypothesis never scored.

The stage does not create a join that geometry rejected. Supplied letters may be scored only with an explicit label and a recorded treatment ([Q-SCI-05](#q-sci-05), closed by [P6-01](../tasks/P6-01.md)). Training on scholarly restoration stays out of scope.

[P6-02](../tasks/P6-02.md) implements `admitted_reading_language` version `1`. The parameter blob records the score `eligible_nfc_code_point_count`: the number of Unicode code points in eligible grapheme texts. Stored text stays Unicode NFC. The count does not strip accents and does not map final sigma. It is an uncalibrated ranking feature. It is not a probability and it is not a language model. `model_hash` is `absent`. `random_seed` is omitted. The stage reads no weights and calls no network. A hypothesis is scored only when a physical `ScreeningEvent` for that id has outcome `admitted` and at least one grapheme on a reading that is not tagged `nomen-sacrum`, `abbreviation`, or `mixed-script` has text status `human_read`, `unclear`, or `ocr_inferred`. The language gate writes `admitted` and one `language` score. Every other offered hypothesis gets `excluded` and no language score. Empty grapheme text is eligible and contributes zero. No eligible grapheme means no score, including when supplied letters are present. Those letters are not stored as graphemes. Supplied letters are added to an admitted score only when each block has a non-empty label and a non-empty treatment, both copied into the parameter blob. The score cites the existing join or assembly id. The join row is not rewritten, and the stage inserts no `JoinHypothesis`. Rank stays inside one hypothesis type. The language-score quality report uses fixture `synthetic_language_quality` version `1`. The known reading is `λογος`. The stated alternative is `λογο`. The metric is the fraction of evaluation items on which the `language` channel ranks the known reading above the stated alternative. A tie counts as a miss. The claim is a synthetic-fixture result. Calibration-uncertainty propagation is implemented by [P6-04](../tasks/P6-04.md). The declared weighted sum is implemented by [P6-05](../tasks/P6-05.md).

### 10. Present channels

- **Inputs.** The run's hypotheses and their channels.
- **Outputs.** The same records, each ranked inside its own `(run, hypothesis_type, channel)`, ready for human review. The UI shows one type and one channel at a time.
- **Failure.** A request for a cross-type total order fails presentation. The runner does not invent a fused key.

The fusion policy is accepted ([Q-SCI-09](#q-sci-09), closed by [P6-01](../tasks/P6-01.md) and [ADR-0009](adr/0009-separate-score-channels.md) option 2). Channels stay stored separately. [P6-05](../tasks/P6-05.md) implements `declared_weighted_sum` version `1`. Inside one run and one hypothesis type, a hypothesis enters the fused list only when it has both a `physical` score and a `language` score. `n_physical` is the physical value. `L_max` is the maximum language score among hypotheses of that type in that run. `n_language` is `language_value / L_max` when `L_max` is greater than 0, else 0. `fused` is `1.0 * n_physical + 0.25 * n_language`. The parameter blob records `weight_physical` `1.0`, `weight_language` `0.25`, `normalization_physical` identity, and `normalization_language` divide by `L_max`. The blob omits `htr`. A physical exclusion stays excluded. A hypothesis with a physical score and no language score stays out of the fused list. Joins and assemblies stay in separate fused lists. Readings stay unranked. The fused value is a presentation sort key. The join row keeps its stored `physical` score. The join id still hashes that physical score. `prw rank`, `prw-review`, and `prw-workbench` Rank joins stay on the `physical` channel.

`prw rank` prints a prefix of the physical join order, and `prw-review` lists that same prefix. The default length is 10. `--n` asks for another length, at least 1. The printed object keeps `record` `physical_join_order`. `joins` is the prefix. `slice` is `top_n`. `n` is the requested length. `hypothesis_count` is the number of hypotheses in the full order, so a short list still names the census. A shorter order is printed whole. Each join stays epistemic class `hypothesis`. The prefix does not rescore the joins and is not written into the pairwise join parameter blob. Recall and the other commands read the full order. Rank 1 remains the first row of that order. It is a hypothesis.

When no scale is supplied, both commands rank in `source_pixels`: the envelope records `length_unit` `px`, calibration is absent, and no millimetre scale is invented. The window lists that pixel-space prefix when `--pixels-per-mm` and `--uncertainty` are omitted, and its placement sketch names the anchor fragment's source pixels.

## Invariants

- Never edit source pixels.
- Never invent ink. A grapheme with text is a human reading or an HTR reading, and the text status says which. A reading is `interpretation`. Supplied text is a `hypothesis` on a scholarly restoration. It is not a grapheme text status.
- Never let the language score create a join that geometry rejected.
- Never train language on `supplied` text or on a scholarly restoration. Score `supplied` text only with an explicit label and a recorded treatment ([Q-SCI-05](#q-sci-05), closed by [P6-01](../tasks/P6-01.md)).
- Record every parameter in the provenance envelope. Record `random_seed` when the algorithm used randomness. Omit it when the algorithm is deterministic.
- Keep near-duplicate assemblies out of top-N only after Q-SCI-08 defines diversity. Until then, do not apply a diversity filter.
- A top-ranked hypothesis remains a hypothesis.



## Known failure modes

These modes are expected limits of the proposal. They are not solved.

- **Wrong scale.** A bad calibration shifts every millimetre pose.
- **Bleed-through.** Ink from the other face is read as text on this face.
- **Warping.** Cockled or shrunken parchment violates a rigid placement.
- **Fragments from another leaf.** The pool can contain pieces that do not belong on the hypothesized page.
- **Script mismatch.** An HTR model for a different hand or period emits `ocr_inferred` text. That text stays `interpretation`. It is not the original reading. [ADR-0010](adr/0010-local-greek-htr-runtime.md) chooses one model for all polytonic Greek. The model card does not claim majuscule, papyrus, or inscription coverage.
- **A wrong top rank.** The highest score can be the wrong join or the wrong reading. Rank is not truth.



## Open questions



### Q-SCI-01

Codex leaves only, or also rolls and irregular sheets?

The page frame is a rectangle in ADR-0008. A roll or a badly irregular sheet does not fit that frame.

- Options: rectangular leaves only, which is the working assumption of the first geometric discussion; leaves and irregular sheets still forced into a rectangle; a later roll model.
- Blocks: any scientific claim about rolls or non-rectangular supports. P4 claims beyond a rectangular synthetic leaf wait on this question.



### Q-SCI-02

How are the shared page frame's width and height ranges chosen?

The project has one `PageFrame`. Width and height are ranges, not a point size, and not a size owned by one assembly. Treating an estimated size as the historical page overstates the evidence.

- Options: ranges taken from a catalogue record; ranges set by an explicit prior; ranges left wide until a later measurement.
- Blocks: a P4 scientific claim beyond the synthetic fixture. On that fixture the generator's page size is a `BenchmarkLabel`, and it is ground truth for the fixture only.



### Q-SCI-03

Rigid placement only, or must the first algorithm model shrinkage, cockling, and gaps between edges?

Real parchment often fails to meet in a rigid plane.

- Options: rigid placements and edges that must meet; rigid placements that allow a recorded gap; a non-rigid warp.
- Blocks: a P4 scientific claim on real parchment. The synthetic fixture can follow the rigid proposal. Anisotropic shrinkage is [Q-SCI-20](#q-sci-20).



### Q-SCI-04

Which Greek hands and periods are in scope, and how are nomina sacra, abbreviations, and mixed-script pages stored?

Closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md) and [P5-01](../tasks/P5-01.md). One model covers all polytonic Greek. Separate majuscule and minuscule models are not used. Nomina sacra, abbreviations, and mixed-script pages are recorded under their own `script` or `language` tag and left unscored. Storage is unchanged. A reading carries `script` and `language`. Stored text is Unicode NFC. Comparison and matching may strip accents and normalize final sigma. Storage never does those stripping steps. PP-OCRv6 medium emits Unicode NFD. An implementation normalizes that output to NFC before storage. That step is an adapter. It is not a change to the storage rule, and this close-out does not implement it. [P5-02](../tasks/P5-02.md) normalizes model output to NFC before storage. The PP-OCR card does not say "polytonic" and does not claim majuscule, papyrus, or inscription coverage. The product scope remains one model for all polytonic Greek, and this is the chosen model.

- Blocks: nothing further for the hand scope or for storing those pages. Scoring that expands abbreviations or flattens nomina sacra stays out. [Q-SCI-16](EVALUATION.md#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). The abbreviation policy is frozen. [P5-04](../tasks/P5-04.md) reports character error rate with the unfrozen `character-error` command. The first number scores `synthetic_line_slots` version `1` on a frozen synthetic line fixture. That reader decodes code-point slots, uses no model, and is not handwriting recognition. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only and are not compared with this figure. P5's official exit criteria are met. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit.



### Q-SCI-05

May language scoring cross a physical gap using supplied letters?

Closed by [P6-01](../tasks/P6-01.md). No ADR: the question does not touch evidence semantics, project format, a public API, or privacy policy. Supplied text already has epistemic class `hypothesis` on a scholarly restoration. This scoring treatment does not re-type a grapheme. Andu approved the policy on 2026-11-15 (Asia/Hong_Kong), in the Elon · Coding chat, after [P5-04](../tasks/P5-04.md) (PR #28) merged to master. Yes, include supplied text with an explicit label and a recorded treatment. Language scoring may use supplied letters only with that label and treatment. Language still does not create a join that geometry rejected. Training on scholarly restoration stays out of scope. [P6-02](../tasks/P6-02.md) implements `admitted_reading_language` version `1`. Supplied letters enter a score only with the label and treatment recorded in that run's parameter blob. The stage still does not train on scholarly restoration and does not create a join.

- Blocks: nothing further for this policy. Calibration-uncertainty propagation is implemented by [P6-04](../tasks/P6-04.md). The declared weighted sum is implemented by [P6-05](../tasks/P6-05.md).



### Q-SCI-07

Are joins pairwise only, or may three fragments meet in one hypothesis?

Tear corners often involve more than two pieces. The hypothesis shape has to say so, or the pairwise poses have to imply the meeting.

- Options: pairwise joins only, with a triple point emerging from consistent pairs; an explicit three-fragment hypothesis type.
- Blocks: adding a triple-fragment type before P3. P3 may implement pairwise joins under this labeled proposal.



### Q-SCI-08

What makes two assemblies distinct inside top-N?

Without a diversity rule, the top of the list can be the same placement with tiny pose changes. A diversity rule chosen after seeing results is evaluation leakage.

- Options: a minimum pose distance in page millimetres; a minimum difference in the set of joins; no diversity filter, so top-N is the N highest assembly scores on the `physical` channel.
- Blocks: a diversity claim in P4. Until the question closes, the search applies no near-duplicate filter.



### Q-SCI-09

May score channels be fused for a default sort, and by which policy?

Closed by [ADR-0009](adr/0009-separate-score-channels.md), accepted as option 2, and by [P6-01](../tasks/P6-01.md). Andu accepted the ADR on 2026-11-15 (Asia/Hong_Kong), in the Elon · Coding chat, after [P5-04](../tasks/P5-04.md) (PR #28) merged to master. Store `physical`, `htr`, and `language` as separate channels, and also allow a declared weighted sum in the parameter blob as the default sort. This close-out does not pick weight values and does not write a fused value. Accepting option 2 is an algorithm change. The later implementation needs a benchmark comparison on the frozen fixture. This close-out does not write that comparison. Language scoring may annotate only hypotheses the physical search already admitted. It does not create joins. Scores remain uncalibrated ranking features. They are not probabilities.

- Blocks: nothing further for the fusion policy. [P6-05](../tasks/P6-05.md) implements `declared_weighted_sum` version `1` with `weight_physical` `1.0` and `weight_language` `0.25`. Rank joins stays on the `physical` channel.



### Q-SCI-14

Which local HTR model, license, and weight hash are required, and is a download ever allowed?

Closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md) and [P5-01](../tasks/P5-01.md). The model is PP-OCRv6 medium, file `medium.safetensors`, by Benjamin Kiessling, ALMAnaCH, Inria Paris, published 4 August 2026, v1. The canonical record is <https://zenodo.org/records/21788410> and <https://doi.org/10.5281/zenodo.21788410> (`10.5281/zenodo.21788410`). An unofficial Hub mirror is not canonical. The license is Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>). Attribution and notices are required. Some training datasets are private and not redistributable. That does not change the Apache-2.0 grant on the published weights. Zenodo does not publish a SHA-256 for `medium.safetensors`. This record does not supply one. The Zenodo MD5 is `e3411a453ce3b9e9efae3f8631d85762`. That MD5 is not a provenance `model_hash`. The record states 63.8 MB. Official use on the card is Kraken >= 7.1.0, `ocr -m medium.safetensors`. Ancient Greek training sources listed on the card are EPARCHOS, HPGTR, HTR_CPgr23 (Palatinus graecus 23), and Stavronikita Monastery collections 53, 79, and 114, plus private datasets and synthetic augmentation. The card cites Ancient Greek CER 7.21% and WER 44.03% on 451 lines, greedy CTC, NFD and whitespace. Those figures are the card's. Weights are supplied from a local path in the default process. A network download is allowed only after a later, separate implementation approval. [ADR-0001](adr/0001-local-only-processing.md) stays in force. This close-out does not fetch the file and does not add it to Git. The model was chosen because it is the licensed multi-corpus Ancient Greek handwriting model. Licensed alternatives that were found are also Kraken models. The only native `.pt` candidate found had no license on its model card. Approved by [ADR-0019](adr/0019-htr-weight-fetch.md): one user-initiated HTTPS GET of `medium.safetensors` from zenodo.org. The SHA-256 pin is in `prw.model_cache`, confirmed against Zenodo MD5 `e3411a453ce3b9e9efae3f8631d85762`. The recognizer still does not download weights.

- Blocks: nothing further for the named model, its license, or the local-path rule. A download remains a separate implementation approval. Approved by [ADR-0019](adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. The SHA-256 pin is in `prw.model_cache`. [Q-SCI-16](EVALUATION.md#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). The abbreviation policy is frozen. [P5-04](../tasks/P5-04.md) reports character error rate with the unfrozen `character-error` command. The first number scores `synthetic_line_slots` version `1` on a frozen synthetic line fixture. That reader decodes code-point slots, uses no model, and is not handwriting recognition. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only and are not compared with this figure. P5's official exit criteria are met. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit.



### Q-SCI-19

Is hair side versus flesh side a join constraint?

Skin side is sometimes visible and can rule out a contact. It is also easy to misread.

- Options: unused; recorded and shown, not scored; a hard constraint; a feature inside the `physical` channel.
- Blocks: using hair or flesh side in P3. Whether the first product records it at all is [Q-PRD-10](PRD.md#q-prd-10).



### Q-SCI-20

Is anisotropic shrinkage residual error or a modeled transform?

A single uniform scale cannot represent different shrinkage along the two skin directions. Fitting a richer transform can absorb the wrong join.

- Options: report shrinkage as residual error and do not fit it; keep the single uniform scale that already lives on `CalibrationTransform` and do not add a second axis; fit a two-axis scale; fit a richer warp.
- Blocks: a shrinkage model. The ADR-0008 proposal leaves shrinkage as residual error until this question closes. A rigid rank penalty is a known limitation in the meantime. See also [Q-SCI-03](#q-sci-03). The uniform scale on a calibration transform is not a placement and is not a shrinkage model.

