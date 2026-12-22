"""Import a DeepLabCut project (docs/rewrite/components/01 §Importers, 11 §Migration).

A DeepLabCut project keeps its labels in ``labeled-data/<video>/``: the frames that were
extracted for labeling (``img<frame number>.png``) and ``CollectedData_<scorer>.csv``. The
import reads them as they are (the DeepLabCut project is never written to) and puts each
folder's labels in the SkellyClicker project in one of three ways:

- **on a video of the project**, or **a video file found on disk** (then added to the target
  group), when its frames show the folder's images. Candidates are found by name (the folder
  is named after its video; DeepLabCut's ``video_sets``; the project's ``videos/`` folder;
  folders the user names) and checked by picture: each labeled image is compared with the
  video's frame of the same number and its neighbors, as the legacy CSV import does. Images
  that turn out to be a neighbor get the corrected frame number; images that match no frame
  go to an image set of their own (or are left out).
- **as an image set** (02 §Image sets) of the folder's images, when the video is gone or
  doesn't match. The images can be labeled, fixed, skipped and trained on like video frames.
- **not at all**.

Bodyparts map to keypoints by name (or as chosen; new ones are added) and DeepLabCut's
skeleton edges between them are added. Labeled points import as ``visible`` with origin
``imported``; a bodypart left empty on a labeled image imports as ``absent`` (DeepLabCut trained
on it as "not there"). Coordinates are unchanged: DeepLabCut puts pixel centers at integers,
like SkellyClicker. Each group's labels are one ``import`` action (one undo step).

**Trained models.** A PyTorch project's trained shuffles (``dlc-models-pytorch/iteration-N/
...shuffleM/train/snapshot-*.pt``) are adopted as a model: the project is copied into
``models/<task>/`` (large files hard-linked, so the copy costs no space on the same disk;
TensorFlow ``dlc-models/`` left out), registered with its iterations, and each trained
shuffle becomes a finished run that can predict at once. Training it again adds the next
iteration. TensorFlow models can't be adopted (the DLC worker runs the PyTorch engine).

Like the legacy import, an import is planned first (a dry run; its frame checks are sent back
when applying, so nothing is decoded twice) and then applied.
"""

from __future__ import annotations

import contextlib
import csv
import math
import os
import re
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import yaml
from pydantic import BaseModel
from skellyclicker_frames.colors import frame_to_rgb
from skellyclicker_frames.images import decode_image, frame_number_hint, image_size, list_images
from skellyclicker_frames.index import build_frame_index
from skellyclicker_frames.reader import FrameReader

import skellyclicker
from skellyclicker.backends.dlc.model_project import (
    MODELS_DIR,
    REGISTRY_FILE,
    IterationEntry,
    ModelRegistry,
    RunEntry,
)
from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.ids import slugify
from skellyclicker.core.labeling import Labeling
from skellyclicker.core.models import Observation, Video, utc_now
from skellyclicker.core.project import AddPlan, Project
from skellyclicker.core.readable_ids import slug
from skellyclicker.importers.legacy import (
    ADD_KEYPOINT,
    FrameCheck,
    LegacyPointReport,
    UncheckedFrame,
    check_frames,
    match_points,
    to_stored,
)
from skellyclicker.importers.opencv_frames import LegacyFrames, thumbnail
from skellyclicker.runs import store as run_store
from skellyclicker.runs.models import Checkpoint, RunRecord
from skellyclicker.runs.runner import assign_run_id
from skellyclicker.video.probe import VIDEO_EXTENSIONS, probe_video

MIN_MATCH = 0.5
"""A candidate video is chosen automatically when at least this share of the folder's labeled
images (with a frame number) show its frames."""
SEARCH_DEPTH = 3
"""How deep under a search folder video files are looked for."""
LINK_MIN_BYTES = 1 << 20
"""Files at least this large are hard-linked into an adopted model instead of copied."""
SHOWN_BY = "the DeepLabCut image"


class DlcImportError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Reading a DeepLabCut project
# ---------------------------------------------------------------------------

Labels = dict[str, dict[str, tuple[float, float] | None]]
"""image name → bodypart → (x, y), or None where the bodypart was left empty."""


@dataclass
class DlcFolder:
    name: str
    path: Path
    images: list[str]  # every image in the folder, natural order
    labels: Labels  # images with at least one placed point
    labels_path: Path | None  # the CollectedData file read (.h5, or .csv)

    @property
    def labeled(self) -> list[str]:
        return [i for i in self.images if i in self.labels]


@dataclass
class TrainedShuffle:
    iteration: int
    shuffle: int
    folder: Path  # dlc-models-pytorch/iteration-N/<task><date>-trainset<pct>shuffle<M>
    checkpoints: list[Checkpoint]  # paths relative to the DeepLabCut project


@dataclass
class DlcProject:
    root: Path
    config: dict[str, Any]
    task: str
    scorer: str
    engine: str
    bodyparts: list[str]
    edges: list[tuple[str, str]]
    folders: list[DlcFolder]
    trained: list[TrainedShuffle]
    iterations: list[int]  # every iteration number the project uses
    warnings: list[str] = field(default_factory=list)


def project_root(path: str | Path) -> Path:
    """A DeepLabCut project folder from the folder or its ``config.yaml``."""
    path = Path(path).expanduser()
    root = path.parent if path.name == "config.yaml" else path
    if not (root / "config.yaml").is_file():
        raise DlcImportError(f"{path} is not a DeepLabCut project (no config.yaml)")
    return root


def _image_name(index_parts: list[str]) -> str:
    """The image file name from a CollectedData row's index (``labeled-data/<folder>/<img>``
    in one cell, or in three)."""
    last = next((p for p in reversed(index_parts) if p), "")
    return re.split(r"[\\/]", last)[-1]


