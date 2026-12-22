"""Image sets: a folder of still images used like a video (docs/rewrite/components/02 §Image sets).

A DeepLabCut ``labeled-data/<video>/`` folder whose video is gone, or any folder of pictures,
can be labeled like a video. Its frames are listed once, when it is indexed, and stored in
the frame index (:attr:`FrameIndex.files`): ``frame_index`` ``i`` is the ``i``-th file of that
list, whatever the folder holds later. Files are listed in natural order (``img2`` before
``img10``), and only those with the size of the first one are frames: labels are in one image
size per set.

Images are decoded by PyAV like video frames and converted by the same
:func:`skellyclicker_frames.colors.frame_to_rgb`, so every process gets the same pixels.
"""

from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from skellyclicker_frames.index import FrameIndex, FrameIndexError

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"})
_DIGITS = re.compile(r"(\d+)")


def natural_key(name: str) -> list:
    """Sort key putting ``img2`` before ``img10`` (case-insensitive)."""
    return [int(part) if part.isdigit() else part.lower() for part in _DIGITS.split(name)]


def list_images(folder: str | Path) -> list[str]:
    """Names of the image files directly in ``folder``, in natural order (no hidden files)."""
    folder = Path(folder)
    names = [
        p.name
        for p in folder.iterdir()
        if p.suffix.lower() in IMAGE_EXTENSIONS and not p.name.startswith(".") and p.is_file()
    ]
    return sorted(names, key=natural_key)


def frame_number_hint(name: str) -> int | None:
    """The last number in a file name's stem (``img0146.png`` → 146), if any. DeepLabCut names
    extracted frames ``img<frame number>``."""
    numbers = _DIGITS.findall(Path(name).stem)
    return int(numbers[-1]) if numbers else None


def decode_image(path: str | Path) -> av.VideoFrame:
    """The image's first (only) frame, as PyAV decodes it."""
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise FrameIndexError(f"{path}: not an image")
        for frame in container.decode(video=0):
            return frame
    raise FrameIndexError(f"{path}: no picture decoded")


def image_size(path: str | Path) -> tuple[int, int]:
    """(width, height) from the image's header (nothing decoded)."""
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise FrameIndexError(f"{path}: not an image")
        ctx = container.streams.video[0].codec_context
        if ctx.width and ctx.height:
            return ctx.width, ctx.height
    frame = decode_image(path)
    return frame.width, frame.height


def build_image_set_index(folder: str | Path, files: list[str] | None = None) -> FrameIndex:
    """The frame index of an image set: ``files`` (names in ``folder``, in this order), or every
    image in the folder in natural order. Files of another size than the first, or that can't
    be read, are left out with a warning."""
    folder = Path(folder)
    if not folder.is_dir():
        raise FrameIndexError(f"{folder} is not a folder")
    names = list_images(folder) if files is None else list(files)
    if not names:
        raise FrameIndexError(f"no images in {folder}")
    kept: list[str] = []
    size: tuple[int, int] | None = None
    other_size: list[str] = []
    unreadable: list[str] = []
    for name in names:
        try:
            this = image_size(folder / name)
        except (OSError, av.error.FFmpegError, FrameIndexError):
            unreadable.append(name)
            continue
        if size is None:
            size = this
        if this != size:
            other_size.append(name)
            continue
        kept.append(name)
    if not kept:
        raise FrameIndexError(f"no readable images in {folder}")
    warnings = []
    if other_size:
        warnings.append(
            f"{len(other_size)} image(s) are not {size[0]}×{size[1]} like the first and were "
            f"left out, e.g. {other_size[0]}"
        )
    if unreadable:
        warnings.append(f"{len(unreadable)} image(s) could not be read, e.g. {unreadable[0]}")
    n = len(kept)
    positions = np.arange(n, dtype=np.int64)
    return FrameIndex(
        pts=positions,
        is_keyframe=np.ones(n, dtype=bool),
        seek_pts=positions.copy(),
        time_base=Fraction(1, 1),
        method="images",
        warnings=tuple(warnings),
        files=tuple(kept),
    )
