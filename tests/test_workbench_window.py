"""Offscreen workbench window. The parent process does not import Qt."""

import json
import os
import subprocess
import sys
from pathlib import Path

_DRIVER = """
import json
import os
import sys
import tempfile
import threading
import uuid
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import qGray
from PySide6.QtWidgets import QApplication, QPushButton

from prw.fixture_tiff import write_fixture_tiff
from prw.review import PoolImage, RankRequest, ReviewFailure
from prw.synthetic_tear import generate_synthetic_leaf
from prw.ui import theme
from prw.ui.components import FragmentCanvas
from prw.ui.tokens import DARK
from prw.workbench import (
    PixelOutline,
    PoolRaster,
    WorkbenchLoad,
    pool_cells,
)
from prw.workbench_qt import WorkbenchWindow, _parser


def click(window: WorkbenchWindow, text: str) -> None:
    matches = [
        button
        for button in window.findChildren(QPushButton)
        if button.text() == text
    ]
    if len(matches) != 1:
        raise AssertionError(text)
    matches[0].click()


def lines(window: WorkbenchWindow) -> list[str]:
    return [
        window.hypotheses.item(index).text()
        for index in range(window.hypotheses.count())
    ]


def drive_window(mode: str) -> dict[str, object]:
    out: dict[str, object] = {}
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        generate_synthetic_leaf(
            root / "benchmarks",
            images_dir=root / "images",
            missing_fragment_percentage=0,
            edge_erosion=0,
            rotation=0,
            lighting_variation=0,
            random_seed=3,
            code_version="test-code",
        )
        found = sorted((root / "images").glob("fragment-*.tif"))
        assert len(found) >= 3
        app = QApplication(["prw-workbench-test"])
        window = WorkbenchWindow()
        window.add_pool_image("piece-a", found[0])
        window.add_pool_image("piece-b", found[2])
        if mode == "px":
            window.set_parameters(
                foreground_threshold=1,
                pixels_per_mm=None,
                uncertainty=None,
                minimum_edge_length_mm=0,
                code_version="test-code",
            )
        else:
            window.set_parameters(
                foreground_threshold=1,
                pixels_per_mm=10,
                uncertainty=0.1,
                minimum_edge_length_mm=0,
                code_version="test-code",
            )
        window.show()
        loop = QEventLoop()
        window.settled.connect(loop.quit)
        QTimer.singleShot(60000, loop.quit)
        window.rank()
        loop.exec()
        if window.status_label.text() == "Loading the pool off the UI thread.":
            print("load timed out", file=sys.stderr)
            raise SystemExit(3)
        out["status"] = window.status_label.text()
        out["frame_label"] = window.frame_label.text()
        out["reminder"] = window.hypothesis_label.text()
        out["heading"] = window.list_heading.text()
        before = lines(window)
        out["first_line"] = before[0] if before else None
        out["all_hypothesis"] = all(
            "hypothesis" in line and "correct_join" not in line for line in before
        )
        out["scale_bar"] = window.canvas.scale_bar_text()
        out["canvas_loaded"] = window.canvas.load() is not None
        out["canvas_session"] = window.canvas.session() is not None
        out["layers"] = list(window.canvas.layers())
        out["layer_controls"] = sorted(window.layer_controls)
        out["sketch_frame"] = (
            window.canvas.sketch().frame if window.canvas.sketch() else None
        )
        out["docks"] = [
            window.fragments_dock.windowTitle(),
            window.joins_dock.windowTitle(),
            window.inspector_dock.windowTitle(),
        ]
        out["docks_visible"] = [
            window.fragments_dock.isVisible(),
            window.joins_dock.isVisible(),
            window.inspector_dock.isVisible(),
        ]
        out["thread_id"] = window.last_load_thread_id
        out["ui_thread_id"] = threading.get_ident()
        pixmap = window.canvas.grab()
        out["pixmap"] = [pixmap.width(), pixmap.height()]
        # Pan, zoom anchored at a cursor point, and home.
        screen = (200.0, 150.0)
        world_before = window.canvas.screen_to_world(*screen)
        window.canvas.zoom_at(screen, 2.0)
        world_after = window.canvas.screen_to_world(*screen)
        out["zoom_keeps_cursor_world"] = (
            abs(world_before[0] - world_after[0]) < 1e-9
            and abs(world_before[1] - world_after[1]) < 1e-9
        )
        out["zoom"] = round(window.canvas.zoom(), 4)
        center_before = window.canvas.center()
        window.canvas.pan_by(12.0, -8.0)
        out["pan_moves_center"] = window.canvas.center() != center_before
        window.canvas.home_view()
        out["home_zoom"] = round(window.canvas.zoom(), 4)
        out["zoom_label"] = window.zoom_label.text()
        # Layer wiring: the inspector row drives the canvas layer state.
        window.layer_controls["outlines"].checkbox.setChecked(False)
        out["checkbox_hides_layer"] = not window.canvas.layer("outlines").visible
        window.layer_controls["outlines"].checkbox.setChecked(True)
        window.layer_controls["fragments"].opacity_slider.setValue(50)
        out["slider_sets_opacity"] = window.canvas.layer("fragments").opacity == 0.5
        window.layer_controls["fragments"].contrast_slider.setValue(20)
        out["slider_sets_contrast"] = window.canvas.layer("fragments").contrast == 0.2
        window.layer_controls["fragments"].opacity_slider.setValue(100)
        window.layer_controls["fragments"].contrast_slider.setValue(100)
        image_before = window.canvas.grab().toImage()
        window.canvas.set_layer_visible("fragments", False)
        image_after = window.canvas.grab().toImage()
        changed = sum(
            1
            for y in range(image_before.height())
            for x in range(image_before.width())
            if image_before.pixel(x, y) != image_after.pixel(x, y)
        )
        out["hiding_base_layer_repaints"] = changed > 0
        window.canvas.set_layer_visible("fragments", True)
        # Hypothesis decisions stay append-only.
        click(window, "Reject hypothesis")
        after_reject = lines(window)
        window.hypotheses.setCurrentRow(1)
        click(window, "Keep as hypothesis")
        after_keep = lines(window)
        out["reject_kept_rows"] = len(after_reject) == len(before)
        out["reject_marked"] = any(
            "rejected-via-ValidationDecision" in line for line in after_reject
        )
        out["keep_accept"] = "validation accept" in after_keep[1]
        out["keep_still_hypothesis"] = (
            "hypothesis" in after_keep[1] and "status proposed" in after_keep[1]
        )
        out["detail"] = window.selection_detail.text()
        out["legend"] = window.legend.text()
        out["caption"] = window.caption.text()
        click(window, "Defer")
        after_defer = lines(window)
        out["defer_recorded"] = "validation defer" in after_defer[1]
        out["rows_stay_hypotheses"] = all(
            "hypothesis" in line for line in after_defer
        )
        out["banner"] = window.banner.text()
        out["title"] = window.windowTitle()
        # Docks hide and show from the View menu actions.
        action = window.joins_dock.toggleViewAction()
        action.trigger()
        out["dock_hidden"] = not window.joins_dock.isVisible()
        action.trigger()
        out["dock_shown"] = window.joins_dock.isVisible()
        # Theme switch through the central service.
        window._switch_theme("dark")
        out["dark_mode"] = theme.current_mode()
        out["dark_applied"] = DARK.background in app.styleSheet()
        window._switch_theme("light")
        out["light_mode"] = theme.current_mode()
    return out


def drive_canvas_pixels() -> dict[str, object]:
    out: dict[str, object] = {}
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "gradient.tif"
        width = height = 4
        samples = bytes(((index * 17 + 5) % 256) for index in range(width * height))
        path.write_bytes(write_fixture_tiff(width, height, samples))
        raster = PoolRaster(
            label="g",
            path=path,
            width=width,
            height=height,
            samples=samples,
            source_hash="sha256:" + "0" * 64,
            decoder_name="lossless_tiff",
            decoder_version="1",
        )
        outline = PixelOutline(
            label="g",
            fragment_id=uuid.uuid4(),
            polygon=((0.0, 0.0), (3.0, 0.0), (3.0, 3.0), (0.0, 3.0)),
        )
        request = RankRequest(
            images=(PoolImage(label="g", path=path),),
            foreground_threshold=1,
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=0,
            code_version="test-code",
            recorded_at="2026-11-09T00:00:00Z",
        )
        load = WorkbenchLoad(
            request=request,
            outcome=ReviewFailure("DriverOnly", "canvas pixel check"),
            rasters=(raster,),
            pixel_outlines=(outline,),
            frame="source_pixels",
            unit="px",
            cells=pool_cells((raster,), "source_pixels", None),
        )
        app = QApplication(["prw-canvas-test"])
        canvas = FragmentCanvas()
        canvas.resize(480, 360)
        canvas.set_pool(load)
        canvas.set_view(1.0, (2.0, 2.0))
        canvas.show()
        app.processEvents()
        image = canvas.grab().toImage()
        # World (2, 2) sits at the widget center (240, 180); the fragment
        # image is drawn at its cell origin, so pixel (x, y) covers screen
        # [238 + x, 239 + x) x [178 + y, 179 + y).
        grays = {
            (x, y): qGray(image.pixel(238 + x, 178 + y))
            for x in range(width)
            for y in range(height)
        }
        expected = {
            (x, y): samples[y * width + x] for x in range(width) for y in range(height)
        }
        out["corner_grays"] = [grays[(0, 0)], grays[(3, 3)]]
        out["expected_grays"] = [expected[(0, 0)], expected[(3, 3)]]
        out["real_pixels_painted"] = grays == expected
        out["scale_bar"] = canvas.scale_bar_text()
        canvas.set_layer_contrast("fragments", 0.0)
        app.processEvents()
        contrasted = canvas.grab().toImage()
        out["contrast_changes_pixels"] = (
            qGray(contrasted.pixel(238, 178)) != samples[0]
        )
        canvas.set_layer_opacity("fragments", 0.0)
        app.processEvents()
        invisible = canvas.grab().toImage()
        out["opacity_zero_hides_pixels"] = (
            qGray(invisible.pixel(238, 178)) != samples[0]
        )
    return out


def _rectangle(x0: int, y0: int, x1: int, y1: int) -> set[tuple[int, int]]:
    return {
        (x_coord, y_coord)
        for x_coord in range(x0, x1 + 1)
        for y_coord in range(y0, y1 + 1)
    }


def _mounted(
    width: int,
    height: int,
    piece: set[tuple[int, int]],
    hole: tuple[int, int],
) -> bytes:
    samples = bytearray([20]) * (width * height)
    for x_coord, y_coord in piece:
        samples[y_coord * width + x_coord] = 180
    samples[hole[1] * width + hole[0]] = 0
    return write_fixture_tiff(width, height, bytes(samples))


def _parse(argv: list[str]) -> tuple[object, object]:
    try:
        return _parser().parse_args(argv), 0
    except SystemExit as exc:
        return None, exc.code


def _wait(window: WorkbenchWindow) -> None:
    loop = QEventLoop()
    window.settled.connect(loop.quit)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(60000)
    window.rank()
    loop.exec()
    window.settled.disconnect(loop.quit)


def drive_mount() -> dict[str, object]:
    out: dict[str, object] = {}
    omitted, omitted_code = _parse([])
    named, named_code = _parse(["--border-mount-treatment", "frame_mode_support"])
    _bad, bad_code = _parse(["--border-mount-treatment", "hole"])
    out["default"] = None if omitted is None else omitted.border_mount_treatment
    out["omitted_code"] = omitted_code
    out["choice"] = None if named is None else named.border_mount_treatment
    out["named_code"] = named_code
    out["bad_choice"] = bad_code
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        first = root / "a.tif"
        second = root / "b.tif"
        first.write_bytes(_mounted(30, 30, _rectangle(8, 8, 21, 21), (2, 2)))
        second.write_bytes(_mounted(36, 36, _rectangle(10, 10, 25, 25), (3, 2)))
        app = QApplication(["prw-workbench-mount"])
        del app
        window = WorkbenchWindow()
        window.add_pool_image("piece-a", first)
        window.add_pool_image("piece-b", second)
        window.set_parameters(
            foreground_threshold=1,
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=0,
            code_version="test-code",
            border_mount_treatment="frame_mode_support",
        )
        out["request_treatment"] = window._request().border_mount_treatment
        out["field_text"] = window.border_mount.text()
        window.show()
        _wait(window)
        out["status"] = window.status_label.text()
        out["frame_label"] = window.frame_label.text()
        out["heading"] = window.list_heading.text()
        shown = lines(window)
        out["first_line"] = shown[0] if shown else None
        out["row_count"] = len(shown)
        sketch = window.canvas.sketch()
        out["sketch_class"] = None if sketch is None else sketch.epistemic_class
        out["sketch_frame"] = None if sketch is None else sketch.frame
        out["posed"] = (
            sketch is not None
            and sketch.epistemic_class == "hypothesis"
            and len(sketch.moved_polygon) >= 3
            and sketch.moved_label != ""
        )
        if window.hypotheses.count() > 1:
            window.hypotheses.setCurrentRow(1)
            again = window.canvas.sketch()
            out["second_pose"] = (
                again is not None and again.epistemic_class == "hypothesis"
            )
        else:
            out["second_pose"] = None
        window.border_mount.setText("hole")
        window.rank()
        out["invalid_status"] = window.status_label.text()
        window.set_parameters(
            foreground_threshold=1,
            pixels_per_mm=None,
            uncertainty=None,
            minimum_edge_length_mm=0,
            code_version="test-code",
        )
        out["cleared_field"] = window.border_mount.text()
        _wait(window)
        out["untreated_status"] = window.status_label.text()
        out["untreated_heading"] = window.list_heading.text()
        untreated = lines(window)
        out["untreated_line"] = untreated[0] if untreated else None
    return out


def main() -> int:
    mode = sys.argv[1]
    if mode == "canvas":
        report = drive_canvas_pixels()
    elif mode == "mount":
        report = drive_mount()
    else:
        report = drive_window(mode)
    print(json.dumps(report), flush=True)
    # Offscreen Qt can segfault while the process tears the platform plugin
    # down, so flush before a hard exit, as tests/test_review_window.py does.
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
"""


