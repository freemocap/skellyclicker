"""Triangulation and reprojection error (docs/rewrite/components/05 §Triangulation & reprojection suggestions).

DLT in undistorted normalized coordinates: each view adds the rows ``x P₃ - P₁`` and
``y P₃ - P₂`` of ``P = [R | t]``; the point is the right singular vector of the smallest
singular value. Batched over points: views a point lacks are NaN and contribute zero rows.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from skellyclicker.geometry.camera import MIN_DEPTH, Camera


@dataclass(frozen=True)
class Triangulation:
    points: np.ndarray  # (N, 3) world points; NaN where it failed
    errors: np.ndarray  # (N, V) reprojection error in px per view; NaN where the view has no pixel
    valid: np.ndarray  # (N,) bool: ≥ 2 views, finite solution, in front of every observing camera

    @property
    def mean_errors(self) -> np.ndarray:
        """(N,) mean reprojection error over each point's views (NaN if invalid)."""
        errors = np.where(self.valid[:, None], self.errors, np.nan)
        counts = np.isfinite(errors).sum(axis=1)
        sums = np.nansum(errors, axis=1)
        return np.where(counts > 0, sums / np.maximum(counts, 1), np.nan)


def triangulate_normalized(
    cameras: Sequence[Camera], normalized: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """``normalized``: (N, V, 2) undistorted normalized coordinates, NaN where missing.

    Returns world points (N, 3) and a mask (N,) of points with ≥ 2 views and a finite solution."""
    n = normalized.shape[0]
    present = np.all(np.isfinite(normalized), axis=2)  # (N, V)
    # Condition the system: express translations in units of the rig's size, so the t column
    # (often thousands of mm) doesn't swamp the rotation columns.
    scale = max(float(np.mean([np.linalg.norm(c.t) for c in cameras])), 1e-12)
    P = np.stack([np.hstack([c.R, c.t[:, None] / scale]) for c in cameras])  # (V, 3, 4)
    xy = np.where(present[..., None], normalized, 0.0)
    rows_x = xy[:, :, 0, None] * P[None, :, 2, :] - P[None, :, 0, :]  # (N, V, 4)
    rows_y = xy[:, :, 1, None] * P[None, :, 2, :] - P[None, :, 1, :]
    A = (
        np.concatenate([rows_x, rows_y], axis=1)
        * np.concatenate([present, present], axis=1)[..., None]
    )
    enough = present.sum(axis=1) >= 2
    points = np.full((n, 3), np.nan)
    if enough.any():
        _, _, vt = np.linalg.svd(A[enough])
        h = vt[:, -1, :]  # (M, 4)
        with np.errstate(divide="ignore", invalid="ignore"):
            solved = h[:, :3] / h[:, 3:4]
        ok = np.abs(h[:, 3]) > 1e-12 * np.linalg.norm(h[:, :3], axis=1)
        solved[~ok] = np.nan
        points[enough] = solved * scale
    return points, enough & np.all(np.isfinite(points), axis=1)


def triangulate(cameras: Sequence[Camera], pixels: np.ndarray) -> Triangulation:
    """``pixels``: (N, V, 2), NaN where view ``v`` has no observation of point ``n``."""
    pixels = np.asarray(pixels, dtype=float)
    if pixels.ndim == 2:
        pixels = pixels[None]
    v = pixels.shape[1]
    if v != len(cameras):
        raise ValueError(f"{v} views of pixels for {len(cameras)} cameras")
    normalized = np.full_like(pixels, np.nan)
    for j, cam in enumerate(cameras):
        normalized[:, j] = cam.undistort(pixels[:, j])
    points, valid = triangulate_normalized(cameras, normalized)
    errors, valid = reprojection_errors(cameras, points, pixels, valid)
    return Triangulation(points=points, errors=errors, valid=valid)


def reprojection_errors(
    cameras: Sequence[Camera], points: np.ndarray, pixels: np.ndarray, valid: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Per-view pixel error (N, V), and ``valid`` narrowed to points in front of every observing camera."""
    present = np.all(np.isfinite(pixels), axis=2)
    errors = np.full(present.shape, np.nan)
    valid = valid.copy()
    for j, cam in enumerate(cameras):
        z = cam.to_camera(np.nan_to_num(points))[:, 2]
        valid &= ~present[:, j] | (z > MIN_DEPTH)
        projected = cam.project(np.nan_to_num(points))
        errors[:, j] = np.where(
            present[:, j], np.linalg.norm(projected - pixels[:, j], axis=1), np.nan
        )
    errors[~valid] = np.nan
    points[~valid] = np.nan
    return errors, valid


def leave_one_out(cameras: Sequence[Camera], pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Leave each view out in turn (points with ≥ 3 views; else NaN). Returns two (N, V) arrays:

    - ``loo``: view ``j``'s error against the point triangulated from the other views;
    - ``others``: the mean error of the other views against that point, i.e. how well the rest
      agree without ``j``. The view whose removal leaves the rest agreeing best is the likely
      wrong one (with 3 views ``loo`` alone can't tell: each good view's point is pulled by
      the bad one)."""
    pixels = np.asarray(pixels, dtype=float)
    if pixels.ndim == 2:
        pixels = pixels[None]
    n, v, _ = pixels.shape
    loo = np.full((n, v), np.nan)
    others = np.full((n, v), np.nan)
    present = np.all(np.isfinite(pixels), axis=2)
    for j in range(v):
        rest = pixels.copy()
        rest[:, j] = np.nan
        tri = triangulate(cameras, rest)
        use = present[:, j] & tri.valid & (present.sum(axis=1) >= 3)
        if use.any():
            projected = cameras[j].project(np.nan_to_num(tri.points[use]))
            loo[use, j] = np.linalg.norm(projected - pixels[use, j], axis=1)
            others[use, j] = tri.mean_errors[use]
    return loo, others
