"""Import labels from the original SkellyClicker (docs/rewrite/components/01 §Importers,
11 §Migration).

The original app saved one wide CSV per labeling session: ``video, frame, {p}_x, {p}_y``
(``video`` is the video's file name, one row per video and frame, empty cells for points not
placed), and read point names from ``tracked_points.json`` (``{"tracked_point_names": [...]}``).

An import is planned first (a dry run: which videos and points match, how many observations
are new, the same, or conflict with existing labels, which frame numbers look wrong) and then
applied as one ``import`` action in the group's history, so one undo step takes it back.
Keypoints added to the skeleton by an import stay (the skeleton is not part of label undo).

**Frame-number check.** The original app read frame ``i`` with OpenCV's
``set(CAP_PROP_POS_FRAMES, i)`` + ``read()``, which lands on the wrong frame for some videos
(e.g. variable frame rate), and OpenCV applies rotation metadata. For each labeled frame the
importer compares what OpenCV returns (:mod:`.opencv_frames`, in a subprocess) with our exact
decode of the same index and its neighbors. Matching frames import as they are; when a
neighbor matches instead, the report proposes that corrected index; when OpenCV showed the
video rotated, coordinates are turned back into stored-frame orientation (02 §Rotation).

Coordinates: the original app stored the integer pixel index of each click, which is that
pixel's center in our convention (centers at integers), so values are imported unchanged.
"""

from __future__ import annotations

import contextlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel

from skellyclicker.core.ids import slugify
from skellyclicker.core.labeling import Labeling
from skellyclicker.core.models import Observation, Video
from skellyclicker.core.project import Project
from skellyclicker.importers.opencv_frames import (
    NOT_SAME_PICTURE,
    SAME_PICTURE,
    LegacyFrames,
    OpenCvUnavailable,
    distance,
    opencv_available,
    read_legacy_frames,
    thumbnail,
)

ADD_KEYPOINT = "+new"
"""``keypoint_map`` value: add this point to the skeleton as a new keypoint."""
SEARCH_WINDOW = 5
"""Frames on each side of a mismatching frame searched for the picture OpenCV showed."""


class LegacyImportError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Reading the original app's files
# ---------------------------------------------------------------------------


@dataclass
class LegacyCsv:
    path: Path
    point_names: list[str]  # column order
    video_names: list[str]  # file order
    points: dict[str, dict[int, dict[str, tuple[float, float]]]]  # video → frame → point → xy
    warnings: list[str]

    def frames(self, video: str) -> list[int]:
        return sorted(self.points.get(video, {}))


def read_legacy_csv(path: str | Path) -> LegacyCsv:
    path = Path(path)
    try:
        df = pd.read_csv(path)
    except (OSError, ValueError, UnicodeDecodeError) as e:
        raise LegacyImportError(f"can't read {path}: {e}") from None
    missing = {"video", "frame"} - set(df.columns)
    if missing:
        raise LegacyImportError(
            f"{path.name} is not a SkellyClicker labels CSV: no {' or '.join(sorted(missing))} column"
        )
    names: list[str] = []
    ignored: list[str] = []
    for col in df.columns:
        col = str(col)
        if col in ("video", "frame"):
            continue
        base = col[:-2]
        if col.endswith("_x") and f"{base}_y" in df.columns:
            names.append(base)
        elif not (col.endswith("_y") and f"{base}_x" in df.columns):
            ignored.append(col)
    if not names:
        raise LegacyImportError(f"{path.name} has no point columns ({{point}}_x, {{point}}_y)")
    warnings = []
    if ignored:
        warnings.append(f"Ignored columns that are not point coordinates: {', '.join(ignored)}.")

    video = df["video"].astype(str).to_numpy()
    frame = pd.to_numeric(df["frame"], errors="coerce").to_numpy(dtype=float)
    good_frame = np.isfinite(frame) & (frame >= 0) & (frame == np.round(frame))
    xy = {
        n: (
            pd.to_numeric(df[f"{n}_x"], errors="coerce").to_numpy(dtype=float),
            pd.to_numeric(df[f"{n}_y"], errors="coerce").to_numpy(dtype=float),
        )
        for n in names
    }
    any_value = np.zeros(len(df), dtype=bool)
    for x, y in xy.values():
        any_value |= np.isfinite(x) | np.isfinite(y)
    bad_rows = int((any_value & ~good_frame).sum())
    if bad_rows:
        warnings.append(f"Skipped {bad_rows} rows with points but no valid frame number.")

    video_names = list(dict.fromkeys(video[good_frame].tolist()))
    points: dict[str, dict[int, dict[str, tuple[float, float]]]] = {v: {} for v in video_names}
    half = duplicates = 0
    for r in np.flatnonzero(any_value & good_frame):
        frame_points = points[video[r]].setdefault(int(frame[r]), {})
        for n, (x, y) in xy.items():
            has_x, has_y = math.isfinite(x[r]), math.isfinite(y[r])
            if has_x and has_y:
                if n in frame_points:  # repeated row: the first wins, as in the original app
                    duplicates += 1
                else:
                    frame_points[n] = (float(x[r]), float(y[r]))
            elif has_x or has_y:
                half += 1
        if not frame_points:
            del points[video[r]][int(frame[r])]
    if half:
        warnings.append(f"Skipped {half} points with only an x or only a y value.")
    if duplicates:
        warnings.append(f"Skipped {duplicates} points from repeated (video, frame) rows.")
    return LegacyCsv(path, names, video_names, points, warnings)


