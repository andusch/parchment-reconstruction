# Architecture decision records

ADRs record decisions for the Parchment Reconstruction Workbench. The glossary is in [DATA_MODEL.md](../DATA_MODEL.md#glossary). Open questions stay in [OPEN_QUESTIONS.md](../OPEN_QUESTIONS.md).

- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.

The phase line above is the project phase. Each ADR status below is the decision status.

## Status

- **Accepted.** The decision is in force. It restates a constraint already required by [AGENTS.md](../../AGENTS.md) or [`.gitignore`](../../.gitignore).
- **Proposed.** A direction is recommended. The recommendation is not implementation approval, and the question IDs it names stay open.
- **Superseded.** A later ADR replaces this one. P0 has no superseded records.

## Template

```markdown
# ADR NNNN: Title

- Status: Accepted | Proposed | Superseded
- Date: YYYY-MM-DD

## Context

## Decision

## Consequences

## Related
```

Proposed records include options. Their Decision section states the recommendation and states that the recommendation is not accepted.

Agent rules that are not given their own ADR remain in force from [AGENTS.md](../../AGENTS.md): document every runtime dependency with its reason and license; migrate stored schemas and test the migration; compare benchmarks when an algorithm changes; stop and ask before changing public APIs, project format, privacy policy, or evidence semantics.

## Index

| ADR | Title | Status |
| --- | --- | --- |
| [0001](0001-local-only-processing.md) | Local-only processing | Accepted |
| [0002](0002-three-coordinate-frames.md) | Three coordinate frames | Accepted |
| [0003](0003-evidence-classes-and-ranked-hypotheses.md) | Evidence classes and ranked hypotheses | Accepted |
| [0004](0004-immutable-sources-and-provenance.md) | Immutable sources and provenance | Accepted |
| [0005](0005-qt-shell-and-headless-core.md) | Qt shell and headless core | Accepted |
| [0006](0006-append-only-hypotheses.md) | Append-only hypotheses | Accepted |
| [0007](0007-project-persistence.md) | Project persistence | Accepted |
| [0008](0008-rigid-rectangular-page.md) | Rigid rectangular page | Proposed |
| [0009](0009-separate-score-channels.md) | Separate score channels | Accepted |
| [0010](0010-local-greek-htr-runtime.md) | Local Greek HTR runtime | Accepted |
| [0011](0011-frame-conventions.md) | Frame conventions | Accepted |
| [0012](0012-export-types.md) | Export types | Accepted |
| [0013](0013-human-outline-correction.md) | Human outline correction | Accepted |
| [0014](0014-stdlib-lossless-tiff.md) | Standard-library lossless TIFF | Accepted |
| [0015](0015-thin-review-window.md) | Thin review window | Accepted |
| [0016](0016-pixel-space-review-list.md) | Pixel-space review list | Accepted |
| [0017](0017-canvas-placement-revisions.md) | Canvas edits are new placement revisions | Accepted |
| [0018](0018-sync-root-warning.md) | Warn when a project path is under a known sync root | Accepted |
| [0019](0019-htr-weight-fetch.md) | HTR weight fetch | Accepted |
| [0020](0020-schema-version-2.md) | Schema version 2 | Accepted |
| [0021](0021-export-omits-actor-strings.md) | Export omits actor strings by default | Accepted |
| [0022](0022-free-text-restriction-note.md) | Free-text restriction note on export | Accepted |
| [0023](0023-unlabeled-gap-markers.md) | Export emits unlabeled gap markers | Accepted |
| [0024](0024-restoration-authoring-out-of-p8-v1.md) | Scholarly restoration authoring is out of P8 v1 | Accepted |
| [0025](0025-operator-outline-and-skip.md) | Operator outline without a machine predecessor, and the skip flag | Accepted |
| [0026](0026-png-jpeg-ingest.md) | PNG and JPEG ingest with a Pillow decoder | Accepted |
| [0027](0027-opencv-sheet-split-fast-segment.md) | OpenCV analysis for large rasters and multi-fragment sheet splitting | Accepted |
| [0028](0028-rank-sheet-admission.md) | rank --sheet admits split fragments to matching in memory and stores them as detected | Accepted |