def read_collected_data(
    path: Path,
) -> tuple[list[str], dict[str, dict[str, tuple[float, float] | None]]]:
    """Bodyparts and points of a single-animal ``CollectedData_*.csv`` (three header rows, one
    or three index columns), read without pandas' guessing (a first row with no points would
    be taken for index names)."""
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    heads = [r[0].strip().lower() if r else "" for r in rows[:4]]
    if "individuals" in heads:
        raise DlcImportError(
            f"{path.name} is from a multi-animal project; SkellyClicker labels one animal per frame"
        )
    if heads[:3] != ["scorer", "bodyparts", "coords"]:
        raise DlcImportError(f"{path.name} is not a DeepLabCut CollectedData file")
    coords = [c.strip() for c in rows[2]]
    if "x" not in coords:
        raise DlcImportError(f"{path.name} has no point columns")
    n_index = coords.index("x")
    names = rows[1][n_index::2]
    if coords[n_index:] != ["x", "y"] * len(names):
        raise DlcImportError(f"{path.name}: expected x, y columns for each bodypart")
    points: dict[str, dict[str, tuple[float, float] | None]] = {}
    for row in rows[3:]:
        if len(row) <= n_index:
            continue
        image = _image_name(row[:n_index])
        values = row[n_index:]
        frame: dict[str, tuple[float, float] | None] = {}
        for j, name in enumerate(names):
            try:
                x, y = float(values[2 * j]), float(values[2 * j + 1])
            except (IndexError, ValueError):
                x = y = math.nan
            frame[name] = (x, y) if math.isfinite(x) and math.isfinite(y) else None
        if image and any(p is not None for p in frame.values()):
            points[image] = frame
    return names, points


def read_collected_h5(
    path: Path,
) -> tuple[list[str], dict[str, dict[str, tuple[float, float] | None]]]:
    """Bodyparts and points of a single-animal ``CollectedData_*.h5``: the pandas table
    DeepLabCut trains from (columns scorer/bodyparts/coords; the index the image path, as one
    string or three levels). Read with pandas + PyTables."""
    import pandas as pd
    import tables  # noqa: F401 - pandas loads it by name; imported here so the bundler keeps it

    try:
        df = pd.read_hdf(path)
    except Exception as e:  # noqa: BLE001 - PyTables/pandas raise many kinds
        raise DlcImportError(f"can't read {path.name}: {e}") from None
    if not isinstance(df, pd.DataFrame) or not isinstance(df.columns, pd.MultiIndex):
        raise DlcImportError(f"{path.name} is not a DeepLabCut CollectedData file")
    level_names = [str(n).lower() if n is not None else "" for n in df.columns.names]
    if "individuals" in level_names:
        raise DlcImportError(
            f"{path.name} is from a multi-animal project; SkellyClicker labels one animal per frame"
        )
    if level_names[-2:] != ["bodyparts", "coords"]:
        raise DlcImportError(f"{path.name} is not a DeepLabCut CollectedData file")
    scorers = list(dict.fromkeys(df.columns.get_level_values(0)))
    df = df[scorers[0]]  # one scorer per file in DeepLabCut; the first if several
    names = [str(b) for b in dict.fromkeys(df.columns.get_level_values(0))]
    missing = [b for b in names if (b, "x") not in df.columns or (b, "y") not in df.columns]
    if missing:
        raise DlcImportError(f"{path.name}: expected x, y columns for each bodypart")
    points: dict[str, dict[str, tuple[float, float] | None]] = {}
    xs = {b: pd.to_numeric(df[(b, "x")], errors="coerce").to_numpy(float) for b in names}
    ys = {b: pd.to_numeric(df[(b, "y")], errors="coerce").to_numpy(float) for b in names}
    for row, key in enumerate(df.index):
        parts = [str(k) for k in key] if isinstance(key, tuple) else [str(key)]
        image = _image_name(parts)
        frame: dict[str, tuple[float, float] | None] = {}
        for b in names:
            x, y = float(xs[b][row]), float(ys[b][row])
            frame[b] = (x, y) if math.isfinite(x) and math.isfinite(y) else None
        if image and any(p is not None for p in frame.values()):
            points[image] = frame
    return names, points


def _pick(files: list[Path], scorer: str) -> Path | None:
    preferred = next((f for f in files if f.stem == f"CollectedData_{scorer}"), None)
    return preferred or (files[0] if files else None)


def read_folder_labels(
    folder: Path, scorer: str, warnings: list[str]
) -> tuple[list[str], Labels, Path | None]:
    """A labeled-data folder's labels: its ``.h5`` (what DeepLabCut trains from), else its
    ``.csv``. The CSV is the fallback when the .h5 can't be read, and is compared with it."""
    h5s = sorted(folder.glob("CollectedData_*.h5"))
    csvs = sorted(folder.glob("CollectedData_*.csv"))
    h5_path, csv_path = _pick(h5s, scorer), _pick(csvs, scorer)
    for files, chosen in ((h5s, h5_path), (csvs, csv_path)):
        if len(files) > 1 and chosen is not None:
            warnings.append(
                f"{folder.name}: several label files; read {chosen.name}, not "
                + ", ".join(f.name for f in files if f != chosen)
            )
    if h5_path is not None:
        try:
            names, labels = read_collected_h5(h5_path)
        except DlcImportError as e:
            if csv_path is None or "multi-animal" in str(e):
                raise
            warnings.append(f"{folder.name}: {e}; read {csv_path.name} instead")
        else:
            if csv_path is not None:
                try:
                    _, csv_labels = read_collected_data(csv_path)
                except DlcImportError:
                    csv_labels = labels
                differ = sorted(
                    i for i in set(labels) | set(csv_labels)
                    if not _same_points(labels.get(i), csv_labels.get(i))
                )  # fmt: skip
                if differ:
                    warnings.append(
                        f"{folder.name}: {h5_path.name} and {csv_path.name} differ on "
                        f"{len(differ)} image(s), e.g. {differ[0]}; read the .h5, which "
                        "DeepLabCut trains from"
                    )
            return names, labels, h5_path
    if csv_path is not None:
        names, labels = read_collected_data(csv_path)
        return names, labels, csv_path
    return [], {}, None


def _same_points(
    a: dict[str, tuple[float, float] | None] | None,
    b: dict[str, tuple[float, float] | None] | None,
) -> bool:
    if a is None or b is None:
        return a is b
    if a.keys() != b.keys():
        return False
    for k, p in a.items():
        q = b[k]
        if (p is None) != (q is None):
            return False
        if p is not None and q is not None and (abs(p[0] - q[0]) > 1e-3 or abs(p[1] - q[1]) > 1e-3):
            return False
    return True


def _shuffle_of(folder: Path) -> int | None:
    m = re.search(r"shuffle(\d+)$", folder.name)
    return int(m.group(1)) if m else None


