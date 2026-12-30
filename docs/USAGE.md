# Using the workbench

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.

This guide runs the commands that exist in version `0.0.0`. The headless console is `prw`. The review window is `prw-review`. The workbench window is `prw-workbench`. Command names and flags are unfrozen. They are not a stable interface. The project format is [ADR-0007](adr/0007-project-persistence.md) option 3: SQLite records and content-addressed originals. `prw project init` writes that directory. `prw rank --project` writes that rank and its validation decisions into an existing project. `prw decide` appends one decision on a hypothesis that project already stores. `prw readings add` appends a human reading in that project. `prw readings list` prints the readings it stores. `prw project restriction` prints or appends the free-text restriction note. `prw export` writes a metadata-only bundle labeled non-auditable, or an audit bundle with master bytes. `prw export-verify` recomputes every hash recorded in that bundle. Without `--project`, rank and the other commands stay in memory.

Terms are defined in the [glossary](DATA_MODEL.md#glossary). A ranked row is a hypothesis. The first row is the highest score in that list.

Work on a synthetic leaf in a disposable directory outside the checkout. Real scans stay out of Git. See [Security and privacy](SECURITY_AND_PRIVACY.md). A public image from [Public-corpus pilot](pilot-public-corpus.md) also stays outside the checkout. Its directory, checksum, and scale note are [Public import path](pilot-import-path.md). A classic lossless TIFF that is not the synthetic fixture layout can be passed to `segment` and `rank`; the layouts those commands still refuse are in that note. PNG and JPEG files can also be passed to `verify`, `segment`, `edge`, `rank`, and `assemble` with no conversion step. The `pillow` decoder reads them ([ADR-0026](adr/0026-png-jpeg-ingest.md)). One worked publisher TIFF is [First public-leaf run](pilot-first-run.md). The synthetic pair that ranks a list of join hypotheses, and the `prw-review` flags for that pair, are [Multi-fragment pool](pilot-multi-fragment-pool.md). [samples/fragmented-leaf](../samples/fragmented-leaf/README.md) generates that leaf in one command. A second leaf, with non-zero edge erosion, rotation, and lighting variation, is [Ragged synthetic demo](ragged-synthetic-demo.md). [samples/ragged-leaf](../samples/ragged-leaf/README.md) runs that demo in one command. This guide keeps using a synthetic leaf.

## Before you start

Install [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer. GitHub Actions runs `ruff check`, `ruff format --check`, `mypy src`, and `pytest -m "not slow"` on macOS and Ubuntu, installs `libegl1` on Ubuntu, and runs the same checks on Windows. A Windows failure does not fail the workflow. That workflow does not build an installer. From the checkout root, `uv run` selects this project. `uv run prw` and `uv run python -m prw.cli` call the same function. `uv run prw-review` opens the review window and `uv run prw-workbench` opens the dock-layout workbench window (pixel canvas, fragment library, ranked joins, inspector). Those commands need the `ui` group, which `uv sync` installs by default. The binding is PySide6-Essentials. See [ADR-0015](adr/0015-thin-review-window.md). `prw recognize` needs the optional `htr` group, which `uv sync` does not install. Install it with `uv sync --group htr`. That install does not download weights.

```bash
cd /path/to/parchment-reconstruction
export CODE DEMO IMAGES BENCHMARKS
CODE=$(git rev-parse HEAD)
DEMO="${TMPDIR:-/tmp}/prw-demo"
IMAGES="$DEMO/images"
BENCHMARKS="$DEMO/benchmarks"
mkdir -p "$DEMO"
```

`$CODE` is the checkout's HEAD. A dirty worktree does not change that SHA. Use an empty `$DEMO`. Keep it outside the repository.

`generate` refuses a destination whose path contains a component named `originals`, `observations`, `runs`, `validations`, or `exports`. It also refuses a destination inside a directory that already holds `manifest.json`. Both refusals happen before any file is created. The first message is `Fixture files are not written into a project evidence database.`

The leaf below uses missing-fragment percentage `0`, edge erosion `0`, rotation `0`, lighting variation `0`, and random seed `3`. The same parameters write the same page bytes. These synthetic images are segmented at foreground threshold `1`.

Stdout of each command below is one JSON object, with sorted keys and no insignificant whitespace. Pipe that stdout through `uv run python -m json.tool` when you want to read it. `prw --help` is plain text.

## 1. See the commands

```bash
uv run prw --help
```

The help text names these twenty-eight commands: `agree`, `assemble`, `assembly-rank`, `character-error`, `decide`, `declared-sum`, `detect-lines`, `edge`, `export`, `export-verify`, `frame`, `generate`, `join-presence`, `language`, `language-quality`, `model`, `placement-error`, `project`, `provenance`, `rank`, `readings`, `recall`, `recognize`, `recognize-lines`, `segment`, `split-sheet`, `sync-check`, `verify`.

## 2. Generate a synthetic leaf

```bash
uv run prw generate \
  --benchmarks "$BENCHMARKS" \
  --images "$IMAGES" \
  --missing-fragment-percentage 0 \
  --edge-erosion 0 \
  --rotation 0 \
  --lighting-variation 0 \
  --random-seed 3 \
  --code-version "$CODE"
```

Exit `0`. `provenance.algorithm_name` is `synthetic_tear`. `provenance.random_seed` is `3`. `provenance.parameter_hash` starts with `sha256:`. The `images` array includes an object with `name` `page.tif` and `role` `page`.

These paths exist afterward:

- `$IMAGES/page.tif`
- `$IMAGES/image_manifest.json`
- four `$IMAGES/fragment-*.tif` files
- `$BENCHMARKS/labels.json`
- `$BENCHMARKS/provenance.json`

`$BENCHMARKS/manifest.json` does not exist. `$DEMO/originals` does not exist.

`labels.json` is the BenchmarkLabel store. Leave it unread as a judge of a printed ranking. The report commands below are the comparison, and each one writes a new file beside that store.

Bind the page, two fragment files, and their recorded hashes. The walkthrough uses the first and third fragment names in sorted order:

```bash
eval "$(uv run python - <<'PY'
import json
import os
import shlex
from pathlib import Path

images = Path(os.environ["IMAGES"])
manifest = json.loads((images / "image_manifest.json").read_text())
entries = manifest["images"]
page = next(item for item in entries if item["role"] == "page")
fragments = sorted(
    (item for item in entries if item["role"] == "fragment"),
    key=lambda item: item["name"],
)
if len(fragments) != 4:
    raise SystemExit("These parameters write four fragment files.")
chosen = (fragments[0], fragments[2])

def emit(name: str, value: object) -> None:
    print(f"{name}={shlex.quote(str(value))}")

emit("PAGE", images / page["name"])
emit("PAGE_HASH", page["content_hash"])
emit("PAGE_BYTES", page["byte_length"])
emit("PIECE_A", images / chosen[0]["name"])
emit("PIECE_B", images / chosen[1]["name"])
emit("PIECE_A_HASH", chosen[0]["content_hash"])
emit("PIECE_B_HASH", chosen[1]["content_hash"])
emit("PIECE_A_ID", chosen[0]["fragment_id"])
emit("PIECE_B_ID", chosen[1]["fragment_id"])
PY
)"
```

`PIECE_A_ID` and `PIECE_B_ID` are the fixture fragment ids from the manifest. They are the ids in the file names `fragment-<id>.tif`.

## 3. Verify a source image

Match the recorded page hash:

```bash
uv run prw verify "$PAGE" --expected "$PAGE_HASH"
```

Exit `0`. `record` is `VerifiedBytes`. `content_hash` equals `$PAGE_HASH`. `byte_length` equals `$PAGE_BYTES`. `media_type` is `image/tiff`.

A different expected hash prints a completed failure and leaves the TIFF bytes in place:

```bash
uv run prw verify "$PAGE" --expected "sha256:abababababababababababababababababababababababababababababababab"
uv run python -c 'import hashlib, sys; from pathlib import Path; print("sha256:" + hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest())' "$PAGE"
```

The verify process exits `1`. `record` is `IntegrityFailure`. `presented_hash` equals `$PAGE_HASH`. `expected_hash` is the digest you passed. The Python line prints `$PAGE_HASH` again. `IntegrityFailure` `id` and `timestamp` change on every mismatch. Compare the two hashes.

A file that is not a TIFF is a different failure:

```bash
printf 'not-a-tiff\n' > "$DEMO/not-a-tiff.txt"
uv run prw verify "$DEMO/not-a-tiff.txt"
```

Exit `1`. `record` is `UnsupportedMediaType`. `byte_length` is `11`.

A path that is not in the image directory exits `2`, prints no JSON, and lists the fragment file names from the sibling manifest. `fragment-0.tif` is not a generated name:

```bash
uv run prw verify "$IMAGES/fragment-0.tif"
```

Stderr contains that path and the text `Fragment files:`.

## 4. Segment a fragment

Pixel outline:

```bash
uv run prw segment "$PIECE_A" \
  --label shelf-4 \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --expected "$PIECE_A_HASH"
```

Exit `0`. `record` is `FragmentOutlineRevision`. `epistemic_class` is `interpretation`. `producer` is `machine`. `frame` is `source_pixels`. `polygon` has at least three positions. `envelope.algorithm_name` is `fragment_outline`. `envelope.algorithm_version` is `2`. `envelope.model_hash` is `absent`. The envelope omits `random_seed`. The label `shelf-4` is a name for this call. It is not a field of the printed outline. The parameter blob's `segmentation_analysis` records candidate regions, preserved damage, and boundary uncertainty. Failures keep those review details in their provenance and insert no outline.

The same file in millimetres. Supply `--pixels-per-mm` and `--uncertainty` together:

```bash
uv run prw segment "$PIECE_A" \
  --label shelf-4 \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --expected "$PIECE_A_HASH" \
  --pixels-per-mm 10 \
  --uncertainty 0.1
```

Exit `0`. `frame` is `fragment_local_mm`. `epistemic_class` is `interpretation`. `producer` is `machine`. `envelope.algorithm_name` is `caller_supplied_scale`.

A claimed resolution is a different flag. It does not stand in for the measurement pair, and the command does not read a TIFF resolution tag:

```bash
uv run prw segment "$PIECE_A" \
  --label shelf-4 \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --expected "$PIECE_A_HASH" \
  --claimed-ppi 400
```

Exit `0`. `frame` stays `source_pixels`. `envelope.algorithm_name` stays `fragment_outline`. `claimed_resolution.evidence_description` is `claimed resolution`. `claimed_resolution.calibration` is `absent`. `claimed_resolution.envelope.algorithm_name` is `claimed_resolution_scale`. The claim's parameter blob stores `claimed_resolution_ppi` and `populates_calibration` false. It does not store `pixels_per_mm`. Passing `--claimed-ppi` together with either measurement flag exits `2`. Stdout is empty. Stderr contains `claimed_resolution_ppi is not a measured pixels_per_mm.`

`--enclosed-background-treatment fill_without_4_interior` fills an enclosed background component that does not contain a pixel and its four edge neighbors. The outline stays an interpretation. The parameter blob names `enclosed_background_treatment`. Omit the flag and no treatment key is added. When a treatment changes the mask, `segmentation_analysis` also records the raw-mask regions and `treatment_effect` `caller_requested`. A component that does contain that element still fails as `hole`.

`--border-mount-treatment not_above_frame_split` reclassifies, as background, each sample that is 4-connected to the image frame through samples at or below the frame's own Otsu split. The split is computed from the one-pixel frame. It is not a caller-chosen ceiling. Samples above the split stay foreground, including where a brighter cutting meets the image edge. The outline stays an interpretation. The parameter blob names `border_mount_treatment`. Omit the flag and the threshold mask is unchanged. The two treatments are independent. Passing both names both in the blob, and the mount reclassification runs first. A second foreground component, such as a bright speck in the mount, still fails as `multiple_components`.

`--border-mount-treatment frame_mode_support` is the other mount rule. The ceiling is the frame's modal luminance plus 32. Ties keep the lower luminance. Samples at or below that ceiling that are 4-connected to the frame become background. A dark sample the flood does not reach stays in the cutting, including a sample below the foreground threshold. A foreground component is then reclassified as background when it contains no 3 by 3 block, or when it stays within one tenth of the shorter side of the frame. The parameter blob records `mat_mode_offset` 32, `support_inradius` 1, and `frame_inset_divisor` 10. A second component that contains a 3 by 3 block and reaches past that tenth still fails as `multiple_components`. A dark opening that does not connect to the frame is part of the cutting. The outline stays an interpretation. Omit the flag and this rule does not run.

One scale flag without the other exits `2`. Stdout is empty. Stderr contains `pixels_per_mm and uncertainty are supplied together.`

A checksum mismatch prints `IntegrityFailure` and no polygon:

```bash
uv run prw segment "$PIECE_A" \
  --label shelf-4 \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --expected "sha256:abababababababababababababababababababababababababababababababab"
```

Exit `1`. `record` is `IntegrityFailure`. The object has no `polygon` key.

A raster that holds several pieces fails here with `multiple_components` by design. `split-sheet` (section 27) is the path that outlines each piece. Rasters above 262,144 pixels are analyzed by a vectorized path that returns byte-identical results, so large canvases finish in seconds with the same run id.

## 5. Name a millimetre frame

This command reads no image. The square is four vertices in order:

```bash
uv run prw frame --polygon 0,0 2,0 2,2 0,2
```

Exit `0`. `kind` is `fragment_local_mm`. `origin` is `[1.0, 1.0]`. `axis_x_direction` is `+x right`. `axis_y_direction` is `+y down`. `unit` is `mm`. `origin_description` is `first-outline centroid`.

## 6. Trace chord edges

```bash
uv run prw edge "$PIECE_A" \
  --label shelf-4 \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1
```

Exit `0`. `record` is `ChordEdges`. `edges` is non-empty. Each `epistemic_class` is `interpretation`. `envelope.algorithm_name` is `edge_chord`. `envelope.model_hash` is `absent`. The envelope omits `random_seed`.

The same command without the scale pair traces in `source_pixels` and exits `0`. The parameter blob records `length_unit` `px` and `minimum_edge_length_px`. Pixel lengths are not millimetres and create no calibration. Passing a nonzero `--minimum-edge-length-mm` without `--pixels-per-mm` exits `2`, because a millimetre minimum applies only to a measured scale.

## 7. Rank joins

A pool image is one repeated flag: `--image LABEL PATH`. The label is a name you choose for this invocation. Pass two different fragment files:

```bash
uv run prw rank \
  --image piece-a "$PIECE_A" \
  --image piece-b "$PIECE_B" \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1
```

Exit `0`. `record` is `physical_join_order`. `slice` is `top_n`. `n` is `10`. `hypothesis_count` is `32`. `joins` has the first 10 rows of that order. Each `score` is less than or equal to the previous score. Every `epistemic_class` is `hypothesis`. Every `channel` is `physical`. `envelope.algorithm_name` is `pairwise_rigid_join`. `envelope.algorithm_version` is `4`. The score is `negative_multiscale_contour_residual`. The blob records `contour_scales` `[4, 8, 16]` and `candidate_policy` `retain_all_candidates`. Stored scores are rounded to 12 decimal places and the blob records `score_quantization` `decimal_places_12`, which removes the observed platform libm difference before content ids are computed. Values that straddle a decimal rounding boundary can still differ. Rectangle exterior-seat logic still supplies a compatibility pose, but rectangle overlap and chord-length gap do not contribute to the score. The envelope omits `random_seed`, and the parameter blob does not store `n`. On this calibrated run the blob records `uncertainty_propagation` `relative_scale_penalty`, each cited `pixels_per_mm`, each cited `uncertainty`, and `r`. A negative raw contour score is multiplied by `1 + r`. A zero score stays `0`. The first row is the highest physical score in the census. It is a hypothesis. `--n 32` prints all 32 rows in the same order. The score and the parameter hash stay the same. `--n 0` exits `2`. Stdout is empty. Stderr is `N is an integer greater than or equal to 1.`

`--project PATH` writes that rank into an existing project from `prw project init`. Stdout stays the same physical join order, including the same join ids. stderr is the sync-folder check. A match warns and does not refuse. The command reads each cited source, checks its SHA-256 against the recorded hash, and stores the bytes in `originals/` by content hash. A checksum mismatch exits `2` and prints no JSON. `--decision 1=reject` records a validation decision on rank 1 of the full physical order. That row stays a hypothesis. Repeat the flag for another rank. The words are `accept`, `reject`, and `defer`. `--decision` without `--project` exits `2` and prints no JSON. `prw project info PATH --decisions` reads the stored join ids and validation decisions back.

The pair is the first and third fragment names in sorted order. With lighting variation `0` the other two files repeat those two rasters. Ranking both copies of one raster exits `2`. The hashes and the review flags are [Multi-fragment pool](pilot-multi-fragment-pool.md).

`$BENCHMARKS/labels.json` is byte-identical to the file `generate` wrote.

Omit the scale pair and the process still exits `0`. `record` is `physical_join_order`. `frame` is `source_pixels`. `length_unit` is `px`. `calibration` is `absent`. `joins` is non-empty for this leaf. The object has no `pixels_per_mm`. The pose translation is in pixels. It is not an object-millimetre length. The pixel scores stay the raw multiscale contour scores. `--claimed-ppi 400` is the same pixel ranking, with `claimed_resolution.calibration` `absent` and `claimed_resolution.evidence_description` `claimed resolution`. The claim's parameter blob stores `claimed_resolution_ppi` and `populates_calibration` false. It does not store `pixels_per_mm`. A claimed resolution is still not a measured scale.

A measured `--pixels-per-mm` ranks in `fragment_local_mm`. The default `--minimum-edge-length-mm 0` keeps every positive-length side. When that trace has more than 48 chords, rank samples the outline at equal arc length and keeps at most 48 vertices. The chord run records `contour_vertex_budget` and `contour_spacing`. `prw edge` does not apply that budget, so a zero minimum there still lists every side. `--minimum-edge-length-mm` other than `0` without a measured scale exits `2`. Stdout is empty. Stderr contains `minimum_edge_length_mm applies only when pixels_per_mm is measured.`

`--border-mount-treatment` and `--enclosed-background-treatment` are segmentation parameters on this command. They do not supply a scale. `recall`, `assemble`, `assembly-rank`, `placement-error`, and `join-presence` reject `--claimed-ppi` with exit `2` and `A claimed resolution does not populate calibration.` Passing the label file as an image exits `2`, prints no JSON, and writes `A BenchmarkLabel join file is not a rank path.` on stderr:

```bash
uv run prw rank \
  --image piece-a "$BENCHMARKS/labels.json" \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1
```

## 8. Write join recall

Recall writes a new report under the benchmarks directory. It reads `labels.json` only for that comparison. `--k` is the prefix length you declare before the run.

Map each pool label to the fixture fragment id from the manifest. The label is the same word you passed to `--image`. The command below uses the section 2 pair: the first and third fragment names in sorted order. On this leaf those files are `fragment-1ff770d6-b967-513e-a5cb-e8386ba1727c.tif` and `fragment-82ee214b-5d6c-56ce-b454-b926130e8601.tif`, and `$PIECE_A_ID` and `$PIECE_B_ID` are the fixture ids in those file names:

```bash
uv run prw recall \
  --image piece-a "$PIECE_A" \
  --image piece-b "$PIECE_B" \
  --benchmarks "$BENCHMARKS" \
  --k 1 \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1 \
  --correspondence "piece-a=$PIECE_A_ID" \
  --correspondence "piece-b=$PIECE_B_ID"
```

Exit `0`. `k` is `1`. `metric` is `join_recall_at_k`. `algorithm_name` is `pairwise_rigid_join`. `recall` is `0.0`. `recall_list` has four entries, and every `status` is `absent`. `reference` is `frozen kind: join row`. `does_not_measure` is `a historical join on real parchment`. `previous_report` is `absent` on the first report. The new file is `$BENCHMARKS/join_recall/join-recall-0001.json`. `labels.json` and `provenance.json` are byte-identical to the files `generate` wrote. The TIFF files are unchanged.

`recall` is the fraction of frozen synthetic joins that appear in the top K. This correspondence maps the pool onto fixture ids `1ff770d6-b967-513e-a5cb-e8386ba1727c` and `82ee214b-5d6c-56ce-b454-b926130e8601`. That id pair is not a frozen join, so the fraction is zero. That zero is the measurement for this pool.

With lighting variation `0` the other two fragment files repeat those two rasters under different fixture ids. The verify-prw doctor export binds `$FRAGMENT_A` and `$FRAGMENT_B` to the first two fragment files in manifest order, `fragment-1ff770d6-b967-513e-a5cb-e8386ba1727c.tif` and `fragment-d7a93980-e44f-5af1-b04e-662485e17740.tif`. Those are distinct rasters. `fragment-d7a93980-e44f-5af1-b04e-662485e17740.tif` is the same pixels as `fragment-82ee214b-5d6c-56ce-b454-b926130e8601.tif`, so a correspondence onto the doctor-exported ids maps this pool onto a frozen join. That command reports `recall` `0.25`, with three `absent` statuses and one `present`.

A later recall writes `$BENCHMARKS/join_recall/join-recall-0002.json` and leaves `join-recall-0001.json` in place.

Omit `--correspondence` and the report is still written. Every `status` is `absent` and `recall` is `0.0`, because the ranked ids were not mapped onto the fixture ids. The mapped command above also prints `0.0`, because the first and third sorted fixture ids are not a frozen join.

## 9. Search assemblies

Assembly search uses the same pool flags, a predeclared N, two pose tolerances, a minimum edge length, and a page rectangle in millimetres:

```bash
uv run prw assemble \
  --image piece-a "$PIECE_A" \
  --image piece-b "$PIECE_B" \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1 \
  --minimum-edge-length-mm 6 \
  --n 2 \
  --translation-tolerance-mm 1 \
  --rotation-tolerance-radians 1 \
  --min-width-mm 0 \
  --max-width-mm 1000 \
  --min-height-mm 0 \
  --max-height-mm 1000
```

Exit `0`. `record` is `AssemblySearch`. This leaf and this pair keep two assemblies. `screening` is non-empty, and each event has `gate` `physical`. `envelope.algorithm_name` is `rigid_assembly_search`. `labels.json` stays byte-identical.

The same command without `--n` exits `1`. `record` is `FailedAssemblySearch`. `status` is `failed`. The object has no `assemblies` key. Omitting the four page-bound flags does the same.

Rank the assemblies that the search kept, in the physical channel:

```bash
uv run prw assembly-rank \
  --image piece-a "$PIECE_A" \
  --image piece-b "$PIECE_B" \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1 \
  --minimum-edge-length-mm 6 \
  --n 2 \
  --translation-tolerance-mm 1 \
  --rotation-tolerance-radians 1 \
  --min-width-mm 0 \
  --max-width-mm 1000 \
  --min-height-mm 0 \
  --max-height-mm 1000
```

Exit `0`. `record` is `physical_assembly_order`. `assemblies` has the same two rows, in physical order. Scores do not increase as you go down the list. Every `epistemic_class` is `hypothesis`. `envelope.algorithm_name` is `rigid_assembly_search`. `envelope.algorithm_version` is `2`. The parameter blob records `uncertainty_propagation` `relative_scale_penalty`, each cited `pixels_per_mm`, each cited `uncertainty`, and `r`.

## 10. Write assembly reports

Add `--benchmarks` to the assembly flags. Placement error and end-to-end join presence each write one new file:

```bash
uv run prw placement-error \
  --image piece-a "$PIECE_A" \
  --image piece-b "$PIECE_B" \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1 \
  --minimum-edge-length-mm 6 \
  --n 2 \
  --translation-tolerance-mm 1 \
  --rotation-tolerance-radians 1 \
  --min-width-mm 0 \
  --max-width-mm 1000 \
  --min-height-mm 0 \
  --max-height-mm 1000 \
  --benchmarks "$BENCHMARKS"

uv run prw join-presence \
  --image piece-a "$PIECE_A" \
  --image piece-b "$PIECE_B" \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1 \
  --minimum-edge-length-mm 6 \
  --n 2 \
  --translation-tolerance-mm 1 \
  --rotation-tolerance-radians 1 \
  --min-width-mm 0 \
  --max-width-mm 1000 \
  --min-height-mm 0 \
  --max-height-mm 1000 \
  --benchmarks "$BENCHMARKS"
```

Both exit `0`. The placement report has `metric` `placement_error`, `n` `2`, `reference` `frozen kind: placement row`, and `does_not_measure` `warped or shrunken real parchment`. Its file is `$BENCHMARKS/placement_error/placement-error-0001.json`.

The join-presence report has `metric` `assembly_join_presence`, `n` `2`, `reference` `frozen kind: join row`, and `does_not_measure` `a historical join on real parchment`. Its file is `$BENCHMARKS/assembly_join_presence/assembly-join-presence-0001.json`.

On each first report, `previous_report` is `absent`. `labels.json`, `provenance.json`, and the TIFF files stay byte-identical. Neither command creates `$DEMO/originals` or `$BENCHMARKS/manifest.json`.

## 11. Print a provenance envelope

A deterministic call omits `random_seed`:

```bash
uv run prw provenance \
  --algorithm-name demo \
  --algorithm-version 1 \
  --code-version "$CODE" \
  --parameter edge_erosion=0.25
```

Exit `0`. The object omits `random_seed`. `parameter_hash` starts with `sha256:`. `parameter_blob` is `{"edge_erosion":0.25}`. `model_hash`, `decoder_name`, and `decoder_version` are `absent`. `source_hashes` is `[]`. `code_version` equals `$CODE`.

Run the same command again. The second stdout matches the first, including `id`.

`--parameter` takes one `name=json` value. `edge_erosion=0.25` is a JSON number. `edge_erosion="0.25"` is a JSON string. `edge_erosion=quarter` exits `2` with an empty stdout and stderr `A parameter value is JSON.`

Add `--random-seed 7` when the algorithm used randomness. That envelope records `random_seed` `7`, and its stdout differs from the deterministic envelope.

## Exit codes

| Exit | Meaning |
| --- | --- |
| `0` | A result JSON object. |
| `1` | A completed failure record: `IntegrityFailure`, `UnsupportedMediaType`, `FailedEdgeChord`, `FailedPairwiseJoin`, or `FailedAssemblySearch`. |
| `2` | A usage error. Stdout is empty. Stderr is the message, with no traceback. |

## Further command

`prw agree` scores a segmented outline against a polygon you supply. Repeat `--reference X,Y` for each vertex. `--frame` must be the frame of that segmentation: `source_pixels`, or `fragment_local_mm` when you also pass the scale pair. The other flags match `segment`: the TIFF path, `--label`, `--foreground-threshold`, `--code-version`, and an optional `--expected` hash. The report is a new file under `$BENCHMARKS/outline_agreement/`. `labels.json` stays unchanged.

`generate` does not print a reference polygon. This guide does not supply coordinates. A polygon you pass is your reference for that report.

Run `uv run prw agree --help` for the flag list.

## 12. Review ranked joins in the window

Joins stay hypotheses. Rank 1 is the first row of the physical score sort. It is not a historical join and it is not the answer.

From the checkout, after the synthetic leaf in section 1 exists:

```bash
uv run prw-review \
  --image piece-a "$PIECE_A" \
  --image piece-b "$PIECE_B" \
  --foreground-threshold 1 \
  --code-version "$CODE" \
  --pixels-per-mm 10 \
  --uncertainty 0.1
```

Omit `--pixels-per-mm` and `--uncertainty` and the window lists the same top-N prefix in source pixels, the pixel rank `prw rank` prints without the scale pair:

```bash
uv run prw-review \
  --image piece-a "$PIECE_A" \
  --image piece-b "$PIECE_B" \
  --foreground-threshold 1 \
  --code-version "$CODE"
```

The rank frame is `source_pixels`, `length_unit` is `px`, and calibration is absent. No millimetre scale is supplied and none is invented in the record; the pose translation is in pixels. The sketch then draws the two outlines in the anchor fragment's source pixels, and its caption says calibration is absent. `--minimum-edge-length-mm` other than `0` without a measured scale is refused on the window status line, and so is one of `--pixels-per-mm` and `--uncertainty` without the other.

The window needs a display. It lists the same top-N prefix `prw rank` prints. The default is 10 of the 32 hypotheses on this pair. The heading says `Showing 10 of 32 hypotheses.` `--n` asks for another length. `--theme dark` switches the token-driven stylesheet to the dark palette; the default is `--theme light`. Both modes keep text contrast at 4.5:1 or better. The look itself is declared in `src/prw/ui` and documented in [UI style guide](UI_STYLE_GUIDE.md); `uv run python -m prw.ui.showcase --theme dark` opens the block gallery. The list labels every shown row `hypothesis`, including rank 1. Rank numbers are positions in the full order. With a measured scale the sketch draws the two outlines in fragment-local millimetres. It does not draw the TIFF. Reject, Keep as hypothesis, and Defer append a validation decision. The other hypotheses stay, including ones outside the prefix. Reject sets the status `rejected-via-ValidationDecision` and does not change the join's epistemic class. Keep and Defer do not change that class or the status.

`Load synthetic pair` writes a disposable leaf under a temporary directory outside the checkout and ranks the first and third sorted fragment files, the same pair as section 7. It does not read `benchmarks/labels.json`. The worked transcript is [Multi-fragment pool](pilot-multi-fragment-pool.md). The one-command generator for that leaf is [samples/fragmented-leaf](../samples/fragmented-leaf/README.md).

The rank call runs off the UI thread, one call at a time. Closing the window waits for that call. There is no cancellation. This window runs that rank on a Qt thread. [Q-ENG-06](OPEN_QUESTIONS.md#q-eng-06) is closed: P7 uses a worker process that calls the same use-case entry points as the CLI. This window does not start that process. The actor string is `local-operator`. It is not a role ([Q-PRD-01](OPEN_QUESTIONS.md#q-prd-01)). The window does not ask for a person's name, and it does not write a project directory.

`uv run prw-workbench` opens the dock-layout workbench window on the same synthetic pair with the same flags (`--image LABEL PATH`, `--pixels-per-mm` with `--uncertainty`, `--theme`, `--n`, `--executor`). `--executor thread` is the default and ranks on the Qt worker thread. `--executor process` ranks in a child process, `python -m prw.worker`, and the window decodes pixels itself. A cancel between stages keeps the partial rows on a cancelled run. A worker that does not stop within the grace period is a failed run whose parameter blob records `reason` `worker_terminated`. The default launch does not start that process. `--border-mount-treatment` accepts `not_above_frame_split` or `frame_mode_support`, the same segmentation parameter `prw rank` passes through. Omit the flag, or leave the Fragments dock field empty, and the threshold mask is unchanged. The parameter does not supply a scale. Instead of one review dialog it lays out docks around a central canvas, napari-style: a `Fragments` dock on the left with the pool and the rank parameters, a `Ranked joins` dock and an `Inspector` dock on the right. An `Assemblies` dock is registered on the right and hidden. The View menu lists it. A `Working reconstructions` dock is registered on the right and hidden too. The View menu lists it. A `Readings` dock is registered on the right and hidden too. The View menu lists it. For the fragment id in its Fragment field, each row shows the anchor, the line, the text, class `interpretation`, the producer, the text status, and a validation word when a decision exists. The heading says readings are unranked because no `htr` score is stored, and it says `Machine reading, interpretation, not validated. No accuracy claim on real manuscripts.` Record human reading appends a human reading. Mark graphemes unclear stores text status `unclear`. Accept reading, Reject reading, and Defer reading append a validation decision and leave the reading's class, producer, and text status in place. A correction is a new row. The earlier reading stays. Saving the selected assembly hypothesis appends a row labeled `Working reconstruction (hypothesis): NAME`. A rename appends another row. The earlier row stays. The ranked joins list stays on its dock. It asks for a measured scale, a page-size prior (not a historical page size), and N, then runs the `assemble` job off the UI thread. With `--executor process` that job is `assemble` in `python -m prw.worker`. The default launch still uses the Qt thread and does not start the process. The list is assembly hypotheses in the physical channel. Rank 1 is not the page. Selecting a row draws that hypothesis in `page_global_mm`, including the prior rectangles, the placed fragments, and the unplaced fragments and contained joins in the row detail. Accept assembly hypothesis, Reject assembly hypothesis, and Defer assembly hypothesis append a validation decision on the selected assembly. The assembly row is not rewritten and its class stays `hypothesis`. Accept writes nothing when a contained join's current status is `rejected` or `rejected-via-ValidationDecision`. The dock status line then says `Accepting this assembly is blocked because a contained join is rejected.` Reject contained join hypothesis appends reject on one contained join hypothesis and appends `contested` on every assembly in that search that lists the join. The list and the dock status line show `contested`. Those four buttons are on the Assemblies dock. Rank joins, Reject hypothesis, Keep as hypothesis, and Defer stay on the ranked joins dock with those labels. The View menu hides and shows each dock. The canvas draws the real decoded TIFF pixels of every pool fragment in a cell grid, not only outline polygons. `outlines`, `joins`, and `assemblies` are overlay layers; the inspector row for each layer toggles visibility and sets opacity and contrast. Left-drag pans, the wheel zooms at the cursor, and double-click, `0`, `H`, or `Home view` resets the view. `Edit placements` on the Assemblies dock is unchecked until the operator checks it. While it is checked, a left-drag that starts on a placed fragment writes a new human assembly hypothesis. That row has `supersedes_id`, `operator_id`, and `session_id`, producer `human`, and no run. The earlier assembly stays. Rank 1 is not the page. With the control unchecked, left-drag still pans. The painted scale bar names the rank frame's unit: millimetres when a measured scale exists, pixels when calibration is absent. The status bar names the frame, the length unit, and that every join is a hypothesis; rank 1 is never treated as a mate. Selecting a row poses the moved fragment's pixels, outline, and both edge chords onto the anchor fragment on the canvas. The default load (rank plus pixel decode) runs on one Qt thread, never on the UI thread. `--executor process` runs the rank in the worker and decodes pixels on a Qt thread. The window calls only the headless use cases through `prw.workbench`; it does not reimplement ranking. Keep, Reject, and Defer behave exactly as in `prw-review`. The File menu lists New project and Open project. The default launch has no project, and those actions do not change the docks, the Rank joins button, or Reject, Keep as hypothesis, and Defer. After a project is open, that rank and those decisions are written into it. View > Export opens the Export dialog. The default launch does not show that dialog. The dialog calls the same `prw.export` use case as `prw export`. It shows the dry-run list, the restriction note, the coverage, and the actor-omission default, then asks before writing. `Include actor strings` starts unchecked. Checking it shows `This bundle will include actor strings.` Export runs off the UI thread. `--executor process` runs worker job `export`. The review window does not export. A path inside a known sync folder shows the sync warning and is not refused. The project notice stays hidden until then. The review window does not open a project. One status label shows `local-operator` and this window's session id. Scholar, imaging operator, and benchmark operator are jobs, not stored roles. [Q-PRD-01](OPEN_QUESTIONS.md#q-prd-01) stays closed: there is no role field.

## 13. Recognize one line image

`recognize` reads one line image you already cut. It does not find lines on a page. It needs a local file named `medium.safetensors` and the `htr` group. The command does not download that file. Without the group it exits `2`, stdout is empty, and stderr tells you to run `uv sync --group htr`.

```bash
uv sync --group htr
uv run prw recognize \
  "$LINE" \
  --model /path/to/medium.safetensors \
  --label shelf-4 \
  --code-version "$CODE"
```

Exit `0`. `record` is `ReadingHypothesis`. `epistemic_class` is `interpretation`. `producer` is `machine`. Each grapheme's `text_status` is `ocr_inferred`. `text` is Unicode NFC. `script` is `Grek` and `language` is `grc` unless you pass other tags. `envelope.algorithm_name` is `greek_line_htr`. `envelope.algorithm_version` is `1`. `envelope.model_hash` starts with `sha256:` and is the digest of the local weight bytes. The envelope omits `random_seed`. The object has no score and no `correct_join`.

Pass `--script` or `--language` when the line is a nomen sacrum, an abbreviation, or mixed script. Those tags are stored. This command does not score them, and it does not score a Greek line either. It does not expand an abbreviation. The abbreviation policy is frozen in [Q-SCI-16](EVALUATION.md#q-sci-16), closed by [P5-03](../tasks/P5-03.md). [P5-04](../tasks/P5-04.md) reports the rate with `character-error`. The tag tokens that command leaves unscored are `nomen-sacrum`, `abbreviation`, and `mixed-script`.

A missing model path exits `2`. Stdout is empty. Stderr says the recognizer reads a local `medium.safetensors` and does not download weights. A file with another name is the same refusal.

## 14. Report character error

`character-error` writes a report under a benchmarks directory. It is unfrozen and is not a stable interface. The first number uses a frozen synthetic line fixture. The images are code-point slots, not handwriting. Ground truth is `kind: line` in `labels.json`. The command does not write a project database.

Use a second disposable directory so this fixture does not share the leaf's `labels.json`:

```bash
LINES="$DEMO/lines"
LINE_IMAGES="$LINES/images"
LINE_BENCHMARKS="$LINES/benchmarks"
uv run prw character-error \
  --generate-fixture \
  --benchmarks "$LINE_BENCHMARKS" \
  --images "$LINE_IMAGES" \
  --code-version "$CODE"
```

Exit `0`. `provenance.algorithm_name` is `synthetic_line_fixture`. The provenance object omits `random_seed`. Eight `line-*.tif` files, `$LINE_IMAGES/image_manifest.json`, `$LINE_BENCHMARKS/labels.json`, and `$LINE_BENCHMARKS/provenance.json` exist. `$LINE_BENCHMARKS/manifest.json` does not exist.

Score that fixture. This invocation does not pass `--model` and does not read weights:

```bash
uv run prw character-error \
  --benchmarks "$LINE_BENCHMARKS" \
  --images "$LINE_IMAGES" \
  --code-version "$CODE"
```

Exit `0`. `metric` is `character_error_rate`. `algorithm_name` is `synthetic_line_slots`. `algorithm_version` is `1`. `model_hash` is `absent`. `random_seed` is `absent`. `abbreviations_expanded` is false. `storage` is `nfc`. `claim` is `synthetic-fixture result`. `edit_distance` is `1`. `reference_length` is `22`. `character_error_rate` is `1` divided by `22`. `scored_line_count` is `5`. `unscored_line_count` is `3`. `line_list` has eight entries. The three unscored exclusions are `nomen-sacrum`, `abbreviation`, and `mixed-script`, and each of those has `character_error_rate` `absent`. `does_not_measure` is `Ancient Greek handwriting, scholarly acceptability, or the PP-OCRv6 medium model card`. `model_card_figures` is `citations only; not this synthetic-fixture result`. `limiting_questions` is `Q-SCI-06`, `Q-SCI-13`, and `Q-SCI-15`. `previous_report` is `absent` on the first report. The new file is `$LINE_BENCHMARKS/character_error/character-error-0001.json`. `labels.json` and the TIFF files stay byte-identical.

That quotient is the measurement for this fixture. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The PP-OCRv6 medium card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations. They are not compared with this figure.

`--model` scores `greek_line_htr` on the same images when the `htr` group is installed and the path is a local file named `medium.safetensors`. The command does not download that file. Without the file it exits `2`, stdout is empty, and stderr says the recognizer reads a local `medium.safetensors` and does not download weights. A result from `--model` is still a synthetic-fixture result.

A later report writes `character-error-0002.json` and leaves `character-error-0001.json` in place.

## 15. Score language

`language` writes a `language` score for one join or assembly the physical gate already admitted. It is unfrozen and is not a stable interface. It does not read an image, does not download weights, and does not write a project database. The score is `eligible_nfc_code_point_count`: the number of Unicode code points in the grapheme texts. It is not a probability. `model_hash` is `absent`. The envelope omits `random_seed`.

Pass one hypothesis with flags. `--source-hash` is a `sha256:` digest you already have. This example uses the digest of the bytes `synthetic-language-source`. The command does not open those bytes.

```bash
uv run prw language \
  --code-version "$CODE" \
  --recorded-at 2020-01-01T00:00:00Z \
  --source-hash sha256:4398e645c2b2c267bd45ffb7b311675733cad13046538fc0ee9e767ace05b51f \
  --hypothesis-id 00000000-0000-4000-8000-000000000001 \
  --hypothesis-type join \
  --physical-run-id 00000000-0000-4000-8000-000000000002 \
  --physical-outcome admitted \
  --script Grek \
  --language grc \
  --grapheme ab=ocr_inferred
```

Exit `0`. `record` is `LanguageScores`. `status` is `completed`. `envelope.algorithm_name` is `admitted_reading_language`. `envelope.algorithm_version` is `1`. `envelope.model_hash` is `absent`. The envelope has no `random_seed` key. `joins` has one object. Its `score.channel` is `language` and its `score.value` is `2`. `assemblies` is empty. `screening` has one object with `gate` `language` and `outcome` `admitted`. The same arguments print the same `run_id`.

`--physical-outcome excluded` keeps `joins` empty and sets `screening[0].outcome` to `excluded`. The object has no `JoinHypothesis`. Omitting `--grapheme` on an admitted hypothesis does the same: no score, and the outcome is `excluded`. Supplied letters are `--supplied-text`, `--supplied-label`, and `--supplied-treatment` together. One of those flags without the other two exits `2`. Stdout is empty.

`--input` reads the same fields from one JSON object. A path under `data/`, `scans/`, or `real_data/`, and a `.tif` path, are refused.

## 16. Check a path for a known sync folder

`sync-check` warns when a path is under a known cloud-sync folder. It does not refuse the path, it does not create a project, and it writes nothing. A missed or wrong result does not make the folder safe.

```bash
uv run prw sync-check "$DEMO"
```

Exit `0`. `record` is `SyncCheck`. `path` is the resolved path. When nothing matches, there is no `match` key and `message` is `No known sync folder detected. That does not make the folder safe.`

When the path is inside a known root, `match.provider` names it and `message` is `This folder is inside NAME. Unpublished images may upload. Choose another folder if that is not intended.` `match.root` is the resolved root. `match.reason` says which rule matched.

The check is best effort. On macOS it looks at `~/Library/Mobile Documents`, each directory in `~/Library/CloudStorage`, `~/Dropbox`, `~/OneDrive*`, `~/Google Drive`, and `~/Box`. On Windows it reads `OneDrive`, `OneDriveConsumer`, and `OneDriveCommercial`, and it looks at `~\Dropbox`, `~\iCloudDrive`, and `~\Google Drive`. On Linux it looks at `~/Dropbox`, `~/Nextcloud`, `~/ownCloud`, `~/OneDrive`, and `~/gdrive`. Dropbox's own `info.json` is read when it is present. `PRW_SYNC_ROOTS` adds more roots: absolute paths, or paths starting with `~`, separated by `:` (`;` on Windows). A Desktop or Documents folder that iCloud or OneDrive "Known Folder Move" syncs is detected on Windows, because that path sits under OneDrive, and is not detected reliably on macOS. A name that only resembles a root, such as `~/Dropboxes`, does not match.

## 17. Create a project directory

`project` writes a directory the operator chooses. `init` creates `manifest.json`, `records.sqlite`, and `originals/`. `info` reads the project id and schema version. `verify` checks the manifest, the schema, and the bytes under `originals/`. `info --decisions` also prints stored join ids and validation decisions. `restriction` prints the current restriction note, or states that no restriction note is stored. `restriction --note TEXT` appends one row. An empty `--note` is refused. Clearing a note is out of scope. The note does not block export. `rank --project` is the rank command that opens a project. The review window stays in memory. The workbench default launch has no project.

```bash
uv run prw project init "$DEMO/project"
uv run prw project verify "$DEMO/project"
```

Exit `0` for both. `init` has `record` `ProjectInit` and `schema_version` `4`. `verify` has `record` `ProjectVerify`, `ok` true, and `problems` an empty array. `manifest.json` and `records.sqlite` exist. `originals/` exists and is empty until an original is stored. Opening a project whose `schema_version` is `1` runs `migrate_1_to_2`, `migrate_2_to_3`, and `migrate_3_to_4` and rewrites the manifest to `4`. Opening a project whose `schema_version` is `2` runs `migrate_2_to_3` and `migrate_3_to_4` and rewrites the manifest to `4`. Opening a project whose `schema_version` is `3` runs `migrate_3_to_4` and rewrites the manifest to `4`. Earlier rows stay.

```bash
uv run prw project restriction "$DEMO/project"
uv run prw project restriction "$DEMO/project" --note "Museum loan. Do not circulate."
```

The first command exits `0`. `record` is `ProjectRestriction`. `stored` is false. `message` is `No restriction note is stored.` The second command exits `0`, appends one row, and prints that note. A later `restriction` without `--note` prints the latest row. An empty `--note` exits `2`.

stderr is the sync-folder check. When nothing matches, the line is `No known sync folder detected. That does not make the folder safe.` When the path is inside a known root, the line is `This folder is inside NAME. Unpublished images may upload. Choose another folder if that is not intended.` The command still exits `0`. It does not refuse.

`--export-dir` and `--model-cache` run the same check on those paths. They do not create the paths, an export, or a model cache. Omit them and only the project path is checked.

`info` prints `record` `ProjectInfo` and `table_count` `28`. Opening a directory that is not a project exits `2`.

## 18. Model weights

`recognize`, `character-error`, and `language` still do not download weights. [ADR-0019](adr/0019-htr-weight-fetch.md) approves one user-initiated HTTPS GET. `prw model fetch` is that GET. Nothing else on the network is approved. The GET is never implicit, and it does not run in CI or in tests. The request carries no project data. Weights stay out of Git.

The pinned file is `medium.safetensors` (PP-OCRv6 medium, Zenodo record 21788410, Apache-2.0, 63.8 MB). The URL is `https://zenodo.org/records/21788410/files/medium.safetensors?download=1`. The SHA-256 pin is `15313b51ace64cbfa81f8f6ef25ad64f04e5a6fb7f7823e67b107527bc081ac9`. The Zenodo MD5 is `e3411a453ce3b9e9efae3f8631d85762`. A file whose digest differs is not the pinned model. The MD5 is not a provenance `model_hash`.

`status` reads the cache and does not fetch. `--cache` overrides `PRW_MODEL_CACHE`. Omit both and the directory is `$XDG_DATA_HOME/parchment-workbench/models`, or `~/.local/share/parchment-workbench/models` when `XDG_DATA_HOME` is unset, on Linux; `~/Library/Application Support/parchment-workbench/models` on macOS; `%LOCALAPPDATA%\parchment-workbench\models` on Windows. A cache inside a known sync folder prints the sync warning and is not refused.

```bash
uv run prw model status --cache "$DEMO/model-cache"
uv run prw model fetch \
  --cache "$DEMO/model-cache" \
  --code-version "$CODE"
```

`status` exits `0`. `record` is `ModelCacheStatus`. An empty cache has `present` false, `pinned` false, and `label` `absent`. `fetch` is the GET. `--code-version` is required. `--cache` is optional. Exit `0` writes a read-only `medium.safetensors` and `fetch.json`. `record` is `ModelFetch`. `label` is `pinned model`. `envelope.algorithm_name` is `pinned_model_fetch`. `envelope.algorithm_version` is `1`. `envelope.model_hash` is `sha256:` plus the pin. The envelope omits `random_seed`. A mismatch, a short file, a redirect off `zenodo.org`, or an interrupted download leaves no usable cache file and exits `2`.

Line detection uses the segmenter bundled with locked Kraken 7.1.1. That choice adds no second download.

## 19. Record a validation decision

`decide` appends `accept`, `reject`, or `defer` on one hypothesis id already stored in a project. A schema version 1, 2, or 3 project is migrated to schema version 4 when opened. The actor is `local-operator`. The hypothesis row is not rewritten. Its epistemic class stays what it was. Accepting a reading does not change that class or a grapheme's text status. Every join stays a hypothesis. Rank 1 is not a mate.

```bash
uv run prw decide \
  --project "$DEMO/project" \
  --target "$JOIN_ID" \
  --decision reject
```

Exit `0`. `record` is `ValidationDecision`. `banner` is `Every join is a hypothesis. Rank 1 is not a mate.` `actor` is `local-operator`. `epistemic_class` for a join or an assembly is `hypothesis`. `decision` is the word you passed. `status_events` lists only the events this call appended.

Rejecting a join appends `rejected-via-ValidationDecision` on that join. It also appends `contested` on every stored assembly whose `join_ids` contain that join. The assembly row stays in place. Accepting an assembly exits `2` when any contained join's current status is `rejected` or `rejected-via-ValidationDecision`. Stdout is empty. Stderr says `Accepting this assembly is blocked because a contained join is rejected.` No decision row is written. Accept and defer append the decision and no status event.

`prw rank --project` stores the joins `decide` can target. An assembly is included when an `assembly_hypothesis` row is already in the project. `--comment` stores a note. Omit it and the decision has no `comment` field. A target that is not a UUID exits `2`.

## 20. Record a human reading

`readings add` appends one human reading and its graphemes. The epistemic class is `interpretation`. The producer is `human`. There is no run and no envelope. The operator is `local-operator`. Each grapheme's text status is `human_read` or `unclear`. Stored text is Unicode NFC. Accents stay. Final sigma stays final sigma. `missing` is not a text status. `human_validated` is not a text status. Supplied text is not stored by this command. A second reading that corrects the first uses `--supersedes` and is a new row. The earlier row stays. Readings are unranked: no `htr` score is stored.

```bash
uv run prw readings add \
  --project "$DEMO/project" \
  --anchor 00000000-0000-4000-8000-000000000010 \
  --script Grek \
  --language grc \
  --session-id session-1 \
  --frame-id 00000000-0000-4000-8000-000000000011 \
  --ink-region "0,0;1,0;1,1" \
  --grapheme "α=human_read" \
  --grapheme "β=unclear" \
  --recorded-at 2026-12-17T12:00:00Z
```

Exit `0`. `record` is `ReadingHypothesis`. `banner` is `Machine reading, interpretation, not validated. No accuracy claim on real manuscripts.` `ranking` is ``unranked: no `htr` score``. `producer` is `human`. `epistemic_class` is `interpretation`. `operator_id` is `local-operator`. The object has no `run_id` and no score. `line` contains `class interpretation`, `producer human`, and `text status human_read unclear`. Each grapheme and the reading get a `proposed` status event. The actor is `local-operator`.

```bash
uv run prw readings list --project "$DEMO/project"
```

Exit `0`. `record` is `ReadingList`. `readings` lists every stored reading, machine or human. A row keeps its class, producer, and text status. `prw decide --decision accept` on that reading id appends a validation decision and does not rewrite the reading. The next list adds `validation accept` beside the text status. The grapheme text status stays what it was.

`--anchor` that is not a UUID exits `2`. A grapheme status of `missing`, `ocr_inferred`, `htr_inferred`, or `human_validated` exits `2` and writes no row. Repeating the same human reading exits `2`. Stderr says the reading is inserted once.

## 21. Recognize supplied lines

`recognize-lines` crops each line you supply from a source image, writes that crop as a new derivative, and runs `greek_line_htr` version 1 on the derivative. The source file is not modified. The command does not detect lines and does not download weights. A measured `pixels_per_mm` and its `uncertainty` place the line in `fragment_local_mm`. There is no claimed-ppi flag on this command. 400 ppi is not a calibration.

The geometry file lists lines in `source_pixels`. Each line has a `baseline` and a `region` and nothing else. A result is an interpretation. The line producer is `human`. The reading producer is `machine`. Each grapheme's `text_status` is `ocr_inferred`. The reading cites the line. The banner is `Machine reading, interpretation, not validated. No accuracy claim on real manuscripts.` Readings are ``unranked: no `htr` score``. The object has no score. `model_label` is `pinned model` only when the weight file is the pinned PP-OCRv6 medium file, and `not the pinned model` otherwise. The envelope algorithm is `greek_line_htr` version `1`. `random_seed` is omitted. `derivatives` record the source hash, the crop parameter hash, and the output hash. A derivative is not a source.

```bash
uv run prw recognize-lines "$DEMO/images/fragment-000.tif" \
  --model "$DEMO/model-cache/medium.safetensors" \
  --geometry "$DEMO/lines.json" \
  --derivative-dir "$DEMO/derivatives" \
  --label shelf-4 \
  --code-version "$CODE" \
  --foreground-threshold 1 \
  --pixels-per-mm 10 \
  --uncertainty 0.1 \
  --operator-id local-operator \
  --session-id session-1
```

Exit `0` when the `htr` group is installed and `--model` is a local `medium.safetensors`. Without that file the command exits `2`, stdout is empty, and stderr says the recognizer reads a local `medium.safetensors` and does not download weights. Without the `htr` group it exits `2` and names `uv sync --group htr`. This command does not fetch the file.

The workbench Readings dock, hidden until the View menu shows it, can draw those lines. Draw lines is off until the operator checks it. A click on a fragment with a measured scale adds a vertex in `fragment_local_mm`. Finish line stores that stroke. Recognize lines crops it with the same line reader as `recognize-lines` and appends a machine reading. The line stays an interpretation with producer `human`. The reading stays an interpretation with producer `machine` and text status `ocr_inferred`. The dock says `Machine reading, interpretation, not validated. No accuracy claim on real manuscripts.` Rank joins, Reject hypothesis, Keep as hypothesis, and Defer stay on the joins dock. Download model asks first. Declining leaves the cache unchanged. The download does not run on launch, in tests, or in CI. Recognition and a confirmed download run off the Qt UI thread. Cancel recognition stops between lines.

## 22. Detect text lines

`detect-lines` writes a synthetic page and one fragment, then scores region intersection-over-union. It is unfrozen and is not a stable interface. The images are drawn strokes, not a manuscript. Ground truth is `kind: line_geometry` in `labels.json`, in `fragment_local_mm`. The command does not write a project database, does not download a segmenter, and does not call HTR.

The page is 40 mm by 24 mm at 4 pixels per millimetre. The uncertainty paired with that scale is 0.25. Three horizontal strokes are 1.5 mm wide. Each baseline has two vertices and each region has four. Those quantities are the synthetic geometry for this fixture.

Use a second disposable directory so this fixture does not share the leaf's `labels.json`:

```bash
LINES="$DEMO/line-geometry"
LINE_IMAGES="$LINES/images"
LINE_BENCHMARKS="$LINES/benchmarks"
uv run prw detect-lines \
  --generate-fixture \
  --benchmarks "$LINE_BENCHMARKS" \
  --images "$LINE_IMAGES" \
  --code-version "$CODE"
```

Exit `0`. `provenance.algorithm_name` is `synthetic_line_geometry`. The provenance object omits `random_seed`. `$LINE_IMAGES/page.tif`, `$LINE_IMAGES/fragment.tif`, `$LINE_IMAGES/image_manifest.json`, `$LINE_IMAGES/fragment_outline.json`, `$LINE_BENCHMARKS/labels.json`, and `$LINE_BENCHMARKS/provenance.json` exist. `$LINE_BENCHMARKS/manifest.json` does not exist.

Score that fragment. This invocation needs the `htr` group. It reads `blla.mlmodel` from the installed Kraken 7.1.1 wheel and does not download it:

```bash
uv run prw detect-lines \
  --benchmarks "$LINE_BENCHMARKS" \
  --images "$LINE_IMAGES" \
  --code-version "$CODE"
```

Exit `0` when Kraken 7.1.1 is installed. `metric` is `region_intersection_over_union`. `algorithm_name` is `bundled_kraken_segmenter`. `algorithm_version` is `1`. `frame` is `fragment_local_mm`. `model_hash` starts with `sha256:` and is the digest of `blla.mlmodel`. `random_seed` is `absent`. `claim` is `synthetic-fixture result`. `pass_threshold` is `absent`. `htr_called` is false. `limiting_questions` is `Q-SCI-15`. `previous_report` is `absent` on the first report. `reference_regions` has three entries. The new file is `$LINE_BENCHMARKS/line_detection/line-detection-0001.json`. `labels.json` and the TIFF files stay byte-identical.

That intersection-over-union is a synthetic-fixture result. It does not measure accuracy on a real manuscript. Without the `htr` group the score exits `2`, stdout is empty, and stderr names `uv sync --group htr`. A second `--generate-fixture` into the same directories exits `2`.

The workbench does not gain a dock or a default-on control for this command. Rank joins, Reject hypothesis, Keep as hypothesis, and Defer stay on the joins dock. Draw lines and Recognize lines stay the human-line path.

## 23. Report language-score quality

`language-quality` writes the language-score quality report. It is unfrozen and is not a stable interface. The metric is the fraction of evaluation items on which the `language` channel ranks a known reading above a stated alternative. The command writes no character error rate, no edit distance, and no perplexity. `eligible_nfc_code_point_count` is the language score. It is not this fraction. The claim is `synthetic-fixture result`. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript.

The fixture is `synthetic_language_quality` version `1`. The known reading is `λογος`. The stated alternative is `λογο`. Ground truth is `kind: language_reading_pair` in `labels.json`. The generator writes no TIFF. The language scorer reads `language_request.json` and does not open `labels.json`. The report writer reads `labels.json` after scoring.

Use a second disposable directory so this fixture does not share the leaf's `labels.json`:

```bash
QUALITY="$DEMO/language-quality"
QUALITY_BENCHMARKS="$QUALITY/benchmarks"
uv run prw language-quality \
  --generate-fixture \
  --benchmarks "$QUALITY_BENCHMARKS" \
  --code-version "$CODE"
```

Exit `0`. `provenance.algorithm_name` is `synthetic_language_quality`. `provenance.algorithm_version` is `1`. `provenance.model_hash` is `absent`. Decoder name and version are `absent`. The provenance object omits `random_seed`. `$QUALITY_BENCHMARKS/labels.json`, `$QUALITY_BENCHMARKS/provenance.json`, `$QUALITY_BENCHMARKS/language_request.json`, and `$QUALITY_BENCHMARKS/source.txt` exist. `$QUALITY_BENCHMARKS/manifest.json` does not exist. No TIFF is written.

Score that fixture:

```bash
uv run prw language-quality \
  --benchmarks "$QUALITY_BENCHMARKS" \
  --code-version "$CODE"
```

Exit `0`. `metric` is `language_score_quality`. `algorithm_name` is `admitted_reading_language`. `algorithm_version` is `1`. `model_hash` is `absent`. `random_seed` is `absent`. `claim` is `synthetic-fixture result`. `evaluation_item_count` is `1`. `success_count` is `1`. `language_score_quality` is `1`. The known-reading join scores `5`. The alternative join scores `4`. A tie would count as a miss. `does_not_measure` names character error rate and perplexity. `limiting_questions` is `Q-SCI-15`. `previous_report` is `absent` on the first report. The new file is `$QUALITY_BENCHMARKS/language_quality/language-quality-0001.json`. `labels.json` and `provenance.json` stay byte-identical.

A later report writes `language-quality-0002.json` and leaves `language-quality-0001.json` in place. A second `--generate-fixture` into the same directory exits `2`.

## 24. Print the declared weighted sum

`declared-sum` prints the fused sort of the `physical` and `language` channels. It is unfrozen and is not a stable interface. Algorithm `declared_weighted_sum` version `1` uses `weight_physical` `1.0` and `weight_language` `0.25`. The blob omits `htr`. The fused value is a presentation sort key. The join row keeps its stored `physical` score. `prw rank` stays on the physical channel.

A hypothesis enters the fused list only when it has both scores. Write a JSON request:

```bash
SUM="$DEMO/declared-sum"
mkdir -p "$SUM"
cat > "$SUM/fused.json" <<'EOF'
{"hypotheses":[{"hypothesis_id":"00000000-0000-4000-8000-000000000011","language_score":5,"physical_score":0.0},{"hypothesis_id":"00000000-0000-4000-8000-000000000012","language_score":4,"physical_score":0.0},{"hypothesis_id":"00000000-0000-4000-8000-000000000013","physical_score":-0.4}],"hypothesis_type":"join","run_id":"00000000-0000-4000-8000-000000000002","source_hashes":["sha256:4398e645c2b2c267bd45ffb7b311675733cad13046538fc0ee9e767ace05b51f"]}
EOF
uv run prw declared-sum \
  --input "$SUM/fused.json" \
  --code-version "$CODE" \
  --recorded-at 2020-01-01T00:00:00Z
```

Exit `0`. `record` is `declared_weighted_sum`. `l_max` is `5`. `joins` has two rows. The known-reading id ranks first. The join that has only a physical score is absent. `envelope.algorithm_name` is `declared_weighted_sum`. `envelope.algorithm_version` is `1`. The envelope omits `random_seed`. The parameter blob records `weight_physical` `1.0` and `weight_language` `0.25`. It omits `htr`.

Write the frozen-fixture comparison after the language-quality fixture and a ragged leaf exist:

```bash
RAGGED="$DEMO/ragged"
uv run prw generate \
  --benchmarks "$RAGGED/benchmarks" \
  --images "$RAGGED/images" \
  --missing-fragment-percentage 0 \
  --edge-erosion 0.15 \
  --rotation 0.3 \
  --lighting-variation 0.25 \
  --random-seed 3 \
  --code-version "$CODE"
uv run prw declared-sum \
  --benchmarks "$QUALITY_BENCHMARKS" \
  --ragged-benchmarks "$RAGGED/benchmarks" \
  --code-version "$CODE"
```

Exit `0`. `metric` is `declared_weighted_sum_order`. `weight_physical` is `1.0`. `weight_language` is `0.25`. `comparison_physical_score` is `0.0`. `l_max` is `5`. `fused_order` lists the known-reading join, then the alternative. `rank_joins_channel` is `physical`. `claim` is `synthetic-fixture result`. `previous_report` is `absent` on the first report. The new file is `$QUALITY_BENCHMARKS/declared_sum/declared-sum-0001.json`. Both `labels.json` files stay byte-identical.

Rank joins, Reject hypothesis, Keep as hypothesis, and Defer stay on the joins dock.

## 25. Export a metadata-only or audit bundle

`export` writes a directory bundle from an existing project. It is unfrozen and is not a stable interface. `--project` and `--out DIR` are required. The default `--type` is `metadata-only`. That bundle is labeled `non-auditable` and writes no `sources/`. `--type audit` copies master bytes from `originals/` into `sources/`, named by the lowercase SHA-256 hex digest, and records those hashes. There is no rendered composite and no operator choice between masters and composites. If a cited original is missing or fails its checksum, audit export exits `2` and writes nothing. It does not fall back to metadata-only. `--coverage all` is the default and keeps every hypothesis. A top-N cut requires `--coverage top-n`, `--hypothesis-type`, `--channel`, and `--top-n`. The cut applies to that type and channel. Other hypothesis types stay complete. There is no cross-type total order. Actor strings are omitted unless `--include-actor-strings` is set. `--dry-run` lists every file, byte count, and hash, prints the restriction note, the coverage, and the actor-string statement, and writes nothing. A write prints that same list, then writes. A non-empty destination is refused. A sync-folder warning on `DIR` does not refuse. The command does not write into the project's `exports/` unless that path is named. Empty `gap_region.jsonl` and `scholarly_restoration.jsonl` files are written, and the manifest records those row counts. `editorial_convention` is `leiden`. No Leiden marker text is filled while the restoration table is empty. Exported join rows keep epistemic class `hypothesis`. Exported grapheme rows keep epistemic class and text status. Validation decisions stay separate records. Every join is a hypothesis. Rank 1 is not a mate. The bundle is not a claim that a join or a reading is historically correct.

```bash
uv run prw export \
  --project "$DEMO/project" \
  --out "$DEMO/bundle" \
  --dry-run
uv run prw export \
  --project "$DEMO/project" \
  --out "$DEMO/bundle"
uv run prw export \
  --project "$DEMO/project" \
  --out "$DEMO/audit-bundle" \
  --type audit
```

The dry run exits `0`. `record` is `Export`. `dry_run` is true. `written` is false. `label` is `non-auditable`. `actor_strings` is `omitted`. `$DEMO/bundle` does not exist. The write exits `0`. `written` is true. `$DEMO/bundle/bundle_manifest.json`, `$DEMO/bundle/README`, `$DEMO/bundle/records/`, and `$DEMO/bundle/runs/` exist. `$DEMO/bundle/sources` does not exist. `records/source_image.jsonl` records each stored `content_hash`. A stored working reconstruction is listed as `Working reconstruction (hypothesis): NAME` with the cited assembly's current status. The audit write exits `0`. `export_type` is `audit`. `$DEMO/audit-bundle/sources/` holds one file per master in `originals/`, named by the lowercase SHA-256 hex digest. Each listed hash matches those bytes.

The workbench Export dialog writes the same bundle. Open a project, choose View > Export, list the files, then confirm the write. The default launch does not open that dialog.

## 26. Verify a written bundle

`export-verify` reads a written bundle and recomputes every hash recorded in `bundle_manifest.json`. It is unfrozen and is not a stable interface. The manifest does not hash itself. A matching bundle exits `0`. A hash mismatch, a byte-count mismatch, a missing listed file, or an unlisted file exits `1` and names the file. A missing bundle or an unreadable manifest exits `2`. Metadata-only source hashes stay recorded. They are not recomputed from bytes, because those bytes are omitted and the bundle stays labeled non-auditable. An audit bundle's `sources/` hashes are recomputed from the copied master bytes. Every join is a hypothesis. Rank 1 is not a mate. A matching hash is not a claim that a join or a reading is historically correct.

```bash
uv run prw export-verify "$DEMO/bundle"
uv run prw export-verify "$DEMO/audit-bundle"
```

Each command exits `0`. `record` is `ExportVerify`. `ok` is true. `problems` is empty. `label` is `non-auditable` for the metadata-only bundle and `audit` for the audit bundle. Each listed file's recomputed `sha256` matches the hash recorded in `bundle_manifest.json`.

## 27. Split a multi-fragment sheet scan

`segment` fails a raster that holds several pieces with `multiple_components`. `split-sheet` is the path for that raster. It thresholds with an explicit polarity, finds every 4-connected component at or above a minimum area, and writes one outline per piece in the sheet's `source_pixels` frame. The algorithm is `sheet_split` version `1`. It is unfrozen and is not a stable interface.

```bash
uv run prw split-sheet "$SHEET" \
  --foreground-threshold 128 \
  --foreground light \
  --min-area-px 100 \
  --code-version "$CODE" \
  --out-dir "$DEMO/crops" \
  --project "$DEMO/project"
```

Exit `0`. `record` is `SheetSplit`. `fragment_count` counts the kept pieces. `group_scan` is true. Each entry of `fragments` carries a deterministic `label` (`<file stem>-NNNN` in scan order), `bounds_px`, `area_px`, `polygon`, `epistemic_class` `interpretation`, and `producer` `machine`. The envelope records the source hash, the full parameter blob with `opencv_version`, and the decoder. `--foreground light` (the default) marks samples at or above the threshold, the `segment` convention; `--foreground dark` marks samples below it, for dark pieces on a light background. Components below `--min-area-px` and degenerate contours are excluded and counted in `excluded_below_min_area` and `excluded_degenerate`. A split that keeps no component exits `1` with `record` `FailedSheetSplit`.

`--out-dir` writes one PNG crop per piece plus `manifest.json`, with exclusive creates. Dark-polarity crops are inverted so the piece is bright, and the manifest records `crops_normalized_to_bright_foreground` and `suggested_rank_foreground_threshold`, plus the full envelope fields of the split run. `--project` writes the run, outlines, fragments, and one `source_image` row whose `group_scan` is true when the split keeps more than one fragment; its required `fragment_id` cites the first kept fragment as a documented placeholder, because schema version 4 has no capture-to-fragments link. [Q-PRD-04](OPEN_QUESTIONS.md#q-prd-04) stays open.

The crops pipe into bounded ranking through the manifest labels:

```bash
uv run prw rank \
  --image sheet-0001 "$DEMO/crops/sheet-0001.png" \
  --image sheet-0002 "$DEMO/crops/sheet-0002.png" \
  --foreground-threshold 128 \
  --code-version "$CODE" \
  --max-candidates-per-pair 4 \
  --project "$DEMO/project"
```

Use the manifest's `suggested_rank_foreground_threshold` for this flag. A crop of a piece with enclosed background can fail re-segmentation with `hole`; `--skip-failed-mask` skips it and reports it. Every join stays a hypothesis.

Ranking the crops re-segments each bounding box, and a crop that contains a small speck fails with `multiple_components` because the single-fragment segmenter has no minimum-area filter. `rank --sheet` avoids that path entirely: it splits the sheet in memory with the same parameters and traces each kept outer contour directly, so every kept piece is ranked.

```bash
uv run prw rank --sheet "$SHEET" \
  --foreground-threshold 128 \
  --foreground light \
  --min-area-px 100 \
  --code-version "$CODE" \
  --max-candidates-per-pair 4 \
  --project "$DEMO/project"
```

Exit `0`. `record` is `physical_join_order` with `length_unit` `px` and `frame` `source_pixels`. No `SkippedFragment` record exists on this path. With `--project`, the split, its `group_scan` source row, and the rank are written into the project; stored fragment rows keep the split's `detected` status, and `split-sheet --project` plus `rank --sheet --project` write identical content-derived rows in either order (status events append). The admission rule is [ADR-0028](adr/0028-rank-sheet-admission.md). Scale flags, `--outline`, `--skip-failed-mask`, and segmentation treatment flags are refused with `--sheet` (exit `2`); `--expected` applies only to `--sheet`. A sheet that keeps one fragment completes with `hypothesis_count` `0`; a sheet that keeps none exits `1` with `record` `FailedSheetSplit`.

## What this build leaves for later

P7's official exit criteria are met. P6 is Done. P8's official exit criteria are met. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript.

[Roadmap](ROADMAP.md) still leaves this work:

- `recognize` stores a machine reading and does not score it. `language` scores graphemes you already have. It does not detect lines. `language-quality` reports the synthetic-fixture fraction in [EVALUATION.md](EVALUATION.md). That fraction is not character error rate. `character-error` reports the synthetic-fixture rate under the frozen abbreviation policy. That rate is not a handwriting measurement and it is not the language-score quality metric. `detect-lines` scores region intersection-over-union on a synthetic page. That score is not an accuracy claim on a real manuscript.
- The readings dock draws lines the operator supplies. It does not detect lines. `detect-lines` is headless. The review window shows ranked joins only. The workbench can rank in a worker process with `--executor process`. The default launch still uses the Qt thread.
- Scholarly restoration authoring. Supplied text stays on a scholarly restoration. `prw readings` does not write one. Metadata-only export records `editorial_convention` `leiden` and fills no marker text while that table is empty.
- `prw model status` and `prw model fetch` are the weight cache. The workbench does not fetch on launch. Passing `--export-dir` or `--model-cache` to `project` only runs the sync-folder check.

Human outline correction is a stored record in [ADR-0013](adr/0013-human-outline-correction.md). This CLI has no command that writes one. Validation decisions are specified in the [product requirements](PRD.md). `prw rank --project --decision RANK=accept|reject|defer` records one on a join in that rank. `prw decide` records one on a stored hypothesis id and applies the assembly rules in section 19.

## When you are done

Remove the disposable directory:

```bash
rm -rf "$DEMO"
```

Design documents, in the order the repository lists them, start at the [README](../README.md#reading-order).
