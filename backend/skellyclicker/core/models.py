"""Domain models and file schemas (docs/rewrite/components/01 §Domain model).

JSON files (``skellyclicker_project.json``, ``group.json``) are these models dumped
with ``model_dump(mode="json")``. Label rows (observations, frame statuses, boxes,
queue entries) live in CSV files managed by :mod:`skellyclicker.core.labels`; the
models here describe one row each.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from skellyclicker.core.ids import new_id, slugify

PROJECT_SCHEMA_VERSION = 2
GROUP_SCHEMA_VERSION = 2  # 2: Video.media (image sets)

GroupKind = Literal["single", "synchronized", "unsynchronized"]
Visibility = Literal["visible", "occluded", "absent"]
Origin = Literal["human", "accepted_prediction", "accepted_projection", "imported"]
FrameStatus = Literal["in_progress", "complete", "skipped", "flagged"]
IndexStatus = Literal["pending", "indexing", "ready", "error"]
Media = Literal["video", "images"]
"""A video file, or an image set: a folder of still images used like a video (02 §Image sets)."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso_ms(dt: datetime) -> str:
    """``2026-12-18T10:22:03.114Z``: the timestamp format used in label files and history."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


# ---------------------------------------------------------------------------
# Skeleton
# ---------------------------------------------------------------------------


class Keypoint(_Model):
    keypoint_id: str  # stable, never reused; labels reference this
    name: str  # display name, may change
    color: str | None = None
    order: int  # export order; changing it changes exports, not stored labels
    archived: bool = False  # soft delete: labels kept, excluded from exports


class Skeleton(_Model):
    keypoints: list[Keypoint] = []
    edges: list[tuple[str, str]] = []
    symmetry_pairs: list[tuple[str, str]] = []
    bbox_classes: list[str] = []

    @model_validator(mode="after")
    def _check_ids(self) -> Skeleton:
        ids = [k.keypoint_id for k in self.keypoints]
        if len(ids) != len(set(ids)):
            raise ValueError("keypoint_id values must be unique")
        known = set(ids)
        for a, b in [*self.edges, *self.symmetry_pairs]:
            if a not in known or b not in known:
                raise ValueError(f"edge/symmetry pair references unknown keypoint: {a}, {b}")
        return self

    @classmethod
    def from_names(cls, names: list[str]) -> Skeleton:
        """Build from an ordered list of point names (e.g. legacy ``tracked_point_names``)."""
        keypoints: list[Keypoint] = []
        used: set[str] = set()
        for order, name in enumerate(names):
            base = f"kp_{slugify(name)}"
            kp_id, n = base, 2
            while kp_id in used:
                kp_id, n = f"{base}_{n}", n + 1
            used.add(kp_id)
            keypoints.append(Keypoint(keypoint_id=kp_id, name=name, order=order))
        return cls(keypoints=keypoints)

    @property
    def active(self) -> list[Keypoint]:
        """Non-archived keypoints in export order."""
        return sorted((k for k in self.keypoints if not k.archived), key=lambda k: k.order)

    def by_id(self, keypoint_id: str) -> Keypoint:
        for k in self.keypoints:
            if k.keypoint_id == keypoint_id:
                return k
        raise KeyError(keypoint_id)

    def sort_position(self) -> dict[str, int]:
        """keypoint_id → position used to sort label rows (export order, archived last)."""
        ordered = sorted(self.keypoints, key=lambda k: (k.archived, k.order, k.keypoint_id))
        return {k.keypoint_id: i for i, k in enumerate(ordered)}

    def policy_hash(self) -> str:
        """Identifies the set of keypoints a frame must have to be complete."""
        ids = sorted(k.keypoint_id for k in self.keypoints if not k.archived)
        return hashlib.sha256("\n".join(ids).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------


class ProjectSettings(_Model):
    default_backend: str = "deeplabcut"
    require_author: bool = False
    # Labels whose reprojection error is above this are highlighted (05).
    reprojection_threshold_px: float = Field(default=5.0, gt=0)


class ProjectFile(_Model):
    """``skellyclicker_project.json``."""

    schema_version: int = PROJECT_SCHEMA_VERSION
    project_id: str = Field(default_factory=new_id)
    name: str
    created_at: datetime = Field(default_factory=utc_now)
    skeleton: Skeleton = Skeleton()
    video_root_hints: list[str] = []
    settings: ProjectSettings = ProjectSettings()


# ---------------------------------------------------------------------------
# Groups and videos
# ---------------------------------------------------------------------------


class SyncInfo(_Model):
    method: Literal["frame_index", "offsets", "timestamps"] = "frame_index"
    # video_id → frame offset: shared index i ↔ video frame i + offset
    offsets: dict[str, int] = {}
    timestamps_path: str | None = None


class Video(_Model):
    video_id: str = Field(default_factory=new_id)
    group_id: str
    camera_id: str | None = None
    path: str  # the video file, or an image set's folder
    media: Media = "video"
    fingerprint: str
    width: int
    height: int
    frame_count: int  # from the frame index, not container metadata
    fps_nominal: float | None
    is_vfr: bool = False
    codec: str
    rotation: int = 0
    index_status: IndexStatus = "pending"
    index_warnings: list[str] = []
    removed_at: datetime | None = None  # set when removed with "ignore its data"
    include_in_datasets: bool = True

    @property
    def is_active(self) -> bool:
        return self.removed_at is None


class VideoGroup(_Model):
    group_id: str = Field(default_factory=new_id)
    name: str
    kind: GroupKind
    video_ids: list[str] = []  # display order; active and ignored videos
    tags: list[str] = []
    include_in_datasets: bool = True
    notes: str = ""
    calibration_id: str | None = None
    sync: SyncInfo | None = None
    allow_length_mismatch: bool = False
    removed_at: datetime | None = None  # removed with "ignore its data": hidden, files kept


class GroupFile(_Model):
    """``groups/<group_id>/group.json``: the group and its videos."""

    schema_version: int = GROUP_SCHEMA_VERSION
    group: VideoGroup
    videos: dict[str, Video] = {}

    @model_validator(mode="after")
    def _check_videos(self) -> GroupFile:
        if set(self.group.video_ids) != set(self.videos):
            raise ValueError("group.video_ids must list exactly the videos in the group file")
        for vid, video in self.videos.items():
            if video.video_id != vid or video.group_id != self.group.group_id:
                raise ValueError(f"video {vid} does not belong to group {self.group.group_id}")
        return self

    def active_videos(self) -> list[Video]:
        return [self.videos[v] for v in self.group.video_ids if self.videos[v].is_active]

    def video_included(self, video_id: str) -> bool:
        """Included in datasets only if both the video and its group are, and it isn't removed."""
        video = self.videos[video_id]
        return self.group.include_in_datasets and video.include_in_datasets and video.is_active