def _checkpoint(path: Path, root: Path) -> Checkpoint | None:
    m = re.fullmatch(r"snapshot-(best-)?(\d+)\.pt", path.name)
    if not m:
        return None  # detector snapshots and anything else
    return Checkpoint(
        path=str(path.relative_to(root)), epochs=int(m.group(2)), best=bool(m.group(1))
    )


def _iterations(folder: Path) -> set[int]:
    if not folder.is_dir():
        return set()
    found = set()
    for d in folder.iterdir():
        m = re.fullmatch(r"iteration-(\d+)", d.name)
        if m and d.is_dir():
            found.add(int(m.group(1)))
    return found


def read_dlc_project(path: str | Path) -> DlcProject:
    root = project_root(path)
    try:
        config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        raise DlcImportError(f"can't read {root / 'config.yaml'}: {e}") from None
    if config.get("multianimalproject"):
        raise DlcImportError(
            "this is a multi-animal DeepLabCut project; SkellyClicker labels one animal per frame"
        )
    warnings: list[str] = []
    task = str(config.get("Task") or root.name)
    scorer = str(config.get("scorer") or "")
    bodyparts = [str(b) for b in (config.get("bodyparts") or [])]
    folders: list[DlcFolder] = []
    labeled_data = root / "labeled-data"
    for folder in sorted(labeled_data.iterdir()) if labeled_data.is_dir() else []:
        if not folder.is_dir() or folder.name.endswith("_labeled"):
            continue  # "<video>_labeled": DeepLabCut's check_labels output, not labels
        names, labels, labels_path = read_folder_labels(folder, scorer, warnings)
        if labels_path is not None:
            extra = [n for n in names if n not in bodyparts]
            if extra:
                warnings.append(
                    f"{folder.name}: bodyparts not in config.yaml: {', '.join(extra)} "
                    "(imported too)"
                )
                bodyparts += extra
        images = list_images(folder)
        missing = [i for i in labels if i not in images]
        if missing:
            warnings.append(
                f"{folder.name}: {len(missing)} labeled image(s) are missing, e.g. {missing[0]}"
            )
            labels = {i: p for i, p in labels.items() if i in images}
        if images:
            folders.append(DlcFolder(folder.name, folder, images, labels, labels_path))
    edges = []
    for edge in config.get("skeleton") or []:
        if isinstance(edge, (list, tuple)) and len(edge) == 2:
            edges.append((str(edge[0]), str(edge[1])))

    trained: list[TrainedShuffle] = []
    pytorch = root / "dlc-models-pytorch"
    for it in sorted(_iterations(pytorch)):
        for shuffle_dir in sorted((pytorch / f"iteration-{it}").iterdir()):
            shuffle = _shuffle_of(shuffle_dir)
            train = shuffle_dir / "train"
            if shuffle is None or not train.is_dir():
                continue
            cps = [c for p in sorted(train.glob("snapshot-*.pt")) if (c := _checkpoint(p, root))]
            if cps:
                trained.append(TrainedShuffle(it, shuffle, shuffle_dir, cps))
    iterations = (
        _iterations(pytorch)
        | _iterations(root / "dlc-models")
        | _iterations(root / "training-datasets")
        | ({int(config["iteration"])} if str(config.get("iteration", "")).isdigit() else set())
    )
    if _iterations(root / "dlc-models"):
        warnings.append(
            "The project has TensorFlow models (dlc-models/), which can't be used here; only "
            "PyTorch models (DeepLabCut 3) are adopted."
        )
    return DlcProject(
        root=root, config=config, task=task, scorer=scorer,
        engine=str(config.get("engine") or ("pytorch" if pytorch.is_dir() else "tensorflow")),
        bodyparts=bodyparts, edges=edges, folders=folders, trained=trained,
        iterations=sorted(iterations), warnings=warnings,
    )  # fmt: skip


# ---------------------------------------------------------------------------
# Request and report
# ---------------------------------------------------------------------------

TargetKind = Literal["video", "file", "images", "skip"]


class FolderTarget(BaseModel):
    """Where a ``labeled-data`` folder's labels go: a project video (``ref`` = video_id), a
    video file to add (``ref`` = its path), an image set of its images, or nowhere."""

    kind: TargetKind
    ref: str | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ref}" if self.ref else self.kind


class DlcImportRequest(BaseModel):
    dlc_path: str
    """The DeepLabCut project folder, or its config.yaml."""
    group_id: str | None = None
    """Group for the video files and image sets the import adds; None: a new group."""
    group_name: str | None = None
    """Name of the new group (default: the DeepLabCut task)."""
    folder_targets: dict[str, FolderTarget] = {}
    """Folder name → where its labels go. Unlisted folders: the best checked candidate, else an
    image set."""
    unmatched: Literal["image_set", "skip"] = "image_set"
    """Labeled images that match no frame of their folder's video: an image set of them, or
    left out."""
    search_paths: list[str] = []
    """More folders to look for the videos in (searched a few levels deep)."""
    keypoint_map: dict[str, str | None] = {}
    """Bodypart → keypoint_id, ``"+new"`` or null (leave out). Unlisted: by name, else added."""
    on_conflict: Literal["keep", "replace"] = "keep"
    use_corrections: bool = True
    adopt_model: bool = True
    checks: dict[str, dict[str, FrameCheck]] | None = None
    """A dry run's frame checks (folder → candidate key → check), reused when applying."""
    dry_run: bool = True


class DlcCandidate(BaseModel):
    target: FolderTarget  # kind "video" or "file"
    label: str  # what to show: the video's file name and group, or the file's path
    found_by: Literal["name", "video_sets", "dlc_videos", "search"]
    checked: int = 0  # labeled images with a frame number that could be compared
    matched: int = 0  # of those, the same picture as the video's frame (perhaps corrected)
    corrected: int = 0
    score: float = 0.0  # matched / checked
    problem: str | None = None  # why it couldn't be checked


class DlcFolderReport(BaseModel):
    name: str
    images: int
    labeled_images: int
    points: int
    candidates: list[DlcCandidate]
    target: FolderTarget
    chosen_by: Literal["check", "user", "default"]
    to_video: int = 0  # labeled images going to the video
    to_image_set: int = 0  # images in the image set made for this folder
    left_out: int = 0  # labeled images left out


