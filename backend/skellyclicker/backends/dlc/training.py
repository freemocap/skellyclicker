"""DeepLabCut training, main-process side (06 §DeepLabCut, 07): the training config (its JSON
Schema drives the settings form), DLC's metric names → canonical ones, and the check that
DLC's own data loader sees exactly our labels."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from skellyclicker.datasets.models import ReviewItem

# Single-animal bottom-up models of DLC 3.0 (top-down ones need a detector: not offered yet).
NetType = Literal[
    "resnet_50",
    "resnet_101",
    "hrnet_w18",
    "hrnet_w32",
    "hrnet_w48",
    "cspnext_s",
    "cspnext_m",
    "cspnext_x",
]


class DlcTrainingConfig(BaseModel):
    """Training parameters for DeepLabCut (PyTorch engine)."""

    model_config = ConfigDict(extra="forbid")

    net_type: NetType = Field(
        "resnet_50",
        description="Model architecture. resnet_50 is DeepLabCut's default; ResNets can use "
        "Apple GPUs (MPS), the others train on CUDA or the CPU.",
    )
    epochs: int = Field(200, ge=1, le=100_000, description="Passes over the training images.")
    save_epochs: int = Field(50, ge=1, description="Save a checkpoint every this many epochs.")
    batch_size: int = Field(
        8, ge=1, le=1024, description="Images per step. Lower it if the GPU runs out of memory."
    )
    learning_rate: float | None = Field(
        None, gt=0, description="Leave empty for DeepLabCut's default (0.0005 for ResNets)."
    )
    eval_interval: int = Field(
        10, ge=1, description="Evaluate on the test images every this many epochs."
    )
    seed: int = Field(42, description="Random seed for weight initialization and augmentation.")
    device: Literal["auto", "cuda", "mps", "cpu"] = Field(
        "auto", description="auto: CUDA if present, else MPS (ResNets only), else the CPU."
    )


def canonical_metric(raw: str) -> tuple[str, str]:
    """DLC's ``losses/train.total_loss`` / ``metrics/test.rmse`` → (canonical name, split).
    DLC's "valid" set is the snapshot's test split."""
    if raw.startswith("losses/"):
        split, _, part = raw[len("losses/") :].partition(".")
        split = "test" if split in ("eval", "valid") else split
        if part == "total_loss":
            return "loss", split
        return f"loss/{part.removesuffix('_loss')}", split
    if raw.startswith("metrics/"):
        split, _, part = raw[len("metrics/") :].partition(".")
        name = {
            "rmse": "rmse_px",
            "rmse_pcutoff": "rmse_px_pcutoff",
            "mAP": "map",
            "mAR": "mar",
        }.get(part, part.lower())
        return name, split
    split, slash, part = raw.partition("/")
    if slash and split in ("train", "test", "val"):
        return part, split
    return raw, "train"


def compare_framework_labels(
    ours: list[ReviewItem], dlc_labels: dict, *, tolerance: float = 1e-6
) -> list[str]:
    """Problems between our read-back labels and what DLC's loader produced (empty = same).
    DLC gives each keypoint ``[x, y, visibility]``; visibility 0 means not labeled."""
    problems: list[str] = []
    theirs = dlc_labels["images"]
    names = list(dlc_labels["bodyparts"])
    for item in ours:
        if item.split not in ("train", "test"):
            continue  # DLC has no val split: those images aren't in its training set
        seen = theirs.get(item.image_path)
        if seen is None:
            problems.append(f"{item.image_path}: not in DeepLabCut's {item.split} set")
            continue
        if seen["split"] != item.split:
            problems.append(f"{item.image_path}: DeepLabCut has it in {seen['split']}")
        if [p.name for p in item.points] != names:
            problems.append(f"{item.image_path}: keypoint order differs")
            continue
        for point, (x, y, vis) in zip(item.points, seen["keypoints"], strict=True):
            labeled = point.x is not None and point.y is not None
            if labeled != (vis > 0):
                problems.append(
                    f"{item.image_path} {point.name}: "
                    + ("labeled here, missing in DeepLabCut" if labeled else "extra in DeepLabCut")
                )
            elif labeled and (
                not math.isclose(point.x, x, abs_tol=tolerance)
                or not math.isclose(point.y, y, abs_tol=tolerance)
            ):
                problems.append(
                    f"{item.image_path} {point.name}: ({point.x}, {point.y}) here, "
                    f"({x}, {y}) in DeepLabCut"
                )
        if len(problems) > 50:
            problems.append("…")
            break
    extra = set(theirs) - {i.image_path for i in ours}
    if extra:
        problems.append(f"{len(extra)} images in DeepLabCut's set aren't in the export")
    return problems
