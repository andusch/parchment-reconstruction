# Parchment Reconstruction Workbench

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 is Done. P8 is not started.

Local-first desktop application that ranks physical and textual reconstruction hypotheses for fragmented parchment. A scholar reviews every hypothesis. Algorithmic output remains a hypothesis about the page and the text.

The Python package is `prw` (`src/prw`), distributed as `parchment-workbench`. The headless console has no third-party requirement in `project.dependencies`. The review window uses PySide6-Essentials from the `ui` group ([ADR-0015](docs/adr/0015-thin-review-window.md)). Line recognition uses Kraken >= 7.1.0 from the optional `htr` group ([ADR-0010](docs/adr/0010-local-greek-htr-runtime.md), [P5-02](tasks/P5-02.md)). That group is not installed by default, and the command does not download weights. Internal helpers emit canonical JSON, `sha256:` digests, and content-derived UUIDv5 identifiers. In-memory provenance envelopes and an append-only status stream record parameters and negative knowledge. In-memory coordinate frames name kind, origin, and axes. Ingest hashes caller-supplied bytes, accepts classic TIFF magic, and records a checksum mismatch as an integrity failure. Pixel commands read other classic lossless TIFF masters with the standard library ([ADR-0014](docs/adr/0014-stdlib-lossless-tiff.md)). A seeded generator writes synthetic fragment geometry, and its ground truth, only under `benchmarks/`. It also writes uncompressed fixture TIFFs and a SHA-256 image manifest beside that store. Those types are not a stable public API. Checks:

```text
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -m "not slow"
```

GitHub Actions runs these four checks, an offscreen `prw-workbench` smoke, and the tracked-log gate on macOS and Ubuntu. Ubuntu installs `libegl1`. Windows runs the same steps, and a failure there does not fail the workflow. There is no installer.

## Headless CLI

`python -m prw.cli` calls ingest (`prw.ingest`), coordinate frames (`prw.frames`), provenance envelopes (`prw.provenance`), the synthetic fixture generator (`prw.synthetic_tear`), segmentation (`prw.segment`), caller-supplied scale (`prw.scale`), outline agreement (`prw.outline_agreement`), chord edges (`prw.edge_chord`), pairwise joins (`prw.pairwise_join`, ordered by `prw.join_rank`), join recall (`prw.join_recall`), assembly search (`prw.assembly_search`), assembly rank (`prw.assembly_rank`), placement error (`prw.placement_error`), end-to-end join presence (`prw.assembly_join_presence`), line recognition (`prw.recognize`), character error (`prw.character_error`, on images from `prw.synthetic_line`), language scoring (`prw.language`), and language-score quality (`prw.language_quality`, on fixture `prw.synthetic_language_quality`), and the declared weighted sum (`prw.declared_weighted_sum`). It does not import Qt. `recognize` and `character-error --model` import Kraken only when that command runs and the `htr` group is installed. `prw-review` opens the review window on the same join-ranking use cases, in `fragment_local_mm` when a measured scale is supplied or in `source_pixels` when calibration is absent ([ADR-0016](docs/adr/0016-pixel-space-review-list.md)). Command names and flags are unfrozen and are not a stable interface. The project format is [ADR-0007](docs/adr/0007-project-persistence.md) option 3: SQLite records and content-addressed originals. `prw project init` writes that directory. `prw rank --project` writes that rank and its validation decisions into an existing project. Without `--project`, rank and the other commands stay in memory.

Processing stays on the local machine, except the fetch approved by [ADR-0019](docs/adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. CI and tests do not run it. Original source images are immutable and checksum-verified. Real scans never enter Git. See [Security and privacy](docs/SECURITY_AND_PRIVACY.md) and [AGENTS.md](AGENTS.md). A partial license review for three public sources, stored outside this checkout, is [Public-corpus pilot](docs/pilot-public-corpus.md). The directory, checksum, and scale note for one of those files are [Public import path](docs/pilot-import-path.md). One worked Cleveland CC0 leaf, with its hash and commands, is [First public-leaf run](docs/pilot-first-run.md). A synthetic pair that ranks a list of join hypotheses, and the review-window flags for that pair, is [Multi-fragment pool](docs/pilot-multi-fragment-pool.md). [samples/fragmented-leaf](samples/fragmented-leaf/README.md) generates that leaf outside the checkout in one command ([PILOT-07](tasks/PILOT-07.md)). [Ragged synthetic demo](docs/ragged-synthetic-demo.md) scores a leaf with non-zero edge erosion, rotation, and lighting variation. [samples/ragged-leaf](samples/ragged-leaf/README.md) runs that demo in one command.

Terms used across these documents are defined once, in the [data model glossary](docs/DATA_MODEL.md#glossary).

## Using the current build

The commands you can run today are the headless `prw` console, the review window `prw-review`, and the dock-layout workbench window `prw-workbench`. [Using the workbench](docs/USAGE.md) walks them on a synthetic leaf: checksums, outlines, ranked joins, and assembly reports. With the optional `htr` group and a local `medium.safetensors`, `prw recognize` reads one line image. `prw character-error` reports character error rate on a frozen synthetic line fixture. That number does not measure Ancient Greek handwriting or the model card. `prw language` writes a `language` score on hypotheses a physical gate already admitted. That score is a code-point count, not a probability. `prw language-quality` reports the synthetic-fixture fraction on which that channel ranks a known reading above a stated alternative. That fraction is not character error rate. `prw declared-sum` prints the declared weighted sum of the `physical` and `language` channels. Rank joins stays on the physical channel. Command names and flags are unfrozen. The window lists those joins as hypotheses.

## Reading order

1. [Product requirements](docs/PRD.md)
2. [Scan protocol](docs/SCAN_PROTOCOL.md)
3. [Architecture](docs/ARCHITECTURE.md)
4. [Data model](docs/DATA_MODEL.md)
5. [Algorithms](docs/ALGORITHM.md)
6. [Evaluation](docs/EVALUATION.md)
7. [Security and privacy](docs/SECURITY_AND_PRIVACY.md)
8. [Risk register](docs/RISK_REGISTER.md)
9. [Roadmap](docs/ROADMAP.md)
10. [Open questions](docs/OPEN_QUESTIONS.md)
11. [Architecture decision records](docs/adr/README.md)

The numbered list is the P0 reading order. [Public-corpus pilot](docs/pilot-public-corpus.md) records the named licenses for three sources under the permitted-corpus rule in [Q-SCI-15](docs/OPEN_QUESTIONS.md#q-sci-15). That question still blocks an accuracy claim on a real manuscript. [Public import path](docs/pilot-import-path.md) is the operator procedure for one file from that set. [First public-leaf run](docs/pilot-first-run.md) records one such file. [Multi-fragment pool](docs/pilot-multi-fragment-pool.md) records the synthetic pair that ranks a list of join hypotheses. [Sample fragmented leaf](samples/fragmented-leaf/README.md) is the one-command way to materialize that pair. [Ragged synthetic demo](docs/ragged-synthetic-demo.md) is the recall and placement-error record for a leaf with non-zero edge erosion, rotation, and lighting variation.

Implementation constraints live in [AGENTS.md](AGENTS.md). Later implementation work uses the [task-ticket template](docs/templates/task-ticket.md).
