"""The single decoded-frame → RGB path (docs/rewrite/components/02 §Exact frame decoding).

Every consumer of pixels (frame server, dataset exporters, on-the-fly inference in a
worker) converts frames through :func:`frame_to_rgb`, so the YUV→RGB matrix (BT.601 vs
BT.709) and range handling are identical everywhere. Do not call
``frame.to_ndarray(format="rgb24")`` anywhere else.
"""

from __future__ import annotations

import av
import numpy as np


def frame_to_rgb(frame: av.VideoFrame) -> np.ndarray:
    """(H, W, 3) uint8 RGB at the stored resolution and orientation (rotation metadata ignored)."""
    rgb = frame.to_ndarray(format="rgb24")
    if frame.format.name == "rgb24":
        # No conversion happened, so the array may share the decoder's buffer. Own it.
        # (PyAV < 18, which Python 3.10 worker envs get, has no to_ndarray(copy=...).)
        rgb = rgb.copy()
    return rgb
