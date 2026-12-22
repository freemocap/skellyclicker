"""Synthetic camera rigs for tests and the shared geometry test vectors (05 §Testing)."""

from __future__ import annotations

import numpy as np

from skellyclicker.geometry.camera import CameraModel

STRONG_DIST = [-0.28, 0.09, 0.0012, -0.0009, -0.012]
RATIONAL_DIST = [0.4, -0.05, 0.0005, 0.0003, 0.002, 0.55, -0.02, 0.003]


def look_at(center, target=(0.0, 0.0, 0.0), up=(0.0, 0.0, 1.0)) -> tuple[np.ndarray, np.ndarray]:
    """World → camera (R, t) for a camera at ``center`` looking at ``target`` (+z forward, +y down)."""
    center = np.asarray(center, dtype=float)
    z = np.asarray(target, dtype=float) - center
    z /= np.linalg.norm(z)
    x = np.cross(z, up)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    R = np.stack([x, y, z])
    return R, -R @ center


def camera(
    camera_id: str,
    center,
    *,
    size=(1280, 720),
    f=1100.0,
    dist=STRONG_DIST,
    name: str | None = None,
    target=(0.0, 0.0, 0.0),
) -> CameraModel:
    R, t = look_at(center, target)
    w, h = size
    return CameraModel(
        camera_id=camera_id,
        name=name or camera_id,
        image_size=size,
        K=[[f, 0.0, (w - 1) / 2 + 7.3], [0.0, f * 1.01, (h - 1) / 2 - 4.1], [0.0, 0.0, 1.0]],
        dist=list(dist),
        R=R.tolist(),
        t=t.tolist(),
    )


def rig(n: int = 4, **kw) -> list[CameraModel]:
    centers = [
        (2000.0, 0.0, 800.0),
        (0.0, 2200.0, 900.0),
        (-1800.0, -1500.0, 1000.0),
        (1500.0, -1900.0, 600.0),
        (-2100.0, 800.0, 1200.0),
    ]
    return [camera(f"cam_{i}", centers[i], **kw) for i in range(n)]


def scene_points(n: int = 40, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.uniform([-300, -300, 0], [300, 300, 500], size=(n, 3))


def camera_toml(cameras: list[CameraModel], *, world: bool = False, metadata: str = "") -> str:
    """A FreeMoCap/anipose-style TOML for ``cameras`` (Rodrigues rotation)."""
    out = []
    for c in cameras:
        R = np.array(c.R)
        rvec = rotation_vector(R)
        lines = [
            f'["{c.camera_id}"]',
            f'name = "{c.name}"',
            f"size = [{c.image_size[0]}, {c.image_size[1]}]",
            f"matrix = {c.K!r}",
            f"distortions = {c.dist!r}",
            f"rotation = {rvec.tolist()!r}",
            f"translation = {c.t!r}",
        ]
        if world:
            lines.append(f"world_orientation = {R.T.tolist()!r}")
            lines.append(f"world_position = {(-R.T @ np.array(c.t)).tolist()!r}")
        out.append("\n".join(lines))
    if metadata:
        out.append(metadata)
    return "\n\n".join(out) + "\n"


def rotation_vector(R: np.ndarray) -> np.ndarray:
    """Inverse of Rodrigues, stable near 0 and π."""
    w = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
    theta = np.arctan2(np.linalg.norm(w) / 2, (np.trace(R) - 1) / 2)
    if theta < 1e-12:
        return np.zeros(3)
    if np.linalg.norm(w) > 1e-6:
        return w / np.linalg.norm(w) * theta
    values, vectors = np.linalg.eig(R)
    axis = np.real(vectors[:, np.argmin(np.abs(values - 1))])
    return axis / np.linalg.norm(axis) * theta
