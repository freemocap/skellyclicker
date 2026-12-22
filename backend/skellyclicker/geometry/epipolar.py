"""Epipolar curves (docs/rewrite/components/05 §Epipolar guides).

With lens distortion the epipolar "line" is a curve: the source pixel's ray is sampled at
depths spaced geometrically between ``near`` and ``far``, each sample projected into the target
camera with distortion, and consecutive projections joined. Samples behind the target camera,
or outside the field of view its distortion model is valid for, split the curve.

The browser draws these itself (``camera-geometry.ts``) with exactly this sampling; this is the
reference the shared test vectors are generated from.
"""

from __future__ import annotations

import math

import numpy as np

from skellyclicker.geometry.camera import MIN_DEPTH, Camera

DEFAULT_SAMPLES = 256
TURNING_STEP = 0.002
TURNING_STEPS = 2000  # radii up to 4 (about 76° off-axis)


def pixel_ray(camera: Camera, pixel: tuple[float, float]) -> tuple[np.ndarray, np.ndarray]:
    """(origin, unit direction) in world coordinates of the ray through ``pixel``."""
    x, y = camera.undistort(np.array([pixel], dtype=float))[0]
    d = camera.R.T @ np.array([x, y, 1.0])
    return camera.center, d / np.linalg.norm(d)


def _distorted_radius(camera: Camera, r: float) -> float:
    k1, k2, _, _, k3, k4, k5, k6 = camera.dist
    r2 = r * r
    return r * (1 + r2 * (k1 + r2 * (k2 + r2 * k3))) / (1 + r2 * (k4 + r2 * (k5 + r2 * k6)))


def valid_radius(camera: Camera) -> float:
    """Largest undistorted normalized radius to draw at.

    Radial distortion stops increasing at some radius and folds back, so rays far outside the
    calibrated view would land inside the image a second time. The limit is the first radius
    where the distorted radius stops growing (scanned in ``TURNING_STEP``s), and at most 1.2×
    the radius the image corners undistort to."""
    turning = math.inf
    prev = 0.0
    for i in range(1, TURNING_STEPS + 1):
        r = i * TURNING_STEP
        rd = _distorted_radius(camera, r)
        if not rd > prev:
            turning = (i - 1) * TURNING_STEP
            break
        prev = rd
    corners = np.array(
        [
            [-0.5, -0.5],
            [camera.width - 0.5, -0.5],
            [-0.5, camera.height - 0.5],
            [camera.width - 0.5, camera.height - 0.5],
        ]
    )
    radii = np.linalg.norm(camera.undistort(corners), axis=1)
    radii = radii[np.isfinite(radii)]
    corner_limit = 1.2 * float(radii.max()) if len(radii) else math.inf
    return min(turning, corner_limit)


def epipolar_polylines(
    target: Camera,
    origin: np.ndarray,
    direction: np.ndarray,
    near: float,
    far: float,
    samples: int = DEFAULT_SAMPLES,
) -> list[np.ndarray]:
    """The ray's curve in ``target``'s pixels: a list of (M, 2) polylines (M ≥ 2)."""
    if not (0 < near < far and samples >= 2):
        raise ValueError("epipolar sampling needs 0 < near < far and at least two samples")
    limit = valid_radius(target)
    depths = near * (far / near) ** (np.arange(samples) / (samples - 1))
    local = target.to_camera(origin[None, :] + depths[:, None] * direction[None, :])
    z = local[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        normalized = local[:, :2] / z[:, None]
    usable = (z > MIN_DEPTH) & (np.linalg.norm(normalized, axis=1) <= limit)
    pixels = target.distort(np.where(usable[:, None], normalized, 0.0))
    lines: list[np.ndarray] = []
    start = None
    for i in range(samples + 1):
        if i < samples and usable[i]:
            if start is None:
                start = i
        elif start is not None:
            if i - start >= 2:
                lines.append(pixels[start:i])
            start = None
    return lines


def depth_range(cameras: list[Camera]) -> tuple[float, float]:
    """Sampling range from the rig's size: 1% to 20× the largest distance between camera centers."""
    centers = [c.center for c in cameras]
    size = max(
        (float(np.linalg.norm(a - b)) for i, a in enumerate(centers) for b in centers[i + 1 :]),
        default=0.0,
    )
    if not size > 0:
        size = max((float(np.linalg.norm(c)) for c in centers), default=1.0) or 1.0
    return 0.01 * size, 20.0 * size