class DlcRunReport(BaseModel):
    iteration: int
    shuffle: int
    checkpoints: int
    best_epochs: int | None
    run_id: str | None = None  # once adopted


class DlcModelReport(BaseModel):
    adoptable: bool
    reason: str = ""
    model_id: str | None = None  # once adopted
    iterations: list[int] = []
    runs: list[DlcRunReport] = []
    size_bytes: int = 0
    linked_bytes: int = 0  # once adopted
    copied_bytes: int = 0
    retrainable: bool = False
    """The project's keypoints after the import are the model's bodyparts, in order, so a new
    snapshot can train as the model's next iteration (otherwise it trains in a new model)."""


class DlcImportReport(BaseModel):
    dlc_path: str
    task: str
    scorer: str
    engine: str
    bodyparts: list[str]
    folders: list[DlcFolderReport]
    points: list[LegacyPointReport]
    keypoints_added: list[str] = []
    edges_added: list[list[str]] = []
    group_id: str | None = None  # the group new videos and image sets go to (once created)
    group_name: str
    new_group: bool
    checks: dict[str, dict[str, FrameCheck]] = {}
    observations: int = 0
    absent: int = 0  # of those, bodyparts left empty on a labeled image
    frames: int = 0
    unchanged: int = 0
    conflicts: int = 0
    on_conflict: Literal["keep", "replace"] = "keep"
    out_of_image: int = 0
    collisions: int = 0
    new_video_ids: list[str] = []
    model: DlcModelReport
    warnings: list[str] = []
    applied: bool = False
    action_ids: dict[str, str] = {}  # group_id → import action


# ---------------------------------------------------------------------------
# Candidate videos
# ---------------------------------------------------------------------------


@dataclass
class _Candidate:
    target: FolderTarget
    label: str
    found_by: str
    path: Path
    video: Video | None = None  # a project video


def _same_name(folder: str, stem: str) -> bool:
    """The folder is named after the video (DeepLabCut), or ``<group>_<video>`` (our export)."""
    f, s = slugify(folder), slugify(stem)
    return bool(s) and (f == s or f.endswith("_" + s))


def _walk_videos(root: Path, depth: int) -> Iterator[Path]:
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for e in entries:
        if e.name.startswith("."):
            continue
        p = Path(e.path)
        if e.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS:
            yield p
        elif e.is_dir() and depth > 0:
            yield from _walk_videos(p, depth - 1)


def find_candidates(
    dlc: DlcProject,
    folder: DlcFolder,
    videos: list[Video],
    search_paths: list[Path],
    group_names: dict[str, str],
) -> list[_Candidate]:
    out: list[_Candidate] = []
    seen: set[str] = set()
    for v in videos:
        if v.media == "video" and _same_name(folder.name, Path(v.path).stem):
            seen.add(os.path.realpath(v.path))
            label = f"{Path(v.path).name} ({group_names.get(v.group_id, '')})"
            out.append(
                _Candidate(
                    FolderTarget(kind="video", ref=v.video_id), label, "name", Path(v.path), v
                )
            )

    def add(path: Path, found_by: str) -> None:
        real = os.path.realpath(path)
        if real in seen or not Path(real).is_file():
            return
        seen.add(real)
        out.append(_Candidate(FolderTarget(kind="file", ref=real), real, found_by, Path(real)))

    for key in dlc.config.get("video_sets") or {}:
        if Path(key).stem == folder.name or _same_name(folder.name, Path(key).stem):
            add(Path(key), "video_sets")
    for path in _walk_videos(dlc.root / "videos", 0):
        if _same_name(folder.name, path.stem):
            add(path, "dlc_videos")
    for root in search_paths:
        for path in _walk_videos(root, SEARCH_DEPTH):
            if _same_name(folder.name, path.stem):
                add(path, "search")
    return out


# ---------------------------------------------------------------------------
# Checking candidates
# ---------------------------------------------------------------------------

OurFrames = Callable[[str, int], np.ndarray]
Progress = Callable[[float | None, str], None]


class _Folders:
    """Thumbnails of a folder's images, decoded once."""

    def __init__(self, folder: DlcFolder) -> None:
        self.folder = folder
        self.by_hint: dict[int, str] = {}
        for image in folder.labeled:
            hint = frame_number_hint(image)
            if hint is not None:
                self.by_hint.setdefault(hint, image)
        self._thumbs: dict[str, tuple[np.ndarray | None, tuple[int, int] | None]] = {}

    def thumb(self, image: str) -> tuple[np.ndarray | None, tuple[int, int] | None]:
        if image not in self._thumbs:
            try:
                rgb = frame_to_rgb(decode_image(self.folder.path / image))
                self._thumbs[image] = (thumbnail(rgb), rgb.shape[:2])
            except Exception:  # noqa: BLE001 - an unreadable image is reported, not fatal
                self._thumbs[image] = (None, None)
        return self._thumbs[image]

    def reader(self, _path: str, frames: list[int]) -> LegacyFrames:
        thumbs, ok, shape = [], [], None
        for f in frames:
            t, s = self.thumb(self.by_hint[f])
            ok.append(t is not None)
            thumbs.append(t if t is not None else np.zeros((1, 1), np.float32))
            shape = shape or s
        return LegacyFrames(thumbs=thumbs, ok=np.array(ok, dtype=bool), shape=shape)  # type: ignore[arg-type]


@contextlib.contextmanager
def _file_videos() -> Iterator[Callable[[Path], tuple[Video, OurFrames]]]:
    """Open video files that aren't in the project yet (frame index in memory)."""
    readers: list[FrameReader] = []

    def open_file(path: Path) -> tuple[Video, OurFrames]:
        probe = probe_video(path)
        index = build_frame_index(path)
        reader = FrameReader(path, index)
        readers.append(reader)
        video = Video(
            video_id=f"file{len(readers)}", group_id="", path=str(path),
            fingerprint=probe.fingerprint, width=probe.width, height=probe.height,
            frame_count=index.frame_count, fps_nominal=probe.fps_nominal, codec=probe.codec,
            rotation=probe.rotation,
        )  # fmt: skip
        return video, lambda _vid, i: reader.get(i)

    try:
        yield open_file
    finally:
        for r in readers:
            r.close()


