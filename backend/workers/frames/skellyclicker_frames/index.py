"""Frame index: the definition of ``frame_index`` (docs/rewrite/components/02 §Frame identity).

``frame_index`` is the 0-based position of a frame in presentation order among the
frames PyAV decodes from the primary video stream, after the container's edit list
is applied. :func:`build_frame_index` computes that mapping, plus what the reader
needs to seek exactly, either from a packet scan (fast, no decoding) or from a full
decode (slow, used when the packet scan cannot be trusted; see
:func:`skellyclicker_frames.verify.verify_index`).

An image set (a folder of still images, :mod:`skellyclicker_frames.images`) has an index
too: ``files`` lists its images, and ``frame_index`` ``i`` is ``files[i]``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Literal

import av
import numpy as np

IndexMethod = Literal["packets", "decode", "images"]


class FrameIndexError(RuntimeError):
    """The video's frames cannot be given a reliable index."""


@dataclass(frozen=True)
class FrameIndex:
    """Presentation-order frame table for one video stream.

    All arrays have one entry per frame, ordered by ``frame_index``.

    ``seek_pts`` is the PTS of the keyframe to seek to before decoding forward to the
    frame. It is usually the PTS of an indexed keyframe, but can belong to a packet the
    edit list hides (then no ``frame_index`` has that PTS), so it is stored as a PTS.

    ``files`` is set for an image set only: the image file names, in frame order (``pts`` is
    then just ``0..N-1``).
    """

    pts: np.ndarray  # int64, strictly increasing
    is_keyframe: np.ndarray  # bool
    seek_pts: np.ndarray  # int64, <= pts
    time_base: Fraction
    method: IndexMethod
    hidden_packets: int = 0  # packets the edit list discards (not frames)
    warnings: tuple[str, ...] = field(default=())
    files: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        n = len(self.pts)
        if not (len(self.is_keyframe) == len(self.seek_pts) == n):
            raise ValueError("FrameIndex arrays must have equal length")
        if self.files is not None and len(self.files) != n:
            raise ValueError("FrameIndex files must have one entry per frame")

    @property
    def is_image_set(self) -> bool:
        return self.files is not None

    @property
    def frame_count(self) -> int:
        return len(self.pts)

    @property
    def time_s(self) -> np.ndarray:
        return self.pts.astype(np.float64) * float(self.time_base)

    def frame_index_of_pts(self, pts: int) -> int | None:
        i = int(np.searchsorted(self.pts, pts))
        if i < len(self.pts) and int(self.pts[i]) == pts:
            return i
        return None

    def is_vfr(self, tolerance_ticks: int = 1, tolerance_fraction: float = 0.01) -> bool:
        """True when frame durations vary by more than rounding.

        A duration may differ from the median by one tick (timestamps rounded to the
        time base, e.g. 33/34 ms at 30 fps in 1/1000) or by ``tolerance_fraction``.
        """
        if self.frame_count < 3:
            return False
        deltas = np.diff(self.pts)
        median = float(np.median(deltas))
        allowed = max(tolerance_ticks, tolerance_fraction * median)
        return bool(np.max(np.abs(deltas - median)) > allowed)

    def to_columns(self) -> dict[str, np.ndarray]:
        columns = {
            "frame_index": np.arange(self.frame_count, dtype=np.int64),
            "pts": self.pts,
            "time_s": self.time_s,
            "is_keyframe": self.is_keyframe,
            "seek_pts": self.seek_pts,
        }
        if self.files is not None:
            columns["file"] = np.array(self.files, dtype=str)
        return columns

    @classmethod
    def from_columns(
        cls,
        columns: dict[str, np.ndarray],
        *,
        time_base: Fraction,
        method: IndexMethod,
        hidden_packets: int = 0,
        warnings: tuple[str, ...] = (),
    ) -> FrameIndex:
        frame_index = np.asarray(columns["frame_index"])
        if not np.array_equal(frame_index, np.arange(len(frame_index))):
            raise FrameIndexError("frame_index column must be 0..N-1 in order")
        files = columns.get("file")
        return cls(
            pts=np.asarray(columns["pts"], dtype=np.int64),
            is_keyframe=np.asarray(columns["is_keyframe"], dtype=bool),
            seek_pts=np.asarray(columns["seek_pts"], dtype=np.int64),
            time_base=time_base,
            method=method,
            hidden_packets=hidden_packets,
            warnings=warnings,
            files=None if files is None else tuple(str(f) for f in files),
        )


