"""Render a stored pixel-space assembly to a composite preview image.

``prw render-assembly --project DIR --out preview.png`` loads the original
fragment images from the project's ``originals/`` and warps each placed
fragment onto a clean canvas at its assembled pose using OpenCV. The renderer
reads only stored hypotheses (assemblies, placements, poses, outlines) and
source bytes; it never draws ground truth into the assembled image and never
reads a BenchmarkLabel store.

The canvas bounds are computed from the placed fragment outlines at their
assembled poses. Fragments are composited in fragment-id order so the result
is deterministic. Each fragment is masked by its stored outline polygon
before warping, so pixels outside the fragment boundary never appear.

This module is a visualization tool, not a solver path. It is not in the
solver import fence and imports no benchmark or recall module.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from prw.schema import StoreError
from prw.store import ProjectStore


@dataclass(frozen=True, slots=True)
class _PlacementInfo:
    """One placed fragment with its pose and outline."""

    fragment_id: uuid.UUID
    fragment_label: str
    outline_polygon: tuple[tuple[float, float], ...]
    rotation_radians: float
    translation_x: float
    translation_y: float
    source_storage_path: str
    source_media_type: str


def _row_uuid(row: dict[str, object], field: str) -> uuid.UUID:
    value = row.get(field)
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        raise StoreError(f"A stored row field {field} is a UUID.")
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise StoreError(f"A stored row field {field} is a UUID.") from exc


def _row_str(row: dict[str, object], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str):
        raise StoreError(f"A stored row field {field} is text.")
    return value


def _row_float(row: dict[str, object], field: str) -> float:
    value = row.get(field)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise StoreError(f"A stored row field {field} is a number.")
    return float(value)


def _load_image_rgb(payload: bytes, media_type: str) -> np.ndarray:
    """Decode image bytes to an RGB uint8 array."""
    if media_type in ("image/png", "image/jpeg"):
        import io

        image = Image.open(io.BytesIO(payload))
        try:
            rgb = image.convert("RGB")
            return np.asarray(rgb, dtype=np.uint8)
        finally:
            image.close()
    if media_type == "image/tiff":
        from prw.lossless_tiff import read_tiff_header

        header = read_tiff_header(payload)
        if not hasattr(header, "width"):
            raise StoreError("The TIFF source does not decode.")
        # Use Pillow for TIFF pixel decode in the renderer (visualization
        # only; solver paths use the stdlib decoder under ADR-0014).
        import io

        image = Image.open(io.BytesIO(payload))
        try:
            rgb = image.convert("RGB")
            return np.asarray(rgb, dtype=np.uint8)
        finally:
            image.close()
    raise StoreError(f"Unsupported media type for rendering: {media_type}")


def _load_placement_infos(
    store: ProjectStore, assembly_id: uuid.UUID
) -> list[_PlacementInfo]:
    """Load the placement details for one stored assembly."""
    assembly_row = store.fetch("assembly_hypothesis", str(assembly_id))
    if assembly_row is None:
        raise StoreError("No stored assembly has that id.")
    placements_raw = assembly_row.get("placements")
    if not isinstance(placements_raw, list):
        raise StoreError("A stored assembly placements is an array.")

    infos: list[_PlacementInfo] = []
    for placement in placements_raw:
        if not isinstance(placement, dict):
            raise StoreError("A stored placement is an object.")
        fragment_id = uuid.UUID(str(placement["fragment_id"]))
        outline_revision_id = uuid.UUID(str(placement["outline_revision_id"]))
        transform_id = uuid.UUID(str(placement["transform_id"]))

        # Load the outline polygon.
        outline_row = store.fetch("fragment_outline_revision", str(outline_revision_id))
        if outline_row is None:
            raise StoreError("A cited outline revision is missing.")
        polygon_raw = outline_row.get("polygon")
        if not isinstance(polygon_raw, list):
            raise StoreError("A stored outline polygon is an array.")
        polygon = tuple(
            (float(point[0]), float(point[1]))
            for point in polygon_raw
            if isinstance(point, list | tuple) and len(point) == 2
        )

        # Load the placement pose.
        transform_row = store.fetch("rigid_transform", str(transform_id))
        if transform_row is None:
            raise StoreError("A cited rigid transform is missing.")
        rotation = _row_float(transform_row, "rotation_radians")
        tx = _row_float(transform_row, "translation_x")
        ty = _row_float(transform_row, "translation_y")

        # Load the fragment label.
        fragment_row = store.fetch("fragment", str(fragment_id))
        if fragment_row is None:
            raise StoreError("A cited fragment is missing.")
        label = _row_str(fragment_row, "label")

        # Find the source image for this fragment. A sheet split stores one
        # group_scan source row (citing the first kept fragment as a
        # documented placeholder), so a fragment without its own row falls
        # back to the group scan and is cropped by its outline below.
        source_row: dict[str, object] | None = None
        group_scan_row: dict[str, object] | None = None
        for candidate in store.list_rows("source_image"):
            if _row_uuid(candidate, "fragment_id") == fragment_id:
                source_row = candidate
                break
            if candidate.get("group_scan") is True and group_scan_row is None:
                group_scan_row = candidate
        if source_row is None:
            source_row = group_scan_row
        if source_row is None:
            raise StoreError(f"No source image is stored for fragment {label}.")
        storage_path = _row_str(source_row, "storage_path")
        media_type = _row_str(source_row, "media_type")

        infos.append(
            _PlacementInfo(
                fragment_id=fragment_id,
                fragment_label=label,
                outline_polygon=polygon,
                rotation_radians=rotation,
                translation_x=tx,
                translation_y=ty,
                source_storage_path=storage_path,
                source_media_type=media_type,
            )
        )
    return infos


def _apply_pose(
    points: np.ndarray, rotation: float, tx: float, ty: float
) -> np.ndarray:
    """Apply a rigid pose to an (N, 2) point array."""
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    rotation_matrix = np.array([[cosine, -sine], [sine, cosine]])
    result: np.ndarray = (rotation_matrix @ points.T).T + np.array([tx, ty])
    return result


def find_top_assembly_id(store: ProjectStore) -> uuid.UUID | None:
    """Return the id of the top-scoring stored assembly, or None."""
    best_id: uuid.UUID | None = None
    best_score = -math.inf
    for row in store.list_rows("assembly_hypothesis"):
        scores_raw = row.get("scores")
        if not isinstance(scores_raw, list) or not scores_raw:
            continue
        first = scores_raw[0]
        if not isinstance(first, dict):
            continue
        value = first.get("value")
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        score = float(value)
        if score > best_score:
            best_score = score
            best_id = _row_uuid(row, "id")
    return best_id


def render_assembly(
    store: ProjectStore,
    out_path: Path,
    *,
    assembly_id: uuid.UUID | None = None,
    background: tuple[int, int, int] = (30, 30, 30),
) -> dict[str, object]:
    """Render a stored assembly to a PNG composite.

    Returns a record describing what was rendered. The canvas is computed
    from the placed fragment outlines at their assembled poses. Each fragment
    is masked by its stored outline and warped by its placement pose. No
    ground truth is drawn.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("render_assembly reads from a ProjectStore.")
    if assembly_id is None:
        assembly_id = find_top_assembly_id(store)
        if assembly_id is None:
            raise StoreError("The project stores no assembly to render.")

    infos = _load_placement_infos(store, assembly_id)
    if not infos:
        raise StoreError("The assembly has no placements to render.")

    # Sort by fragment id for deterministic compositing order.
    infos.sort(key=lambda info: str(info.fragment_id))

    # Compute canvas bounds from posed outlines.
    all_points: list[np.ndarray] = []
    for info in infos:
        polygon = np.asarray(info.outline_polygon, dtype=np.float64)
        posed = _apply_pose(
            polygon, info.rotation_radians, info.translation_x, info.translation_y
        )
        all_points.append(posed)
    all_coords = np.concatenate(all_points, axis=0)
    min_x = float(all_coords[:, 0].min())
    min_y = float(all_coords[:, 1].min())
    max_x = float(all_coords[:, 0].max())
    max_y = float(all_coords[:, 1].max())
    margin = 20.0
    canvas_min_x = min_x - margin
    canvas_min_y = min_y - margin
    canvas_width = math.ceil(max_x - min_x + 2 * margin)
    canvas_height = math.ceil(max_y - min_y + 2 * margin)
    if canvas_width <= 0 or canvas_height <= 0:
        raise StoreError("The assembly has zero extent.")
    # Cap canvas size to avoid excessive memory.
    max_dimension = 4096
    if canvas_width > max_dimension or canvas_height > max_dimension:
        scale = max_dimension / max(canvas_width, canvas_height)
        canvas_width = int(canvas_width * scale)
        canvas_height = int(canvas_height * scale)
    else:
        scale = 1.0

    canvas = np.full((canvas_height, canvas_width, 3), background, dtype=np.uint8)

    rendered_fragments: list[dict[str, object]] = []
    for info in infos:
        payload = store.read_original(info.source_storage_path)
        image_rgb = _load_image_rgb(payload, info.source_media_type)
        img_height, img_width = image_rgb.shape[:2]

        # Build the fragment mask from its outline polygon (in the
        # fragment's source_pixels frame, which is the image pixel frame).
        polygon = np.asarray(info.outline_polygon, dtype=np.float64)
        mask = np.zeros((img_height, img_width), dtype=np.uint8)
        integer_polygon = np.round(polygon).astype(np.int32)
        cv2.fillPoly(mask, [integer_polygon], color=255)

        # Apply the mask to the image.
        masked = cv2.bitwise_and(image_rgb, image_rgb, mask=mask)

        # Build the warp: source image pixels -> canvas pixels.
        # The placement pose maps fragment frame -> page frame.
        # Canvas pixel = (page point - canvas_min) * scale.
        cosine = math.cos(info.rotation_radians)
        sine = math.sin(info.rotation_radians)
        # Affine: [x'] = [cos -sin] [x] + [tx - canvas_min_x]
        #         [y']   [sin  cos] [y]   [ty - canvas_min_y]
        # then scale by `scale`.
        offset_x = (info.translation_x - canvas_min_x) * scale
        offset_y = (info.translation_y - canvas_min_y) * scale
        warp_matrix = np.array(
            [
                [cosine * scale, -sine * scale, offset_x],
                [sine * scale, cosine * scale, offset_y],
            ],
            dtype=np.float64,
        )
        warped = cv2.warpAffine(
            masked,
            warp_matrix,
            (canvas_width, canvas_height),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0, 0, 0),
        )
        warped_mask = cv2.warpAffine(
            mask,
            warp_matrix,
            (canvas_width, canvas_height),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )

        # Composite: where the warped mask is set, take the warped pixels.
        alpha = (warped_mask.astype(np.float64) / 255.0)[:, :, None]
        canvas = (
            canvas.astype(np.float64) * (1.0 - alpha)
            + warped.astype(np.float64) * alpha
        ).astype(np.uint8)

        rendered_fragments.append(
            {
                "fragment_id": str(info.fragment_id),
                "label": info.fragment_label,
                "rotation_degrees": round(math.degrees(info.rotation_radians), 6),
                "translation_px": (
                    round(info.translation_x, 6),
                    round(info.translation_y, 6),
                ),
            }
        )

    # Write the PNG.
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result_image = Image.fromarray(canvas, mode="RGB")
    result_image.save(out_path, "PNG")

    return {
        "record": "AssemblyRender",
        "assembly_id": str(assembly_id),
        "out_path": str(out_path),
        "canvas_width": canvas_width,
        "canvas_height": canvas_height,
        "canvas_scale": scale,
        "placed_fragment_count": len(infos),
        "fragments": rendered_fragments,
        "ground_truth_drawn": False,
    }