def read_tracked_points(path: str | Path) -> list[str]:
    """Point names from ``tracked_points.json`` (or any ``*_tracked_points.json``)."""
    path = Path(path)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise LegacyImportError(f"can't read {path}: {e}") from None
    names = data.get("tracked_point_names") if isinstance(data, dict) else data
    if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
        raise LegacyImportError(f'{path.name}: expected {{"tracked_point_names": ["point", ...]}}')
    return list(dict.fromkeys(n.strip() for n in names))


# ---------------------------------------------------------------------------
# Request and report
# ---------------------------------------------------------------------------


class FrameCorrection(BaseModel):
    legacy_video: str
    video_id: str
    frame_index: int  # as the original app numbered it
    corrected_index: int  # our frame showing the picture the original app showed


class UncheckedFrame(BaseModel):
    legacy_video: str
    video_id: str
    frame_index: int
    reason: str


class RotatedVideo(BaseModel):
    legacy_video: str
    video_id: str
    quarter_turns: int  # counterclockwise turns from stored to what the original app showed


class FrameCheck(BaseModel):
    status: Literal["checked", "unavailable", "off"]
    message: str = ""
    checked_frames: int = 0
    matched_frames: int = 0
    corrections: list[FrameCorrection] = []
    unresolved: list[UncheckedFrame] = []
    rotated: list[RotatedVideo] = []


class LegacyImportRequest(BaseModel):
    csv_path: str
    tracked_points_path: str | None = None
    group_id: str
    video_map: dict[str, str | None] = {}
    """Original video name → video_id, or null to leave it out. Unlisted names match by file name."""
    keypoint_map: dict[str, str | None] = {}
    """Original point name → keypoint_id, ``"+new"`` (add to the skeleton) or null (leave out).
    Unlisted names match by name, else are added."""
    on_conflict: Literal["keep", "replace"] = "keep"
    """Where the project already has a different point: keep it, or replace it."""
    check_frames: bool = True
    frame_check: FrameCheck | None = None
    """A dry run's check, reused when applying (no second decode)."""
    use_corrections: bool = True
    dry_run: bool = True


class LegacyVideoReport(BaseModel):
    name: str
    labeled_frames: int
    points: int
    video_id: str | None
    matched_by: Literal["name", "chosen", "none"]


class LegacyPointReport(BaseModel):
    name: str
    points: int  # in the CSV, over all videos
    in_csv: bool
    in_tracked_points: bool
    target: str | None  # keypoint_id, "+new" or None
    matched_by: Literal["name", "chosen", "new"]