def check_candidate(folder: _Folders, video: Video, ours: OurFrames) -> FrameCheck:
    frames = sorted(folder.by_hint)
    return check_frames(
        [(folder.folder.name, video, frames)],
        ours,
        legacy_reader=folder.reader,
        shown_by=SHOWN_BY,
    )


def _score(check: FrameCheck, hinted: int) -> tuple[int, int, float]:
    matched = check.matched_frames + len(check.corrections)
    return matched, len(check.corrections), (matched / hinted if hinted else 0.0)


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


@dataclass
class _FolderPlan:
    folder: DlcFolder
    target: FolderTarget
    video: Video | None = None  # a project video, or the file's video once added
    turns: int = 0
    frame_of: dict[str, int] = field(default_factory=dict)  # image → frame of the video
    image_set: list[str] | None = None  # images of the image set made for this folder
    image_set_video: Video | None = None
    left_out: int = 0


def _choose(
    req: DlcImportRequest,
    folder: DlcFolder,
    candidates: list[_Candidate],
    checks: dict[str, FrameCheck],
    hinted: int,
) -> tuple[FolderTarget, Literal["check", "user", "default"]]:
    chosen = req.folder_targets.get(folder.name)
    if chosen is not None:
        return chosen, "user"
    scored = [
        (_score(checks[c.target.key], hinted)[2], c.target.kind == "video", c)
        for c in candidates
        if c.target.key in checks
    ]
    best = max(scored, key=lambda s: (s[0], s[1]), default=None)
    if best is not None and best[0] >= MIN_MATCH:
        return best[2].target, "check"
    return FolderTarget(kind="images" if folder.images else "skip"), "default"


def _plan_folder(
    req: DlcImportRequest, folder: DlcFolder, target: FolderTarget, check: FrameCheck | None,
    video: Video | None,
) -> _FolderPlan:  # fmt: skip
    plan = _FolderPlan(folder, target, video)
    if target.kind == "skip":
        plan.left_out = len(folder.labeled)
        return plan
    if target.kind == "images":
        plan.image_set = list(folder.images)
        return plan
    assert check is not None and video is not None
    plan.turns = next((r.quarter_turns for r in check.rotated), 0)
    corrections = (
        {c.frame_index: c.corrected_index for c in check.corrections} if req.use_corrections else {}
    )
    unresolved = {u.frame_index for u in check.unresolved}
    leftover = []
    for image in folder.labeled:
        hint = frame_number_hint(image)
        if hint is None or hint in unresolved or not 0 <= hint < video.frame_count:
            leftover.append(image)
            continue
        plan.frame_of[image] = corrections.get(hint, hint)
    if leftover and req.unmatched == "image_set":
        plan.image_set = leftover
    else:
        plan.left_out = len(leftover)
    return plan


@dataclass
class _Writes:
    by_group: dict[str, list[Observation]] = field(default_factory=dict)
    frames: set[tuple[str, int]] = field(default_factory=set)
    absent: int = 0
    unchanged: int = 0
    conflicts: int = 0
    out_of_image: int = 0
    collisions: int = 0


def _observations(
    project: Project,
    req: DlcImportRequest,
    dlc: DlcProject,
    plans: list[_FolderPlan],
    targets: dict[str, str | None],
    new_ids: set[str],
) -> _Writes:
    """The observations to write. ``targets``: bodypart → keypoint_id (placeholders for keypoints
    not added yet, in ``new_ids``). Videos still to be added have placeholder ids too."""
    store = project.store
    assert store is not None
    w = _Writes()
    source = f"dlc:{dlc.task}"
    in_project = {v for g in project.groups.values() for v in g.videos}

    def write(video: Video, frame: int, image_points: dict, turns: int, ref: str) -> None:
        existing_video = video.video_id in in_project
        if (video.video_id, frame) in w.frames:
            w.collisions += 1
            return
        w.frames.add((video.video_id, frame))
        for bodypart, xy in image_points.items():
            kp = targets.get(bodypart)
            if kp is None:
                continue
            if xy is None:
                x = y = None
            else:
                x, y = to_stored(xy[0], xy[1], turns, video.width, video.height)
                if not (-0.5 <= x <= video.width - 0.5 and -0.5 <= y <= video.height - 0.5):
                    w.out_of_image += 1
                    continue
            existing = None
            if existing_video and kp not in new_ids:
                existing = store.get(
                    video.group_id, "labels",
                    {"video_id": video.video_id, "frame_index": frame, "keypoint_id": kp},
                )  # fmt: skip
            if existing is not None:
                same = (
                    existing.get("visibility") == "absent"
                    if x is None
                    else existing.get("x") is not None
                    and abs(existing["x"] - x) < 1e-6
                    and abs(existing["y"] - y) < 1e-6
                )
                if same:
                    w.unchanged += 1
                    continue
                w.conflicts += 1
                if req.on_conflict == "keep":
                    continue
            w.absent += x is None
            w.by_group.setdefault(video.group_id, []).append(
                Observation(
                    video_id=video.video_id, frame_index=frame, keypoint_id=kp, x=x, y=y,
                    visibility="absent" if x is None else "visible", origin="imported",
                    source_ref=f"{source}/{ref}",
                )
            )  # fmt: skip

    for plan in plans:
        name = plan.folder.name
        if plan.video is not None:
            for image, frame in plan.frame_of.items():
                write(plan.video, frame, plan.folder.labels[image], plan.turns, f"{name}/{image}")
        if plan.image_set_video is not None and plan.image_set is not None:
            for frame, image in enumerate(plan.image_set):
                if image in plan.folder.labels:
                    write(
                        plan.image_set_video, frame, plan.folder.labels[image], 0, f"{name}/{image}"
                    )
    return w


# ---------------------------------------------------------------------------
# Adopting the trained model
# ---------------------------------------------------------------------------


def _size(root: Path) -> int:
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        if Path(dirpath) == root:
            dirnames[:] = [d for d in dirnames if d != "dlc-models"]
        for name in filenames:
            p = Path(dirpath) / name
            if not p.is_symlink():
                with contextlib.suppress(OSError):
                    total += p.stat().st_size
    return total