# ---------------------------------------------------------------------------
# Label rows
# ---------------------------------------------------------------------------


class Observation(_Model):
    video_id: str
    frame_index: int
    keypoint_id: str
    x: float | None
    y: float | None
    visibility: Visibility
    origin: Origin = "human"
    source_ref: str | None = None
    updated_at: str | None = None  # iso_ms; set by the store

    @model_validator(mode="after")
    def _xy_matches_visibility(self) -> Observation:
        placed = self.x is not None and self.y is not None
        if self.visibility == "absent" and (self.x is not None or self.y is not None):
            raise ValueError("absent observations have no coordinates")
        if self.visibility != "absent" and not placed:
            raise ValueError(f"{self.visibility} observations need x and y")
        return self


class LabeledFrame(_Model):
    video_id: str
    frame_index: int
    status: FrameStatus
    complete_policy_hash: str | None = None
    note: str = ""
    updated_at: str | None = None


class BoundingBox(_Model):
    """Hand-drawn box. Edges in canonical pixel coordinates (pixel centers at integers)."""

    video_id: str
    frame_index: int
    box_id: str = Field(default_factory=new_id)
    class_name: str
    x_min: float
    y_min: float
    x_max: float
    y_max: float
    origin: Origin = "human"
    source_ref: str | None = None
    updated_at: str | None = None

    @field_validator("x_max")
    @classmethod
    def _x_order(cls, v: float, info) -> float:
        if "x_min" in info.data and v <= info.data["x_min"]:
            raise ValueError("x_max must be greater than x_min")
        return v

    @field_validator("y_max")
    @classmethod
    def _y_order(cls, v: float, info) -> float:
        if "y_min" in info.data and v <= info.data["y_min"]:
            raise ValueError("y_max must be greater than y_min")
        return v


class QueueEntry(_Model):
    """A frame waiting to be labeled (sampled or suggested), not a label."""

    video_id: str
    frame_index: int
    source: str  # e.g. "uniform", "kmeans", "low_confidence"
    priority: float = 0.0
    updated_at: str | None = None


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


class SessionRecord(_Model):
    """One line of ``sessions.jsonl``."""

    session_id: str
    started_at: datetime
    ended_at: datetime | None = None  # None after a crash
    label: str = ""
    author: str | None = None
    app_version: str
