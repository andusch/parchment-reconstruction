# Ragged synthetic leaf

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.

One command generates a synthetic leaf with non-zero edge erosion, rotation, and lighting variation, freezes `benchmarks/labels.json`, and writes join recall at K=1 and K=3 plus placement error at N=2. The TIFF bytes stay in the destination directory. They are not committed.

The measured numbers, the command list, and the physical-channel diagnosis are [Ragged synthetic demo](../../docs/ragged-synthetic-demo.md).

## Run

From the checkout root, with [uv](https://docs.astral.sh/uv/) on `PATH`:

```bash
./samples/ragged-leaf/run.sh
```

Pass an empty directory outside the checkout as the first argument to write somewhere else. The default directory is `${TMPDIR:-/tmp}/prw-ragged-leaf/`. A path inside the checkout, or a destination that already holds a file, exits `2`.

The default `--code-version` is `5b668f1ffdb78d4fbe5781c09a006038db29ecae`. The current measured record uses that string with `fragment_outline` version `2`, `pairwise_rigid_join` version `3`, and `rigid_assembly_search` version `3`. The previous join-version-2 record stays in the note, including its recall-at-3 result of `0.75`; the current synthetic result is `0.5`. The shared-cut and exterior-side records remain historical comparisons. Joins stay hypotheses.