def _run_driver(tmp_path: Path, mode: str) -> dict[str, object]:
    driver = tmp_path / "drive_workbench.py"
    driver.write_text(_DRIVER, encoding="utf-8")
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, str(driver), mode],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)  # type: ignore[no-any-return]


def test_workbench_window_calibrated_dock_layout(tmp_path: Path) -> None:
    report = _run_driver(tmp_path, "mm")
    assert report["status"] == "Ranked hypotheses."
    assert report["frame_label"] == "frame fragment_local_mm · unit mm"
    assert report["reminder"] == "Every join is a hypothesis. Rank 1 is not a mate."
    assert report["heading"] == "Showing 10 of 32 hypotheses."
    assert report["first_line"].startswith("Rank 1 hypothesis")
    assert report["all_hypothesis"] is True
    assert report["scale_bar"].endswith(" mm")
    assert report["canvas_loaded"] is True
    assert report["canvas_session"] is True
    assert report["layers"] == ["fragments", "outlines", "joins", "assemblies"]
    assert report["layer_controls"] == [
        "assemblies",
        "fragments",
        "joins",
        "outlines",
    ]
    assert report["sketch_frame"] == "fragment_local_mm"
    assert report["docks"] == ["Fragments", "Ranked joins", "Inspector"]
    assert report["docks_visible"] == [True, True, True]
    assert report["thread_id"] not in (0, report["ui_thread_id"])
    assert report["pixmap"][0] > 0 and report["pixmap"][1] > 0
    assert report["zoom_keeps_cursor_world"] is True
    assert report["zoom"] > 0
    assert report["pan_moves_center"] is True
    assert report["home_zoom"] > 0
    assert report["zoom_label"].startswith("zoom ")
    assert report["checkbox_hides_layer"] is True
    assert report["slider_sets_opacity"] is True
    assert report["slider_sets_contrast"] is True
    assert report["hiding_base_layer_repaints"] is True
    assert report["reject_kept_rows"] is True
    assert report["reject_marked"] is True
    assert report["keep_accept"] is True
    assert report["keep_still_hypothesis"] is True
    assert report["defer_recorded"] is True
    assert report["rows_stay_hypotheses"] is True
    assert "hypothesis" in report["banner"]
    assert "not a historical join" in report["banner"]
    assert "hypothesis" in report["legend"]
    assert "piece-b" in report["legend"] and "piece-a" in report["legend"]
    assert "Rank 2" in report["detail"]
    assert "validation accept" in report["detail"]
    assert "hypothesis" in report["caption"]
    assert "fragment-local" in report["caption"]
    assert "hypothes" in report["title"]
    assert report["dock_hidden"] is True
    assert report["dock_shown"] is True
    assert report["dark_mode"] == "dark"
    assert report["dark_applied"] is True
    assert report["light_mode"] == "light"


