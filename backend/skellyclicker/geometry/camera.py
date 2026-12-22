"""Camera models: the stored schema and the numeric operations on it.

Conventions (docs/rewrite/components/05):

- Pixels are OpenCV's: pixel centers at integer coordinates, the same as our label convention
  (README §4), so calibration pixels and label pixels need no offset.
- ``R``, ``t`` map world to camera: ``X_cam = R @ X_world + t``. The camera looks down +z.
- Distortion is OpenCV's pinhole model, ``(k1, k2, p1, p2[, k3[, k4, k5, k6]])``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, field_validator

# Undistortion: fixed-point iteration as in OpenCV's cvUndistortPoints, run to convergence.
UNDISTORT_MAX_ITERATIONS = 100
UNDISTORT_TOLERANCE = 1e-14
# A point closer to the camera plane than this (in camera z) counts as behind the camera.
MIN_DEPTH = 1e-9


class CameraModel(BaseModel):
    """One calibrated camera, as stored in a group's ``calibration.json``."""

    model_config = ConfigDict(extra="forbid")

    camera_id: str  # the section name in the source file; unique within a calibration
    name: str  # the camera's ``name`` in the source file (often the video's file name)
    image_size: tuple[int, int]  # (width, height) the calibration was made at
    K: list[list[float]]  # 3x3: [[fx, 0, cx], [0, fy, cy], [0, 0, 1]] (no skew, as OpenCV)
    dist: list[float]  # OpenCV order: k1, k2, p1, p2[, k3[, k4, k5, k6]]
    model: Literal["pinhole"] = "pinhole"
    R: list[list[float]]  # world → camera rotation, 3x3
    t: list[float]  # world → camera translation

    @field_validator("K", "R")
    @classmethod
    def _three_by_three(cls, value: list[list[float]]) -> list[list[float]]:
        if len(value) != 3 or any(len(row) != 3 for row in value):
            raise ValueError("must be a 3x3 matrix")
        if not all(math.isfinite(v) for row in value for v in row):
            raise ValueError("must be finite")
        return value

    @field_validator("K")
    @classmethod
    def _intrinsics(cls, value: list[list[float]]) -> list[list[float]]:
        (fx, skew, _), (zero, fy, _), last = value
        if not (fx > 0 and fy > 0):
            raise ValueError("focal lengths must be positive")
        if skew != 0 or zero != 0 or list(last) != [0, 0, 1]:
            raise ValueError("must be [[fx, 0, cx], [0, fy, cy], [0, 0, 1]] (skew isn't supported)")
        return value

    @field_validator("t")
    @classmethod
    def _three(cls, value: list[float]) -> list[float]:
        if len(value) != 3 or not all(math.isfinite(v) for v in value):
            raise ValueError("must be 3 finite numbers")
        return value

    @field_validator("dist")
    @classmethod
    def _dist(cls, value: list[float]) -> list[float]:
        if len(value) not in (4, 5, 8):
            raise ValueError(
                f"{len(value)} distortion coefficients: expected 4, 5 or 8 "
                "(k1, k2, p1, p2[, k3[, k4, k5, k6]]); thin-prism and tilt models aren't supported"
            )
        if not all(math.isfinite(v) for v in value):
            raise ValueError("must be finite")
        return value

    @field_validator("image_size")
    @classmethod
    def _size(cls, value: tuple[int, int]) -> tuple[int, int]:
        if value[0] <= 0 or value[1] <= 0:
            raise ValueError("must be positive")
        return value


