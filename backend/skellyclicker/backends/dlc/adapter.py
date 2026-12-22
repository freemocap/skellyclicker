"""DeepLabCut adapter, dataset part (06 §DeepLabCut, 09 §Export).

Export layout (a single-animal DLC 3.x project folder):

```
config.yaml                      # Task, scorer, bodyparts (skeleton order), skeleton edges,
                                 # video_sets, engine: pytorch, TrainingFraction
videos/<name>.<ext>              # symlinks to the source videos, where the OS allows
labeled-data/<name>/img<N>.png   # our exact decode, lossless
labeled-data/<name>/CollectedData_<scorer>.csv
skellyclicker_split.json         # our train/test(/val) image lists: the worker passes them to
                                 # create_training_dataset instead of DLC's random split
```

``<name>`` is unique per video (group + video stem), and is the stem of the ``video_sets``
key, because DLC finds each video's ``labeled-data`` folder by that stem. The ``.h5`` copy of
CollectedData needs PyTables, which the main environment doesn't have: the DLC worker writes
it from the CSV before training. Coordinates: DLC uses the same convention as ours (pixel
centers at integers), so the conversion is the identity; the read-back check proves it.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from skellyclicker.backends.base import Capabilities, ExportedImage, Placed
from skellyclicker.core.models import Skeleton
from skellyclicker.datasets.models import (
    DatasetSnapshot,
    ExportOptions,
    ReviewItem,
    ReviewPoint,
)

SPLIT_FILE = "skellyclicker_split.json"
MANIFEST_FILE = "export_manifest.json"


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_") or "video"


def place_image(source: Path, dest: Path) -> None:
    """Hardlink (images are shared across exports of a snapshot), else copy."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    try:
        os.link(source, dest)
    except OSError:
        shutil.copyfile(source, dest)


def bodyparts_of(skeleton: Skeleton, keypoint_ids: list[str]) -> tuple[list[str], list[list[str]]]:
    """DLC's ``bodyparts`` and ``skeleton`` for these keypoints, in export order."""
    names = [skeleton.by_id(k).name for k in keypoint_ids]
    if len(set(names)) != len(names):
        raise ValueError("keypoint names must be unique for DeepLabCut")
    edges = [
        [skeleton.by_id(a).name, skeleton.by_id(b).name]
        for a, b in skeleton.edges
        if a in keypoint_ids and b in keypoint_ids
    ]
    return names, edges


def dlc_config(
    *,
    task: str,
    scorer: str,
    date: str,
    project_path: str,
    video_sets: dict,
    bodyparts: list[str],
    skeleton: list[list[str]],
    training_fractions: list[float],
    iteration: int = 0,
) -> dict:
    """A single-animal DLC 3 project config.yaml (PyTorch engine)."""
    return {
        "Task": task,
        "scorer": scorer,
        "date": date,
        "multianimalproject": False,
        "identity": None,
        "project_path": project_path,
        "engine": "pytorch",
        "video_sets": video_sets,
        "bodyparts": bodyparts,
        "start": 0,
        "stop": 1,
        "numframes2pick": 20,
        "skeleton": skeleton,
        "skeleton_color": "black",
        "pcutoff": 0.6,
        "dotsize": 12,
        "alphavalue": 0.7,
        "colormap": "rainbow",
        "TrainingFraction": training_fractions,
        "iteration": iteration,
        "default_net_type": "resnet_50",
        "default_augmenter": "default",
        "snapshotindex": -1,
        "detector_snapshotindex": -1,
        "batch_size": 8,
        "detector_batch_size": 1,
        "cropping": False,
        "x1": 0,
        "x2": 640,
        "y1": 277,
        "y2": 624,
        "corner2move2": [50, 50],
        "move2corner": True,
        "SuperAnimalConversionTables": None,
    }