def copy_dlc_project(src: Path, dest: Path) -> tuple[int, int]:
    """Copy a DeepLabCut project into ``dest`` (an empty folder), hard-linking files of at least
    :data:`LINK_MIN_BYTES` (weights, images, videos) and copying the rest. Symlinks stay links
    (to the same absolute target). TensorFlow ``dlc-models/`` is left out. Nothing in ``src``
    is changed; hard-linked files are never written in place (DeepLabCut and our staging
    replace or add files). Returns (linked bytes, copied bytes)."""
    linked = copied = 0
    for dirpath, dirnames, filenames in os.walk(src):
        here = Path(dirpath)
        rel = here.relative_to(src)
        if rel == Path("."):
            dirnames[:] = [d for d in dirnames if d != "dlc-models"]
        (dest / rel).mkdir(parents=True, exist_ok=True)
        for name in [*filenames, *(d for d in dirnames if (here / d).is_symlink())]:
            s, d = here / name, dest / rel / name
            if s.is_symlink():
                target = os.readlink(s)
                if not os.path.isabs(target):
                    target = os.path.normpath(os.path.join(here, target))
                os.symlink(target, d)
                continue
            size = s.stat().st_size
            if size >= LINK_MIN_BYTES:
                try:
                    os.link(s, d)
                    linked += size
                    continue
                except OSError:
                    pass
            shutil.copy2(s, d)
            copied += size
        dirnames[:] = [d for d in dirnames if not (here / d).is_symlink()]
    return linked, copied


def adopt_model(
    project: Project,
    dlc: DlcProject,
    report: DlcModelReport,
    lock: Callable[[], contextlib.AbstractContextManager],
) -> None:
    """Copy the DeepLabCut project into ``models/`` and register it with its trained runs."""
    root = project.root / MODELS_DIR
    root.mkdir(parents=True, exist_ok=True)
    base = slug(dlc.task)
    model_id, n = base, 1
    while True:
        try:
            (root / model_id).mkdir()
            break
        except FileExistsError:
            n += 1
            model_id = f"{base}_{n}"
    folder = root / model_id
    try:
        report.linked_bytes, report.copied_bytes = copy_dlc_project(dlc.root, folder)
        config = yaml.safe_load((folder / "config.yaml").read_text(encoding="utf-8"))
        config["project_path"] = str(folder.resolve())
        atomic_write_text(folder / "config.yaml", yaml.safe_dump(config, sort_keys=False))
        registry = ModelRegistry(
            model_id=model_id,
            name=dlc.task,
            backend="dlc",
            keypoints=list(dlc.bodyparts),
            edges=[list(e) for e in dlc.edges],
            iterations=[IterationEntry(iteration=i, snapshot_id=None) for i in dlc.iterations],
            imported_from=str(dlc.root),
        )
        with lock():
            for t, run in zip(dlc.trained, report.runs, strict=True):
                started = datetime.fromtimestamp(
                    min((dlc.root / c.path).stat().st_mtime for c in t.checkpoints), UTC
                )
                record = RunRecord(
                    run_id="", name=f"{dlc.task}: iteration {t.iteration}, shuffle {t.shuffle}",
                    snapshot_id="", backend="dlc",
                    config={"device": "auto", "imported_from": str(t.folder)},
                    state="succeeded", created_at=started, started_at=started,
                    finished_at=datetime.fromtimestamp(
                        max((dlc.root / c.path).stat().st_mtime for c in t.checkpoints), UTC
                    ),
                    progress=1.0, message="Imported from DeepLabCut",
                    model_id=model_id, model_path=str(folder),
                    iteration=t.iteration, shuffle=t.shuffle,
                    app_version=skellyclicker.__version__,
                    checkpoints=[
                        c.model_copy(update={"path": str(folder / c.path)}) for c in t.checkpoints
                    ],
                )  # fmt: skip
                assign_run_id(project, record)
                run_store.save_record(project, record)
                registry.runs.append(
                    RunEntry(run_id=record.run_id, iteration=t.iteration, shuffle=t.shuffle)
                )
                run.run_id = record.run_id
            registry.last_used_at = utc_now()
            atomic_write_text(folder / REGISTRY_FILE, registry.model_dump_json(indent=2))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    report.model_id = model_id


def _model_report(dlc: DlcProject) -> DlcModelReport:
    runs = [
        DlcRunReport(
            iteration=t.iteration, shuffle=t.shuffle, checkpoints=len(t.checkpoints),
            best_epochs=max((c.epochs or 0 for c in t.checkpoints if c.best), default=None),
        )
        for t in dlc.trained
    ]  # fmt: skip
    if dlc.engine != "pytorch" and not dlc.trained:
        reason = "It uses the TensorFlow engine; only PyTorch models (DeepLabCut 3) can be used."
        return DlcModelReport(adoptable=False, reason=reason)
    if not dlc.trained:
        return DlcModelReport(
            adoptable=False, reason="No trained PyTorch model (no snapshot-*.pt files)."
        )
    return DlcModelReport(
        adoptable=True, iterations=dlc.iterations, runs=runs, size_bytes=_size(dlc.root)
    )


# ---------------------------------------------------------------------------
# Running an import
# ---------------------------------------------------------------------------


def _edges_to_add(
    project: Project, dlc: DlcProject, ids: dict[str, str | None]
) -> list[tuple[str, str]]:
    have = {frozenset(e) for e in project.skeleton.edges}
    out = []
    for a, b in dlc.edges:
        ka, kb = ids.get(a), ids.get(b)
        if ka and kb and ka != kb and frozenset((ka, kb)) not in have:
            have.add(frozenset((ka, kb)))
            out.append((ka, kb))
    return out


