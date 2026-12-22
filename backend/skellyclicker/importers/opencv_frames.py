"""Read frames the way the original app did (OpenCV seek + read), in a subprocess.

The original SkellyClicker got frame ``i`` with ``cap.set(CAP_PROP_POS_FRAMES, i)`` then
``cap.read()``. That seek is not exact for every video, and OpenCV applies rotation metadata,
so the importer compares those frames with our exact decode (11 §Migration).

OpenCV runs in a child process: its wheels bundle their own FFmpeg, which clashes with
PyAV's in one process (duplicate ObjC classes on macOS, "may cause mysterious crashes"), and
a crash in it must not take the backend down. The child imports only OpenCV and NumPy and
returns small grayscale thumbnails, which is all the comparison needs.

Protocol: the parent writes JSON ``{"path", "frames", "size", "out"}`` to stdin; the child
writes ``out`` (``.npz`` with ``thumbs`` (N, size, size) float32, ``ok`` (N,) bool and
``shape`` (h, w)) and prints one JSON status line.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from skellyclicker.frozen import is_frozen

THUMB_SIZE = 32
_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


def thumbnail(rgb: np.ndarray, size: int = THUMB_SIZE) -> np.ndarray:
    """(size, size) float32 block means of luma (fewer blocks for tinier images). Same
    function on both sides."""
    luma = rgb[..., :3].astype(np.float32) @ _LUMA
    h, w = luma.shape
    rows = np.linspace(0, h, min(size, h) + 1).astype(int)
    cols = np.linspace(0, w, min(size, w) + 1).astype(int)
    sums = np.add.reduceat(np.add.reduceat(luma, rows[:-1], axis=0), cols[:-1], axis=1)
    return (sums / np.outer(np.diff(rows), np.diff(cols))).astype(np.float32)


def distance(a: np.ndarray, b: np.ndarray) -> float:
    """Mean absolute difference of two thumbnails after normalizing brightness and contrast
    (decoders disagree slightly on color conversion). About 0 for the same picture. Frames of
    a nearly static scene can be close too, so callers compare against neighboring frames
    rather than using one absolute threshold."""
    za = (a - a.mean()) / (a.std() + 1e-3)
    zb = (b - b.mean()) / (b.std() + 1e-3)
    return float(np.abs(za - zb).mean())


SAME_PICTURE = 0.005  # at or below: the same frame, no need to look at neighbors
NOT_SAME_PICTURE = 0.25  # above: not the same picture at all (wrong video, or decode garbage)


class OpenCvUnavailable(RuntimeError):
    pass


@dataclass
class LegacyFrames:
    thumbs: np.ndarray  # (N, size, size)
    ok: np.ndarray  # (N,) bool: OpenCV returned a frame
    shape: tuple[int, int] | None  # (h, w) as OpenCV returned it (rotation applied)


def opencv_available() -> bool:
    if is_frozen():
        # The desktop app's executable is the app itself, not a Python that could run
        # OpenCV in a subprocess (and OpenCV isn't bundled): the frame check is skipped.
        return False
    try:
        r = subprocess.run(
            [sys.executable, "-c", "import cv2"], capture_output=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def read_legacy_frames(
    path: str | Path, frames: list[int], *, timeout: float = 600
) -> LegacyFrames:
    """Thumbnails of ``frames`` as the original app decoded them. Raises OpenCvUnavailable."""
    with tempfile.TemporaryDirectory(prefix="sc-cv2-") as tmp:
        out = Path(tmp) / "frames.npz"
        request = {"path": str(path), "frames": frames, "size": THUMB_SIZE, "out": str(out)}
        if is_frozen():
            raise OpenCvUnavailable("the frame check isn't available in the desktop app")
        env = {**os.environ, "OPENCV_LOG_LEVEL": "ERROR"}
        try:
            r = subprocess.run(
                [sys.executable, "-m", __name__],
                input=json.dumps(request),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as e:
            raise OpenCvUnavailable(f"OpenCV timed out reading {path}") from e
        status = _last_json(r.stdout)
        if r.returncode != 0 or status is None or not status.get("ok"):
            message = (status or {}).get("error") or r.stderr.strip()[-500:] or "OpenCV failed"
            raise OpenCvUnavailable(message)
        with np.load(out) as data:
            shape = tuple(int(v) for v in data["shape"])
            return LegacyFrames(
                thumbs=data["thumbs"],
                ok=data["ok"],
                shape=(shape[0], shape[1]) if shape[0] > 0 else None,
            )


def _last_json(stdout: str) -> dict | None:
    for line in reversed(stdout.strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return None


def _child() -> int:
    request = json.loads(sys.stdin.read())
    try:
        import cv2
    except ImportError:
        print(json.dumps({"ok": False, "error": "OpenCV is not installed (cv2)"}))
        return 0
    cap = cv2.VideoCapture(request["path"])
    if not cap.isOpened():
        print(json.dumps({"ok": False, "error": f"OpenCV could not open {request['path']}"}))
        return 0
    size = int(request["size"])
    frames = request["frames"]
    thumbs = np.zeros((len(frames), size, size), dtype=np.float32)
    ok = np.zeros(len(frames), dtype=bool)
    shape = (0, 0)
    for i, frame_index in enumerate(frames):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)  # exactly what the original app did
        success, bgr = cap.read()
        if not success or bgr is None:
            continue
        shape = bgr.shape[:2]
        thumbs[i] = thumbnail(bgr[..., ::-1], size)
        ok[i] = True
    cap.release()
    np.savez(request["out"], thumbs=thumbs, ok=ok, shape=np.array(shape))
    print(json.dumps({"ok": True}))
    return 0


if __name__ == "__main__":
    sys.exit(_child())
