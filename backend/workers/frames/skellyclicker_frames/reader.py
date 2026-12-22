"""Frame-exact random access (docs/rewrite/components/02 §Exact frame decoding).

:class:`FrameReader` returns the pixels of ``frame_index`` and nothing else: every
returned frame's PTS is checked against the index, and a frame that cannot be reached
exactly raises :class:`FrameIdentityError` instead of returning a nearby frame.

For an image set (``path`` a folder, ``index.files`` set) frame ``i`` is the image file
``index.files[i]``: nothing to seek, each image is decoded on its own.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from pathlib import Path

import av
import numpy as np

from skellyclicker_frames.colors import frame_to_rgb
from skellyclicker_frames.index import FrameIndex


class FrameIdentityError(RuntimeError):
    """The requested frame could not be decoded exactly."""


# Stepping forward at most this many frames past the current position decodes forward
# even across a keyframe, instead of seeking (seeking costs a decoder flush).
_MAX_FORWARD_WITHOUT_SEEK = 30


class FrameReader:
    """Exact decoder for one video. Thread-safe (calls are serialized)."""

    def __init__(self, path: str | Path, index: FrameIndex, *, threads: bool = True) -> None:
        self.path = Path(path)
        self.index = index
        self._lock = threading.Lock()
        self._frames: Iterator[av.VideoFrame] | None = None
        self._last_pts: int | None = None  # PTS of the last frame taken from the decoder
        self.seeks = 0  # number of container seeks done; for tests and profiling
        if index.files is not None:
            if not self.path.exists():
                raise FileNotFoundError(2, "No such file or directory", str(self.path))
            if not self.path.is_dir():
                raise FrameIdentityError(f"{self.path}: an image set's index needs its folder")
            self._container = None
            return
        self._container = av.open(str(self.path))
        self._stream = self._container.streams.video[0]
        if threads:
            self._stream.codec_context.thread_type = "AUTO"
        if self._stream.time_base != index.time_base:
            self._container.close()
            raise FrameIdentityError(
                f"{self.path}: stream time base {self._stream.time_base} != index time base {index.time_base}"
            )

    # -- public -------------------------------------------------------------------

    @property
    def frame_count(self) -> int:
        return self.index.frame_count

    def get(self, frame_index: int) -> np.ndarray:
        """(H, W, 3) uint8 RGB pixels of ``frame_index`` at source resolution."""
        frame = self.get_frame(frame_index)
        return frame_to_rgb(frame)

    def get_frame(self, frame_index: int) -> av.VideoFrame:
        """The decoded ``av.VideoFrame`` for ``frame_index`` (PTS verified)."""
        if not 0 <= frame_index < self.index.frame_count:
            raise IndexError(
                f"frame_index {frame_index} out of range 0..{self.index.frame_count - 1}"
            )
        if self.index.files is not None:
            return self._get_image(frame_index)
        with self._lock:
            return self._get_locked(frame_index)

    def close(self) -> None:
        with self._lock:
            self._frames = None
            if self._container is not None:
                self._container.close()

    def __enter__(self) -> FrameReader:  # noqa: PYI034 (no typing.Self on 3.10; no extra deps)
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internals ----------------------------------------------------------------

    def _get_image(self, frame_index: int) -> av.VideoFrame:
        from skellyclicker_frames.images import decode_image

        assert self.index.files is not None
        path = self.path / self.index.files[frame_index]
        try:
            return decode_image(path)
        except (OSError, av.error.FFmpegError) as e:
            raise FrameIdentityError(f"{path}: could not read image {frame_index}: {e}") from e

    def _get_locked(self, frame_index: int) -> av.VideoFrame:
        target = int(self.index.pts[frame_index])
        seek_pts = int(self.index.seek_pts[frame_index])

        if self._can_decode_forward(frame_index, target, seek_pts):
            frame = self._decode_until(target)
            if frame is not None:
                return frame

        for anchor in self._seek_candidates(frame_index, seek_pts):
            self._seek(anchor)
            frame = self._decode_until(target)
            if frame is not None:
                return frame
        raise FrameIdentityError(
            f"{self.path}: could not decode frame {frame_index} (pts {target}) exactly"
        )

    def _can_decode_forward(self, frame_index: int, target: int, seek_pts: int) -> bool:
        if self._frames is None or self._last_pts is None or self._last_pts >= target:
            return False
        if self._last_pts >= seek_pts:
            return True  # the decoder has already passed this frame's keyframe
        last_index = self.index.frame_index_of_pts(self._last_pts)
        return last_index is not None and frame_index - last_index <= _MAX_FORWARD_WITHOUT_SEEK

    def _seek_candidates(self, frame_index: int, seek_pts: int) -> Iterator[int]:
        """Seek anchors to try in order: the frame's keyframe, two earlier keyframes, the start."""
        yield seek_pts
        earlier = np.unique(self.index.seek_pts[: frame_index + 1])
        earlier = earlier[earlier < seek_pts][::-1]
        yield from (int(p) for p in earlier[:2])
        first = int(min(self.index.seek_pts[0], self.index.pts[0]))
        if first < seek_pts:
            yield first

    def _seek(self, pts: int) -> None:
        self._container.seek(pts, stream=self._stream, backward=True, any_frame=False)
        self._frames = self._decode_iter()
        self._last_pts = None
        self.seeks += 1

    def _decode_iter(self) -> Iterator[av.VideoFrame]:
        for packet in self._container.demux(self._stream):
            yield from packet.decode()

    def _decode_until(self, target: int) -> av.VideoFrame | None:
        """Decode forward to ``target``. None if the decoder passed it or the stream ended."""
        if self._frames is None:
            return None
        for frame in self._frames:
            if frame.pts is None:
                continue
            self._last_pts = int(frame.pts)
            if frame.pts == target:
                return frame
            if frame.pts > target:
                return None
        self._frames = None
        self._last_pts = None
        return None


class ReaderPool:
    """LRU of open :class:`FrameReader` objects, keyed by video id.

    Open readers hold a file handle and decoder state; ``max_open`` bounds them.
    ``open_reader`` creates a reader for a key that is not open.
    """

    def __init__(self, open_reader: Callable[[str], FrameReader], max_open: int = 16) -> None:
        self._open_reader = open_reader
        self._max_open = max_open
        self._readers: OrderedDict[str, FrameReader] = OrderedDict()
        self._lock = threading.Lock()

    def reader(self, video_id: str) -> FrameReader:
        evicted: list[FrameReader] = []
        with self._lock:
            reader = self._readers.get(video_id)
            if reader is not None:
                self._readers.move_to_end(video_id)
                return reader
            reader = self._open_reader(video_id)
            self._readers[video_id] = reader
            while len(self._readers) > self._max_open:
                _, old = self._readers.popitem(last=False)
                evicted.append(old)
        for old in evicted:
            old.close()
        return reader

    def get(self, video_id: str, frame_index: int) -> np.ndarray:
        return self.reader(video_id).get(frame_index)

    def close(self, video_id: str | None = None) -> None:
        with self._lock:
            if video_id is None:
                readers = list(self._readers.values())
                self._readers.clear()
            else:
                reader = self._readers.pop(video_id, None)
                readers = [reader] if reader else []
        for reader in readers:
            reader.close()
