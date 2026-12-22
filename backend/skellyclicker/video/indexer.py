"""Build, store and verify per-video frame indexes (docs/rewrite/components/02 §Frame identity).

The index file ``video_index/<video_id>.parquet`` has one row per frame:
``frame_index, pts, time_s, is_keyframe, seek_pts`` and, after the verification pass,
``dhash, content_hash``. Index-level facts (time base, how it was built, warnings) are in
the parquet schema metadata. An image set's index also has a ``file`` column: the image of
each frame (02 §Image sets).
"""

from __future__ import annotations

import json
import os
from fractions import Fraction
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel
from skellyclicker_frames.images import build_image_set_index
from skellyclicker_frames.index import FrameIndex, IndexMethod, build_frame_index
from skellyclicker_frames.verify import verify_index

from skellyclicker.video.probe import VideoProbe

INDEX_SCHEMA_VERSION = 1
_META_KEY = b"skellyclicker"


class IndexReport(BaseModel):
    frame_count: int
    is_vfr: bool
    method: IndexMethod
    verified: bool
    rebuilt: bool = False  # the verification pass replaced a wrong packet-scan index
    warnings: list[str]


def report_for(index: FrameIndex, probe: VideoProbe | None, *, verified: bool) -> IndexReport:
    warnings = list(index.warnings)
    if probe is not None:
        warnings += probe.warnings
        if (
            probe.container_frame_count is not None
            and probe.container_frame_count != index.frame_count
            and not index.is_image_set  # images left out are in the index's own warnings
        ):
            warnings.append(
                f"container reports {probe.container_frame_count} frames; the index has "
                f"{index.frame_count}. The index is used."
            )
    return IndexReport(
        frame_count=index.frame_count,
        is_vfr=index.is_vfr(),
        method=index.method,
        verified=verified,
        warnings=warnings,
    )


def write_index(
    index: FrameIndex,
    path: str | Path,
    *,
    dhash: np.ndarray | None = None,
    content_hash: np.ndarray | None = None,
) -> None:
    """Write atomically (temp file + rename)."""
    columns = index.to_columns()
    verified = dhash is not None and content_hash is not None
    if verified:
        columns = {**columns, "dhash": dhash, "content_hash": content_hash}
    meta = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "time_base": [index.time_base.numerator, index.time_base.denominator],
        "method": index.method,
        "hidden_packets": index.hidden_packets,
        "warnings": list(index.warnings),
        "verified": verified,
    }
    table = pa.table(columns).replace_schema_metadata({_META_KEY: json.dumps(meta).encode()})
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".tmp-{path.name}")
    pq.write_table(table, tmp)
    os.replace(tmp, path)


class StoredIndex(BaseModel, arbitrary_types_allowed=True):
    index: FrameIndex
    verified: bool
    dhash: np.ndarray | None
    content_hash: np.ndarray | None


def read_index(path: str | Path) -> StoredIndex:
    table = pq.read_table(path)
    meta = json.loads(table.schema.metadata[_META_KEY])
    if meta["schema_version"] != INDEX_SCHEMA_VERSION:
        raise ValueError(
            f"{path}: index schema {meta['schema_version']}, expected {INDEX_SCHEMA_VERSION}"
        )
    cols = {name: table.column(name).to_numpy() for name in table.column_names}
    index = FrameIndex.from_columns(
        cols,
        time_base=Fraction(*meta["time_base"]),
        method=meta["method"],
        hidden_packets=meta["hidden_packets"],
        warnings=tuple(meta["warnings"]),
    )
    return StoredIndex(
        index=index,
        verified=meta["verified"],
        dhash=cols.get("dhash"),
        content_hash=cols.get("content_hash"),
    )


def index_video(
    video_path: str | Path, index_path: str | Path, probe: VideoProbe | None = None
) -> IndexReport:
    """Fast packet-scan index. Enough to start labeling; run :func:`verify_video_index` after."""
    index = build_frame_index(video_path, method="packets")
    write_index(index, index_path)
    return report_for(index, probe, verified=False)


def index_image_set(
    folder: str | Path, index_path: str | Path, files: list[str] | None = None
) -> IndexReport:
    """Index an image set: ``files`` (in that order), or every image in ``folder``."""
    index = build_image_set_index(folder, files)
    write_index(index, index_path)
    return report_for(index, None, verified=False)


def verify_video_index(
    video_path: str | Path, index_path: str | Path, probe: VideoProbe | None = None
) -> IndexReport:
    """Decode every frame, check it against the stored index and store per-frame hashes.

    If the packet scan disagrees with the decoder, the index is rebuilt from a full decode
    and the report says so. Frame indexes can change in that case: callers must treat a
    rebuilt index of a video that already has labels as an error to resolve, not apply silently.
    """
    stored = read_index(index_path)
    result = verify_index(video_path, stored.index)
    index = stored.index
    extra: list[str] = []
    if not result.ok and index.is_image_set:
        # An image set's frames are its file list; re-listing the folder could renumber them.
        raise RuntimeError(f"{video_path}: {result.message}")
    if not result.ok:
        extra.append(
            f"packet index disagreed with decoder ({result.message}); rebuilt by full decode"
        )
        index = build_frame_index(video_path, method="decode")
        result = verify_index(video_path, index)
        if not result.ok:
            raise RuntimeError(
                f"{video_path}: decode-built index fails verification: {result.message}"
            )
    write_index(index, index_path, dhash=result.dhash, content_hash=result.content_hash)
    report = report_for(index, probe, verified=True)
    report.rebuilt = bool(extra)
    report.warnings = extra + report.warnings
    return report