def test_workbench_window_pixel_space_names_calibration_absent(
    tmp_path: Path,
) -> None:
    report = _run_driver(tmp_path, "px")
    assert report["status"] == "Ranked hypotheses."
    assert report["frame_label"] == "frame source_pixels · unit px · calibration absent"
    assert report["scale_bar"].endswith(" px")
    assert report["sketch_frame"] == "source_pixels"
    assert "Calibration is absent" in report["caption"]
    assert "source pixels" in report["caption"]
    assert "fragment-local millimetres" not in report["caption"]
    assert report["first_line"].startswith("Rank 1 hypothesis")
    assert report["all_hypothesis"] is True
    assert report["thread_id"] not in (0, report["ui_thread_id"])
    assert report["reject_marked"] is True
    assert report["keep_still_hypothesis"] is True


def test_workbench_canvas_paints_the_real_decoded_pixels(tmp_path: Path) -> None:
    report = _run_driver(tmp_path, "canvas")
    assert report["real_pixels_painted"] is True
    assert report["corner_grays"] == report["expected_grays"]
    assert report["scale_bar"].endswith(" px")
    assert report["contrast_changes_pixels"] is True
    assert report["opacity_zero_hides_pixels"] is True


def test_workbench_help_mentions_hypotheses() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "prw.workbench_window", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "hypothes" in completed.stdout
    assert "--border-mount-treatment" in completed.stdout
    assert "frame_mode_support" in completed.stdout
    assert "not_above_frame_split" in completed.stdout


def test_workbench_window_applies_border_mount_treatment(tmp_path: Path) -> None:
    report = _run_driver(tmp_path, "mount")
    assert report["default"] is None
    assert report["omitted_code"] == 0
    assert report["choice"] == "frame_mode_support"
    assert report["named_code"] == 0
    assert report["bad_choice"] == 2
    assert report["request_treatment"] == "frame_mode_support"
    assert report["field_text"] == "frame_mode_support"
    assert report["status"] == "Ranked hypotheses."
    assert report["frame_label"] == "frame source_pixels · unit px · calibration absent"
    assert str(report["heading"]).startswith("Showing ")
    assert str(report["first_line"]).startswith("Rank 1 hypothesis")
    assert report["row_count"] >= 1
    assert report["sketch_class"] == "hypothesis"
    assert report["sketch_frame"] == "source_pixels"
    assert report["posed"] is True
    assert report["second_pose"] is True
    assert "border_mount_treatment" in str(report["invalid_status"])
    assert report["cleared_field"] == ""
    assert report["untreated_status"] == "FailedSegmentation: hole"
    assert report["untreated_heading"] == "Ranked join hypotheses"
    assert report["untreated_line"] == "FailedSegmentation: hole"
