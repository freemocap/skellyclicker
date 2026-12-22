"""Synthetic "barcode" videos for verifying frame identity and pixel coordinates.

Every generated frame carries two things (docs/rewrite/components/02 §Verification suite):

1. **Its own index as a barcode**: a grid of ``BARCODE_COLUMNS x 4`` blocks of
   ``BLOCK_SIZE`` px. Row 0 holds the 32-bit index (MSB first), row 1 its bitwise
   complement, rows 2 and 3 repeat rows 0 and 1. Blocks are large and black/white,
   so they survive lossy compression; the complement rows make a misread detectable
   instead of silently wrong.
2. **A single bright pixel** at a known location that depends on the index
   (:func:`bright_pixel_location`), on a black background, below the barcode. It is
   the ground truth for pixel-coordinate tests: its center is the canonical
   coordinate ``(x, y)``.

Videos are written with PyAV. Edit lists and rotation metadata are added by a
stream-copy remux with the ``ffmpeg`` CLI, which must then be on ``PATH``.

This module lives in ``skellyclicker_frames`` (not the app) so the same generator and
decoder can run inside every framework worker env (check 5 of the suite). Keep it
Python 3.10-compatible and dependent only on av + numpy.
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import shutil
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

# Bump when the generated pixels or encoding change, so cached fixtures are rebuilt.
GENERATOR_VERSION = 1

BLOCK_SIZE = 16
BARCODE_COLUMNS = 32
BARCODE_ROWS = 4
BARCODE_ORIGIN = (8, 8)  # (x, y) of the top-left corner of the first block
BARCODE_WIDTH = BARCODE_COLUMNS * BLOCK_SIZE
BARCODE_HEIGHT = BARCODE_ROWS * BLOCK_SIZE

# Bright-pixel area: below the barcode, inset from the borders.
_PIXEL_MARGIN = 16
_PIXEL_TOP = BARCODE_ORIGIN[1] + BARCODE_HEIGHT + _PIXEL_MARGIN

MIN_WIDTH = BARCODE_ORIGIN[0] + BARCODE_WIDTH + 8
MIN_HEIGHT = _PIXEL_TOP + 2 * _PIXEL_MARGIN

# Base for VFR timestamps (the common MP4 video time base).
VFR_TIME_BASE = Fraction(1, 90000)


class BarcodeError(ValueError):
    """The barcode in a frame could not be read consistently."""


# ---------------------------------------------------------------------------
# Frame content
# ---------------------------------------------------------------------------


def bright_pixel_location(index: int, width: int, height: int) -> tuple[int, int]:
    """Integer pixel (x, y) of frame ``index``'s bright pixel, in stored-frame orientation."""
    span_x = width - 2 * _PIXEL_MARGIN
    span_y = height - _PIXEL_TOP - _PIXEL_MARGIN
    x = _PIXEL_MARGIN + (index * 97) % span_x
    y = _PIXEL_TOP + (index * 61) % span_y
    return x, y


def _bits(value: int) -> np.ndarray:
    return np.array([(value >> (BARCODE_COLUMNS - 1 - b)) & 1 for b in range(BARCODE_COLUMNS)])


def render_frame(index: int, width: int, height: int) -> np.ndarray:
    """RGB uint8 image (H, W, 3) for frame ``index``."""
    if width < MIN_WIDTH or height < MIN_HEIGHT:
        raise ValueError(
            f"barcode frames need at least {MIN_WIDTH}x{MIN_HEIGHT}, got {width}x{height}"
        )
    if not 0 <= index < 2**BARCODE_COLUMNS:
        raise ValueError(f"index out of range: {index}")
    image = np.zeros((height, width, 3), dtype=np.uint8)
    bits = _bits(index)
    rows = [bits, 1 - bits, bits, 1 - bits]
    x0, y0 = BARCODE_ORIGIN
    for r, row in enumerate(rows):
        for c, bit in enumerate(row):
            if bit:
                y = y0 + r * BLOCK_SIZE
                x = x0 + c * BLOCK_SIZE
                image[y : y + BLOCK_SIZE, x : x + BLOCK_SIZE] = 255
    px, py = bright_pixel_location(index, width, height)
    image[py, px] = 255
    return image