def run_dlc_import(
    project: Project,
    labeling: Labeling,
    req: DlcImportRequest,
    *,
    ours: OurFrames,
    lock: Callable[[], contextlib.AbstractContextManager] = contextlib.nullcontext,
    progress: Progress | None = None,
) -> DlcImportReport:
    """Dry-run or apply ``req``. Decoding and copying run outside ``lock()``; matching,
    planning and writing run inside it."""
    say = progress or (lambda f, m: None)
    say(None, "Reading the DeepLabCut project")
    dlc = read_dlc_project(req.dlc_path)
    if not dlc.folders:
        raise DlcImportError(f"{dlc.root} has no labeled-data folders with images")
    warnings = list(dlc.warnings)
    search_paths = [Path(p).expanduser() for p in req.search_paths]

    with lock():
        if req.group_id is not None:
            gf = project.groups.get(req.group_id)
            if gf is None or gf.group.removed_at is not None:
                raise DlcImportError(f"no such group: {req.group_id}")
        videos = [v for g in project.active_groups() for v in g.active_videos()]
        group_names = {g.group.group_id: g.group.name for g in project.active_groups()}
        match_points(dlc.bodyparts, project, req.keypoint_map)  # validates overrides early
        candidates = {
            f.name: find_candidates(dlc, f, videos, search_paths, group_names) for f in dlc.folders
        }
        for name, target in req.folder_targets.items():
            if target.kind == "video":
                video = next((v for v in videos if v.video_id == target.ref), None)
                if video is None or video.media != "video":
                    raise DlcImportError(
                        f"{name}: {target.ref} is not an active video of the project"
                    )
                if not any(c.target.key == target.key for c in candidates.get(name, [])):
                    candidates.setdefault(name, []).append(_Candidate(
                        target, f"{Path(video.path).name} ({group_names.get(video.group_id, '')})",
                        "name", Path(video.path), video,
                    ))  # fmt: skip
            if target.kind == "file":
                if not target.ref or not Path(target.ref).is_file():
                    raise DlcImportError(f"{name}: no video file {target.ref}")
                key = os.path.realpath(target.ref)
                if not any(c.target.key == f"file:{key}" for c in candidates.get(name, [])):
                    candidates.setdefault(name, []).append(
                        _Candidate(FolderTarget(kind="file", ref=key), key, "search", Path(key))
                    )
                req.folder_targets[name] = FolderTarget(kind="file", ref=key)

    # Frame checks (outside the lock: decoding).
    thumbs = {f.name: _Folders(f) for f in dlc.folders}
    checks: dict[str, dict[str, FrameCheck]] = {k: dict(v) for k, v in (req.checks or {}).items()}
    file_videos: dict[str, Video] = {}
    with _file_videos() as open_file:
        todo = [(f, c) for f in dlc.folders for c in candidates[f.name]]
        for i, (folder, cand) in enumerate(todo):
            say(i / max(1, len(todo)), f"Checking {cand.label} against {folder.name}")
            known = checks.get(folder.name, {}).get(cand.target.key)
            if cand.target.kind == "file":
                try:
                    video, frames = open_file(cand.path)
                    file_videos[cand.target.key] = video
                except Exception as e:  # noqa: BLE001 - an unreadable candidate is reported
                    checks.setdefault(folder.name, {})[cand.target.key] = FrameCheck(
                        status="unavailable", message=f"can't read the video: {e}"
                    )
                    continue
            else:
                video, frames = cand.video, ours
            if known is None:
                assert video is not None
                checks.setdefault(folder.name, {})[cand.target.key] = check_candidate(
                    thumbs[folder.name], video, frames
                )
    say(1.0, "Checked the videos")

    with lock():
        bodypart_targets = match_points(dlc.bodyparts, project, req.keypoint_map)
        new_names = [n for n in dlc.bodyparts if bodypart_targets[n][0] == ADD_KEYPOINT]
        group = project.groups.get(req.group_id) if req.group_id else None
        group_name = group.group.name if group else (req.group_name or dlc.task)

        folder_reports: list[DlcFolderReport] = []
        plans: list[_FolderPlan] = []
        for folder in dlc.folders:
            hinted = len(thumbs[folder.name].by_hint)
            target, chosen_by = _choose(
                req, folder, candidates[folder.name], checks.get(folder.name, {}), hinted
            )
            check = checks.get(folder.name, {}).get(target.key)
            video = None
            if target.kind == "video":
                video = next(v for v in videos if v.video_id == target.ref)
            elif target.kind == "file":
                video = file_videos.get(target.key)
                if video is None:
                    raise DlcImportError(f"{folder.name}: can't read {target.ref}")
            if target.kind in ("video", "file") and (check is None or check.status != "checked"):
                check = FrameCheck(status="checked", unresolved=[
                    UncheckedFrame(legacy_video=folder.name, video_id="", frame_index=h, reason="not checked")
                    for h in thumbs[folder.name].by_hint
                ])  # fmt: skip
            plan = _plan_folder(req, folder, target, check, video)
            plans.append(plan)
            reports_c = []
            for c in candidates[folder.name]:
                ch = checks.get(folder.name, {}).get(c.target.key)
                matched, corrected, score = _score(ch, hinted) if ch else (0, 0, 0.0)
                reports_c.append(DlcCandidate(
                    target=c.target, label=c.label, found_by=c.found_by,  # type: ignore[arg-type]
                    checked=ch.checked_frames if ch else 0, matched=matched, corrected=corrected,
                    score=round(score, 3),
                    problem=(ch.message or None) if ch and ch.status != "checked" else None,
                ))  # fmt: skip
            folder_reports.append(DlcFolderReport(
                name=folder.name, images=len(folder.images), labeled_images=len(folder.labeled),
                points=sum(p is not None for pts in folder.labels.values() for p in pts.values()),
                candidates=reports_c, target=target, chosen_by=chosen_by,
                to_video=len(plan.frame_of), to_image_set=len(plan.image_set or []),
                left_out=plan.left_out,
            ))  # fmt: skip

        needs_group = any(p.image_set or p.target.kind == "file" for p in plans)
        if (
            group is not None
            and group.group.kind == "synchronized"
            and any(p.image_set for p in plans)
        ):
            raise DlcImportError(
                f"{group.group.name} is a synchronized group, which can't hold image sets; "
                "choose another group or a new one"
            )
        model = _model_report(dlc)
        report = DlcImportReport(
            dlc_path=str(dlc.root), task=dlc.task, scorer=dlc.scorer, engine=dlc.engine,
            bodyparts=dlc.bodyparts, folders=folder_reports, points=[], group_id=req.group_id,
            group_name=group_name, new_group=needs_group and group is None, checks=checks,
            on_conflict=req.on_conflict, model=model, warnings=warnings,
        )  # fmt: skip

        def point_reports(ids: dict[str, str | None]) -> list[LegacyPointReport]:
            return [
                LegacyPointReport(
                    name=n,
                    points=sum(f.labels[i].get(n) is not None for f in dlc.folders for i in f.labels),
                    in_csv=True, in_tracked_points=True,
                    target=ADD_KEYPOINT if n in new_names and req.dry_run else ids[n],
                    matched_by="new" if n in new_names else bodypart_targets[n][1],
                )
                for n in dlc.bodyparts
            ]  # fmt: skip

        def retrainable(names_after: list[str]) -> bool:
            return model.adoptable and names_after == dlc.bodyparts

        if req.dry_run:
            ids = {
                n: (f"{ADD_KEYPOINT}:{n}" if t == ADD_KEYPOINT else t)
                for n, (t, _) in bodypart_targets.items()
            }
            for p in plans:
                if p.target.kind == "file":
                    p.video = file_videos[p.target.key].model_copy(
                        update={"video_id": f"new:{p.folder.name}", "group_id": "new"}
                    )
                if p.image_set:
                    w_, h_ = image_size(p.folder.path / p.image_set[0])
                    p.image_set_video = Video(
                        video_id=f"new-images:{p.folder.name}", group_id="new", path=str(p.folder.path),
                        media="images", fingerprint="", width=w_, height=h_,
                        frame_count=len(p.image_set), fps_nominal=None, codec="",
                    )  # fmt: skip
            writes = _observations(project, req, dlc, plans, ids, {ids[n] for n in new_names})
            report.points = point_reports(ids)
            report.keypoints_added = new_names
            names_by_id = {k.keypoint_id: k.name for k in project.skeleton.keypoints}
            report.edges_added = [
                [
                    names_by_id.get(a, a.removeprefix(f"{ADD_KEYPOINT}:")),
                    names_by_id.get(b, b.removeprefix(f"{ADD_KEYPOINT}:")),
                ]
                for a, b in _edges_to_add(project, dlc, ids)
            ]
            after = [k.name for k in project.skeleton.active] + new_names
            model.retrainable = retrainable(after)
            _fill(report, writes)
            _warn(report, project, model, after, dlc)
            return report

        # -- apply: add the videos and image sets --------------------------------------------
        if needs_group and group is None:
            gid = project.create_group(group_name, "unsynchronized").group_id
        else:
            gid = req.group_id or ""
        report.group_id = gid if needs_group else req.group_id
        plan_add = AddPlan(group_id=gid, on_match="restore", matches={})
        files = [p for p in plans if p.target.kind == "file"]
        if files:
            paths = list(dict.fromkeys(os.path.realpath(p.target.ref or "") for p in files))
            added = project.prepare_add_videos(gid, paths, on_match="restore")
            by_path = {os.path.realpath(v.path): v for v in added.videos}
            plan_add = added
            for p in files:
                p.video = by_path[os.path.realpath(p.target.ref or "")]
        for p in plans:
            if p.image_set:
                p.image_set_video = project.plan_image_set(plan_add, p.folder.path, p.image_set)

    if plan_add.videos:
        say(None, "Indexing the videos and image sets")
        try:
            project.index_add_plan(plan_add, progress=lambda i, n: say(i / n, f"Indexed {i}/{n}"))
        except BaseException:
            plan_add.discard(project)
            raise

    with lock():
        if plan_add.videos:
            project.commit_add_plan(plan_add)
            report.new_video_ids = [v.video_id for v in plan_add.new]
        added_ids = {n: project.add_keypoint(n).keypoint_id for n in new_names}
        ids = {n: added_ids.get(n, t) for n, (t, _) in bodypart_targets.items()}
        edges = _edges_to_add(project, dlc, ids)
        if edges:
            project.update_skeleton(
                project.skeleton.model_copy(update={"edges": [*project.skeleton.edges, *edges]})
            )
        names_by_id = {k.keypoint_id: k.name for k in project.skeleton.keypoints}
        report.edges_added = [[names_by_id[a], names_by_id[b]] for a, b in edges]
        report.keypoints_added = new_names
        report.points = point_reports(ids)
        for p in plans:  # the frame counts are the index's now
            if p.video is not None:
                p.video = project.video(p.video.video_id)
            if p.image_set_video is not None:
                p.image_set_video = project.video(p.image_set_video.video_id)
                if p.image_set_video.frame_count != len(p.image_set or []):
                    # Images of another size were left out of the set: keep the index's list.
                    from skellyclicker.video.indexer import read_index

                    files_ = read_index(project.index_path(p.image_set_video.video_id)).index.files
                    p.image_set = list(files_ or [])
        writes = _observations(project, req, dlc, plans, ids, set())
        _fill(report, writes)
        after = [k.name for k in project.skeleton.active]
        model.retrainable = retrainable(after)
        _warn(report, project, model, after, dlc)
        for group_id, obs in writes.by_group.items():
            result = labeling.import_observations(group_id, obs)
            if result:
                report.action_ids[group_id] = result.action_id
        report.applied = True

    if req.adopt_model and model.adoptable:
        say(None, "Copying the trained model")
        adopt_model(project, dlc, model, lock)
    return report


