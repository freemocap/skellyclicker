"""Frame server: decoded frames by (video_id, frame_index), encoded for HTTP
(docs/rewrite/components/02 §Frame transport to the frontend, §Performance).

- Decoding goes through ``skellyclicker_frames`` readers, so every served frame is the exact
  frame the index names.
- Two caches: a small LRU of decoded RGB arrays (reused by encoders and, later, on-the-fly
  inference) and a byte-budgeted LRU of encoded images.
- Read-ahead: when requests step forward, the next frames are decoded in the background. When
  they step backward, the frames before the request are decoded in one forward pass and
  cached, so stepping back through a long GOP costs one seek per ``READ_BEHIND`` frames
  instead of one per frame.
"""

from __future__ import annotations

import hashlib
import io
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image
from skellyclicker_frames.reader import FrameReader, ReaderPool

from skellyclicker.video.indexer import read_index

ImageFormat = Literal["webp", "jpeg", "png"]
MEDIA_TYPES: dict[ImageFormat, str] = {
    "webp": "image/webp",
    "jpeg": "image/jpeg",
    "png": "image/png",
}

log = logging.getLogger(__name__)

READ_AHEAD = 8
READ_BEHIND = 30


@dataclass(frozen=True)
class VideoSource:
    """Where to read a video: its file, its index file, and a content fingerprint for cache keys."""

    path: Path
    index_path: Path
    fingerprint: str


@dataclass(frozen=True)
class EncodedFrame:
    data: bytes
    media_type: str
    frame_index: int
    pts: int
    source_width: int
    source_height: int
    etag: str
    index_version: str  # changes if the video's frame index is rebuilt


class _LRU:
    def __init__(self, max_items: int | None = None, max_bytes: int | None = None) -> None:
        self._items: OrderedDict = OrderedDict()
        self._max_items = max_items
        self._max_bytes = max_bytes
        self._bytes = 0
        self._lock = threading.Lock()

    @staticmethod
    def _size(value) -> int:
        if isinstance(value, np.ndarray):
            return value.nbytes
        if isinstance(value, EncodedFrame):
            return len(value.data)
        return 0

    def get(self, key):
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def __contains__(self, key) -> bool:
        with self._lock:
            return key in self._items

    def put(self, key, value) -> None:
        with self._lock:
            old = self._items.pop(key, None)
            if old is not None:
                self._bytes -= self._size(old)
            self._items[key] = value
            self._bytes += self._size(value)
            while self._items and (
                (self._max_items is not None and len(self._items) > self._max_items)
                or (self._max_bytes is not None and self._bytes > self._max_bytes)
            ):
                _, evicted = self._items.popitem(last=False)
                self._bytes -= self._size(evicted)

    def drop(self, predicate: Callable[[object], bool]) -> None:
        with self._lock:
            for key in [k for k in self._items if predicate(k)]:
                self._bytes -= self._size(self._items.pop(key))


def encode_rgb(rgb: np.ndarray, fmt: ImageFormat, quality: int, max_dim: int) -> bytes:
    image = Image.fromarray(rgb)
    if max_dim and max(image.size) > max_dim:
        image.thumbnail((max_dim, max_dim), Image.Resampling.BOX)
    buf = io.BytesIO()
    if fmt == "png":
        image.save(buf, format="PNG", compress_level=1)
    elif fmt == "jpeg":
        image.save(buf, format="JPEG", quality=quality)
    elif fmt == "webp":
        image.save(buf, format="WEBP", quality=quality, method=0)
    else:
        raise ValueError(f"unknown format {fmt!r}")
    return buf.getvalue()


