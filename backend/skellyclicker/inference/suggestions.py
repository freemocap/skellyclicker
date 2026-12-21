"""Frame suggestions (08 §Frame suggestions): which frames to label next, from a run's
predictions. Suggestions go into the group's to-label queue (01 §Large dataset management)
only when the user adds them; until then they're a preview.

Signals, each looking at one video's predicted frames:

- ``low_confidence``: frames where some keypoints are below the accept threshold. Strength:
  the share of unsure keypoints (ties: the lower mean confidence first).
- ``jump``: a confident keypoint moves much further between neighbouring predicted frames
  than it usually does: more than ``jump_factor`` × its median speed in this video, and at
  least ``jump_min_px``. Usually a swap or a wrong detection. Strength: how many times its
  usual speed. The later frame of the pair is suggested.
- ``disagreement``: another run predicts a keypoint more than ``disagreement_px`` away, where
  at least one of them is confident. Strength: the distance over the threshold.

Choosing: each signal ranks its own candidates; they are taken in turn (so every signal is
represented), skipping frames already labeled or queued and frames closer than ``spacing`` to
one already chosen or queued in the same video (one bad stretch shouldn't fill the list),
up to ``max_count``. Earlier picks get higher queue priority.
"""

from __future__ import annotations

import itertools
import math
import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from skellyclicker.inference.predictions import Point

Signal = Literal["low_confidence", "jump", "disagreement"]
SIGNALS: tuple[Signal, ...] = ("low_confidence", "jump", "disagreement")
MAX_GAP = 10  # frames: neighbours further apart than this aren't compared for jumps
MIN_SPEED_SAMPLES = 5
MIN_USUAL_SPEED = 0.5  # px/frame: a keypoint that barely moves still needs a real jump


@dataclass(frozen=True)
class Reason:
    signal: Signal
    score: float
    keypoint_id: str | None = None
    value: float | None = None  # confidence (low_confidence), px (jump, disagreement)
    ratio: float | None = None  # jump: × the keypoint's usual speed
    count: int | None = None  # low_confidence: unsure keypoints
    total: int | None = None  # low_confidence: keypoints predicted
    gap: int | None = None  # jump: frames between the two predictions


@dataclass
class Suggestion:
    video_id: str
    frame_index: int
    priority: float
    reasons: list[Reason] = field(default_factory=list)


Frames = dict[int, list[Point]]


def low_confidence(frames: Frames, min_confidence: float) -> dict[int, Reason]:
    out: dict[int, Reason] = {}
    for f, points in frames.items():
        unsure = [p for p in points if p.confidence < min_confidence]
        if not unsure:
            continue
        worst = min(unsure, key=lambda p: p.confidence)
        mean = sum(p.confidence for p in points) / len(points)
        out[f] = Reason(
            "low_confidence",
            score=len(unsure) / len(points) + (1 - mean) / 100,
            keypoint_id=worst.keypoint_id,
            value=round(worst.confidence, 3),
            count=len(unsure),
            total=len(points),
        )
    return out


def jumps(frames: Frames, min_confidence: float, factor: float, min_px: float) -> dict[int, Reason]:
    order = sorted(frames)
    pairs: list[tuple[int, int, str, float]] = []  # (a, b, keypoint, distance)
    speeds: dict[str, list[float]] = {}
    for a, b in itertools.pairwise(order):
        if b - a > MAX_GAP:
            continue
        before = {p.keypoint_id: p for p in frames[a] if p.confidence >= min_confidence}
        for q in frames[b]:
            p = before.get(q.keypoint_id)
            if p is None or q.confidence < min_confidence:
                continue
            d = math.hypot(q.x - p.x, q.y - p.y)
            pairs.append((a, b, q.keypoint_id, d))
            speeds.setdefault(q.keypoint_id, []).append(d / (b - a))
    usual = {
        k: max(MIN_USUAL_SPEED, statistics.median(v))
        for k, v in speeds.items()
        if len(v) >= MIN_SPEED_SAMPLES
    }
    out: dict[int, Reason] = {}
    for a, b, k, d in pairs:
        if k not in usual or d < min_px:
            continue
        ratio = d / (b - a) / usual[k]
        if ratio > factor and (b not in out or ratio > out[b].score):
            out[b] = Reason(
                "jump", score=ratio, keypoint_id=k, value=round(d, 1), ratio=round(ratio, 1),
                gap=b - a,
            )  # fmt: skip
    return out


def disagreement(
    frames: Frames, other: Frames, min_confidence: float, px: float
) -> dict[int, Reason]:
    out: dict[int, Reason] = {}
    for f in frames.keys() & other.keys():
        theirs = {p.keypoint_id: p for p in other[f]}
        worst: tuple[float, str] | None = None
        for p in frames[f]:
            q = theirs.get(p.keypoint_id)
            if q is None or max(p.confidence, q.confidence) < min_confidence:
                continue
            d = math.hypot(p.x - q.x, p.y - q.y)
            if worst is None or d > worst[0]:
                worst = (d, p.keypoint_id)
        if worst is not None and worst[0] > px:
            out[f] = Reason(
                "disagreement", score=worst[0] / px, keypoint_id=worst[1], value=round(worst[0], 1)
            )
    return out


def choose(
    candidates: dict[Signal, dict[tuple[str, int], Reason]],
    *,
    exclude: set[tuple[str, int]],
    queued: Iterable[tuple[str, int]],
    max_count: int,
    spacing: int,
) -> list[Suggestion]:
    ranked = {
        s: sorted(c.items(), key=lambda kv: (-kv[1].score, kv[0])) for s, c in candidates.items()
    }
    taken: dict[str, list[int]] = {}
    for v, f in queued:
        taken.setdefault(v, []).append(f)
    chosen: list[tuple[str, int]] = []
    cursors = dict.fromkeys(ranked, 0)

    def fits(v: str, f: int) -> bool:
        return (v, f) not in exclude and all(
            abs(f - g) >= max(1, spacing) for g in taken.get(v, [])
        )

    while len(chosen) < max_count and any(cursors[s] < len(ranked[s]) for s in ranked):
        for s, items in ranked.items():
            if len(chosen) >= max_count:
                break
            while cursors[s] < len(items):
                (v, f), _ = items[cursors[s]]
                cursors[s] += 1
                if fits(v, f):
                    chosen.append((v, f))
                    taken.setdefault(v, []).append(f)
                    break
    out = []
    for i, (v, f) in enumerate(chosen):
        reasons = [c[(v, f)] for s, c in candidates.items() if (v, f) in c]
        out.append(
            Suggestion(v, f, priority=round(1 - i / max(1, len(chosen)), 4), reasons=reasons)
        )
    return out
