"""Reading calibration files into :class:`CameraModel` lists (docs/rewrite/components/05 §Calibration import).

Supported: anipose ``calibration.toml`` and FreeMoCap's camera calibration TOMLs, old and new.
They share one layout: a table per camera with ``name``, ``size`` ([width, height]),
``matrix`` (3x3), ``distortions`` and ``rotation`` (Rodrigues) + ``translation``, both world →
camera. Newer FreeMoCap files add ``world_orientation`` (camera → world rotation) and
``world_position`` (camera center); when present they must agree with ``rotation`` /
``translation``, so a file that mixes conventions fails instead of drawing wrong geometry.
Other tables (``metadata``) are ignored.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import ValidationError

from skellyclicker.geometry.camera import CameraModel, rodrigues

SourceFormat = Literal["freemocap", "freemocap_anipose", "anipose"]
Units = Literal["mm", "m", "arbitrary"]


class CalibrationFormatError(ValueError):
    """The file isn't a calibration we can read; the message says what is wrong, and where."""


@dataclass
class ParsedCalibration:
    cameras: list[CameraModel]
    source_format: SourceFormat
    units: Units
    source_hash: str  # sha256 of the file's bytes
    reprojection_error_px: float | None = None  # as the calibration tool reported it
    warnings: list[str] = field(default_factory=list)


def read_calibration(path: str | Path) -> ParsedCalibration:
    path = Path(path)
    data = path.read_bytes()
    try:
        doc = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise CalibrationFormatError(f"{path.name} is not a TOML file: {exc}") from exc
    return parse_calibration(doc, source_hash=hashlib.sha256(data).hexdigest(), label=path.name)


def parse_calibration(
    doc: dict[str, Any], *, source_hash: str = "", label: str = "file"
) -> ParsedCalibration:
    sections = {k: v for k, v in doc.items() if isinstance(v, dict) and "matrix" in v}
    if not sections:
        raise CalibrationFormatError(
            f"{label} has no camera tables (a table with name, size, matrix, distortions, "
            "rotation and translation per camera)"
        )
    cameras: list[CameraModel] = []
    has_world = False
    for key, section in sections.items():
        cameras.append(_camera(key, section, label))
        has_world = has_world or "world_orientation" in section or "world_position" in section
    names = [c.name for c in cameras]
    if len(set(names)) != len(names):
        raise CalibrationFormatError(f"{label}: camera names repeat: {names}")

    metadata = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
    board = metadata.get("board") if isinstance(metadata.get("board"), dict) else {}
    if has_world or "square_length_mm" in board:
        source_format: SourceFormat = "freemocap"
    elif "charuco_square_size" in metadata:
        source_format = "freemocap_anipose"
    else:
        source_format = "anipose"
    # FreeMoCap measures the board in mm; anipose in whatever unit its config used.
    units: Units = "arbitrary" if source_format == "anipose" else "mm"
    error = metadata.get("reprojection_error_px")
    return ParsedCalibration(
        cameras=cameras,
        source_format=source_format,
        units=units,
        source_hash=source_hash,
        reprojection_error_px=float(error) if isinstance(error, int | float) else None,
    )


def _camera(key: str, section: dict[str, Any], label: str) -> CameraModel:
    where = f"{label} [{key}]"
    if section.get("fisheye"):
        raise CalibrationFormatError(f"{where}: fisheye calibrations aren't supported yet")
    missing = [
        f for f in ("size", "matrix", "distortions", "rotation", "translation") if f not in section
    ]
    if missing:
        raise CalibrationFormatError(f"{where}: missing {', '.join(missing)}")
    try:
        rotation = np.asarray(section["rotation"], dtype=float)
        if rotation.shape == (3,):
            R = rodrigues(rotation)
        elif rotation.shape == (3, 3):
            R = rotation
        else:
            raise CalibrationFormatError(
                f"{where}: rotation must be a Rodrigues vector (3) or a 3x3 matrix"
            )
        if not np.allclose(R @ R.T, np.eye(3), atol=1e-6) or np.linalg.det(R) < 0:
            raise CalibrationFormatError(f"{where}: rotation is not a rotation matrix")
        t = np.asarray(section["translation"], dtype=float).reshape(-1)
        size = section["size"]
        if not (isinstance(size, list) and len(size) == 2):
            raise CalibrationFormatError(f"{where}: size must be [width, height]")
        camera = CameraModel(
            camera_id=str(key),
            name=str(section.get("name", key)),
            image_size=(int(size[0]), int(size[1])),
            K=[[float(v) for v in row] for row in section["matrix"]],
            dist=[float(v) for v in np.asarray(section["distortions"], dtype=float).reshape(-1)],
            R=R.tolist(),
            t=t.tolist(),
        )
    except CalibrationFormatError:
        raise
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise CalibrationFormatError(f"{where}: {problems}") from exc
    except (TypeError, ValueError) as exc:
        raise CalibrationFormatError(f"{where}: {exc}") from exc

    center = -R.T @ t
    tolerance = max(1e-3, 1e-6 * float(np.linalg.norm(center)))
    if "world_position" in section:
        position = np.asarray(section["world_position"], dtype=float).reshape(-1)
        if position.shape != (3,) or np.linalg.norm(position - center) > tolerance:
            raise CalibrationFormatError(
                f"{where}: world_position {position.tolist()} disagrees with the camera center "
                f"-Rᵀt = {center.tolist()} from rotation and translation"
            )
    if "world_orientation" in section:
        orientation = np.asarray(section["world_orientation"], dtype=float)
        if orientation.shape != (3, 3) or not np.allclose(orientation, R.T, atol=1e-6):
            raise CalibrationFormatError(
                f"{where}: world_orientation is not the inverse of rotation (expected Rᵀ)"
            )
    return camera