class FrameServer:
    def __init__(
        self,
        resolve: Callable[[str], VideoSource],
        *,
        max_open_readers: int = 16,
        decoded_frames: int = 96,
        encoded_bytes: int = 256 * 1024 * 1024,
        background_workers: int = 2,
    ) -> None:
        """``resolve(video_id)`` returns the video's source; raises KeyError for unknown ids."""
        self._resolve = resolve
        self._sources: dict[str, VideoSource] = {}
        self._versions: dict[str, str] = {}
        self._pool = ReaderPool(self._open_reader, max_open=max_open_readers)
        self._decoded = _LRU(max_items=decoded_frames)
        self._encoded = _LRU(max_bytes=encoded_bytes)
        self._last_request: dict[str, int] = {}
        self._pending: set[tuple[str, int]] = set()
        self._pending_lock = threading.Lock()
        self._executor = ThreadPoolExecutor(
            max_workers=background_workers, thread_name_prefix="frame-prefetch"
        )

    def _source(self, video_id: str) -> VideoSource:
        source = self._sources.get(video_id)
        if source is None:
            source = self._resolve(video_id)
            self._sources[video_id] = source
        return source

    def _open_reader(self, video_id: str) -> FrameReader:
        source = self._source(video_id)
        return FrameReader(source.path, read_index(source.index_path).index)

    def reader(self, video_id: str) -> FrameReader:
        return self._pool.reader(video_id)

    def index_version(self, video_id: str) -> str:
        """Short digest of the frame index: frame_index i means the same pixels while it is unchanged."""
        version = self._versions.get(video_id)
        if version is None:
            index = self.reader(video_id).index
            h = hashlib.sha1(index.pts.tobytes())
            h.update(str(index.time_base).encode())
            version = h.hexdigest()[:12]
            self._versions[video_id] = version
        return version

    def forget(self, video_id: str | None = None) -> None:
        """Drop readers and caches (for a video whose file or index changed, or all)."""
        self._pool.close(video_id)
        if video_id is None:
            self._sources.clear()
            self._versions.clear()
            self._decoded.drop(lambda k: True)
            self._encoded.drop(lambda k: True)
        else:
            self._sources.pop(video_id, None)
            self._versions.pop(video_id, None)
            self._decoded.drop(lambda k: k[0] == video_id)
            self._encoded.drop(lambda k: k[0] == video_id)

    def close(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=True)
        self._pool.close()

    # -- decoding -----------------------------------------------------------------

    def rgb(self, video_id: str, frame_index: int) -> np.ndarray:
        """Decoded RGB pixels (cached). Do not modify the returned array."""
        key = (video_id, frame_index)
        cached = self._decoded.get(key)
        if cached is not None:
            return cached
        rgb = self.reader(video_id).get(frame_index)
        rgb.setflags(write=False)
        self._decoded.put(key, rgb)
        return rgb

    def _decode_range(self, video_id: str, start: int, stop: int) -> None:
        """Decode frames [start, stop) in increasing order (one seek) into the decoded cache."""
        for i in range(start, stop):
            if (video_id, i) not in self._decoded:
                self.rgb(video_id, i)

    # -- encoding -----------------------------------------------------------------

    def frame(
        self,
        video_id: str,
        frame_index: int,
        *,
        fmt: ImageFormat = "jpeg",
        quality: int = 92,
        max_dim: int = 0,
    ) -> EncodedFrame:
        reader = self.reader(video_id)
        if not 0 <= frame_index < reader.frame_count:
            raise IndexError(f"frame_index {frame_index} out of range 0..{reader.frame_count - 1}")
        source = self._source(video_id)
        quality = 100 if fmt == "png" else quality
        key = (video_id, frame_index, fmt, quality, max_dim)
        cached = self._encoded.get(key)
        previous = self._last_request.get(video_id)
        self._last_request[video_id] = frame_index
        if cached is None:
            if (
                previous is not None
                and frame_index < previous
                and (video_id, frame_index) not in self._decoded
            ):
                # Stepping backward: decode the frames before this one in one forward pass.
                self._decode_range(video_id, max(0, frame_index - READ_BEHIND), frame_index)
            rgb = self.rgb(video_id, frame_index)
            version = self.index_version(video_id)
            etag = hashlib.sha1(f"{source.fingerprint}:{version}:{key[1:]}".encode()).hexdigest()[
                :20
            ]
            cached = EncodedFrame(
                data=encode_rgb(rgb, fmt, quality, max_dim),
                media_type=MEDIA_TYPES[fmt],
                frame_index=frame_index,
                pts=int(reader.index.pts[frame_index]),
                source_width=rgb.shape[1],
                source_height=rgb.shape[0],
                etag=f'"{etag}"',
                index_version=version,
            )
            self._encoded.put(key, cached)
        if previous is not None and frame_index > previous:
            self.prefetch(
                video_id,
                range(frame_index + 1, min(frame_index + 1 + READ_AHEAD, reader.frame_count)),
            )
        return cached

    def prefetch(self, video_id: str, frames: range) -> None:
        """Decode frames in the background (in increasing order, so one seek at most)."""
        todo = [i for i in frames if (video_id, i) not in self._decoded]
        if not todo:
            return
        job = (video_id, todo[0])
        with self._pending_lock:
            if job in self._pending:
                return
            self._pending.add(job)

        def run() -> None:
            try:
                for i in todo:
                    if (video_id, i) not in self._decoded:
                        self.rgb(video_id, i)
            except Exception:
                log.debug("prefetch of %s failed", video_id, exc_info=True)
            finally:
                with self._pending_lock:
                    self._pending.discard(job)

        self._executor.submit(run)
