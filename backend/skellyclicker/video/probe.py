"""Container/stream metadata and the video content fingerprint (docs/rewrite/components/01 §Video, 02)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import av
from pydantic import BaseModel

FINGERPRINT_CHUNK = 4 * 1024 * 1024

# Pixel formats the app treats as ordinary; anything else gets a probe warning.
_COMMON_PIX_FMTS = {"yuv420p", "yuvj420p", "nv12"}


class VideoProbe(BaseModel):
    """What the container says about a video. Frame counts here are NOT trusted (see 02)."""

    path: str
    size_bytes: int
    fingerprint: str
    container_format: str
    codec: str
    pix_fmt: str | None
    width: int
    height: int
    fps_nominal: float | None
    container_frame_count: int | None  # nb_frames; often an estimate
    duration_s: float | None
    rotation: int  # display rotation in degrees from container metadata; pixels are not rotated
    warnings: list[str] = []


def fingerprint(path: str | Path, duration_s: float | None) -> str:
    """Fast, stable content fingerprint: size + first/last 4 MB + container duration.

    Used to relink moved videos and to recognize a re-added video; not a full-file hash.
    """
    path = Path(path)
    size = path.stat().st_size
    h = hashlib.sha256()
    h.update(f"size={size};duration={duration_s!r};".encode())
    with path.open("rb") as f:
        h.update(f.read(FINGERPRINT_CHUNK))
        if size > FINGERPRINT_CHUNK:
            f.seek(max(FINGERPRINT_CHUNK, size - FINGERPRINT_CHUNK))
            h.update(f.read(FINGERPRINT_CHUNK))
    return h.hexdigest()[:32]


def probe_video(path: str | Path) -> VideoProbe:
    path = Path(path)
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ValueError(f"no video stream in {path}")
        stream = container.streams.video[0]
        cctx = stream.codec_context
        duration_s = None
        if stream.duration is not None:
            duration_s = float(stream.duration * stream.time_base)
        elif container.duration is not None:
            duration_s = container.duration / av.time_base
        rate = stream.average_rate or stream.guessed_rate
        # Rotation is reported on decoded frames (display matrix side data), so decode one.
        rotation = 0
        for frame in container.decode(stream):
            rotation = round(frame.rotation or 0) % 360
            break
        probe = VideoProbe(
            path=str(path.resolve()),
            size_bytes=path.stat().st_size,
            fingerprint=fingerprint(path, duration_s),
            container_format=container.format.name,
            codec=cctx.name,
            pix_fmt=cctx.pix_fmt,
            width=cctx.width,
            height=cctx.height,
            fps_nominal=float(rate) if rate else None,
            container_frame_count=stream.frames or None,
            duration_s=duration_s,
            rotation=rotation,
        )
    if probe.rotation:
        probe.warnings.append(
            f"rotation metadata {probe.rotation}°: frames and labels stay in stored (unrotated) orientation"
        )
    if probe.pix_fmt and probe.pix_fmt not in _COMMON_PIX_FMTS:
        probe.warnings.append(
            f"unusual pixel format {probe.pix_fmt}; decoding converts it to 8-bit RGB"
        )
    return probe
