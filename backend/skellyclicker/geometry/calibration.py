"""A group's calibration: the stored file and camera ↔ video matching (docs/rewrite/components/05).

``groups/<group_id>/calibration.json`` holds the canonical cameras (copied on import, so the
project doesn't depend on the source file) and the assignment of cameras to videos. The source
file is never modified.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from skellyclicker.core.ids import new_id
from skellyclicker.core.models import Video, utc_now
from skellyclicker.geometry.calibration_io import SourceFormat, Units
from skellyclicker.geometry.camera import Camera, CameraModel, uniform_scale

CALIBRATION_FILE = "calibration.json"
CALIBRATION_SCHEMA_VERSION = 1

CameraState = Literal["calibrated", "none", "needs_match", "size_mismatch"]


class CameraAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: str
    # The video is a uniform rescale of the calibration's image size: intrinsics are scaled.
    rescale: bool = False
    matched_by: Literal["name", "user", "test"] = "user"


class Calibration(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    schema_version: int = CALIBRATION_SCHEMA_VERSION
    calibration_id: str = Field(default_factory=new_id)
    source_path: str
    source_hash: str
    source_format: SourceFormat
    units: Units
    imported_at: datetime = Field(default_factory=utc_now)
    reprojection_error_px: float | None = None  # as the calibration tool reported it
    cameras: list[CameraModel]
    assignment: dict[str, CameraAssignment] = {}  # video_id → camera

    @model_validator(mode="after")
    def _check(self) -> Calibration:
        ids = [c.camera_id for c in self.cameras]
        if len(set(ids)) != len(ids):
            raise ValueError(f"camera ids repeat: {ids}")
        used = [a.camera_id for a in self.assignment.values()]
        if unknown := set(used) - set(ids):
            raise ValueError(f"assignment names unknown cameras: {sorted(unknown)}")
        if len(set(used)) != len(used):
            raise ValueError("a camera is assigned to more than one video")
        return self

    def camera(self, camera_id: str) -> CameraModel:
        for c in self.cameras:
            if c.camera_id == camera_id:
                return c
        raise KeyError(camera_id)

    def camera_state(self, video: Video) -> CameraState:
        a = self.assignment.get(video.video_id)
        if a is None:
            return "needs_match"
        cam = self.camera(a.camera_id)
        size = (video.width, video.height)
        if size == tuple(cam.image_size):
            return "calibrated"
        if a.rescale and uniform_scale(cam.image_size, size) is not None:
            return "calibrated"
        return "size_mismatch"

    def numeric_camera(self, video: Video) -> Camera:
        """The video's camera at the video's size (state must be ``calibrated``)."""
        a = self.assignment[video.video_id]
        return Camera.from_model(self.camera(a.camera_id), (video.width, video.height))


def calibration_path(group_dir: Path) -> Path:
    return group_dir / CALIBRATION_FILE


def load_calibration(group_dir: Path) -> Calibration | None:
    path = calibration_path(group_dir)
    if not path.exists():
        return None
    return Calibration.model_validate_json(path.read_text())


# ---------------------------------------------------------------------------
# Matching by name
# ---------------------------------------------------------------------------

_VIDEO_EXT = re.compile(r"\.(mp4|mov|avi|mkv|m4v|webm|mpg|mpeg)$", re.IGNORECASE)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _VIDEO_EXT.sub("", name.strip()).lower())


def _names(video: Video) -> set[str]:
    out = {_norm(Path(video.path).name)}
    if video.camera_id:
        out.add(_norm(video.camera_id))
    return {n for n in out if n}


def _match_strength(camera: CameraModel, video: Video) -> int:
    """3: the camera's name equals a video name; 2: its section id does; 1: a video name ends
    with either; 0: no match. Names outrank section ids, which are often generic (``cam_0``)."""
    vid_names = _names(video)
    name, cid = _norm(camera.name), _norm(camera.camera_id)
    if name and name in vid_names:
        return 3
    if cid and cid in vid_names:
        return 2
    for c in {n for n in (name, cid) if n}:
        for v in vid_names:
            # "…_synced_Cam2" ends with "cam2". A name starting with a digit must not continue
            # a number: camera "1" doesn't match "cam11".
            if v.endswith(c) and not (c[0].isdigit() and v[-len(c) - 1].isdigit()):
                return 1
    return 0


def match_by_name(cameras: list[CameraModel], videos: list[Video]) -> dict[str, str]:
    """video_id → camera_id where exactly one camera matches a video best and vice versa."""
    strengths = {(c.camera_id, v.video_id): _match_strength(c, v) for c in cameras for v in videos}
    out: dict[str, str] = {}
    for v in videos:
        best = max((strengths[(c.camera_id, v.video_id)] for c in cameras), default=0)
        if best == 0:
            continue
        cams = [c.camera_id for c in cameras if strengths[(c.camera_id, v.video_id)] == best]
        if len(cams) != 1:
            continue
        rivals = [w for w in videos if strengths[(cams[0], w.video_id)] >= best and w is not v]
        if not rivals:
            out[v.video_id] = cams[0]
    return out


def auto_assign(
    calibration: Calibration, videos: list[Video], keep: dict[str, CameraAssignment] | None = None
) -> dict[str, CameraAssignment]:
    """Assignment after an import: earlier choices whose camera still exists, then name matches.

    A camera whose size differs from the video's by a uniform rescale gets ``rescale`` only if
    the user chose it before; otherwise the state shows ``size_mismatch`` until they confirm."""
    ids = {c.camera_id for c in calibration.cameras}
    video_ids = {v.video_id for v in videos}
    out = {vid: a for vid, a in (keep or {}).items() if a.camera_id in ids and vid in video_ids}
    taken = {a.camera_id for a in out.values()}
    free_cams = [c for c in calibration.cameras if c.camera_id not in taken]
    free_videos = [v for v in videos if v.video_id not in out]
    for vid, cid in match_by_name(free_cams, free_videos).items():
        out[vid] = CameraAssignment(camera_id=cid, matched_by="name")
    return out
