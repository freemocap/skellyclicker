"""Dataset snapshot, export and review models (docs/rewrite/components/09)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from skellyclicker.core.models import Origin, Skeleton, Visibility, utc_now

Split = Literal["train", "val", "test"]
SPLITS: tuple[Split, ...] = ("train", "val", "test")
CheckLevel = Literal["error", "warn", "info"]


class SnapshotSelection(BaseModel):
    group_ids: list[str] | None = None  # None: every group included in datasets
    tags_include: list[str] = []
    tags_exclude: list[str] = []
    frame_status: list[Literal["complete", "in_progress"]] = ["complete"]
    # Accepted predictions/projections were copied in by a person, so they are labels.
    origins: list[Origin] = ["human", "imported", "accepted_projection", "accepted_prediction"]
    keypoints: list[str] | None = None  # keypoint ids; None: every active keypoint
    max_frames_per_video: int | None = Field(default=None, ge=1)
    include_absent_as: Literal["missing", "skip_frame"] = "missing"


class SplitSpec(BaseModel):
    strategy: Literal["random_frame", "by_video", "by_group", "by_tag", "manual"] = "by_video"
    # moment: all views of a synchronized group's frame stay in one split (no near-duplicates
    # across splits). Ignored outside synchronized groups.
    unit: Literal["frame", "moment"] = "moment"
    test_fraction: float = Field(default=0.1, ge=0, lt=1)
    val_fraction: float = Field(default=0.0, ge=0, lt=1)
    seed: int = 0
    stratify_by: Literal["none", "group", "tag"] = "group"
    manual: dict[str, Split] = {}  # strategy "manual": "<video_id>:<frame_index>" → split


class ItemObservation(BaseModel):
    keypoint_id: str
    x: float | None
    y: float | None
    visibility: Visibility
    origin: Origin


class SnapshotItem(BaseModel):
    video_id: str
    group_id: str
    frame_index: int
    moment: str  # items with the same moment are views of one instant (same split)
    split: Split
    frame_dhash: int | None  # from the verified frame index, when there is one
    observations: list[ItemObservation]

    @property
    def key(self) -> str:
        return f"{self.video_id}:{self.frame_index}"


class SplitCount(BaseModel):
    items: int = 0
    moments: int = 0
    visible_by_keypoint: dict[str, int] = {}  # keypoint_id → visible (or occluded) points


class SnapshotStats(BaseModel):
    items: int
    by_split: dict[str, SplitCount]
    by_split_and_group: dict[str, dict[str, int]]  # split → group_id → items
    by_video: dict[str, int]  # video_id → items


class CheckResult(BaseModel):
    check: str
    level: CheckLevel
    message: str
    count: int = 0
    examples: list[str] = []  # item keys or file paths, at most a few


class SnapshotVideo(BaseModel):
    """What an export needs about a video, frozen with the snapshot."""

    video_id: str
    group_id: str
    group_name: str
    camera_id: str | None
    path: str
    width: int
    height: int
    frame_count: int


class DatasetSnapshot(BaseModel):
    snapshot_id: str = ""  # "<project>_dataset_<n>", given when saved (save_snapshot)
    name: str
    created_at: datetime = Field(default_factory=utc_now)
    selection: SnapshotSelection
    split: SplitSpec
    skeleton: Skeleton  # frozen copy
    keypoint_ids: list[str]  # the snapshot's keypoints, in export order
    videos: dict[str, SnapshotVideo]
    items: list[SnapshotItem]
    stats: SnapshotStats
    checks: list[CheckResult]
    parent_snapshot_id: str | None = None


class SnapshotSummary(BaseModel):
    snapshot_id: str
    name: str
    created_at: datetime
    selection: SnapshotSelection
    split: SplitSpec
    keypoint_ids: list[str]
    stats: SnapshotStats
    checks: list[CheckResult]
    parent_snapshot_id: str | None
    exports: list[str] = []  # backends exported

    @classmethod
    def of(cls, s: DatasetSnapshot, exports: list[str] | None = None) -> SnapshotSummary:
        return cls(
            **s.model_dump(include=set(cls.model_fields) - {"exports"}), exports=exports or []
        )


# -- export ------------------------------------------------------------------------


class ExportOptions(BaseModel):
    scorer: str = "human"  # DLC: scorer name in CollectedData_<scorer>
    task: str | None = None  # DLC: project Task; default: the snapshot name


class ManifestKeypoint(BaseModel):
    keypoint_id: str
    name: str
    column: int


class ExportItem(BaseModel):
    video_id: str
    frame_index: int
    split: Split
    path: str  # relative to the export folder
    sha256: str
    content_hash: int  # exact hash of the RGB pixels (skellyclicker_frames.hashing)


class ExportManifest(BaseModel):
    snapshot_id: str
    backend: str
    adapter_version: str
    framework_target: str
    options: dict
    conversion: str  # canonical → framework coordinates
    keypoints: list[ManifestKeypoint]
    items: list[ExportItem]
    decoder: dict[str, str]  # PyAV and FFmpeg library versions
    created_at: datetime = Field(default_factory=utc_now)
    notes: list[str] = []


class ReviewPoint(BaseModel):
    name: str
    x: float | None
    y: float | None
    visible: bool


class ReviewItem(BaseModel):
    """One labeled image as the framework will see it: read back from the exported files."""

    image_path: str  # relative to the export folder
    split: Split | None
    points: list[ReviewPoint]  # in the export's column order
    source: str | None = None  # "<video_id>:<frame_index>", from the manifest


class ExportSummary(BaseModel):
    backend: str
    path: str
    manifest: ExportManifest
    checks: list[CheckResult]