class LegacyImportReport(BaseModel):
    csv_path: str
    tracked_points_path: str | None
    group_id: str
    videos: list[LegacyVideoReport]
    points: list[LegacyPointReport]
    keypoints_added: list[str] = []  # names, in skeleton order
    observations: int = 0  # to write (or written)
    frames: int = 0  # frames getting at least one observation
    complete_frames: int = 0  # of those, complete after the import
    unchanged: int = 0  # already in the project at the same place
    conflicts: int = 0  # the project has the point somewhere else
    on_conflict: Literal["keep", "replace"] = "keep"
    out_of_range: int = 0  # frame beyond the video's end
    out_of_image: int = 0
    collisions: int = 0  # two original frames corrected onto one frame: the first kept
    frame_check: FrameCheck
    warnings: list[str] = []
    applied: bool = False
    action_id: str | None = None


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def _stem(name: str) -> str:
    return PureWindowsPath(name).stem.lower()  # also splits on "/"


def match_videos(
    names: list[str], videos: list[Video], overrides: dict[str, str | None]
) -> dict[str, tuple[str | None, Literal["name", "chosen", "none"]]]:
    known = {v.video_id for v in videos}
    by_stem: dict[str, list[str]] = {}
    for v in videos:
        aliases = {_stem(v.path)} | ({v.camera_id.lower()} if v.camera_id else set())
        for alias in aliases:
            by_stem.setdefault(alias, []).append(v.video_id)
    used: set[str] = set()
    out: dict[str, tuple[str | None, Literal["name", "chosen", "none"]]] = {}
    for name in names:
        if name in overrides:
            vid = overrides[name]
            if vid is not None and vid not in known:
                raise LegacyImportError(f"video {vid} is not an active video of this group")
            if vid is not None and vid in used:
                raise LegacyImportError(f"two original videos can't go to one video ({name})")
            if vid:
                used.add(vid)
            out[name] = (vid, "chosen")
    for name in names:
        if name in out:
            continue
        candidates = set(by_stem.get(_stem(name), [])) - used
        if len(candidates) == 1:
            vid = candidates.pop()
            used.add(vid)
            out[name] = (vid, "name")
        else:
            out[name] = (None, "none")
    return {n: out[n] for n in names}


def match_points(
    names: list[str], project: Project, overrides: dict[str, str | None]
) -> dict[str, tuple[str | None, Literal["name", "chosen", "new"]]]:
    active = project.skeleton.active
    known = {k.keypoint_id for k in active}
    used: set[str] = set()
    out: dict[str, tuple[str | None, Literal["name", "chosen", "new"]]] = {}
    for name in names:
        if name in overrides:
            target = overrides[name]
            if target not in (None, ADD_KEYPOINT) and target not in known:
                raise LegacyImportError(f"{target} is not an active keypoint")
            if target not in (None, ADD_KEYPOINT):
                if target in used:
                    raise LegacyImportError(
                        f"two original points can't go to one keypoint ({name})"
                    )
                used.add(target)
            out[name] = (target, "chosen")
    for matcher in (lambda k, n: k.name == n, lambda k, n: slugify(k.name) == slugify(n)):
        for name in names:
            if name in out:
                continue
            hits = [k.keypoint_id for k in active if k.keypoint_id not in used and matcher(k, name)]
            if len(hits) == 1:
                used.add(hits[0])
                out[name] = (hits[0], "name")
    for name in names:
        out.setdefault(name, (ADD_KEYPOINT, "new"))
    return {n: out[n] for n in names}


# ---------------------------------------------------------------------------
# Frame check
# ---------------------------------------------------------------------------

OurFrames = Callable[[str, int], np.ndarray]
"""(video_id, frame_index) → RGB from our exact reader."""
LegacyReader = Callable[[str, list[int]], LegacyFrames]
Progress = Callable[[float | None, str], None]


def _rotations_for(shape: tuple[int, int] | None, ours: np.ndarray) -> list[int]:
    if shape is None:
        return []
    return [k for k in range(4) if np.rot90(ours, k).shape[:2] == tuple(shape)]


class _Thumbs:
    """Our thumbnails of one video, turned ``k`` quarter turns, cached."""

    def __init__(self, ours: OurFrames, video_id: str) -> None:
        self._ours, self._video_id = ours, video_id
        self._cache: dict[tuple[int, int], np.ndarray] = {}

    def __call__(self, frame: int, k: int) -> np.ndarray:
        if (frame, k) not in self._cache:
            self._cache[(frame, k)] = thumbnail(np.rot90(self._ours(self._video_id, frame), k))
        return self._cache[(frame, k)]


