"""Triangulation and reprojection at one moment of a calibrated group (docs/rewrite/components/05
§Triangulation & reprojection suggestions).

Only **independent** observations triangulate: ``origin`` ``human`` or ``imported``, with a
position (visible or occluded). Accepted projections and predictions never do, so suggestions
can't confirm themselves. From ≥ 2 independent views a keypoint gets a 3D point, then:

- views without an observation of it get a *projection* (a suggestion), unless it falls
  behind the camera or outside the image;
- views with an independent observation get its reprojection error, and with ≥ 3 such views
  leave-one-out errors. When a view is over the threshold, the view whose removal leaves the
  others agreeing within it (best agreement wins) is marked ``suspect``: likely the wrong one.

The browser computes the same thing itself for display (``camera-geometry.ts``); this is the
server's version, used to accept projections and for QA.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from skellyclicker.core.models import GroupFile
from skellyclicker.geometry.calibration import Calibration
from skellyclicker.geometry.camera import Camera
from skellyclicker.geometry.triangulate import leave_one_out, triangulate

INDEPENDENT_ORIGINS = frozenset({"human", "imported"})


def is_independent(row: Mapping[str, Any]) -> bool:
    return (
        row.get("origin") in INDEPENDENT_ORIGINS
        and row.get("visibility") in ("visible", "occluded")
        and row.get("x") is not None
        and row.get("y") is not None
    )


@dataclass
class ViewGeometry:
    video_id: str
    frame_index: int
    has_observation: bool
    independent: bool
    projection: tuple[float, float] | None = None  # for views without an observation
    outside: bool = False  # the projection falls outside the image or behind the camera
    error_px: float | None = None  # for independent views
    loo_error_px: float | None = None  # with ≥ 3 independent views
    others_error_px: float | None = None  # the other views' agreement without this one
    suspect: bool = False  # likely the wrong view (see ``moment_geometry``)


@dataclass
class KeypointGeometry:
    keypoint_id: str
    point: tuple[float, float, float] | None
    independent_views: int
    views: list[ViewGeometry] = field(default_factory=list)


@dataclass
class MomentGeometry:
    shared_index: int
    keypoints: list[KeypointGeometry]
    calibrated: list[str]  # video_ids with a usable camera


def moment_geometry(
    gf: GroupFile,
    calibration: Calibration,
    labels_at: Mapping[str, Mapping[str, Mapping[str, Any]]],
    shared_index: int,
    keypoint_ids: list[str],
    threshold_px: float = 5.0,
) -> MomentGeometry:
    """``labels_at``: video_id → keypoint_id → label row, at this moment's frame of each video."""
    offsets = gf.group.sync.offsets if gf.group.sync else {}
    videos = []
    cameras: list[Camera] = []
    for v in gf.active_videos():
        frame = shared_index + offsets.get(v.video_id, 0)
        if calibration.camera_state(v) != "calibrated" or not 0 <= frame < v.frame_count:
            continue
        videos.append((v, frame))
        cameras.append(calibration.numeric_camera(v))
    out = MomentGeometry(
        shared_index=shared_index, keypoints=[], calibrated=[v.video_id for v, _ in videos]
    )
    if len(videos) < 2:
        return out
    n, nv = len(keypoint_ids), len(videos)
    pixels = np.full((n, nv, 2), np.nan)
    rows: list[list[Mapping[str, Any] | None]] = []
    for i, kp in enumerate(keypoint_ids):
        kp_rows = []
        for j, (v, _) in enumerate(videos):
            row = labels_at.get(v.video_id, {}).get(kp)
            kp_rows.append(row)
            if row is not None and is_independent(row):
                pixels[i, j] = (row["x"], row["y"])
        rows.append(kp_rows)
    tri = triangulate(cameras, pixels)
    loo, others = leave_one_out(cameras, pixels)
    for i, kp in enumerate(keypoint_ids):
        independent = int(np.all(np.isfinite(pixels[i]), axis=1).sum())
        point = tuple(float(c) for c in tri.points[i]) if tri.valid[i] else None
        kg = KeypointGeometry(keypoint_id=kp, point=point, independent_views=independent)  # type: ignore[arg-type]
        for j, (v, frame) in enumerate(videos):
            row = rows[i][j]
            vg = ViewGeometry(
                video_id=v.video_id,
                frame_index=frame,
                has_observation=row is not None,
                independent=bool(np.all(np.isfinite(pixels[i, j]))),
            )
            if point is not None:
                if vg.independent:
                    vg.error_px = _f(tri.errors[i, j])
                    vg.loo_error_px = _f(loo[i, j])
                    vg.others_error_px = _f(others[i, j])
                elif row is None:
                    px = cameras[j].project(np.array([point]))[0]
                    inside = bool(
                        np.all(np.isfinite(px))
                        and -0.5 <= px[0] <= v.width - 0.5
                        and -0.5 <= px[1] <= v.height - 0.5
                    )
                    vg.projection = (float(px[0]), float(px[1])) if inside else None
                    vg.outside = not inside
            kg.views.append(vg)
        _mark_suspect(kg, threshold_px)
        out.keypoints.append(kg)
    return out


def _mark_suspect(kg: KeypointGeometry, threshold_px: float) -> None:
    worst = max((v.error_px for v in kg.views if v.error_px is not None), default=None)
    if worst is None or worst <= threshold_px:
        return
    scored = [v for v in kg.views if v.others_error_px is not None]
    if not scored:
        return
    best = min(scored, key=lambda v: v.others_error_px or 0.0)
    if best.others_error_px is not None and best.others_error_px <= threshold_px:
        best.suspect = True


def _f(x: float) -> float | None:
    return float(x) if np.isfinite(x) else None
