"""The adapter interface (06 §Interface), dataset part. Training, inference and monitoring
methods join it with the worker environments."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel

from skellyclicker.datasets.models import DatasetSnapshot, ExportOptions, ReviewItem, SnapshotItem


class Capabilities(BaseModel):
    task: list[Literal["keypoints", "bbox", "keypoints+bbox"]]
    multi_view: bool
    supports_visibility: Literal["none", "binary", "ternary"]
    live_inference: bool
    min_labeled_frames: int
    uses_unlabeled_video: bool
    resumable_training: bool
    fine_tune_from_checkpoint: bool


@dataclass(frozen=True)
class ExportedImage:
    """An image the export driver wrote for an item, to place in the framework's layout."""

    item: SnapshotItem
    source: Path  # datasets/<sid>/images/... (hardlink or copy it into the export)


@dataclass(frozen=True)
class Placed:
    item: SnapshotItem
    path: str  # relative to the export folder


class ModelBackend(Protocol):
    name: str
    display_name: str
    adapter_version: str
    framework_target: str
    conversion: str  # canonical → framework coordinates, recorded in the manifest
    capabilities: Capabilities

    def to_framework(self, x: float, y: float, width: int, height: int) -> tuple[float, float]: ...
    def to_canonical(self, x: float, y: float, width: int, height: int) -> tuple[float, float]: ...

    def export(
        self,
        snapshot: DatasetSnapshot,
        out_dir: Path,
        images: list[ExportedImage],
        options: ExportOptions,
    ) -> tuple[list[Placed], list[str]]:
        """Write the framework-native files. Returns where each item's image went, and notes."""
        ...

    def declared_keypoints(self, export_dir: Path) -> list[str]:
        """Keypoint names the framework's config declares, in order."""
        ...

    def read_back(self, export_dir: Path) -> Iterator[ReviewItem]:
        """Read the exported files back the way the framework does (its own loader where it
        can run in the main process), independent of the labeling code path."""
        ...
