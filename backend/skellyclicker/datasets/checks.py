"""Dataset checks (09 §Automated checks). Snapshot checks are framework-agnostic; export
checks (frame identity, coordinate round trip, keypoint order, image mode) live in
:mod:`skellyclicker.datasets.export`."""

from __future__ import annotations

import itertools
import math
from collections import Counter, defaultdict
from typing import TYPE_CHECKING

from skellyclicker.datasets.models import CheckResult, DatasetSnapshot
from skellyclicker.geometry.qa import reprojection_qa

if TYPE_CHECKING:
    from skellyclicker.core.project import Project

LEAKAGE_FRAME_GAP = 5  # frames of one video closer than this are near-duplicates
LOW_COUNT = 20  # fewer labeled frames than this rarely trains a usable model
IMBALANCE_SHARE = 0.5


def _result(check, level, message, keys) -> CheckResult:
    keys = list(keys)
    return CheckResult(
        check=check, level=level, message=message, count=len(keys), examples=keys[:5]
    )


def snapshot_checks(s: DatasetSnapshot, *, low_count: int = LOW_COUNT) -> list[CheckResult]:
    out: list[CheckResult] = []
    names = {k.keypoint_id: k.name for k in s.skeleton.keypoints}

    seen = Counter(i.key for i in s.items)
    dupes = [k for k, n in seen.items() if n > 1]
    if dupes:
        out.append(
            _result("duplicate_items", "error", "The same frame appears more than once.", dupes)
        )

    oob, nan = [], []
    for item in s.items:
        v = s.videos[item.video_id]
        for o in item.observations:
            if o.visibility == "absent":
                continue
            if o.x is None or o.y is None or not (math.isfinite(o.x) and math.isfinite(o.y)):
                nan.append(f"{item.key} {names.get(o.keypoint_id, o.keypoint_id)}")
            elif not (-0.5 <= o.x <= v.width - 0.5 and -0.5 <= o.y <= v.height - 0.5):
                oob.append(f"{item.key} {names.get(o.keypoint_id, o.keypoint_id)}")
    if nan:
        out.append(_result("nan_coords", "error", "Placed points without finite coordinates.", nan))
    if oob:
        out.append(_result("out_of_bounds", "error", "Placed points outside the image.", oob))

    by_split = Counter(i.split for i in s.items)
    wanted = {"train": True, "test": s.split.test_fraction > 0, "val": s.split.val_fraction > 0}
    for split, needed in wanted.items():
        if needed and not by_split[split]:
            out.append(_result("empty_split", "error", f"The {split} split is empty.", []))

    for split in ("train", "test", "val"):
        if not by_split[split]:
            continue
        visible = s.stats.by_split[split].visible_by_keypoint
        missing = [names.get(k, k) for k in s.keypoint_ids if not visible.get(k)]
        if missing:
            out.append(
                _result(
                    "keypoint_absent_in_split",
                    "warn",
                    f"No placed {', '.join(missing)} in the {split} split (its metrics will be NaN).",
                    missing,
                )
            )

    moments: dict[str, set[str]] = defaultdict(set)
    for i in s.items:
        moments[i.moment].add(i.split)
    split_moments = [m for m, splits in moments.items() if len(splits) > 1]
    if split_moments:
        out.append(
            _result(
                "split_leakage",
                "warn",
                "Views of the same moment are in different splits.",
                split_moments,
            )
        )
    near = _near_pairs(s)
    if near:
        level, message = (
            (
                "info",
                (
                    "Random frame splits put neighboring frames (near-duplicates) in training "
                    "and test, so test scores will look better than they are."
                ),
            )
            if s.split.strategy in ("random_frame", "manual")
            else ("warn", "Neighboring frames of one video are in training and test.")
        )
        out.append(_result("split_leakage", level, message, near))

    if len(s.items) < low_count:
        out.append(
            _result(
                "low_count",
                "warn",
                f"Only {len(s.items)} labeled frames; models usually need at least {low_count}.",
                [],
            )
        )
    if len(s.stats.by_video) > 1:
        video, n = max(s.stats.by_video.items(), key=lambda kv: kv[1])
        if n > IMBALANCE_SHARE * len(s.items):
            out.append(
                _result(
                    "imbalance",
                    "info",
                    f"One video has {n} of {len(s.items)} frames.",
                    [video],
                )
            )
    return out


def _near_pairs(s: DatasetSnapshot) -> list[str]:
    by_video: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for i in s.items:
        by_video[i.video_id].append((i.frame_index, i.split))
    pairs = []
    for vid, frames in by_video.items():
        frames.sort()
        for (fa, sa), (fb, sb) in itertools.pairwise(frames):
            if fb - fa < LEAKAGE_FRAME_GAP and {sa, sb} == {"train", "test"}:
                pairs.append(f"{vid}:{fa}/{fb}")
    return pairs


def reprojection_checks(project: Project, s: DatasetSnapshot) -> list[CheckResult]:
    """Labels that disagree with the other calibrated views of their moment (05 §QA uses).

    Per calibrated synchronized group in the snapshot, its items' independent labels are
    triangulated. ``reprojection_outliers`` lists labels further than the project's threshold
    from where the other views put them (worst first; suspects are the likely wrong view).
    ``calibration_mismatch``: a group whose *median* error is over the threshold, which points
    at the calibration or the camera assignment rather than at single labels."""
    threshold = project.file.settings.reprojection_threshold_px
    names = {k.keypoint_id: k.name for k in s.skeleton.keypoints}
    wanted = set(s.keypoint_ids)
    outliers = []
    mismatched = []
    groups = sorted({i.group_id for i in s.items})
    for gid in groups:
        gf = project.groups.get(gid)
        cal = project.calibrations.get(gid)
        if gf is None or cal is None or gf.group.kind != "synchronized":
            continue
        rows = [
            ((i.video_id, i.frame_index, o.keypoint_id), o.model_dump())
            for i in s.items
            if i.group_id == gid
            for o in i.observations
        ]
        qa = reprojection_qa(gf, cal, rows, threshold, wanted)
        median = qa.median_error_px
        if median is not None and median > threshold:
            mismatched.append(f"{gf.group.name}: median {median:.1f} px")
        for e in qa.outliers():
            mark = " (likely wrong view)" if e.suspect else ""
            outliers.append(
                f"{e.video_id}:{e.frame_index} {names.get(e.keypoint_id, e.keypoint_id)} "
                f"{e.error_px:.1f} px{mark}"
            )
    out = []
    if mismatched:
        out.append(
            _result(
                "calibration_mismatch",
                "warn",
                f"Labels disagree with the calibration everywhere (median error over {threshold:g} px): "
                "check the calibration and the camera assignment.",
                mismatched,
            )
        )
    if outliers:
        out.append(
            _result(
                "reprojection_outliers",
                "warn",
                f"Labels more than {threshold:g} px from where the other views put them.",
                outliers,
            )
        )
    return out
