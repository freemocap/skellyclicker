"""Exporting predictions for analysis (08 §Batch inference, outputs).

The live cache (``predictions/live/``) is keyed by ids and is dropped when a video is
re-indexed; an export is a permanent, self-describing copy with keypoint and camera names:

``predictions/exports/<run_id>/<timestamp>_<format>/``
  - the data, in the chosen format (below)
  - ``manifest.json``: the run, model, checkpoint and backend that made it, the keypoints
    (id ↔ name), each video (id, camera, path, frame count, frames predicted, frame-index
    version, file) and the pixel convention.

Formats:
  - ``csv_long``: one ``predictions.csv``, a row per video, frame and keypoint
    (``video_id, camera, frame_index, keypoint, x, y, confidence``). The tidy form, for
    pandas/R/spreadsheets.
  - ``parquet``: the same table as ``predictions.parquet`` (typed, compact, fast to load).
  - ``csv_wide``: one CSV per video, a row per predicted frame, columns
    ``frame_index, <kp>_x, <kp>_y, <kp>_confidence`` for each keypoint.
  - ``dlc_csv``: one CSV per video in DeepLabCut's own output layout (three header rows:
    scorer / bodyparts / coords = x, y, likelihood; a row for every frame, empty where not
    predicted), so scripts written for DLC's ``analyze_videos`` output read it unchanged:
    ``pd.read_csv(path, header=[0, 1, 2], index_col=0)``.
  - ``dlc_h5``: the same table as DeepLabCut's ``.h5`` (``pd.read_hdf(path)``; key
    ``df_with_missing`` as DLC writes it; PyTables "fixed" layout, which pandas 2 (DLC's own
    envs) can read too, unlike a pandas 3 "table" file).

Coordinates are in the video's own pixels with pixel centers at integers (README §4), which is
DeepLabCut's convention too, so no format converts them. Frames are our frame indices: frame
``i`` is the ``i``-th frame the video decodes to (02 §Frame identity).
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd

from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.models import utc_now
from skellyclicker.inference.predictions import PredictionStore
from skellyclicker.jobs.runner import JobContext

ExportFormat = Literal["csv_long", "csv_wide", "dlc_csv", "dlc_h5", "parquet"]
PER_VIDEO = {"csv_wide": ".csv", "dlc_csv": ".csv", "dlc_h5": ".h5"}
DLC_H5_KEY = "df_with_missing"  # the key DeepLabCut writes and reads
EXPORTS_DIR = Path("predictions") / "exports"
PIXEL_CONVENTION = (
    "video pixels; pixel centers at integer coordinates ((0, 0) is the center of the "
    "top-left pixel), as in DeepLabCut"
)


@dataclass
class ExportVideo:
    video_id: str
    camera: str  # unique within the export; used in file names
    path: str
    frame_count: int
    version: str


@dataclass
class ExportRun:
    run_id: str
    name: str
    backend: str
    model_id: str | None
    checkpoint: str


def export_folder(project_root: Path, run_id: str, fmt: str, now: datetime) -> Path:
    stamp = now.strftime("%Y%m%d-%H%M%S")
    base = project_root / EXPORTS_DIR / run_id / f"{stamp}_{fmt}"
    folder, n = base, 2
    while folder.exists():
        folder = base.with_name(f"{base.name}_{n}")
        n += 1
    return folder


def export_predictions(
    ctx: JobContext,
    *,
    store: PredictionStore,
    run: ExportRun,
    videos: list[ExportVideo],
    keypoints: list[tuple[str, str]],  # (keypoint_id, name) in skeleton order
    fmt: ExportFormat,
    folder: Path,
) -> dict:
    tmp = folder.with_name(f".tmp-{folder.name}")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    names = dict(keypoints)
    try:
        tables: list[pd.DataFrame] = []
        described = []
        for n, video in enumerate(videos):
            ctx.progress(n / max(1, len(videos)), f"Reading {video.camera}")
            cached = store.get(
                run.run_id,
                video.video_id,
                video.version,
                store.frames(run.run_id, video.video_id, video.version),
            )
            rows = [
                (f, names[p.keypoint_id], p.x, p.y, p.confidence)
                for f in sorted(cached)
                for p in cached[f]
                if p.keypoint_id in names
            ]
            df = pd.DataFrame(rows, columns=["frame_index", "keypoint", "x", "y", "confidence"])
            entry = {
                "video_id": video.video_id,
                "camera": video.camera,
                "video_path": video.path,
                "frame_count": video.frame_count,
                "frames_predicted": len(cached),
                "index_version": video.version,
            }
            if fmt in PER_VIDEO:
                file = f"{video.camera}{PER_VIDEO[fmt]}"
                _write_per_video(df, tmp / file, fmt, video.frame_count, keypoints, run)
                entry["file"] = file
            else:
                df.insert(0, "camera", video.camera)
                df.insert(0, "video_id", video.video_id)
                tables.append(df)
            described.append(entry)
        if fmt in ("csv_long", "parquet"):
            ctx.progress(0.95, "Writing")
            columns = ["video_id", "camera", "frame_index", "keypoint", "x", "y", "confidence"]
            table = (
                pd.concat(tables, ignore_index=True) if tables else pd.DataFrame(columns=columns)
            )
            file = "predictions.csv" if fmt == "csv_long" else "predictions.parquet"
            if fmt == "csv_long":
                table.to_csv(tmp / file, index=False)
            else:
                table.astype({"frame_index": "int64"}).to_parquet(tmp / file, index=False)
            for entry in described:
                entry["file"] = file
        manifest = {
            "kind": "skellyclicker_predictions",
            "schema": 1,
            "created_at": utc_now().isoformat(),
            "format": fmt,
            "run": {
                "run_id": run.run_id,
                "name": run.name,
                "backend": run.backend,
                "model_id": run.model_id,
                "checkpoint": run.checkpoint,
            },
            "pixel_convention": PIXEL_CONVENTION,
            "keypoints": [{"keypoint_id": k, "name": n} for k, n in keypoints],
            "videos": described,
        }
        atomic_write_text(tmp / "manifest.json", json.dumps(manifest, indent=2) + "\n")
        tmp.rename(folder)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return {
        "path": str(folder),
        "format": fmt,
        "files": sorted(p.name for p in folder.iterdir()),
        "videos": len(videos),
        "frames": sum(v["frames_predicted"] for v in described),
    }


def _write_per_video(
    df: pd.DataFrame,
    path: Path,
    fmt: str,
    frame_count: int,
    keypoints: list[tuple[str, str]],
    run: ExportRun,
) -> None:
    order = [name for _, name in keypoints]
    if df.empty:
        wide = pd.DataFrame(index=pd.Index([], name="frame_index"))
    else:
        wide = df.pivot(index="frame_index", columns="keypoint", values=["x", "y", "confidence"])
    if fmt == "csv_wide":
        columns = {f"{k}_{c}": (c, k) for k in order for c in ("x", "y", "confidence")}
        out = pd.DataFrame(
            {col: wide[key] if key in wide.columns else np.nan for col, key in columns.items()},
            index=wide.index,
        )
        out.index.name = "frame_index"
        out.to_csv(path)
        return
    # DeepLabCut's layout: every frame; header rows scorer / bodyparts / coords.
    scorer = f"SkellyClicker_{run.run_id}"
    frames = pd.RangeIndex(frame_count)
    data = {}
    for k in order:
        for ours, theirs in (("x", "x"), ("y", "y"), ("confidence", "likelihood")):
            values = wide[(ours, k)] if (ours, k) in wide.columns else pd.Series(dtype=float)
            data[(scorer, k, theirs)] = values.reindex(frames)
    out = pd.DataFrame(data, index=frames)
    out.columns = pd.MultiIndex.from_tuples(out.columns, names=["scorer", "bodyparts", "coords"])
    if fmt == "dlc_h5":
        # "fixed", not DLC's "table": pandas 3 table files can't be read by pandas 2 (DLC
        # 3.0's envs), and DLC reads with pd.read_hdf, which takes either.
        out.to_hdf(path, key=DLC_H5_KEY, format="fixed", mode="w")
    else:
        out.to_csv(path)