def check_frames(
    targets: list[tuple[str, Video, list[int]]],
    ours: OurFrames,
    legacy_reader: LegacyReader = read_legacy_frames,
    progress: Progress | None = None,
    *,
    shown_by: str = "OpenCV",
) -> FrameCheck:
    """Compare the original app's frames with ours for ``(legacy name, video, frames)``.

    ``legacy_reader`` gives the pictures labeled as those frame numbers (by default, what the
    original app's OpenCV read showed); ``shown_by`` names their source in the report."""
    check = FrameCheck(status="checked")
    total = sum(len(f) for _, _, f in targets) or 1
    done = 0
    for name, video, all_frames in targets:
        frames = [f for f in all_frames if f < video.frame_count]
        if not frames:
            continue
        if progress:
            progress(done / total, f"Checking frame numbers: {name}")
        try:
            legacy = legacy_reader(video.path, frames)
        except OpenCvUnavailable as e:
            check.unresolved += [
                UncheckedFrame(legacy_video=name, video_id=video.video_id, frame_index=f,
                               reason=str(e))
                for f in frames
            ]  # fmt: skip
            done += len(frames)
            continue
        ours_thumb = _Thumbs(ours, video.video_id)

        first = next((j for j, ok in enumerate(legacy.ok) if ok), None)
        turns = None
        if first is not None:
            ks = _rotations_for(legacy.shape, ours(video.video_id, frames[first]))
            if ks:
                turns = min(
                    ks, key=lambda k: distance(legacy.thumbs[first], ours_thumb(frames[first], k))
                )
        if turns is None:
            reason = (
                f"{shown_by} returned no frames"
                if first is None
                else f"{shown_by} shows {legacy.shape[1]}×{legacy.shape[0]}, the video is "
                f"{video.width}×{video.height}"
            )
            check.unresolved += [
                UncheckedFrame(legacy_video=name, video_id=video.video_id, frame_index=f,
                               reason=reason)
                for f in frames
            ]  # fmt: skip
            done += len(frames)
            continue
        if turns:
            check.rotated.append(
                RotatedVideo(legacy_video=name, video_id=video.video_id, quarter_turns=turns)
            )
        for j, i in enumerate(frames):
            done += 1
            if progress and j % 20 == 0:
                progress(done / total, f"Checking frame numbers: {name}")
            if not legacy.ok[j]:
                check.unresolved.append(
                    UncheckedFrame(legacy_video=name, video_id=video.video_id, frame_index=i,
                                   reason=f"{shown_by} returned no frame")
                )  # fmt: skip
                continue
            check.checked_frames += 1
            t = legacy.thumbs[j]
            d0 = distance(t, ours_thumb(i, turns))
            if d0 <= SAME_PICTURE:
                check.matched_frames += 1
                continue
            window = range(max(0, i - SEARCH_WINDOW), min(video.frame_count, i + SEARCH_WINDOW + 1))
            scores = {c: distance(t, ours_thumb(c, turns)) for c in window}
            best = min(scores, key=lambda c: (scores[c], abs(c - i)))
            if scores[best] > NOT_SAME_PICTURE:
                check.unresolved.append(
                    UncheckedFrame(legacy_video=name, video_id=video.video_id, frame_index=i,
                                   reason=f"no nearby frame looks like what {shown_by} showed")
                )  # fmt: skip
            elif best != i and scores[best] < d0 / 2:
                check.corrections.append(
                    FrameCorrection(legacy_video=name, video_id=video.video_id, frame_index=i,
                                    corrected_index=best)
                )  # fmt: skip
            else:
                check.matched_frames += 1
    if progress:
        progress(1.0, "Checked frame numbers")
    return check


def to_stored(x: float, y: float, turns: int, width: int, height: int) -> tuple[float, float]:
    """A point in the picture OpenCV showed (stored frame turned ``turns`` quarter turns
    counterclockwise, as ``np.rot90``) → stored-frame coordinates. Pixel centers at integers."""
    turns %= 4
    if turns == 1:
        return width - 1 - y, x
    if turns == 2:
        return width - 1 - x, height - 1 - y
    if turns == 3:
        return y, height - 1 - x
    return x, y


