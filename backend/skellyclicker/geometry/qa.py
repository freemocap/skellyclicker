"""Reprojection-error QA over a whole group (docs/rewrite/components/05 §QA uses).

Every moment where a keypoint has independent observations in ≥ 2 calibrated views is
triangulated (the same rules as :mod:`skellyclicker.geometry.moment`); each of those
observations gets its reprojection error, and with ≥ 3 views the ``suspect`` mark. Used by:

- the labeled-frame list (each frame's largest error, filter "error > threshold");
- the group's calibration health (median error over all labeled points: high everywhere means
  the calibration or the camera assignment is probably wrong);
- the dataset check ``reprojection_outliers`` (09).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from skellyclicker.core.models import GroupFile
from skellyclicker.geometry.calibration import Calibration
from skellyclicker.geometry.moment import is_independent
from skellyclicker.geometry.triangulate import leave_one_out, triangulate


@dataclass(frozen=True)
class PointError:
    video_id: str
    frame_index: int
    shared_index: int
    keypoint_id: str
    error_px: float
    suspect: bool


HISTOGRAM_BINS = 20  # equal bins over [0, 2 × threshold), then one overflow bin


@dataclass
class KeypointStats:
    keypoint_id: str
    count: int
    median_px: float
    p95_px: float
    max_px: float
    over_threshold: int
    bins: list[int]  # HISTOGRAM_BINS equal bins over [0, histogram_max(threshold))
    overflow: int  # errors ≥ histogram_max(threshold)


def histogram_max(threshold_px: float) -> float:
    """The histogram's range: twice the threshold, so the threshold sits mid-axis and the
    rare large errors go in one overflow bin instead of squashing the rest."""
    return 2 * threshold_px


def histogram(values: list[float], threshold_px: float) -> tuple[list[int], int]:
    top = histogram_max(threshold_px)
    width = top / HISTOGRAM_BINS
    bins = [0] * HISTOGRAM_BINS
    overflow = 0
    for v in values:
        if v >= top:
            overflow += 1
        else:
            bins[min(HISTOGRAM_BINS - 1, int(v / width))] += 1
    return bins, overflow


@dataclass
class GroupQA:
    threshold_px: float
    errors: list[PointError] = field(default_factory=list)
    points: int = 0  # triangulated (moment, keypoint) pairs
    moments: int = 0  # moments with at least one triangulated point
    calibrated_views: int = 0

    @property
    def median_error_px(self) -> float | None:
        return float(np.median([e.error_px for e in self.errors])) if self.errors else None

    def outliers(self) -> list[PointError]:
        """Errors over the threshold, worst first."""
        return sorted(
            (e for e in self.errors if e.error_px > self.threshold_px),
            key=lambda e: e.error_px,
            reverse=True,
        )

    def by_keypoint(self) -> list[KeypointStats]:
        values: dict[str, list[float]] = {}
        for e in self.errors:
            values.setdefault(e.keypoint_id, []).append(e.error_px)
        out = []
        for kp, v in values.items():
            bins, overflow = histogram(v, self.threshold_px)
            out.append(
                KeypointStats(
                    keypoint_id=kp,
                    count=len(v),
                    median_px=float(np.median(v)),
                    p95_px=float(np.percentile(v, 95)),
                    max_px=float(max(v)),
                    over_threshold=sum(1 for x in v if x > self.threshold_px),
                    bins=bins,
                    overflow=overflow,
                )
            )
        return out

    def by_frame(self) -> dict[tuple[str, int], PointError]:
        """(video_id, frame_index) → that frame's worst error."""
        out: dict[tuple[str, int], PointError] = {}
        for e in self.errors:
            key = (e.video_id, e.frame_index)
            if key not in out or e.error_px > out[key].error_px:
                out[key] = e
        return out


def reprojection_qa(
    gf: GroupFile,
    calibration: Calibration,
    rows: Iterable[tuple[tuple[str, int, str], Mapping[str, Any]]],
    threshold_px: float,
    keypoint_ids: set[str] | None = None,
) -> GroupQA:
    """``rows``: ``((video_id, frame_index, keypoint_id), label row)`` pairs, e.g. the labels
    table's items or a snapshot's observations."""
    offsets = gf.group.sync.offsets if gf.group.sync else {}
    videos = [v for v in gf.active_videos() if calibration.camera_state(v) == "calibrated"]
    qa = GroupQA(threshold_px=threshold_px, calibrated_views=len(videos))
    if len(videos) < 2:
        return qa
    column = {v.video_id: j for j, v in enumerate(videos)}
    cameras = [calibration.numeric_camera(v) for v in videos]
    found: dict[tuple[int, str], dict[int, tuple[float, float]]] = {}
    for (video_id, frame_index, keypoint_id), row in rows:
        j = column.get(video_id)
        if j is None or not is_independent(row):
            continue
        if keypoint_ids is not None and keypoint_id not in keypoint_ids:
            continue
        shared = int(frame_index) - offsets.get(video_id, 0)
        found.setdefault((shared, keypoint_id), {})[j] = (float(row["x"]), float(row["y"]))
    keys = sorted(k for k, views in found.items() if len(views) >= 2)
    if not keys:
        return qa
    pixels = np.full((len(keys), len(videos), 2), np.nan)
    for i, k in enumerate(keys):
        for j, xy in found[k].items():
            pixels[i, j] = xy
    tri = triangulate(cameras, pixels)
    _, others = leave_one_out(cameras, pixels)
    moments: set[int] = set()
    for i, (shared, kp) in enumerate(keys):
        if not tri.valid[i]:
            continue
        qa.points += 1
        moments.add(shared)
        errs = tri.errors[i]
        suspect_j = _suspect(errs, others[i], threshold_px)
        for j, v in enumerate(videos):
            if math.isfinite(errs[j]):
                qa.errors.append(
                    PointError(
                        video_id=v.video_id,
                        frame_index=shared + offsets.get(v.video_id, 0),
                        shared_index=shared,
                        keypoint_id=kp,
                        error_px=float(errs[j]),
                        suspect=j == suspect_j,
                    )
                )
    qa.moments = len(moments)
    return qa


def _suspect(errors: np.ndarray, others: np.ndarray, threshold_px: float) -> int | None:
    """The view whose removal leaves the others agreeing best, if some error is over the
    threshold and that agreement is within it (as ``moment._mark_suspect``)."""
    finite = errors[np.isfinite(errors)]
    if not len(finite) or finite.max() <= threshold_px or not np.isfinite(others).any():
        return None
    j = int(np.nanargmin(others))
    return j if others[j] <= threshold_px else None