def _luma(rgb: np.ndarray) -> np.ndarray:
    rgb = rgb.astype(np.float32)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def read_barcode(rgb: np.ndarray) -> int:
    """Decode the frame index from an RGB image produced from :func:`render_frame`.

    Raises :class:`BarcodeError` if the complement/repeat rows disagree.
    """
    luma = _luma(rgb)
    x0, y0 = BARCODE_ORIGIN
    inset = BLOCK_SIZE // 4
    rows = []
    for r in range(BARCODE_ROWS):
        y = y0 + r * BLOCK_SIZE
        row = []
        for c in range(BARCODE_COLUMNS):
            x = x0 + c * BLOCK_SIZE
            block = luma[y + inset : y + BLOCK_SIZE - inset, x + inset : x + BLOCK_SIZE - inset]
            row.append(1 if block.mean() >= 128 else 0)
        rows.append(np.array(row))
    if not (
        np.array_equal(rows[0], rows[2])
        and np.array_equal(rows[1], rows[3])
        and np.array_equal(rows[0], 1 - rows[1])
    ):
        raise BarcodeError("barcode rows disagree; frame is not a clean barcode frame")
    value = 0
    for bit in rows[0]:
        value = (value << 1) | int(bit)
    return value


def find_bright_pixel(rgb: np.ndarray) -> tuple[int, int]:
    """Integer (x, y) of the brightest pixel in the bright-pixel area."""
    luma = _luma(rgb)
    luma[: _PIXEL_TOP - _PIXEL_MARGIN // 2, :] = -1  # ignore the barcode area
    y, x = np.unravel_index(int(np.argmax(luma)), luma.shape)
    return int(x), int(y)


# ---------------------------------------------------------------------------
# Video specs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BarcodeVideoSpec:
    """How to encode one synthetic video. All randomness is derived from the fields."""

    name: str
    codec: str = "libx264"
    extension: str = "mp4"
    pix_fmt: str = "yuv420p"
    width: int = 640
    height: int = 480
    frame_count: int = 90
    fps: int = 30
    gop: int = 30
    b_frames: int = 0
    # VFR: each frame's timestamp is shifted by up to this fraction of a frame duration.
    vfr_jitter: float = 0.0
    # Edit list: remux starting at this frame with stream copy. The leading frames stay in
    # the file (back to the previous keyframe) but the edit list hides them.
    trim_start_frames: int = 0
    # Display rotation in degrees, written as container metadata. Pixels are not rotated.
    rotation: int = 0
    codec_options: tuple[tuple[str, str], ...] = ()
    bit_rate: int | None = None
    codec_tag: str | None = None

    @property
    def expected_barcodes(self) -> list[int]:
        """The barcode a correct decoder reads at each frame_index 0..N-1."""
        return list(range(self.trim_start_frames, self.frame_count))

    @property
    def needs_ffmpeg_cli(self) -> bool:
        return bool(self.trim_start_frames or self.rotation)

    def cache_key(self) -> str:
        payload = json.dumps(
            {"generator_version": GENERATOR_VERSION, **dataclasses.asdict(self)}, sort_keys=True
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:12]


_X264_QUALITY = (("crf", "10"), ("preset", "fast"))
_X265_QUALITY = (("crf", "10"), ("preset", "fast"), ("x265-params", "log-level=error"))

STANDARD_VARIANTS: tuple[BarcodeVideoSpec, ...] = (
    BarcodeVideoSpec(name="h264_cfr", codec_options=_X264_QUALITY),
    BarcodeVideoSpec(
        name="h264_bframes_long_gop",
        frame_count=300,
        gop=250,
        b_frames=3,
        codec_options=_X264_QUALITY,
    ),
    BarcodeVideoSpec(name="h264_vfr", vfr_jitter=0.4, b_frames=2, codec_options=_X264_QUALITY),
    BarcodeVideoSpec(
        name="h264_edit_list", trim_start_frames=7, b_frames=2, codec_options=_X264_QUALITY
    ),
    BarcodeVideoSpec(
        name="hevc", codec="libx265", b_frames=3, codec_options=_X265_QUALITY, codec_tag="hvc1"
    ),
    BarcodeVideoSpec(
        name="mjpeg_avi", codec="mjpeg", extension="avi", pix_fmt="yuvj422p", bit_rate=40_000_000
    ),
    BarcodeVideoSpec(
        name="odd_resolution", width=641, height=479, pix_fmt="yuv444p", codec_options=_X264_QUALITY
    ),
    BarcodeVideoSpec(name="rotation_90", rotation=90, codec_options=_X264_QUALITY),
    BarcodeVideoSpec(name="h264_10bit", pix_fmt="yuv420p10le", codec_options=_X264_QUALITY),
)


@dataclass(frozen=True)
class BarcodeVideo:
    spec: BarcodeVideoSpec
    path: Path
    expected_barcodes: list[int] = field(repr=False)

    @property
    def frame_count(self) -> int:
        return len(self.expected_barcodes)


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------


def _frame_pts(spec: BarcodeVideoSpec) -> tuple[list[int], Fraction]:
    """Presentation timestamps for each generated frame and their time base."""
    if spec.vfr_jitter <= 0:
        return list(range(spec.frame_count)), Fraction(1, spec.fps)
    step = int(VFR_TIME_BASE.denominator / spec.fps)
    rng = np.random.default_rng(spec.frame_count * 1000 + spec.fps)
    jitter = rng.uniform(-spec.vfr_jitter, spec.vfr_jitter, spec.frame_count) * step
    jitter[0] = 0
    pts = [int(i * step + j) for i, j in enumerate(jitter)]
    assert all(b > a for a, b in itertools.pairwise(pts)), "VFR timestamps must increase"
    return pts, VFR_TIME_BASE


def _encode(spec: BarcodeVideoSpec, path: Path) -> None:
    pts_list, time_base = _frame_pts(spec)
    with av.open(str(path), "w") as container:
        stream = container.add_stream(spec.codec, rate=spec.fps)
        cctx = stream.codec_context
        cctx.width = spec.width
        cctx.height = spec.height
        cctx.pix_fmt = spec.pix_fmt
        stream.time_base = time_base
        cctx.time_base = time_base
        cctx.gop_size = spec.gop
        cctx.max_b_frames = spec.b_frames
        if spec.bit_rate:
            cctx.bit_rate = spec.bit_rate
        if spec.codec_tag:
            cctx.codec_tag = spec.codec_tag
        if spec.codec_options:
            stream.options = dict(spec.codec_options)
        for index, pts in enumerate(pts_list):
            frame = av.VideoFrame.from_ndarray(
                render_frame(index, spec.width, spec.height), format="rgb24"
            )
            frame.pts = pts
            frame.time_base = time_base
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def _remux_with_ffmpeg(spec: BarcodeVideoSpec, source: Path, dest: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError(f"variant {spec.name!r} needs the ffmpeg CLI on PATH")
    cmd = [ffmpeg, "-y", "-loglevel", "error"]
    if spec.rotation:
        cmd += ["-display_rotation:v:0", str(spec.rotation)]
    if spec.trim_start_frames:
        # Input seeking + stream copy: ffmpeg keeps packets back to the previous keyframe
        # (they are needed to decode) and writes an edit list that hides them.
        cmd += ["-ss", f"{spec.trim_start_frames / spec.fps:.6f}"]
    cmd += ["-i", str(source), "-c", "copy", "-map", "0:v:0", str(dest)]
    subprocess.run(cmd, check=True)


def generate(spec: BarcodeVideoSpec, out_dir: Path, *, force: bool = False) -> BarcodeVideo:
    """Write ``spec`` to ``out_dir`` (reusing a cached file with the same spec) and return it."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{spec.name}-{spec.cache_key()}.{spec.extension}"
    if force or not path.exists():
        tmp = path.with_name(f".tmp-{path.name}")
        if spec.needs_ffmpeg_cli:
            raw = path.with_name(f".raw-{path.name}")
            _encode(spec, raw)
            _remux_with_ffmpeg(spec, raw, tmp)
            raw.unlink()
        else:
            _encode(spec, tmp)
        tmp.replace(path)
    return BarcodeVideo(spec=spec, path=path, expected_barcodes=spec.expected_barcodes)