# ---------------------------------------------------------------------------
# Planning and applying
# ---------------------------------------------------------------------------


@dataclass
class _Plan:
    observations: list[Observation]
    report: LegacyImportReport


def _point_list(csv: LegacyCsv, tracked: list[str] | None, warnings: list[str]) -> list[str]:
    if tracked is None:
        return csv.point_names
    extra = [n for n in csv.point_names if n not in tracked]
    if extra:
        warnings.append(
            f"The CSV has points that tracked_points.json doesn't list: {', '.join(extra)}."
        )
    return [*tracked, *extra]


def _same_place(row: dict | None, x: float, y: float) -> bool:
    return (
        row is not None
        and row.get("x") is not None
        and abs(row["x"] - x) < 1e-6
        and abs(row["y"] - y) < 1e-6
    )


def _plan(
    project: Project,
    req: LegacyImportRequest,
    csv: LegacyCsv,
    point_names: list[str],
    tracked: list[str] | None,
    check: FrameCheck,
    targets: dict[str, str | None],  # legacy point → keypoint_id (placeholders for new ones)
    new_ids: set[str],
    warnings: list[str],
) -> _Plan:
    gf = project.groups[req.group_id]
    videos = match_videos(csv.video_names, gf.active_videos(), req.video_map)
    points = match_points(point_names, project, req.keypoint_map)
    store = project.store
    assert store is not None
    corrections = (
        {(c.legacy_video, c.frame_index): c.corrected_index for c in check.corrections}
        if req.use_corrections
        else {}
    )
    turns_of = {r.legacy_video: r.quarter_turns for r in check.rotated}
    source_ref = f"legacy:{Path(req.csv_path).name}"
    report = LegacyImportReport(
        csv_path=req.csv_path,
        tracked_points_path=req.tracked_points_path,
        group_id=req.group_id,
        videos=[
            LegacyVideoReport(
                name=name,
                labeled_frames=len(csv.points.get(name, {})),
                points=sum(len(p) for p in csv.points.get(name, {}).values()),
                video_id=videos[name][0],
                matched_by=videos[name][1],
            )
            for name in csv.video_names
        ],
        points=[
            LegacyPointReport(
                name=name,
                points=sum(name in fp for frames in csv.points.values() for fp in frames.values()),
                in_csv=name in csv.point_names,
                in_tracked_points=tracked is not None and name in tracked,
                target=points[name][0],
                matched_by=points[name][1],
            )
            for name in point_names
        ],
        on_conflict=req.on_conflict,
        frame_check=check,
        warnings=warnings,
    )
    problems = project.group_problems(req.group_id)
    if problems:
        warnings.append("This group can't be labeled until this is fixed: " + "; ".join(problems))
    active = {k.keypoint_id for k in project.skeleton.active} | new_ids
    out: list[Observation] = []
    written_frames: dict[tuple[str, int], set[str]] = {}
    claimed: dict[tuple[str, int], int] = {}  # target frame → original frame that took it
    for name in csv.video_names:
        vid = videos[name][0]
        if vid is None:
            continue
        video = gf.videos[vid]
        turns = turns_of.get(name, 0)
        if video.rotation % 360 and check.status != "checked":
            warnings.append(
                f"{name} has {video.rotation}° rotation metadata. The original app probably "
                "showed it turned, so its points may be in turned coordinates; they were not "
                "checked or converted (OpenCV is needed for that)."
            )
        for frame, frame_points in sorted(csv.points.get(name, {}).items()):
            target = corrections.get((name, frame), frame)
            if not 0 <= target < video.frame_count:
                report.out_of_range += sum(targets.get(p) is not None for p in frame_points)
                continue
            if claimed.setdefault((vid, target), frame) != frame:
                report.collisions += sum(targets.get(p) is not None for p in frame_points)
                continue
            for pname, (x, y) in frame_points.items():
                kp = targets.get(pname)
                if kp is None:
                    continue
                sx, sy = to_stored(x, y, turns, video.width, video.height)
                if not (-0.5 <= sx <= video.width - 0.5 and -0.5 <= sy <= video.height - 0.5):
                    report.out_of_image += 1
                    continue
                existing = None
                if kp not in new_ids:
                    existing = store.get(
                        req.group_id,
                        "labels",
                        {"video_id": vid, "frame_index": target, "keypoint_id": kp},
                    )
                if _same_place(existing, sx, sy):
                    report.unchanged += 1
                    continue
                if existing is not None:
                    report.conflicts += 1
                    if req.on_conflict == "keep":
                        continue
                out.append(
                    Observation(
                        video_id=vid, frame_index=target, keypoint_id=kp, x=sx, y=sy,
                        visibility="visible", origin="imported", source_ref=source_ref,
                    )
                )  # fmt: skip
                written_frames.setdefault((vid, target), set()).add(kp)
    for (vid, frame), kps in written_frames.items():
        present = {k[2] for k in store.frame_rows(req.group_id, "labels", vid, frame)} | kps
        report.complete_frames += bool(active) and active <= present
    report.observations = len(out)
    report.frames = len(written_frames)
    if report.collisions:
        warnings.append(
            f"{report.collisions} points were left out because two original frames were "
            "corrected onto the same frame (the first one was kept)."
        )
    return _Plan(out, report)


