"""Testing camera ↔ video assignments with labels (docs/rewrite/components/05 §Camera ↔ video matching).

Every assignment of calibration cameras to the group's videos (among size-compatible pairs) is
scored by triangulating the group's labeled points and measuring reprojection error; the best
is preselected for the user to confirm.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from skellyclicker.core.models import Video
from skellyclicker.geometry.calibration import Calibration
from skellyclicker.geometry.camera import Camera, uniform_scale
from skellyclicker.geometry.triangulate import reprojection_errors, triangulate_normalized

# Only the user's own placements are independent evidence: accepted projections and predictions
# would make the geometry confirm itself.
INDEPENDENT_ORIGINS = frozenset({"human", "imported"})
MAX_ASSIGNMENTS = 50_000
MAX_POINTS = 300


class MatchTestError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class MultiViewPoints:
    keys: list[tuple[int, str]]  # (shared frame index, keypoint_id) per point
    pixels: np.ndarray  # (N, V, 2), NaN where the view has no independent visible observation


def collect_points(
    rows: Mapping[tuple[Any, ...], Mapping[str, Any]],
    videos: list[Video],
    offsets: Mapping[str, int] | None = None,
    *,
    min_views: int = 2,
) -> MultiViewPoints:
    """Independent, visible observations by moment, for points seen in at least ``min_views`` videos.

    ``rows`` is the labels table (key ``(video_id, frame_index, keypoint_id)``). Shared frame
    index ``i`` is frame ``i + offsets[video_id]`` of each video (01 §Sync)."""
    offsets = offsets or {}
    column = {v.video_id: j for j, v in enumerate(videos)}
    found: dict[tuple[int, str], dict[int, tuple[float, float]]] = {}
    for (video_id, frame_index, keypoint_id), row in rows.items():
        j = column.get(video_id)
        if j is None or row.get("origin") not in INDEPENDENT_ORIGINS:
            continue
        if row.get("visibility") != "visible" or row.get("x") is None or row.get("y") is None:
            continue
        shared = int(frame_index) - offsets.get(video_id, 0)
        found.setdefault((shared, keypoint_id), {})[j] = (float(row["x"]), float(row["y"]))
    keys = sorted(k for k, views in found.items() if len(views) >= min_views)
    pixels = np.full((len(keys), len(videos), 2), np.nan)
    for i, k in enumerate(keys):
        for j, xy in found[k].items():
            pixels[i, j] = xy
    return MultiViewPoints(keys=keys, pixels=pixels)


@dataclass(frozen=True)
class AssignmentScore:
    assignment: dict[str, str]  # video_id → camera_id
    rescaled: list[str]  # video_ids whose camera is a uniform rescale
    median_error_px: float  # median over points of their mean reprojection error (inf if most fail)
    mean_error_px: float  # over valid points
    points: int
    failed_points: int  # behind a camera or no finite solution


def _compatible(calibration: Calibration, video: Video) -> list[tuple[str, bool]]:
    size = (video.width, video.height)
    out = []
    for cam in calibration.cameras:
        if tuple(cam.image_size) == size:
            out.append((cam.camera_id, False))
        elif uniform_scale(cam.image_size, size) is not None:
            out.append((cam.camera_id, True))
    return out


def score_assignments(
    calibration: Calibration, videos: list[Video], points: MultiViewPoints, *, top: int = 5
) -> list[AssignmentScore]:
    """Scores of the best ``top`` complete assignments, best first."""
    if len(points.keys) == 0:
        raise MatchTestError(
            "not_enough_labels",
            "label at least one keypoint in two or more views at the same moment first "
            "(three or more views tell assignments apart much better)",
        )
    options = [_compatible(calibration, v) for v in videos]
    for v, opts in zip(videos, options, strict=True):
        if not opts:
            raise MatchTestError(
                "no_compatible_camera",
                f"no camera in the calibration has the size of {v.camera_id or v.path} "
                f"({v.width}x{v.height}), or a uniform rescale of it",
            )
    count = _count_injective(options)
    if count > MAX_ASSIGNMENTS:
        raise MatchTestError(
            "too_many_assignments",
            f"{count} possible assignments; set some cameras by hand first",
        )
    pixels = points.pixels
    if len(pixels) > MAX_POINTS:
        pixels = pixels[np.linspace(0, len(pixels) - 1, MAX_POINTS).round().astype(int)]

    # Undistort each video's pixels once per compatible camera.
    cams: dict[tuple[int, str], Camera] = {}
    normalized: dict[tuple[int, str], np.ndarray] = {}
    for j, (v, opts) in enumerate(zip(videos, options, strict=True)):
        for cid, _ in opts:
            cam = Camera.from_model(calibration.camera(cid), (v.width, v.height))
            cams[(j, cid)] = cam
            normalized[(j, cid)] = cam.undistort(pixels[:, j])

    scores: list[AssignmentScore] = []
    for choice in itertools.product(*options):
        ids = [cid for cid, _ in choice]
        if len(set(ids)) != len(ids):
            continue
        cam_list = [cams[(j, cid)] for j, cid in enumerate(ids)]
        norm = np.stack([normalized[(j, cid)] for j, cid in enumerate(ids)], axis=1)
        pts, valid = triangulate_normalized(cam_list, norm)
        errors, valid = reprojection_errors(cam_list, pts, pixels, valid)
        # errors is NaN where a view has no pixel and on every invalid point's row.
        filled = np.where(valid[:, None], errors, 0.0)
        counts = np.isfinite(np.where(valid[:, None], errors, np.nan)).sum(axis=1)
        sums = np.nansum(filled, axis=1)
        per_point = np.where(valid, sums / np.maximum(counts, 1), math.inf)
        finite = per_point[np.isfinite(per_point)]
        scores.append(
            AssignmentScore(
                assignment={v.video_id: cid for v, cid in zip(videos, ids, strict=True)},
                rescaled=[v.video_id for v, (_, r) in zip(videos, choice, strict=True) if r],
                median_error_px=float(np.median(per_point)),
                mean_error_px=float(finite.mean()) if len(finite) else math.inf,
                points=len(per_point),
                failed_points=int((~valid).sum()),
            )
        )
    scores.sort(key=lambda s: (s.median_error_px, s.failed_points, s.mean_error_px))
    return scores[:top]


def _count_injective(options: list[list[tuple[str, bool]]]) -> int:
    """Number of assignments (upper bound when options differ; exact when all are the same)."""
    total = 1
    for opts in options:
        total *= len(opts)
    distinct = {cid for opts in options for cid, _ in opts}
    if all(len(o) == len(distinct) for o in options):
        return math.perm(len(distinct), len(options))
    return total
