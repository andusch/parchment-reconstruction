# Mangalia damage-matrix measurements

## Goal

Reproduce the previous-versus-new segmentation and join comparison on one frozen synthetic leaf. The previous root is `master` at `02db9c35b8738e441bc6b1fc0160234680a23731`. The new root is the pull-request checkout. No real manuscript images are inputs.

## Fixture

Generate the fixture with the unchanged ragged-leaf script in a new empty directory:

```bash
NEW_ROOT=/path/to/pull-request-checkout
FIXTURE=/tmp/mangalia-ragged-new
(cd "$NEW_ROOT" && ./samples/ragged-leaf/run.sh "$FIXTURE")
```

Run the same script from the previous root into another new directory. Compare every TIFF, `image_manifest.json`, `benchmarks/labels.json`, and `benchmarks/provenance.json` byte for byte before comparing reports. The measured fixture has label hash `sha256:a837cb997ea892862275e853fa21c2e0172b34495f56e65ee8a17a6f381d48ac` and generator parameter hash `sha256:fb1cae07ef9d8c8558acd9bec77a8c3ede97637785567ff6c48fdfaa567c86cb`.

The scripts verify the supplied image hashes. `measure_outline.py` also regenerates the seeded leaf and refuses a label or image mismatch. Ground truth stays under the temporary `benchmarks/` directories. Solver calls do not read it.

## Runtime and memory

```bash
PREVIOUS_ROOT=/path/to/master-checkout
NEW_ROOT=/path/to/pull-request-checkout
FIXTURE=/tmp/mangalia-ragged-new
EVIDENCE="$NEW_ROOT/benchmarks/comparisons/mangalia-damage-matrix"

python3 "$EVIDENCE/run_performance.py" \
  --previous-root "$PREVIOUS_ROOT" \
  --new-root "$NEW_ROOT" \
  --fixture "$FIXTURE" \
  --output /tmp/mangalia-perf-final \
  --rank-script "$EVIDENCE/measure_rank.py" \
  --runs 5
```

The command runs one warmup and five measured repetitions per version and mode. It alternates previous and new order. It writes `summary.json` and every raw run. Full-rank wall time covers `cli.main`, not process startup or imports. Stage timing wraps `SegmentationLog.segment` and `PairwiseJoinLog.propose` and includes that instrumentation.

`peak_rss_bytes` covers the whole measurement process. `tracemalloc` covers Python allocations only. The full-command traced peak is about 2 GB on both versions because the existing CLI calls `read(MAX_INPUT_BYTES + 1)`. It is not an algorithm-stage memory measurement. Stage `peak_additional_bytes` is the traced high-water increase above memory at stage entry.

## Outline agreement and join presence

Use new work and output paths for each run:

```bash
for LABEL in previous new; do
  if [ "$LABEL" = previous ]; then
    ROOT="$PREVIOUS_ROOT"
  else
    ROOT="$NEW_ROOT"
  fi

  uv run --project "$ROOT" python "$EVIDENCE/measure_outline.py" \
    --root "$ROOT" \
    --fixture "$FIXTURE" \
    --work "/tmp/mangalia-$LABEL-outline" \
    --output "/tmp/mangalia-perf-final/outline-$LABEL.json"

  python3 "$EVIDENCE/measure_presence.py" \
    --root "$ROOT" \
    --fixture "$FIXTURE" \
    --work "/tmp/mangalia-$LABEL-presence" \
    --output "/tmp/mangalia-perf-final/presence-$LABEL.json"
done
```

Outline agreement is intersection-over-union against generator polygons in `source_pixels`. Join presence uses the frozen labels only in the comparison command, with N=2. Both scripts refuse to change the frozen labels.

## Dependencies and limits

The scripts use the Python standard library and the existing `prw` package. They add no runtime dependency and no licensed third-party material.

These are synthetic-fixture measurements. Five runs on one small leaf describe host spread, not a general performance ratio. Q-SCI-15 blocks a real-manuscript accuracy claim. Q-SCI-17 still blocks treating a human outline as ground truth.
