# Parchment workbench verification map

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is not started.

This directory is the maintained source for verifying the user-facing behavior of the parchment-workbench CLI and the review window. Read this index before driving the app, then use the matching feature file as the recipe.

## Baseline preconditions

- The checkout root is the parchment-reconstruction repository, and `uv` is on `PATH`.
- Launch with `uv run python .cursor/skills/verify-prw/verify_prw.py launch`.
- Require the line `prw-verify ready <run-id>` before exporting variables or driving a feature.
- The instance is `$TMPDIR/prw-verify/<run-id>/`. It is outside the checkout. Its seed is one synthetic leaf: missing-fragment percentage `0`, edge erosion `0`, rotation `0`, lighting variation `0`, random seed `3`, and `code-version` equal to `git rev-parse HEAD` at launch.
- Export doctor fields with `eval "$(uv run python .cursor/skills/verify-prw/verify_prw.py exports --run RUN_ID)"`.
- Run `doctor --run "$RUN_ID"` and require `prw-verify doctor ok`, version `0.0.0`, and a `commands` line of `agree,assemble,assembly-rank,character-error,decide,declared-sum,detect-lines,edge,export,export-verify,frame,generate,join-presence,language,language-quality,model,placement-error,project,provenance,rank,readings,recall,recognize,recognize-lines,segment,sync-check,verify`.
- Drive only the instance this launch created. A second run id is a second instance. The same run id refuses a concurrent drive.
- There is no port and no account. The seeded instance is not a project database. The project-store feature creates one under scratch. Do not open `data/`, `scans/`, `real_data/`, or a TIFF inside the checkout.
- `prw-review` and `prw-workbench` are separate console scripts. They are not names on the `commands` line. The review-window and workbench-window features drive them. `--program` defaults to `prw`.
- Every name on the `commands` line has a feature file. `--claimed-ppi` and `--enclosed-background-treatment fill_without_4_interior` are covered on the USAGE paths in the segment, rank, recall, and assembly features. `--border-mount-treatment not_above_frame_split` is covered on the segment and rank features. Drive the feature file. Do not report a command as verified through a different command.

## Driving conventions

- Start every recipe from the seeded baseline unless its preconditions say otherwise.
- Treat every flag as literal. Substitute only the exported doctor variables, and keep those substitutions quoted.
- Run the CLI through `verify_prw.py run`. The helper exits with the CLI status. A non-zero status is the observation when the recipe says so.
- Parse stdout as one JSON object. Assert fields. A missing key is an assertion about the parsed object.
- A journey that writes a second leaf uses `$SCRATCH` and leaves `$IMAGES` and `$BENCHMARKS` in place.
- Restore nothing by editing the seed. Cleanup removes the instance. Do not remove proof artifacts during cleanup.

## Proof and skip reporting

- Capture the command, stdout, stderr, and exit code for each step.
- A checksum or ranking proof includes a second view of the bytes or of the label file the command must leave unchanged.
- Record the feature id and entry point. `meta.txt` stores both.
- Report an unreachable path with the attempted command and the unmet precondition.
- Do not report a skipped entry point as verified through a different command.

## Feature entry contract