@dataclass(frozen=True)
class Camera:
    """Numeric form of a :class:`CameraModel`, possibly rescaled to a video's size."""

    camera_id: str
    width: int
    height: int
    K: np.ndarray  # 3x3
    dist: np.ndarray  # 8: k1, k2, p1, p2, k3, k4, k5, k6 (missing ones are 0)
    R: np.ndarray  # 3x3
    t: np.ndarray  # 3

    @classmethod
    def from_model(cls, model: CameraModel, size: tuple[int, int] | None = None) -> Camera:
        """``size``: the video's (width, height) when it is a uniform rescale of the calibration's."""
        K = np.array(model.K, dtype=float)
        width, height = model.image_size
        if size is not None and tuple(size) != (width, height):
            s = uniform_scale(model.image_size, size)
            if s is None:
                raise ValueError(
                    f"camera {model.camera_id}: {size[0]}x{size[1]} is not a uniform rescale of "
                    f"{width}x{height}"
                )
            K = scale_intrinsics(K, s)
            width, height = size
        dist = np.zeros(8)
        dist[: len(model.dist)] = model.dist
        return cls(
            camera_id=model.camera_id,
            width=width,
            height=height,
            K=K,
            dist=dist,
            R=np.array(model.R, dtype=float),
            t=np.array(model.t, dtype=float),
        )

    @property
    def center(self) -> np.ndarray:
        """Camera center in world coordinates: ``-Rᵀ t``."""
        return -self.R.T @ self.t

    def to_camera(self, points: np.ndarray) -> np.ndarray:
        """World points (N, 3) → camera coordinates (N, 3)."""
        return np.asarray(points, dtype=float) @ self.R.T + self.t

    def distort(self, normalized: np.ndarray) -> np.ndarray:
        """Undistorted normalized coordinates (N, 2) → pixels (N, 2)."""
        x, y = normalized[:, 0], normalized[:, 1]
        k1, k2, p1, p2, k3, k4, k5, k6 = self.dist
        r2 = x * x + y * y
        radial = (1 + r2 * (k1 + r2 * (k2 + r2 * k3))) / (1 + r2 * (k4 + r2 * (k5 + r2 * k6)))
        xd = x * radial + 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
        yd = y * radial + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
        K = self.K
        return np.stack([K[0, 0] * xd + K[0, 2], K[1, 1] * yd + K[1, 2]], axis=1)

    def project(self, points: np.ndarray) -> np.ndarray:
        """World points (N, 3) → pixels (N, 2); NaN for points at or behind the camera plane."""
        local = self.to_camera(np.atleast_2d(points))
        z = local[:, 2]
        front = z > MIN_DEPTH
        safe_z = np.where(front, z, 1.0)
        pixels = self.distort(local[:, :2] / safe_z[:, None])
        pixels[~front] = np.nan
        return pixels

    def undistort(self, pixels: np.ndarray) -> np.ndarray:
        """Pixels (N, 2) → undistorted normalized coordinates (N, 2).

        OpenCV's fixed-point iteration (``cv2.undistortPoints`` without R/P), run until the
        update is below ``UNDISTORT_TOLERANCE`` instead of a fixed 5 iterations."""
        pixels = np.atleast_2d(np.asarray(pixels, dtype=float))
        K = self.K
        yd = (pixels[:, 1] - K[1, 2]) / K[1, 1]
        xd = (pixels[:, 0] - K[0, 2]) / K[0, 0]
        k1, k2, p1, p2, k3, k4, k5, k6 = self.dist
        x, y = xd.copy(), yd.copy()
        for _ in range(UNDISTORT_MAX_ITERATIONS):
            r2 = x * x + y * y
            icdist = (1 + r2 * (k4 + r2 * (k5 + r2 * k6))) / (1 + r2 * (k1 + r2 * (k2 + r2 * k3)))
            dx = 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
            dy = p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
            nx, ny = (xd - dx) * icdist, (yd - dy) * icdist
            done = np.nanmax(np.abs(np.concatenate([nx - x, ny - y])), initial=0.0)
            x, y = nx, ny
            if done < UNDISTORT_TOLERANCE:
                break
        return np.stack([x, y], axis=1)


def rodrigues(rvec: list[float] | np.ndarray) -> np.ndarray:
    """Rotation vector → 3x3 rotation matrix (as ``cv2.Rodrigues``)."""
    r = np.asarray(rvec, dtype=float).reshape(3)
    theta = float(np.linalg.norm(r))
    if theta < 1e-12:
        return np.eye(3)
    k = r / theta
    Kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(theta) * Kx + (1 - math.cos(theta)) * (Kx @ Kx)


def uniform_scale(calibrated: tuple[int, int], video: tuple[int, int]) -> float | None:
    """The factor if ``video`` is ``calibrated`` scaled uniformly (same aspect ratio), else None.

    Allows the width/height rounding an encoder does (half a pixel in either dimension)."""
    cw, ch = calibrated
    vw, vh = video
    s = vw / cw
    if abs(ch * s - vh) <= 0.5 + 1e-9:
        return s
    return None


def scale_intrinsics(K: np.ndarray, s: float) -> np.ndarray:
    """Intrinsics for the image scaled by ``s``.

    Pixel centers sit at integers, so pixel *edges* scale: ``x' + 0.5 = s (x + 0.5)``. Focal
    lengths scale by ``s``; the principal point by ``s (c + 0.5) - 0.5``."""
    out = np.array(K, dtype=float)
    out[0, 0] *= s
    out[1, 1] *= s
    out[0, 2] = s * (out[0, 2] + 0.5) - 0.5
    out[1, 2] = s * (out[1, 2] + 0.5) - 0.5
    return out
