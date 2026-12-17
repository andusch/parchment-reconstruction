# UI style guide

- Status: Active for the `prw-review` window and the `prw-workbench` window
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.
- Scope: the Qt shells only. The headless `prw` console has no UI.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)

## The registry model

The window is built from a small component registry in `src/prw/ui`,
modeled on the component-registry workflow of 21st.dev: declare tokens
once, build one stylesheet from them, compose named blocks, and browse the
catalog in a gallery. The package `__init__` imports no Qt, so the
headless console and the tests read the registry without a display.

```text
src/prw/ui/
├── tokens.py       # every color, spacing step, radius, type size, motion token
├── stylesheet.py   # the only place tokens become QSS (no Qt import)
├── theme.py        # central apply_theme(app, mode): the only theme switch
├── components.py   # the blocks: Panel, BannerCard, NoteCard, buttons, fields, lists, PlacementCanvas, FragmentCanvas, LayerControls
├── registry.py     # the catalog: one entry per block, with the tokens it uses
└── showcase.py     # python -m prw.ui.showcase renders the catalog as a window
```

## The two shells

- `prw-review` (`prw.review_qt`) is the thin single-window review slice of ADR-0015.
- `prw-workbench` (`prw.workbench_qt`) is the napari-like dock layout: a central
  `FragmentCanvas` (real decoded TIFF pixels of the pool in a cell grid, with
  `outlines`, `joins`, and `assemblies` overlay layers, pan, zoom, home, and a
  painted scale bar in the rank frame's unit) plus `Fragments`, `Ranked joins`,
  and `Inspector` docks that hide and show from the View menu. An `Assemblies`
  dock and a `Working reconstructions` dock are registered beside them and
  stay hidden until that menu shows them. A saved row is labeled
  `Working reconstruction (hypothesis): NAME`.
  The inspector's `LayerControls` rows drive one layer's visibility, opacity,
  and contrast. The window calls only headless use cases through `prw.workbench`;
  the load runs on
  one Qt thread. Docks are plain `QDockWidget`s styled by object name, so later
  assembly and export docks plug in without new chrome.

Rules for the kit:

1. A widget never hard-codes a hex value and never calls
   `setStyleSheet`. It sets a variant property (`variant="primary"`,
   `panel="card"`, `kind="banner"`, `role="section"`) or an object name,
   and the stylesheet resolves the tokens.
2. To add a block: declare any new token in `tokens.py`, add the selector
   in `stylesheet.py` (widget blocks, dock titles, menus, the status bar, and
   the canvas all live there too), add the class in `components.py`, and
   register it in `registry.py`. `tests/test_ui_tokens.py` fails if the
   stylesheet contains a hex value that no palette declares.
3. `python -m prw.ui.showcase [--theme light|dark]` opens the gallery.
   The command is unfrozen and is not a stable interface.

## Color

Direction chosen with the ui-ux-pro-max skill (queries: "scholarly
research desktop tool scientific data-dense dark heritage parchment"
design system, "data-dense dashboard" style, "scholarly academic heritage"
color): academic navy + citation gold, paired light and dark modes. Dark
uses lighter tonal variants, not inverted colors.

| Token | Light | Dark |
| --- | --- | --- |
| background | `#F8FAFC` | `#0B1220` |
| card | `#FFFFFF` | `#131F33` |
| foreground | `#0F172A` | `#E7EDF6` |
| muted / muted foreground | `#E9EEF5` / `#475569` | `#1C2A42` / `#A3B3C9` |
| border | `#7E8FA3` | `#5A7396` |
| primary / on primary | `#1E3A5F` / `#FFFFFF` | `#8FB3E2` / `#0B1220` |
| accent / on accent | `#B45309` / `#FFFFFF` | `#D9A45B` / `#241A08` |
| danger / on danger | `#DC2626` / `#FFFFFF` | `#F08A8A` / `#2A0B0B` |
| ring | `#1E3A5F` | `#8FB3E2` |
| paper (placement card) | `#F4F1EA` | `#1A2436` |
| anchor / moved sketch | `#1F4E79` / `#8C2F39` | `#9CC0EE` / `#F0A3AB` |

`tests/test_ui_tokens.py` computes the WCAG 2.x ratio of every pair and
asserts 4.5:1 or better for all text pairs and 3:1 or better for borders
and sketch lines, in both modes. Measured worst text pair: 4.83 (light,
on-danger) and 6.75 (dark, muted foreground on muted).

## Typography, spacing, motion

- Type scale: caption 12/500, body 13/400, label 12/600, title 16/600,
  heading 20/700, display 24/700; line height 1.5. The hypothesis list is
  monospaced so rank, score, and join id align in columns.
- Fonts are system stacks, not bundled files: the workbench makes no
  network call (AGENTS.md rule 5) and adds no runtime dependency (rule 9).
  Headings use a serif stack (`Iowan Old Style`, `Georgia`,
  `Times New Roman`), body a sans stack (`SF Pro Text`, `Segoe UI`,
  `Inter`, `Helvetica Neue`), data a mono stack (`SF Mono`,
  `Cascadia Code`, `Consolas`). This maps the skill's suggested pairing
  (Crimson Pro / Atkinson Hyperlegible) onto installed system faces. The
  stacks in `tokens.py` are preference lists that end in a generic alias;
  `prw.ui.theme.resolved_font_stacks` filters each list to the families
  `QFontDatabase` reports on this machine and ends the emitted stack in a
  concrete installed family, so the stylesheet never requests a family Qt
  would report missing (the `qt.qpa.fonts` startup warning). Generic
  aliases are never emitted: on some platforms the alias itself is the
  missing family.
- Spacing is a 4pt rhythm: 4, 8, 12, 16, 24, 32, 48. Radii: 4/6/8/12.
- Motion tokens are 150/200/300 ms. The shell animates nothing today, so
  reduced-motion is trivially satisfied; hover and press feedback are
  QSS state changes. Buttons and list rows keep a 32 px minimum height.

## Accessibility commitments

- Visible focus: every button, field, list, checkbox indicator, and slider
  handle has a 2px ring-colored `:focus` rule in the stylesheet.
- Contrast: asserted numerically in CI by `tests/test_ui_tokens.py`, in
  both themes, not eyeballed.
- Labels: every input has a visible label above it; placeholders only
  hint at optional values.
- No emoji icons and no color-only meaning; the banner states the
  hypothesis class in text, and the sketch caption repeats the frame and
  epistemic class in text.
- One primary action per screen (`Rank joins`); the destructive decision
  (`Reject hypothesis`) uses the danger variant and sits in the decision
  row, separated from the primary button.

## What the kit deliberately does not do

- No new runtime dependency: the kit runs on PySide6-Essentials, already
  in the `ui` group ([ADR-0015](adr/0015-thin-review-window.md)). No font
  files, icon packages, or animation libraries are added.
- No per-widget stylesheets and no theme logic outside `prw.ui.theme`.
- No change to evidence semantics: the window still shows ranked
  hypotheses, never a truth label, and the banner text is unchanged.