def save_npz(index: FrameIndex, path: str | Path) -> None:
    """Write the index in a numpy-only format, for model workers (their envs have no pyarrow).
    The app's own index files are parquet; this is a copy made for a worker."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".tmp-{path.stem}.npz")
    np.savez(
        tmp,
        pts=index.pts,
        is_keyframe=index.is_keyframe,
        seek_pts=index.seek_pts,
        time_base=np.array([index.time_base.numerator, index.time_base.denominator], np.int64),
        method=np.array(index.method),
        hidden_packets=np.array(index.hidden_packets, np.int64),
        **({} if index.files is None else {"files": np.array(index.files, dtype=str)}),
    )
    tmp.replace(path)


def load_npz(path: str | Path) -> FrameIndex:
    with np.load(path, allow_pickle=False) as data:
        num, den = (int(v) for v in data["time_base"])
        columns = {
            "frame_index": np.arange(len(data["pts"]), dtype=np.int64),
            "pts": data["pts"],
            "is_keyframe": data["is_keyframe"],
            "seek_pts": data["seek_pts"],
        }
        if "files" in data.files:  # ("file" can't be a savez keyword)
            columns["file"] = data["files"]
        return FrameIndex.from_columns(
            columns,
            time_base=Fraction(num, den),
            method=str(data["method"]),  # type: ignore[arg-type]
            hidden_packets=int(data["hidden_packets"]),
        )


def _seek_anchors(all_pts: np.ndarray, all_key: np.ndarray, frame_pts: np.ndarray) -> np.ndarray:
    """For each frame, the PTS of the last keyframe at or before it in presentation order."""
    key_pts = np.sort(all_pts[all_key])
    if len(key_pts) == 0:
        raise FrameIndexError("stream has no keyframes")
    positions = np.searchsorted(key_pts, frame_pts, side="right") - 1
    if np.any(positions < 0):
        first_bad = int(frame_pts[np.argmax(positions < 0)])
        raise FrameIndexError(f"frame at pts {first_bad} comes before the first keyframe")
    return key_pts[positions]


def _check_unique(pts: np.ndarray) -> None:
    if len(pts) > 1 and np.any(np.diff(pts) == 0):
        dup = int(pts[1:][np.diff(pts) == 0][0])
        raise FrameIndexError(f"two frames share pts {dup}; frames cannot be told apart")


def _index_from_packets(
    stream: av.video.stream.VideoStream, container: av.container.InputContainer
) -> FrameIndex:
    pts_list: list[int] = []
    key_list: list[bool] = []
    discard_list: list[bool] = []
    for packet in container.demux(stream):
        if packet.size == 0:
            continue  # end-of-stream flush packet
        if packet.pts is None:
            raise FrameIndexError("packet without pts; packet scan cannot order frames")
        pts_list.append(int(packet.pts))
        key_list.append(bool(packet.is_keyframe))
        discard_list.append(bool(packet.is_discard))

    all_pts = np.array(pts_list, dtype=np.int64)
    all_key = np.array(key_list, dtype=bool)
    discard = np.array(discard_list, dtype=bool)

    shown = ~discard
    order = np.argsort(all_pts[shown], kind="stable")
    pts = all_pts[shown][order]
    is_key = all_key[shown][order]
    _check_unique(pts)

    warnings = []
    hidden = int(discard.sum())
    if hidden:
        warnings.append(f"edit list hides {hidden} packet(s); they are not frames")
    return FrameIndex(
        pts=pts,
        is_keyframe=is_key,
        seek_pts=_seek_anchors(all_pts, all_key, pts),
        time_base=stream.time_base,
        method="packets",
        hidden_packets=hidden,
        warnings=tuple(warnings),
    )


def _index_from_decode(
    stream: av.video.stream.VideoStream, container: av.container.InputContainer
) -> FrameIndex:
    # Keyframe packets give the seek anchors (including any the edit list hides);
    # decoded frames give the frame list itself.
    key_pts: list[int] = []
    frame_pts: list[int] = []
    for packet in container.demux(stream):
        if packet.size and packet.is_keyframe and packet.pts is not None:
            key_pts.append(int(packet.pts))
        for frame in packet.decode():
            if frame.pts is None:
                raise FrameIndexError("decoded frame without pts")
            frame_pts.append(int(frame.pts))
    pts = np.array(frame_pts, dtype=np.int64)
    if np.any(np.diff(pts) < 0):
        raise FrameIndexError("decoder returned frames out of presentation order")
    _check_unique(pts)
    key = np.array(key_pts, dtype=np.int64)
    return FrameIndex(
        pts=pts,
        is_keyframe=np.isin(pts, key),
        seek_pts=_seek_anchors(key, np.ones(len(key), dtype=bool), pts),
        time_base=stream.time_base,
        method="decode",
        warnings=("index built by full decode",),
    )


def build_frame_index(path: str | Path, method: IndexMethod = "packets") -> FrameIndex:
    """Build the frame index of the first video stream in ``path``, or of the image set in
    ``path`` if it is a folder (``method`` is then ignored)."""
    if Path(path).is_dir():
        from skellyclicker_frames.images import build_image_set_index

        return build_image_set_index(path)
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise FrameIndexError(f"no video stream in {path}")
        stream = container.streams.video[0]
        if method == "packets":
            index = _index_from_packets(stream, container)
        elif method == "decode":
            stream.codec_context.thread_type = "AUTO"
            index = _index_from_decode(stream, container)
        else:
            raise ValueError(f"unknown index method {method!r}")
    if index.frame_count == 0:
        raise FrameIndexError(f"no frames in {path}")
    return index