def run_legacy_import(
    project: Project,
    labeling: Labeling,
    req: LegacyImportRequest,
    *,
    ours: OurFrames,
    lock: Callable[[], contextlib.AbstractContextManager] = contextlib.nullcontext,
    legacy_reader: LegacyReader = read_legacy_frames,
    opencv: Callable[[], bool] | None = None,
    progress: Progress | None = None,
) -> LegacyImportReport:
    """Dry-run or apply ``req``. Slow work (decoding) runs outside ``lock()``; matching,
    planning and writing run inside it."""
    if progress:
        progress(None, "Reading the CSV")
    csv = read_legacy_csv(req.csv_path)
    tracked = read_tracked_points(req.tracked_points_path) if req.tracked_points_path else None
    warnings = list(csv.warnings)
    point_names = _point_list(csv, tracked, warnings)

    with lock():
        gf = project.groups.get(req.group_id)
        if gf is None or gf.group.removed_at is not None:
            raise LegacyImportError(f"no such group: {req.group_id}")
        videos = match_videos(csv.video_names, gf.active_videos(), req.video_map)
        match_points(point_names, project, req.keypoint_map)  # validates overrides early
        targets = [
            (name, gf.videos[vid], csv.frames(name))
            for name, (vid, _) in videos.items()
            if vid is not None and csv.points.get(name)
        ]

    if req.frame_check is not None:
        check = req.frame_check
    elif not req.check_frames:
        check = FrameCheck(status="off", message="Frame numbers were not checked.")
    elif not (opencv or opencv_available)():
        check = FrameCheck(
            status="unavailable",
            message="OpenCV is not installed, so frame numbers can't be checked against the "
            "original app. Install skellyclicker[legacy-import] to check them.",
        )
    else:
        check = check_frames(targets, ours, legacy_reader, progress)

    with lock():
        points = match_points(point_names, project, req.keypoint_map)
        new_names = [n for n in point_names if points[n][0] == ADD_KEYPOINT]
        if req.dry_run:
            ids = {
                n: (f"{ADD_KEYPOINT}:{n}" if t == ADD_KEYPOINT else t)
                for n, (t, _) in points.items()
            }
            plan = _plan(project, req, csv, point_names, tracked, check, ids,
                         {ids[n] for n in new_names}, warnings)  # fmt: skip
            plan.report.keypoints_added = new_names
            return plan.report
        added = {n: project.add_keypoint(n).keypoint_id for n in new_names}
        ids = {n: added.get(n, t) for n, (t, _) in points.items()}
        # Keypoints added now are matched by name from here on, like any other.
        overrides = {**req.keypoint_map, **{n: added[n] for n in new_names}}
        req = req.model_copy(update={"keypoint_map": overrides})
        plan = _plan(project, req, csv, point_names, tracked, check, ids, set(), warnings)
        result = labeling.import_observations(req.group_id, plan.observations)
        plan.report.keypoints_added = new_names
        for point in plan.report.points:
            if point.name in added:
                point.matched_by = "new"
        plan.report.applied = True
        plan.report.action_id = result.action_id if result else None
        return plan.report
