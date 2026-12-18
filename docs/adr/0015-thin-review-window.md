# ADR 0015: Thin review window

- Status: Accepted
- Date: 2026-11-09

## Context

[ADR 0005](0005-qt-shell-and-headless-core.md) chooses Qt as the shell and requires expensive work off the UI thread. It does not choose a Python binding. Worker thread versus worker process was [Q-ENG-06](../OPEN_QUESTIONS.md#q-eng-06). That question is closed: P7 uses a worker process that calls the same use-case entry points as the CLI. This window still uses a Qt thread. A person still needs to see ranked join hypotheses, not only CLI JSON. When this ADR was accepted, full P7 also waited on roles ([Q-PRD-01](../OPEN_QUESTIONS.md#q-prd-01)), the first desktop target ([Q-PRD-06](../OPEN_QUESTIONS.md#q-prd-06)), a working reconstruction ([Q-PRD-09](../OPEN_QUESTIONS.md#q-prd-09)), a project store ([Q-ENG-01](../OPEN_QUESTIONS.md#q-eng-01)), and a sync-folder warning ([Q-PRI-01](../OPEN_QUESTIONS.md#q-pri-01)). Andu closed Q-PRD-01, Q-PRD-06, Q-PRD-09, and Q-PRI-01 on 9 December 2026 (Asia/Hong_Kong). [Q-ENG-01](../OPEN_QUESTIONS.md#q-eng-01) is closed by [ADR 0007](0007-project-persistence.md). This ADR does not implement the store or those other decisions.

## Options

1. PySide6-Essentials for a thin window. The import name is PySide6. The binding is LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only. Rank runs on a Qt thread. The session stays in memory. The Essentials build omits Qt WebEngine.
2. PyQt6. Its GPL terms sit beside an MIT workbench only with a separate commercial license.
3. The standard-library Tk shell. No new dependency, and a later replacement by the Qt shell from ADR 0005.
4. Text only. No placement sketch.

## Decision

Option 1. This is the Pilot-05 slice. It does not close the questions above.

- The review window uses PySide6-Essentials. The import name is PySide6. The reason is ADR 0005. The license of the binding is LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only. Shiboken6 is the required transitive package and uses that same license. It is the CPython binding runtime. The workbench stays MIT. Qt is not vendored. WebEngine is not installed.
- PySide6-Essentials is the `ui` dependency group. `uv` installs that group by default so the checks can import the window. `project.dependencies` stays empty. The headless `prw` console does not import PySide6.
- `prw-review` opens the window. The command is unfrozen and is not a stable interface.
- One rank runs on a `QThread` and calls `load_ranked_joins`, which calls the same segment, scale, chord, pairwise-join, and `physical_join_order` use cases as `prw rank`. The UI thread paints and routes input. A second rank waits. Closing the window waits for the current rank. There is no cancellation and no worker process in this window. [Q-ENG-06](../OPEN_QUESTIONS.md#q-eng-06) is closed: P7 uses a worker process that calls the same use-case entry points as the CLI. This window does not start that process.
- The actor string is `local-operator`. The window does not ask for a person's name. [Q-PRD-01](../OPEN_QUESTIONS.md#q-prd-01) is closed: there is no role field. This string is not a role and stays.
- This window makes no packaging claim. [Q-PRD-06](../OPEN_QUESTIONS.md#q-prd-06) is closed: the first desktop target is macOS, Linux, and Windows. CI runs an offscreen workbench smoke on macOS and Ubuntu, installs `libegl1` on Ubuntu, and runs the same smoke on Windows. A Windows failure does not fail the workflow. Packaging is not done.
- A decision is `accept`, `reject`, or `defer`. Reject also appends `rejected-via-ValidationDecision`. Accept and defer do not change status. No decision rewrites the join, drops another join, or changes epistemic class. This window does not edit a placement. [Q-PRD-09](../OPEN_QUESTIONS.md#q-prd-09) is closed by [ADR 0017](0017-canvas-placement-revisions.md): the canvas can be edited, and each move is a new revision that cites the earlier placement. [ADR 0006](0006-append-only-hypotheses.md) stays in force.
- The session is in memory. The window does not write `manifest.json` or `originals/`. [Q-ENG-01](../OPEN_QUESTIONS.md#q-eng-01) is closed by [ADR 0007](0007-project-persistence.md). This window still does not write those files.
- The window does not detect a sync folder. [Q-PRI-01](../OPEN_QUESTIONS.md#q-pri-01) is closed by [ADR 0018](0018-sync-root-warning.md): warn when the path is under a known sync root. This window does not implement that warning and does not refuse project creation.
- The sketch draws outline polygons in the rank's frame: `fragment_local_mm` when a measured scale is supplied, `source_pixels` for an uncalibrated pixel rank ([ADR 0016](0016-pixel-space-review-list.md)). Rank 1 and every other row are labeled hypothesis.

## Consequences

- An operator with the `ui` group can load a synthetic multi-fragment pool and read ranked joins as hypotheses.
- This window still does not include readings, assemblies, or HTR. Those live in the workbench. The 9 December 2026 decisions — a worker process, no role field, macOS, Linux, and Windows as the first desktop target, canvas edits as new placement revisions, and a sync-root warning — are not implemented in this window. P7's official exit criteria are met. Packaging is not done.
- CI installs the default groups, `dev` and `ui`, including PySide6-Essentials. It does not install the `htr` group.

## Related

- [ADR 0005](0005-qt-shell-and-headless-core.md)
- [ADR 0006](0006-append-only-hypotheses.md)
- [ADR 0017](0017-canvas-placement-revisions.md)
- [ADR 0018](0018-sync-root-warning.md)
- [PILOT-05](../../tasks/PILOT-05.md)
