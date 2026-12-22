"""Evaluation computed by us (07 §Evaluation), from the worker's predictions and our labels, so
the numbers mean the same for every framework: Euclidean error in pixels of the source frame,
over labeled points only, per split and per keypoint, plus PCK at fixed pixel thresholds."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable

import numpy as np

from skellyclicker.datasets.models import ReviewItem
from skellyclicker.runs.models import Evaluation, KeypointError, SplitEvaluation

PCK_THRESHOLDS_PX = (2, 5, 10, 20)

ToCanonical = Callable[[float, float, str], tuple[float, float]]  # (x, y, image_path)


def _stats(errors: list[float]) -> tuple[float | None, float | None]:
    if not errors:
        return None, None
    e = np.asarray(errors, dtype=float)
    return float(np.sqrt(np.mean(e**2))), float(np.median(e))


def evaluate(
    items: list[ReviewItem],
    predictions: dict,
    *,
    to_canonical: ToCanonical = lambda x, y, path: (x, y),
) -> Evaluation:
    """``predictions``: ``{"checkpoint", "bodyparts", "images": {path: [[x, y, score], ...]}}``
    in framework coordinates (converted with ``to_canonical``)."""
    order = list(predictions["bodyparts"])
    found = predictions["images"]
    per_split: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    images: dict[str, int] = defaultdict(int)
    missing = 0
    for item in items:
        split = item.split or "unassigned"
        guess = found.get(item.image_path)
        if guess is None:
            missing += 1
            continue
        images[split] += 1
        by_name = dict(zip(order, guess, strict=False))
        for point in item.points:
            if point.x is None or point.y is None:
                continue
            p = by_name.get(point.name)
            if p is None or not all(math.isfinite(v) for v in p[:2]):
                continue
            px, py = to_canonical(p[0], p[1], item.image_path)
            per_split[split][point.name].append(math.hypot(px - point.x, py - point.y))
    splits: dict[str, SplitEvaluation] = {}
    for split, by_kp in per_split.items():
        everything = [e for errs in by_kp.values() for e in errs]
        rmse, median = _stats(everything)
        keypoints = []
        for name in order:
            errs = by_kp.get(name, [])
            k_rmse, k_median = _stats(errs)
            keypoints.append(
                KeypointError(name=name, count=len(errs), rmse_px=k_rmse, median_px=k_median)
            )
        splits[split] = SplitEvaluation(
            images=images[split],
            points=len(everything),
            rmse_px=rmse,
            median_px=median,
            pck={
                f"{t}px": (sum(e <= t for e in everything) / len(everything))
                if everything
                else None
                for t in PCK_THRESHOLDS_PX
            },
            keypoints=keypoints,
        )
    return Evaluation(
        checkpoint=str(predictions.get("checkpoint", "")),
        splits=dict(sorted(splits.items())),
        missing_predictions=missing,
    )
