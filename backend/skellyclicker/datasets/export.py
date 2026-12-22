"""Export driver (09 §Export): images, manifest, adapter, read-back checks.

1. Each item's frame is decoded with our exact reader and written once as a lossless PNG to
   ``datasets/<sid>/images/<video_id>/<frame>.png``, shared by every export of the snapshot.
2. The adapter writes the framework's files into a temporary folder, hardlinking the images.
3. ``export_manifest.json`` records the item ↔ file mapping, image hashes, keypoint columns,
   the coordinate conversion and the decoder versions.
4. The export is read back with the adapter's independent reader and checked
   (``checks.json``): frame identity, coordinate round trip, keypoint order, image mode.
5. The temporary folder replaces ``datasets/<sid>/exports/<backend>/``.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
from collections.abc import Callable
from pathlib import Path

import av
import numpy as np
from PIL import Image
from skellyclicker_frames.hashing import content_hash

from skellyclicker.backends import get_backend
from skellyclicker.backends.base import ExportedImage, ModelBackend
from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.project import Project
from skellyclicker.datasets.checks import _result
from skellyclicker.datasets.models import (
    CheckResult,
    DatasetSnapshot,
    ExportItem,
    ExportManifest,
    ExportOptions,
    ExportSummary,
    ManifestKeypoint,
    ReviewItem,
)
from skellyclicker.datasets.snapshot import snapshot_dir
from skellyclicker.video.indexer import read_index

MANIFEST_FILE = "export_manifest.json"
CHECKS_FILE = "checks.json"
COORD_TOLERANCE = 1e-6

ReadFrame = Callable[[str, int], np.ndarray]
Progress = Callable[[float | None, str], None]


def export_dir(project: Project, snapshot_id: str, backend: str) -> Path:
    if backend not in ("dlc",):
        raise KeyError(backend)
    return snapshot_dir(project, snapshot_id) / "exports" / backend


def _png_pixels(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB") if im.mode != "RGB" else im)


def write_images(
    project: Project,
    snapshot: DatasetSnapshot,
    read_frame: ReadFrame,
    progress: Progress | None = None,
) -> dict[str, tuple[Path, str, int]]:
    """item key → (png path, sha256, content hash of the decoded pixels)."""
    root = snapshot_dir(project, snapshot.snapshot_id) / "images"
    out: dict[str, tuple[Path, str, int]] = {}
    n = len(snapshot.items) or 1
    for i, item in enumerate(sorted(snapshot.items, key=lambda it: (it.video_id, it.frame_index))):
        path = root / item.video_id / f"{item.frame_index:06d}.png"
        if path.exists():
            rgb = _png_pixels(path)
        else:
            rgb = read_frame(item.video_id, item.frame_index)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".tmp-{path.name}")
            Image.fromarray(rgb).save(tmp, format="PNG", compress_level=6)
            tmp.replace(path)
        out[item.key] = (path, hashlib.sha256(path.read_bytes()).hexdigest(), content_hash(rgb))
        if progress and i % 10 == 0:
            progress(0.8 * i / n, f"Writing images ({i}/{n})")
    return out


def decoder_versions() -> dict[str, str]:
    versions = {"pyav": av.__version__}
    for lib, ver in getattr(av, "library_versions", {}).items():
        versions[lib] = ".".join(str(p) for p in ver)
    return versions


def export_snapshot(
    project: Project,
    snapshot: DatasetSnapshot,
    backend_name: str,
    options: ExportOptions,
    read_frame: ReadFrame,
    progress: Progress | None = None,
) -> ExportSummary:
    backend = get_backend(backend_name)
    final = export_dir(project, snapshot.snapshot_id, backend_name).resolve()  # DLC needs absolute
    tmp = final.with_name(f".tmp-{backend_name}")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        images = write_images(project, snapshot, read_frame, progress)
        if progress:
            progress(0.85, f"Writing the {backend.display_name} files")
        # Written into a temporary folder; paths in it that name that folder are rewritten
        # to the final one when it moves into place (_relocate).
        placed, notes = backend.export(
            snapshot, tmp, [ExportedImage(i, images[i.key][0]) for i in snapshot.items], options
        )
        manifest = ExportManifest(
            snapshot_id=snapshot.snapshot_id,
            backend=backend.name,
            adapter_version=backend.adapter_version,
            framework_target=backend.framework_target,
            options=options.model_dump(),
            conversion=backend.conversion,
            keypoints=[
                ManifestKeypoint(keypoint_id=k, name=snapshot.skeleton.by_id(k).name, column=i)
                for i, k in enumerate(snapshot.keypoint_ids)
            ],
            items=[
                ExportItem(
                    video_id=p.item.video_id,
                    frame_index=p.item.frame_index,
                    split=p.item.split,
                    path=p.path,
                    sha256=images[p.item.key][1],
                    content_hash=images[p.item.key][2],
                )
                for p in placed
            ],
            decoder=decoder_versions(),
            notes=notes,
        )
        atomic_write_text(tmp / MANIFEST_FILE, manifest.model_dump_json(indent=1))
        if progress:
            progress(0.9, "Reading the export back")
        checks = export_checks(project, snapshot, backend, tmp, manifest)
        atomic_write_text(
            tmp / CHECKS_FILE, json.dumps([c.model_dump() for c in checks], indent=1) + "\n"
        )
        _relocate(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if progress:
        progress(1.0, "Exported")
    return ExportSummary(backend=backend.name, path=str(final), manifest=manifest, checks=checks)


def _relocate(tmp: Path, final: Path) -> None:
    """Move the finished export into place; paths inside it that name the temporary folder
    (e.g. DLC's project_path and video_sets) are rewritten first."""
    config = tmp / "config.yaml"
    if config.exists():
        config.write_text(config.read_text().replace(str(tmp), str(final)))
    if final.exists():
        shutil.rmtree(final)
    tmp.rename(final)


def load_export(project: Project, snapshot_id: str, backend: str) -> ExportSummary:
    folder = export_dir(project, snapshot_id, backend)
    if not (folder / MANIFEST_FILE).exists():
        raise KeyError(f"{snapshot_id}/{backend}")
    manifest = ExportManifest.model_validate_json((folder / MANIFEST_FILE).read_text())
    checks = [CheckResult.model_validate(c) for c in json.loads((folder / CHECKS_FILE).read_text())]
    return ExportSummary(backend=backend, path=str(folder), manifest=manifest, checks=checks)


def list_exports(project: Project, snapshot_id: str) -> list[str]:
    root = snapshot_dir(project, snapshot_id) / "exports"
    return sorted(p.parent.name for p in root.glob(f"*/{MANIFEST_FILE}"))


# -- checks ---------------------------------------------------------------------------


def export_checks(
    project: Project,
    snapshot: DatasetSnapshot,
    backend: ModelBackend,
    folder: Path,
    manifest: ExportManifest,
) -> list[CheckResult]:
    out: list[CheckResult] = []
    names = [k.name for k in manifest.keypoints]
    review = list(backend.read_back(folder))
    by_source = {r.source: r for r in review if r.source}
    items = {i.key: i for i in snapshot.items}

    declared = backend.declared_keypoints(folder)
    order_bad = [] if declared == names else ["config"]
    order_bad += [r.image_path for r in review if [p.name for p in r.points] != names]
    if order_bad:
        out.append(
            _result(
                "keypoint_order",
                "error",
                f"Keypoints read back are not {', '.join(names)} in that order.",
                order_bad,
            )
        )

    missing = [k for k in items if k not in by_source]
    if missing:

        def nothing_placed(key: str) -> bool:
            return all(o.visibility == "absent" for o in items[key].observations)

        # A video whose items all have no placed point: DLC's CSV reader drops the first.
        empty_videos = {
            items[k].video_id
            for k in missing
            if all(nothing_placed(i.key) for i in items.values() if i.video_id == items[k].video_id)
        }
        message = "Snapshot items not found in the exported labels."
        if empty_videos and all(items[k].video_id in empty_videos for k in missing):
            message += (
                " They are frames with no placed point, in a video whose exported frames all"
                " have none: the format can't keep them. Leave these frames out of the"
                " snapshot (e.g. mark them skipped) or label a point in another frame of"
                " that video."
            )
        out.append(
            _result(
                "duplicate_items" if len(review) > len(items) else "missing_items",
                "error",
                message,
                missing,
            )
        )

    coord_bad = []
    for key, item in items.items():
        r = by_source.get(key)
        if r is None:
            continue
        v = snapshot.videos[item.video_id]
        back = {p.name: p for p in r.points}
        for o in item.observations:
            name = snapshot.skeleton.by_id(o.keypoint_id).name
            p = back.get(name)
            if p is None:
                continue  # reported by keypoint_order
            if o.visibility == "absent" or o.x is None or o.y is None:
                if p.visible:
                    coord_bad.append(f"{key} {name}")
                continue
            if not p.visible or p.x is None or p.y is None:
                coord_bad.append(f"{key} {name}")
                continue
            x, y = backend.to_canonical(p.x, p.y, v.width, v.height)
            if not (
                math.isclose(x, o.x, abs_tol=COORD_TOLERANCE)
                and math.isclose(y, o.y, abs_tol=COORD_TOLERANCE)
            ):
                coord_bad.append(f"{key} {name}")
        placed = {
            snapshot.skeleton.by_id(o.keypoint_id).name
            for o in item.observations
            if o.visibility != "absent"
        }
        coord_bad += [f"{key} {p.name}" for p in r.points if p.visible and p.name not in placed]
    if coord_bad:
        out.append(
            _result(
                "roundtrip_coords",
                "error",
                "Coordinates read back differ from the snapshot's.",
                coord_bad,
            )
        )

    identity_bad, mode_bad = [], []
    unverified = set()
    index_hashes: dict[str, np.ndarray | None] = {}
    for it in manifest.items:
        if it.video_id not in index_hashes:
            try:
                index_hashes[it.video_id] = read_index(project.index_path(it.video_id)).content_hash
            except (OSError, ValueError):
                index_hashes[it.video_id] = None
        rgb = _png_pixels(folder / it.path)
        v = snapshot.videos[it.video_id]
        if rgb.shape != (v.height, v.width, 3):
            mode_bad.append(it.path)
            continue
        expected = index_hashes[it.video_id]
        if expected is not None and it.frame_index < len(expected):
            ok = content_hash(rgb) == int(expected[it.frame_index])
        else:
            unverified.add(it.video_id)
            ok = content_hash(rgb) == it.content_hash
        if not ok:
            identity_bad.append(it.path)
    if mode_bad:
        out.append(
            _result(
                "image_mode",
                "error",
                "Exported images differ in size or channels from the video.",
                mode_bad,
            )
        )
    if identity_bad:
        out.append(
            _result(
                "frame_identity",
                "error",
                "Exported images are not the frames they are labeled as.",
                identity_bad,
            )
        )
    if unverified:
        out.append(
            _result(
                "frame_identity",
                "info",
                "Some videos' frame indexes aren't verified yet, so their images were "
                "checked against this export's own decode only.",
                sorted(unverified),
            )
        )
    return out


def review_page(
    project: Project,
    snapshot_id: str,
    backend: str,
    *,
    offset: int = 0,
    limit: int = 100,
    split: str | None = None,
) -> tuple[int, list[ReviewItem]]:
    folder = export_dir(project, snapshot_id, backend)
    if not (folder / MANIFEST_FILE).exists():
        raise KeyError(f"{snapshot_id}/{backend}")
    items = [r for r in get_backend(backend).read_back(folder) if split is None or r.split == split]
    return len(items), items[offset : offset + limit]
