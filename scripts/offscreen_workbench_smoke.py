"""Show the workbench once on the offscreen Qt platform and exit.

CI runs this on macOS, Ubuntu, and Windows. It is not a product command
and it does not rank, decide, or package.
"""

from __future__ import annotations

import os
import sys

# Set before Qt loads so a display is never required.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

REQUIRED_BUTTONS = (
    "Rank joins",
    "Reject hypothesis",
    "Keep as hypothesis",
    "Defer",
)


def main() -> int:
    """Construct the default window and require the four join actions."""
    from PySide6.QtWidgets import QApplication, QPushButton

    from prw.workbench_qt import WorkbenchWindow

    app = QApplication(["prw-workbench-offscreen-smoke"])
    window = WorkbenchWindow()
    window.show()
    app.processEvents()
    labels = {button.text() for button in window.findChildren(QPushButton)}
    missing = [label for label in REQUIRED_BUTTONS if label not in labels]
    if missing:
        print("missing buttons: " + ", ".join(missing), file=sys.stderr)
        return 1
    print("offscreen workbench smoke ok")
    sys.stdout.flush()
    # Offscreen Qt can segfault while the process tears the platform plugin down.
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
