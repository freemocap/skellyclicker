"""Per-frame hashes for cheap frame-identity checks (docs/rewrite/components/02).

- :func:`content_hash` is exact: equal only for bit-identical RGB. Use it to compare two
  decodes made with this package (exporter vs. reader, a re-index vs. the stored one).
- :func:`dhash` is perceptual (64-bit difference hash): close in Hamming distance for the
  same frame decoded by different decoders or re-encoded. It is coarse, so neighboring
  frames of a static scene can share a dhash; use it to shortlist, then compare pixels.
"""

from __future__ import annotations

import hashlib

import numpy as np


def content_hash(rgb: np.ndarray) -> int:
    """64-bit exact hash of the image bytes and shape, as a signed int64-compatible int."""
    h = hashlib.blake2b(digest_size=8)
    h.update(np.asarray(rgb.shape, dtype=np.int64).tobytes())
    h.update(np.ascontiguousarray(rgb).tobytes())
    return int.from_bytes(h.digest(), "little", signed=True)


def _block_means(luma: np.ndarray, rows: int, cols: int) -> np.ndarray:
    h, w = luma.shape
    row_edges = np.linspace(0, h, rows + 1).astype(int)
    col_edges = np.linspace(0, w, cols + 1).astype(int)
    sums = np.add.reduceat(np.add.reduceat(luma, row_edges[:-1], axis=0), col_edges[:-1], axis=1)
    counts = np.outer(np.diff(row_edges), np.diff(col_edges))
    return sums / counts


def dhash(rgb: np.ndarray) -> int:
    """64-bit difference hash, as a signed int64-compatible int."""
    luma = rgb[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    grid = _block_means(luma, 8, 9)
    bits = (grid[:, 1:] > grid[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return value - (1 << 64) if value >= (1 << 63) else value


def hamming(a: int, b: int) -> int:
    return ((a ^ b) & ((1 << 64) - 1)).bit_count()
