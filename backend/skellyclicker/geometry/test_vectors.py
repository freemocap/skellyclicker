"""Shared geometry test vectors (docs/rewrite/components/05 §Shared implementation).

``python -m skellyclicker.geometry.test_vectors`` writes ``frontend/tests/unit/geometry_test_vectors.json``.
pytest checks that the file matches what this module produces now; vitest checks the browser
port (``camera-geometry.ts``) against it to 1e-6 px. Synthetic cameras only: strong radial and
tangential distortion, the rational model, a portrait FreeMoCap-like camera whose barrel
distortion folds back, a rescaled camera, and non-identity rotations everywhere.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from skellyclicker.geometry.camera import Camera, CameraModel
from skellyclicker.geometry.epipolar import depth_range, epipolar_polylines, pixel_ray, valid_radius
from skellyclicker.geometry.testing import RATIONAL_DIST, camera, rig, scene_points
from skellyclicker.geometry.triangulate import leave_one_out, triangulate

VERSION = 1
DEFAULT_PATH = (
    Path(__file__).resolve().parents[3]
    / "frontend"
    / "tests"
    / "unit"
    / "geometry_test_vectors.json"
)


def _cameras() -> list[Camera]:
    models: list[CameraModel] = rig(4)
    models.append(
        camera("rational", (1600, 900, 1500), dist=RATIONAL_DIST, size=(1280, 720), f=900)
    )
    models.append(
        camera(
            "portrait",
            (-900, 2100, 700),
            size=(720, 1280),
            f=880,
            dist=[-0.3, 0.0, 0.0, 0.0, 0.0],
        )
    )
    cams = [Camera.from_model(m) for m in models]
    # A uniform rescale: a 1280x720 calibration used on a 640x360 video.
    half = Camera.from_model(models[1].model_copy(update={"camera_id": "cam_1_half"}), (640, 360))
    return [*cams, half]


def _camera_json(c: Camera) -> dict[str, Any]:
    return {
        "camera_id": c.camera_id,
        "image_size": [c.width, c.height],
        "K": c.K.tolist(),
        "dist": c.dist.tolist(),
        "R": c.R.tolist(),
        "t": c.t.tolist(),
    }


def _nullable(rows: np.ndarray) -> list[list[float] | None]:
    return [None if not np.all(np.isfinite(r)) else [float(v) for v in r] for r in rows]


def _grid(values: np.ndarray) -> list[list[float | None]]:
    return [[None if not np.isfinite(e) else float(e) for e in row] for row in values]


def build() -> dict[str, Any]:
    cams = _cameras()
    by_id = {c.camera_id: c for c in cams}
    pts = scene_points(12, seed=11)
    # One point behind most cameras' image planes is impossible to see; add one at a camera's back.
    behind = by_id["cam_0"].center + (by_id["cam_0"].center - pts[0])
    project_points = np.vstack([pts, behind[None]])

    project = [
        {
            "camera": c.camera_id,
            "points": project_points.tolist(),
            "pixels": _nullable(c.project(project_points)),
        }
        for c in cams
    ]

    rng = np.random.default_rng(12)
    undistort = []
    for c in cams:
        px = np.column_stack([rng.uniform(0, c.width - 1, 20), rng.uniform(0, c.height - 1, 20)])
        undistort.append(
            {"camera": c.camera_id, "pixels": px.tolist(), "normalized": c.undistort(px).tolist()}
        )

    triangulate_cases = []
    for ids, noise in [
        (["cam_0", "cam_1", "cam_2", "cam_3"], 0.0),
        (["cam_0", "cam_1", "rational", "portrait"], 1.5),
        (["cam_2", "cam_1_half"], 0.4),
    ]:
        group = [by_id[i] for i in ids]
        pixels = np.stack([c.project(pts) for c in group], axis=1)
        pixels = pixels + rng.normal(0, noise, pixels.shape) if noise else pixels
        pixels[0, 1:] = np.nan  # one view only: no point
        pixels[1, 0] = np.nan  # the rest of the views
        tri = triangulate(group, pixels)
        loo, others = leave_one_out(group, pixels)
        triangulate_cases.append(
            {
                "cameras": ids,
                "pixels": [_nullable(p) for p in pixels],
                "points": _nullable(tri.points),
                "errors": _grid(tri.errors),
                "loo": _grid(loo),
                "others": _grid(others),
            }
        )

    epipolar = []
    near, far = depth_range(cams[:4])
    for src_id, tgt_id in [
        ("cam_0", "cam_1"),
        ("cam_1", "rational"),
        ("cam_2", "portrait"),
        ("portrait", "cam_3"),
        ("cam_3", "cam_1_half"),
    ]:
        src, tgt = by_id[src_id], by_id[tgt_id]
        for pixel in src.project(pts[:3]):
            origin, direction = pixel_ray(src, (float(pixel[0]), float(pixel[1])))
            lines = epipolar_polylines(tgt, origin, direction, near, far, 96)
            epipolar.append(
                {
                    "source": src_id,
                    "target": tgt_id,
                    "pixel": pixel.tolist(),
                    "origin": origin.tolist(),
                    "direction": direction.tolist(),
                    "near": near,
                    "far": far,
                    "samples": 96,
                    "lines": [line.tolist() for line in lines],
                }
            )

    return {
        "version": VERSION,
        "tolerance_px": 1e-6,
        "cameras": [_camera_json(c) for c in cams],
        "valid_radius": {c.camera_id: valid_radius(c) for c in cams},
        "depth_range": {"cameras": [c.camera_id for c in cams[:4]], "near": near, "far": far},
        "project": project,
        "undistort": undistort,
        "triangulate": triangulate_cases,
        "epipolar": epipolar,
    }


def write(path: Path = DEFAULT_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(build(), indent=1) + "\n")
    return path


if __name__ == "__main__":
    print(write(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH))
