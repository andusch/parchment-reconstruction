"""Render the block registry as a gallery window.

``python -m prw.ui.showcase [--theme light|dark]`` opens a scrollable
page that shows every block in ``prw.ui.registry`` with a caption. This is
the local analog of a component-registry site: browse the kit, then compose
it in ``prw.review_qt``. The command is unfrozen and is not a stable
interface.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from PySide6.QtWidgets import (
    QApplication,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from prw.review import PlacementSketch
from prw.ui import block_names
from prw.ui.components import (
    BannerCard,
    DangerButton,
    Field,
    GhostButton,
    HypothesisList,
    LabeledField,
    ListHeading,
    MetaLine,
    NoteCard,
    Panel,
    PlacementCanvas,
    PoolList,
    PrimaryButton,
    StatusLine,
)
from prw.ui.theme import apply_theme, modes


def _sample_sketch() -> PlacementSketch:
    return PlacementSketch(
        anchor_label="piece-a",
        moved_label="piece-b",
        anchor_polygon=((0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0)),
        moved_polygon=((8.0, 1.0), (18.0, 1.0), (18.0, 9.0), (8.0, 9.0)),
        anchor_edge=((10.0, 0.0), (10.0, 8.0)),
        moved_edge=((8.0, 1.0), (8.0, 9.0)),
        caption="Sample placement sketch, frame fragment_local_mm.",
        frame="fragment_local_mm",
        epistemic_class="hypothesis",
    )


def build_gallery() -> QWidget:
    """Build the gallery page showing one panel per registered block."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setSpacing(16)

    heading = ListHeading("prw.ui block registry")
    layout.addWidget(heading)
    layout.addWidget(
        MetaLine(
            f"{len(block_names())} blocks. Tokens live in prw.ui.tokens; "
            "the stylesheet is built from them in prw.ui.stylesheet."
        )
    )

    banner_panel = Panel("BannerCard + NoteCard")
    banner_panel.add(BannerCard("Rank 1 is a hypothesis, not a historical join."))
    banner_panel.add(NoteCard("A decision does not delete the other rows."))
    layout.addWidget(banner_panel)

    buttons = Panel("Buttons")
    row = buttons.add_row(
        PrimaryButton("Rank joins"),
        DangerButton("Reject hypothesis"),
        GhostButton("Defer"),
    )
    row.addStretch(1)
    layout.addWidget(buttons)

    fields = Panel("Field + LabeledField")
    fields.add(LabeledField("Pixels per millimetre", "absent: rank in source pixels"))
    fields.add(Field("fragment label"))
    layout.addWidget(fields)

    lists = Panel("HypothesisList + PoolList")
    hypotheses = HypothesisList()
    hypotheses.addItem("Rank 1 hypothesis  score 0.9812  join 3fa7...")
    hypotheses.addItem("Rank 2 hypothesis  score 0.9104  join 88c2...")
    lists.add(hypotheses)
    pool = PoolList()
    pool.addItem("piece-a  /tmp/leaf/images/fragment-000.tif")
    pool.addItem("piece-b  /tmp/leaf/images/fragment-002.tif")
    lists.add(pool)
    layout.addWidget(lists)

    canvas_panel = Panel("PlacementCanvas")
    canvas_panel.add(StatusLine("Select a hypothesis to see a placement sketch."))
    canvas = PlacementCanvas()
    canvas.set_sketch(_sample_sketch())
    canvas_panel.add(canvas, stretch=1)
    layout.addWidget(canvas_panel)

    layout.addStretch(1)
    return page


def run(argv: Sequence[str] | None = None) -> int:
    """Open the gallery window."""
    args = _parser().parse_args(None if argv is None else list(argv))
    app = QApplication(["prw-ui-showcase"])
    apply_theme(app, args.theme)
    window = QScrollArea()
    window.setWindowTitle("prw.ui block registry")
    window.setWidgetResizable(True)
    window.setWidget(build_gallery())
    window.resize(900, 760)
    window.show()
    return int(app.exec())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m prw.ui.showcase",
        description=(
            "Show the prw.ui block registry as a gallery window. The "
            "command is unfrozen and is not a stable interface."
        ),
    )
    parser.add_argument("--theme", choices=modes(), default="light")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