def _fill(report: DlcImportReport, w: _Writes) -> None:
    report.observations = sum(len(o) for o in w.by_group.values())
    report.absent = w.absent
    report.frames = len({(o.video_id, o.frame_index) for obs in w.by_group.values() for o in obs})
    report.unchanged, report.conflicts = w.unchanged, w.conflicts
    report.out_of_image, report.collisions = w.out_of_image, w.collisions
    if w.collisions:
        report.warnings.append(
            f"{w.collisions} labeled image(s) were left out because another image of the same "
            "folder went to the same frame."
        )


def _warn(
    report: DlcImportReport,
    project: Project,
    model: DlcModelReport,
    after: list[str],
    dlc: DlcProject,
) -> None:
    if model.adoptable and not model.retrainable:
        report.warnings.append(
            "The project's keypoints ("
            + ", ".join(after)
            + ") are not the model's bodyparts ("
            + ", ".join(dlc.bodyparts)
            + ") in the same order: the model can predict the "
            "keypoints with the same names, and new training goes into a new model."
        )
    blocked = {
        f.target.ref
        for f in report.folders
        if f.target.kind == "video"
        and f.target.ref
        and project.group_problems(project.video(f.target.ref).group_id)
    }
    if blocked:
        report.warnings.append(
            "Some videos are in a group that can't be labeled until its problems are fixed, so "
            "their labels can't be imported yet."
        )
    for f in report.folders:
        if f.target.kind == "file" and f.to_video == 0:
            report.warnings.append(f"{f.name}: none of its images match {f.target.ref}.")