Each feature file starts with an H1 title, the status line, the phase line, and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with verify-prw` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, stable handles, required state, commands, and observable proof.

## Features

- [Verify a source image](./verify-source.md) covers a matching checksum, a mismatch, a non-TIFF, and a missing path.
- [Generate a synthetic leaf](./generate-fixtures.md) covers writing a leaf, repeating it, and refusing a project-directory destination.
- [Segment a fragment](./segment-outline.md) covers a pixel outline, a millimetre outline, `--claimed-ppi`, `--enclosed-background-treatment fill_without_4_interior`, `--border-mount-treatment not_above_frame_split`, a checksum failure, and a missing path.
- [Segment a lossless master](./segment-lossless-master.md) covers a non-fixture TIFF outline, a rank of two such files, and unchanged bytes.
- [Name a millimetre frame](./frame-polygon.md) covers the centroid origin of a caller square.
- [Trace chord edges](./edge-chords.md) covers millimetre chords and a missing scale.
- [Rank joins](./rank-joins.md) covers physical order, the top-N print, `--n`, a missing scale, `--claimed-ppi`, `--border-mount-treatment not_above_frame_split`, a BenchmarkLabel path, two copies of one raster, and a missing image.
- [Store a rank](./rank-project.md) covers `prw rank --project`, the same join ids without that flag, validation decisions read back by `prw project info --decisions`, and `prw project verify`.
- [Record a validation decision](./decide.md) covers `prw decide` on a join stored by `prw rank --project`.
- [Record a human reading](./readings.md) covers `prw readings add` and `prw readings list`, then `prw decide` accept on that reading.
- [Write join recall](./recall-joins.md) covers the sorted-id pair, the doctor-exported pair, and a rejected `--claimed-ppi`.
- [Score an outline](./agree-outline.md) covers a caller polygon and a refused BenchmarkLabel path.
- [Search assemblies](./assemble-search.md) covers a kept pair, a missing N, a missing page rectangle, and a rejected `--claimed-ppi`.
- [Rank assemblies](./assembly-rank.md) covers physical assembly order and a rejected `--claimed-ppi`.
- [Write placement error](./placement-error.md) covers the first placement-error report and a rejected `--claimed-ppi`.
- [Write join presence](./join-presence.md) covers the first end-to-end join-presence report and a rejected `--claimed-ppi`.
- [Create a project](./project-store.md) covers a clean init and verify, a Dropbox warning for the project, an export directory, and a model cache, and the restriction note read and append. It does not create the extra paths.
- [Export a metadata-only or audit bundle](./export.md) covers `prw export --dry-run`, a metadata-only write labeled non-auditable, and an audit write with master bytes.
- [Verify a written bundle](./export-verify.md) covers `prw export-verify` on a matching metadata-only bundle, a matching audit bundle, and a hash mismatch that names the file.
- [Record provenance](./provenance-envelope.md) covers a deterministic envelope, a seeded envelope, and a rejected parameter.
- [Recognize a line](./recognize-line.md) covers a missing weight path and a missing htr group. It does not download weights.
- [Report character error](./character-error.md) covers the frozen synthetic line fixture, the first character-error report, and a missing weight path. It does not download weights.
- [Detect text lines](./detect-lines.md) covers the synthetic page-of-lines fixture and the first region intersection-over-union report. It does not download a segmenter and it does not call HTR.
- [Fetch model weights](./model-fetch.md) covers `prw model status` on an empty cache. It does not run `prw model fetch` and it does not download weights.
- [Score language](./language-score.md) covers an admitted count, a repeated run, a physical exclusion, a hypothesis with no grapheme, and supplied letters that lack a treatment.
- [Report language-score quality](./language-quality.md) covers the frozen synthetic reading pair and the first language-score quality report. The claim is a synthetic-fixture result.
- [Print the declared weighted sum](./declared-sum.md) covers the fused sort of physical and language scores and the first frozen-fixture comparison. Rank joins stays on the physical channel.
- [Check a sync folder](./sync-check.md) covers a synthetic Dropbox path and a path under no known root. It warns and does not refuse.
- [Review ranked joins](./review-window.md) covers help, an offscreen list of hypotheses, the pixel-space (unscaled) list when no scale is supplied, Load synthetic pair, a BenchmarkLabel path, and a missing image.
- [Open the workbench window](./workbench-window.md) covers help and the nine launch flags, an offscreen list of hypotheses with Reject hypothesis, Keep as hypothesis, and Defer, the pixel-space (unscaled) list, the Rank joins button, Load synthetic pair, a BenchmarkLabel path, a missing image, a single scale flag, the hidden Assemblies dock, and the Export dialog off the default launch.
