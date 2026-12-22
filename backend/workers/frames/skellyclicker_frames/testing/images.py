"""Write test images with PyAV (no imaging library needed)."""

from __future__ import annotations

from pathlib import Path

import av
import numpy as np

_CODECS = {".png": ("png", "rgb24"), ".jpg": ("mjpeg", "yuvj444p"), ".jpeg": ("mjpeg", "yuvj444p")}


def write_image(path: str | Path, rgb: np.ndarray) -> Path:
    """Write (H, W, 3) uint8 RGB as a PNG (lossless) or JPEG, by ``path``'s suffix."""
    path = Path(path)
    codec, pix_fmt = _CODECS[path.suffix.lower()]
    frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24")
    with av.open(str(path), "w", format="image2") as out:
        stream = out.add_stream(codec)
        cctx = stream.codec_context
        cctx.width, cctx.height = rgb.shape[1], rgb.shape[0]
        cctx.pix_fmt = pix_fmt
        if pix_fmt != "rgb24":
            frame = frame.reformat(format=pix_fmt)
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    return path
