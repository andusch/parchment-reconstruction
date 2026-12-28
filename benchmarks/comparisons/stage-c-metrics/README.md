# Stage C metrics measurement

## Goal

Reproduce the Stage C exit-gate measurement on the frozen ragged synthetic
leaf. The fixture is the same one used by
`benchmarks/comparisons/2026-12-28-mangalia-damage-matrix.json`. The label
file hash is `sha256:a837cb997ea892862275e853fa21c2e0172b34495f56e65ee8a17a6f381d48ac`.
No real manuscript images are inputs.

## Definitions

Both metric definitions were written into `docs/EVALUATION.md` before any
number was computed:

- False-join rate at K: the fraction of the physical-channel top K join
  hypotheses that are not a frozen synthetic join in the BenchmarkLabel
  store. K values are 1 and 3, the same values recorded for join recall.
- Assembly coverage at N: for each assembly in the predeclared top N, the
  fraction of fixture fragments that the assembly places, plus the count of
  unplaced fragments and any recorded gap hypotheses. N is 2, the same
  value recorded for end-to-end join presence.

## Fixture

Generate the fixture with the unchanged ragged-leaf script in a new empty
directory:

```bash
./samples/ragged-leaf/run.sh /tmp/stage-c-fixture
```

The script verifies the supplied image hashes and confirms the frozen
labels are unchanged after scoring.

## Running the measurement

```bash
uv run python benchmarks/comparisons/stage-c-metrics/measure_stage_c.py
```

The script runs seven commands on the fixture and captures wall time and
peak RSS for each:

| Command | Metric |
| --- | --- |
| `recall --k 1` | Join recall at K=1 |
| `recall --k 3` | Join recall at K=3 |
| `false-join-rate --k 1` | False-join rate at K=1 |
| `false-join-rate --k 3` | False-join rate at K=3 |
| `placement-error --n 2` | Placement error at N=2 |
| `join-presence --n 2` | Assembly join presence at N=2 |
| `assembly-coverage --n 2` | Assembly coverage at N=2 |

Results are written to `/tmp/stage-c-results/summary.json` and one JSON
file per command. The script refuses to continue if `labels.json` or
`provenance.json` changed during scoring.

## Dependencies and limits

The script uses the Python standard library and the existing `prw` package.
It adds no runtime dependency and no licensed third-party material.

These are synthetic-fixture measurements. One run per command on one host
describes that run, not a general performance ratio. Q-SCI-15 blocks a
real-manuscript accuracy claim.
