"""Relinking moved videos and image sets (01 §Project, 02 §Frame identity).

A video's labels are tied to its frame index, so a new path is accepted only if it holds the
same frames:

- **fingerprint**: the file (or the image set's images, by name and size) has the stored
  fingerprint. The usual case: the file was moved or copied.
- **pictures**: the fingerprint differs (a remuxed file, an image set copied with other
  images next to it, a file with changed metadata), but the stored index decodes on it, every
  sampled frame shows the same picture as when the video was verified (the stored ``dhash``),
  and the size is the same.

Anything else is refused: it isn't the same video, and its labels would land on other frames.

``find_moved`` searches folders for missing videos: same file or folder name first, then a
moved common parent (``/Volumes/old/a/b.mp4`` found at ``/Volumes/new/a/b.mp4`` makes
``/Volumes/new/a/c.mp4`` the first guess for ``/Volumes/old/a/c.mp4``), then, for videos,
every video file found (fingerprint only, up to a limit).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from skellyclicker_frames.hashing import dhash, hamming
from skellyclicker_frames.images import list_images
from skellyclicker_frames.reader import FrameReader

from skellyclicker.core.models import Video
from skellyclicker.video.indexer import StoredIndex
from skellyclicker.video.probe import VIDEO_EXTENSIONS, image_set_fingerprint, probe_video

log = logging.getLogger(__name__)

RelinkHow = Literal["fingerprint", "pictures"]

SAMPLE_FRAMES = 8
DHASH_TOLERANCE = 2  # bits of 64; the same decode gives 0
MAX_WALK_ENTRIES = 200_000
MAX_DEPTH = 6
MAX_FINGERPRINTED = 300  # video files fingerprinted per search when no name matches


class RelinkCheck(BaseModel):
    ok: bool
    how: RelinkHow | None = None
    fingerprint: str | None = None  # the new fingerprint, when ok
    problem: str | None = None


def _refuse(problem: str) -> RelinkCheck:
    return RelinkCheck(ok=False, problem=problem)


def _sample(n: int) -> list[int]:
    if n <= SAMPLE_FRAMES:
        return list(range(n))
    return sorted({round(i * (n - 1) / (SAMPLE_FRAMES - 1)) for i in range(SAMPLE_FRAMES)})


def _same_pictures(path: Path, stored: StoredIndex) -> str | None:
    """None if sampled frames decoded from ``path`` with the stored index match its hashes."""
    if stored.dhash is None:
        return "its frames were never verified, so they can't be compared by picture"
    try:
        with FrameReader(path, stored.index) as reader:
            for i in _sample(stored.index.frame_count):
                if hamming(dhash(reader.get(i)), int(stored.dhash[i])) > DHASH_TOLERANCE:
                    return f"frame {i} shows a different picture"
    except Exception as e:  # noqa: BLE001 - FrameIdentityError, decode and OS errors
        return f"its frames don't line up with this video's ({e})"
    return None


def check_relink(video: Video, path: str | Path, stored: StoredIndex) -> RelinkCheck:
    """Whether ``path`` holds the same frames as ``video`` (see module doc)."""
    path = Path(path).expanduser()
    if video.media == "images":
        return _check_image_set(video, path, stored)
    if not path.is_file():
        return _refuse(f"{path} is not a file")
    try:
        probe = probe_video(path)
    except Exception as e:  # noqa: BLE001 - not a video PyAV can open
        return _refuse(f"can't open {path.name}: {e}")
    if probe.fingerprint == video.fingerprint:
        return RelinkCheck(ok=True, how="fingerprint", fingerprint=probe.fingerprint)
    if (probe.width, probe.height) != (video.width, video.height):
        return _refuse(
            f"{path.name} is {probe.width}×{probe.height}, the video was "
            f"{video.width}×{video.height}"
        )
    problem = _same_pictures(path, stored)
    if problem:
        return _refuse(f"{path.name} is a different file: {problem}")
    return RelinkCheck(ok=True, how="pictures", fingerprint=probe.fingerprint)


def _check_image_set(video: Video, folder: Path, stored: StoredIndex) -> RelinkCheck:
    if not folder.is_dir():
        return _refuse(f"{folder} is not a folder (this is an image set)")
    files = list(stored.index.files or ())
    missing = [f for f in files if not (folder / f).is_file()]
    if missing:
        return _refuse(
            f"{len(missing)} of the set's {len(files)} images are not in {folder.name}, "
            f"e.g. {missing[0]}"
        )
    own = image_set_fingerprint(folder, files)
    if own == video.fingerprint or image_set_fingerprint(folder, list_images(folder)) == (
        video.fingerprint
    ):
        return RelinkCheck(ok=True, how="fingerprint", fingerprint=video.fingerprint)
    problem = _same_pictures(folder, stored)
    if problem:
        return _refuse(f"the images in {folder.name} differ: {problem}")
    return RelinkCheck(ok=True, how="pictures", fingerprint=own)


# -- search -----------------------------------------------------------------------


@dataclass
class _Found:
    files: dict[str, list[Path]] = field(default_factory=dict)  # lower-case name -> paths
    dirs: dict[str, list[Path]] = field(default_factory=dict)
    videos: list[Path] = field(default_factory=list)
    entries: int = 0
    truncated: bool = False


def _walk(roots: Iterable[Path]) -> _Found:
    found = _Found()
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        base_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            real = os.path.realpath(dirpath)
            if real in seen:
                dirnames[:] = []
                continue
            seen.add(real)
            here = Path(dirpath)
            depth = len(here.parts) - base_depth
            dirnames[:] = [d for d in sorted(dirnames) if not d.startswith(".")]
            if depth >= MAX_DEPTH:
                dirnames[:] = []
            for d in dirnames:
                found.dirs.setdefault(d.lower(), []).append(here / d)
            for f in filenames:
                if f.startswith("."):
                    continue
                p = here / f
                found.files.setdefault(f.lower(), []).append(p)
                if p.suffix.lower() in VIDEO_EXTENSIONS:
                    found.videos.append(p)
            found.entries += len(dirnames) + len(filenames)
            if found.entries > MAX_WALK_ENTRIES:
                found.truncated = True
                return found
    return found


def _moved_prefix(old: Path, new: Path) -> tuple[Path, Path] | None:
    """The parents that changed: ``/a/x/y/v.mp4`` → ``/b/y/v.mp4`` gives (``/a/x``, ``/b``)."""
    o, n = old.parts, new.parts
    k = 0
    while k < min(len(o), len(n)) and o[-1 - k] == n[-1 - k]:
        k += 1
    if k == 0 or k >= len(o) or k >= len(n):
        return None
    return Path(*o[: len(o) - k]), Path(*n[: len(n) - k])


@dataclass
class MovedResult:
    found: dict[str, tuple[Path, RelinkCheck]]  # video_id -> new path, check
    tried: dict[str, list[str]]  # video_id -> problems of candidates that were refused
    truncated: bool


def find_moved(
    videos: list[Video],
    roots: list[Path],
    stored: Callable[[str], StoredIndex],
    *,
    progress: Callable[[int, int], None] | None = None,
) -> MovedResult:
    """Look for each of ``videos`` (missing ones) under ``roots``."""
    walk = _walk(roots)
    found: dict[str, tuple[Path, RelinkCheck]] = {}
    tried: dict[str, list[str]] = {v.video_id: [] for v in videos}
    checked: set[tuple[str, str]] = set()
    prefixes: list[tuple[Path, Path]] = []

    def attempt(video: Video, candidate: Path) -> bool:
        key = (video.video_id, os.path.realpath(candidate))
        if key in checked or video.video_id in found:
            return video.video_id in found
        checked.add(key)
        try:
            check = check_relink(video, candidate, stored(video.video_id))
        except Exception as e:  # noqa: BLE001 - a missing index and the like: keep searching
            check = _refuse(str(e))
        if check.ok:
            found[video.video_id] = (candidate, check)
            moved = _moved_prefix(Path(video.path), candidate)
            if moved and moved not in prefixes:
                prefixes.append(moved)
            return True
        if check.problem:
            tried[video.video_id].append(f"{candidate}: {check.problem}")
        return False

    def by_prefix(video: Video) -> bool:
        old = Path(video.path)
        for old_root, new_root in prefixes:
            try:
                rest = old.relative_to(old_root)
            except ValueError:
                continue
            candidate = new_root / rest
            if candidate.exists() and attempt(video, candidate):
                return True
        return False

    pending = list(videos)
    for n, video in enumerate(pending):
        if progress:
            progress(n, len(pending))
        if by_prefix(video):
            continue
        name = Path(video.path).name.lower()
        same_name = (walk.dirs if video.media == "images" else walk.files).get(name, [])
        for candidate in same_name:
            if attempt(video, candidate):
                break
    # A parent found late can still place videos looked at before it.
    for video in pending:
        if video.video_id not in found:
            by_prefix(video)
    # Renamed video files: their fingerprint, among every video file found.
    rest = [v for v in pending if v.video_id not in found and v.media == "video"]
    if rest:
        by_fingerprint = {v.fingerprint: v for v in rest}
        for path in walk.videos[:MAX_FINGERPRINTED]:
            if not by_fingerprint:
                break
            try:
                fp = probe_video(path).fingerprint
            except Exception:  # noqa: BLE001, S112 - not a readable video
                continue
            video = by_fingerprint.pop(fp, None)
            if video is not None:
                found[video.video_id] = (
                    path,
                    RelinkCheck(ok=True, how="fingerprint", fingerprint=fp),
                )
        if len(walk.videos) > MAX_FINGERPRINTED:
            walk.truncated = True
    if progress:
        progress(len(pending), len(pending))
    return MovedResult(found=found, tried=tried, truncated=walk.truncated)
