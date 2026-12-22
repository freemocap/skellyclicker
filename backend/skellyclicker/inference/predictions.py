"""Prediction storage (01 §Predictions, 08 §Live cache).

The live cache is one PredictionSet per (run, video): ``predictions/live/<run_id>/<video_id>.parquet``
with columns ``frame_index, keypoint_id, x, y, confidence`` in the canonical pixel convention
(centers at integers). It survives restarts, and is dropped when the video's frame index
changes (the file records the index version it was made with). Predictions are never labels:
they reach the labels only through ``Labeling.accept_predictions``.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from skellyclicker.core.project import Project

LIVE_DIR = Path("predictions") / "live"
_META_KEY = b"skellyclicker"
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Point:
    keypoint_id: str
    x: float
    y: float
    confidence: float


class PredictionStore:
    """The live cache of one project; thread-safe."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self._lock = threading.Lock()
        # (run_id, video_id) -> (index_version, frame_index -> points)
        self._sets: dict[tuple[str, str], tuple[str, dict[int, list[Point]]]] = {}

    def _path(self, run_id: str, video_id: str) -> Path:
        return self.project.root / LIVE_DIR / run_id / f"{video_id}.parquet"

    def _load(self, run_id: str, video_id: str, version: str) -> dict[int, list[Point]]:
        key = (run_id, video_id)
        held = self._sets.get(key)
        if held is not None and held[0] == version:
            return held[1]
        frames: dict[int, list[Point]] = {}
        path = self._path(run_id, video_id)
        if path.exists():
            table = pq.read_table(path)
            meta = json.loads((table.schema.metadata or {}).get(_META_KEY, b"{}"))
            if meta.get("index_version") == version and meta.get("schema") == SCHEMA_VERSION:
                cols = table.to_pydict()
                for f, k, x, y, c in zip(
                    cols["frame_index"], cols["keypoint_id"], cols["x"], cols["y"],
                    cols["confidence"], strict=True,
                ):  # fmt: skip
                    frames.setdefault(int(f), []).append(Point(k, x, y, c))
        self._sets[key] = (version, frames)
        return frames

    def get(
        self, run_id: str, video_id: str, version: str, frames: list[int]
    ) -> dict[int, list[Point]]:
        with self._lock:
            cached = self._load(run_id, video_id, version)
            return {f: cached[f] for f in frames if f in cached}

    def frames(self, run_id: str, video_id: str, version: str) -> list[int]:
        with self._lock:
            return sorted(self._load(run_id, video_id, version))

    def put(
        self,
        run_id: str,
        video_id: str,
        version: str,
        found: dict[int, list[Point]],
        *,
        write: bool = True,
    ) -> None:
        """Add predictions. ``write=False`` keeps them in memory only, until ``flush`` (whole-
        video prediction writes every few seconds, not the whole file for every few frames)."""
        if not found:
            return
        with self._lock:
            cached = self._load(run_id, video_id, version)
            cached.update(found)
            if write:
                self._write(run_id, video_id, version, cached)

    def flush(self, run_id: str, video_id: str, version: str) -> None:
        with self._lock:
            held = self._sets.get((run_id, video_id))
            if held is not None and held[0] == version:
                self._write(run_id, video_id, version, held[1])

    def summary(
        self, run_id: str, video_id: str, version: str, min_confidence: float
    ) -> tuple[list[int], list[float]]:
        """Predicted frames and, for each, the share of its keypoints at least
        ``min_confidence`` (for the timeline's confidence strip)."""
        with self._lock:
            cached = self._load(run_id, video_id, version)
            frames = sorted(cached)
            shares = [
                round(sum(p.confidence >= min_confidence for p in cached[f]) / len(cached[f]), 3)
                if cached[f]
                else 0.0
                for f in frames
            ]
            return frames, shares

    def _write(
        self, run_id: str, video_id: str, version: str, frames: dict[int, list[Point]]
    ) -> None:
        rows = [(f, p) for f in sorted(frames) for p in frames[f]]
        table = pa.table(
            {
                "frame_index": pa.array([f for f, _ in rows], pa.int64()),
                "keypoint_id": pa.array([p.keypoint_id for _, p in rows], pa.string()),
                "x": pa.array([p.x for _, p in rows], pa.float64()),
                "y": pa.array([p.y for _, p in rows], pa.float64()),
                "confidence": pa.array([p.confidence for _, p in rows], pa.float64()),
            }
        )
        meta = {"schema": SCHEMA_VERSION, "index_version": version, "run_id": run_id}
        table = table.replace_schema_metadata({_META_KEY: json.dumps(meta).encode()})
        path = self._path(run_id, video_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".tmp-{path.name}")
        pq.write_table(table, tmp)
        os.replace(tmp, path)

    def forget_run(self, run_id: str) -> None:
        with self._lock:
            for key in [k for k in self._sets if k[0] == run_id]:
                del self._sets[key]
            shutil.rmtree(self.project.root / LIVE_DIR / run_id, ignore_errors=True)
