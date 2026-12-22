"""Verification decode pass (docs/rewrite/components/02 §Frame identity).

Decodes every frame in order, checks that the decoder yields exactly the frames the
index lists, and records per-frame hashes. When a packet-scan index disagrees with the
decoder, the caller rebuilds the index with ``build_frame_index(path, method="decode")``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np

from skellyclicker_frames.colors import frame_to_rgb
from skellyclicker_frames.hashing import content_hash, dhash
from skellyclicker_frames.index import FrameIndex


@dataclass(frozen=True)
class IndexVerification:
    ok: bool
    decoded_count: int
    first_mismatch: int | None  # frame_index of the first disagreement, if any
    message: str
    dhash: np.ndarray  # int64 per frame_index (only when ok)
    content_hash: np.ndarray  # int64 per frame_index (only when ok)


def verify_index(path: str | Path, index: FrameIndex) -> IndexVerification:
    if index.files is not None:
        return _verify_image_set(Path(path), index)
    decoded_pts: list[int] = []
    dhashes: list[int] = []
    chashes: list[int] = []
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_type = "AUTO"
        for frame in container.decode(stream):
            if frame.pts is None:
                return _fail(len(decoded_pts), len(decoded_pts), "decoded frame without pts")
            i = len(decoded_pts)
            decoded_pts.append(int(frame.pts))
            if i >= index.frame_count or int(index.pts[i]) != frame.pts:
                return _fail(
                    i + 1,
                    i,
                    f"frame {i}: decoder pts {frame.pts}, index pts "
                    f"{int(index.pts[i]) if i < index.frame_count else 'none (past end)'}",
                )
            rgb = frame_to_rgb(frame)
            dhashes.append(dhash(rgb))
            chashes.append(content_hash(rgb))
    if len(decoded_pts) != index.frame_count:
        return _fail(
            len(decoded_pts),
            len(decoded_pts),
            f"decoder yielded {len(decoded_pts)} frames, index has {index.frame_count}",
        )
    return IndexVerification(
        ok=True,
        decoded_count=len(decoded_pts),
        first_mismatch=None,
        message="ok",
        dhash=np.array(dhashes, dtype=np.int64),
        content_hash=np.array(chashes, dtype=np.int64),
    )


def _verify_image_set(folder: Path, index: FrameIndex) -> IndexVerification:
    """Decode every image of the set (all present, all the same size) and hash it."""
    from skellyclicker_frames.images import decode_image

    assert index.files is not None
    dhashes: list[int] = []
    chashes: list[int] = []
    size = None
    for i, name in enumerate(index.files):
        try:
            rgb = frame_to_rgb(decode_image(folder / name))
        except (OSError, av.error.FFmpegError, RuntimeError) as e:
            return _fail(i, i, f"image {i} ({name}): {e}")
        if size is None:
            size = rgb.shape
        elif rgb.shape != size:
            return _fail(i, i, f"image {i} ({name}) is {rgb.shape[1]}×{rgb.shape[0]}, not "
                               f"{size[1]}×{size[0]}")  # fmt: skip
        dhashes.append(dhash(rgb))
        chashes.append(content_hash(rgb))
    return IndexVerification(
        ok=True,
        decoded_count=len(index.files),
        first_mismatch=None,
        message="ok",
        dhash=np.array(dhashes, dtype=np.int64),
        content_hash=np.array(chashes, dtype=np.int64),
    )


def _fail(decoded: int, at: int, message: str) -> IndexVerification:
    empty = np.zeros(0, dtype=np.int64)
    return IndexVerification(False, decoded, at, message, empty, empty)