class DlcBackend:
    name = "dlc"
    display_name = "DeepLabCut"
    adapter_version = "1"
    framework_target = "deeplabcut>=3.0,<4 (PyTorch engine)"
    conversion = "identity: DLC puts pixel centers at integers, like SkellyClicker"
    capabilities = Capabilities(
        task=["keypoints"],
        multi_view=False,
        supports_visibility="none",  # occluded keeps its point, absent is empty
        live_inference=True,
        min_labeled_frames=20,
        uses_unlabeled_video=False,
        resumable_training=True,
        fine_tune_from_checkpoint=True,
    )

    def to_framework(self, x: float, y: float, width: int, height: int) -> tuple[float, float]:
        return x, y

    def to_canonical(self, x: float, y: float, width: int, height: int) -> tuple[float, float]:
        return x, y

    # -- export -------------------------------------------------------------------

    @staticmethod
    def folder_names(snapshot: DatasetSnapshot) -> dict[str, str]:
        """video_id → labeled-data folder name (unique, stable for a snapshot)."""
        names: dict[str, str] = {}
        used: set[str] = set()
        for vid in sorted(snapshot.videos, key=lambda v: (snapshot.videos[v].group_name, v)):
            v = snapshot.videos[vid]
            base = f"{_slug(v.group_name)}_{_slug(Path(v.path).stem)}"
            name, n = base, 2
            while name.lower() in used:
                name, n = f"{base}_{n}", n + 1
            used.add(name.lower())
            names[vid] = name
        return names

    def export(
        self,
        snapshot: DatasetSnapshot,
        out_dir: Path,
        images: list[ExportedImage],
        options: ExportOptions,
    ) -> tuple[list[Placed], list[str]]:
        scorer = _slug(options.scorer)
        folders = self.folder_names(snapshot)
        keypoints = [snapshot.skeleton.by_id(k) for k in snapshot.keypoint_ids]
        names, edges = bodyparts_of(snapshot.skeleton, snapshot.keypoint_ids)

        video_sets: dict[str, dict[str, str]] = {}
        notes: list[str] = []
        used_videos = {img.item.video_id for img in images}
        for vid in sorted(used_videos, key=lambda v: folders[v]):
            v = snapshot.videos[vid]
            link = out_dir / "videos" / f"{folders[vid]}{Path(v.path).suffix}"
            link.parent.mkdir(parents=True, exist_ok=True)
            try:
                link.symlink_to(v.path)
            except OSError:
                notes.append(f"Could not link {v.path} into videos/ (DLC only needs its name).")
            video_sets[str(link)] = {"crop": f"0, {v.width}, 0, {v.height}"}

        placed: list[Placed] = []
        rows: dict[str, list[tuple[tuple[str, str, str], list[float]]]] = {}
        for img in sorted(images, key=lambda i: (folders[i.item.video_id], i.item.frame_index)):
            item = img.item
            v = snapshot.videos[item.video_id]
            folder = folders[item.video_id]
            width = max(1, math.ceil(math.log10(max(v.frame_count, 2))))  # DLC's own naming
            image_name = f"img{item.frame_index:0{width}d}.png"
            rel = f"labeled-data/{folder}/{image_name}"
            place_image(img.source, out_dir / rel)
            placed.append(Placed(item, rel))
            by_kp = {o.keypoint_id: o for o in item.observations}
            values: list[float] = []
            for kp in keypoints:
                o = by_kp.get(kp.keypoint_id)
                if o is None or o.visibility == "absent" or o.x is None or o.y is None:
                    values += [np.nan, np.nan]
                else:
                    values += list(self.to_framework(o.x, o.y, v.width, v.height))
            rows.setdefault(folder, []).append((("labeled-data", folder, image_name), values))

        columns = pd.MultiIndex.from_tuples(
            [(scorer, n, c) for n in names for c in ("x", "y")],
            names=["scorer", "bodyparts", "coords"],
        )
        for folder, entries in rows.items():
            # A first data row with no placed point is taken for a row of index names by
            # pandas' read_csv with three header rows, which is how DLC reads CollectedData
            # (convertcsv2h5 then rewrites the CSV without it): put a frame with a placed point
            # first. Rows are found by path, not position, so the order is otherwise free.
            first = next((i for i, e in enumerate(entries) if np.isfinite(e[1]).any()), 0)
            entries = [entries[first], *entries[:first], *entries[first + 1 :]]
            index = pd.MultiIndex.from_tuples([e[0] for e in entries])
            df = pd.DataFrame([e[1] for e in entries], index=index, columns=columns)
            df.to_csv(out_dir / "labeled-data" / folder / f"CollectedData_{scorer}.csv")

        splits: dict[str, list[str]] = {"train": [], "test": [], "val": []}
        for p in placed:
            splits[p.item.split].append(p.path)
        (out_dir / SPLIT_FILE).write_text(json.dumps(splits, indent=1) + "\n")
        if splits["val"]:
            notes.append(
                "DLC has no validation split: val images are listed separately in "
                f"{SPLIT_FILE} and are not used for training."
            )
        notes.append(f"CollectedData_{scorer}.h5 is written by the DLC worker before training.")

        n_train, n_test = len(splits["train"]), len(splits["test"])
        fraction = round(n_train / (n_train + n_test), 2) if n_train + n_test else 1.0
        task = _slug(options.task or snapshot.name)
        config = dlc_config(
            task=task,
            scorer=scorer,
            date=snapshot.created_at.strftime("%b%d"),
            project_path=str(out_dir),
            video_sets=video_sets,
            bodyparts=names,
            skeleton=edges,
            training_fractions=[fraction],
        )
        (out_dir / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
        for sub in ("training-datasets", "dlc-models-pytorch"):
            (out_dir / sub).mkdir(exist_ok=True)
        return placed, notes

    # -- read back ----------------------------------------------------------------

    def declared_keypoints(self, export_dir: Path) -> list[str]:
        """The keypoint names the framework is told about, in order (config.yaml bodyparts)."""
        return list(yaml.safe_load((export_dir / "config.yaml").read_text())["bodyparts"])

    def read_back(self, export_dir: Path) -> Iterator[ReviewItem]:
        """Parse CollectedData CSVs as DLC does (three header rows, three index columns), and
        the bodyparts list from config.yaml. Independent of the export code path."""
        config = yaml.safe_load((export_dir / "config.yaml").read_text())
        split_of: dict[str, str] = {}
        split_path = export_dir / SPLIT_FILE
        if split_path.exists():
            for split, paths in json.loads(split_path.read_text()).items():
                split_of.update(dict.fromkeys(paths, split))
        source_of: dict[str, str] = {}
        manifest_path = export_dir / MANIFEST_FILE
        if manifest_path.exists():
            for it in json.loads(manifest_path.read_text())["items"]:
                source_of[it["path"]] = f"{it['video_id']}:{it['frame_index']}"
        for video in config["video_sets"]:
            folder = export_dir / "labeled-data" / Path(video).stem
            for csv in sorted(folder.glob("CollectedData_*.csv")):
                df = pd.read_csv(csv, header=[0, 1, 2], index_col=[0, 1, 2])
                parts = list(dict.fromkeys(df.columns.get_level_values("bodyparts")))
                for idx, row in df.iterrows():
                    rel = "/".join(str(p) for p in idx)
                    points = []
                    for bp in parts:
                        x = row.xs((bp, "x"), level=("bodyparts", "coords")).iloc[0]
                        y = row.xs((bp, "y"), level=("bodyparts", "coords")).iloc[0]
                        placed = bool(np.isfinite(x) and np.isfinite(y))
                        points.append(
                            ReviewPoint(
                                name=bp,
                                x=float(x) if placed else None,
                                y=float(y) if placed else None,
                                visible=placed,
                            )
                        )
                    yield ReviewItem(
                        image_path=rel,
                        split=split_of.get(rel),  # type: ignore[arg-type]
                        points=points,
                        source=source_of.get(rel),
                    )
