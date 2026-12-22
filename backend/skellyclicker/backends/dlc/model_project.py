"""Models: named DeepLabCut projects in ``models/``, each developed on its own.

    models/<model_id>/                    a normal DLC project (open it in DLC's GUI, napari, ...)
      config.yaml                         iteration = the run being prepared or trained
      labeled-data/, videos/              the newest staged snapshot's labels (images add up)
      training-datasets/iteration-N/      DLC's frozen copy of each iteration's labels
      dlc-models-pytorch/iteration-N/...shuffleM/
      skellyclicker_model.json            name, keypoints, snapshot ↔ iteration, run ↔ shuffle

Within a model: **snapshot = iteration** (a new snapshot gets the next iteration; training one
again reuses its iteration) and **run = shuffle** (another architecture or other settings on the
same data). A project can have several models, also with the same keypoints, for separate
lines of development. A model's keypoints (names, order) and skeleton are fixed when it is
created: DLC can't change bodyparts under existing iterations.

Staging a snapshot rewrites ``labeled-data/*/CollectedData_*`` and ``video_sets`` to that
snapshot. Earlier iterations are unaffected: ``create_training_dataset`` keeps its own copy of
each iteration's labels. Everything from staging to the end of training happens under
:meth:`DlcModelProject.lock`, because ``config.yaml``'s ``iteration`` and ``labeled-data`` are
shared.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from skellyclicker.backends.dlc.adapter import dlc_config
from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.models import utc_now
from skellyclicker.core.readable_ids import slug

MODELS_DIR = "models"
REGISTRY_FILE = "skellyclicker_model.json"
SPLIT_FILE = "skellyclicker_split.json"
_NOT_DLC = {"export_manifest.json", "checks.json", SPLIT_FILE, "skellyclicker_dlc_labels.json"}

_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
_locks_guard = threading.Lock()


class IterationEntry(BaseModel):
    iteration: int
    snapshot_id: str | None
    """The dataset snapshot staged as this iteration; None for an iteration of an imported
    DeepLabCut project (its labels are only in ``training-datasets/iteration-N/``)."""
    staged_at: datetime = Field(default_factory=utc_now)


class RunEntry(BaseModel):
    run_id: str
    iteration: int
    shuffle: int


class ModelRegistry(BaseModel):
    model_id: str  # the folder name
    name: str = ""  # display name, can change; empty: the model_id
    backend: str
    keypoints: list[str]
    edges: list[list[str]]
    created_at: datetime = Field(default_factory=utc_now)
    iterations: list[IterationEntry] = []
    runs: list[RunEntry] = []
    last_used_at: datetime | None = None
    imported_from: str | None = None
    """The DeepLabCut project this model was copied from (01 §Importers), if any."""


class ModelIncompatible(ValueError):
    """A snapshot's keypoints or skeleton differ from the model's."""


class DlcModelProject:
    def __init__(self, path: Path, registry: ModelRegistry) -> None:
        self.path = path
        self.registry = registry

    # -- finding / creating --------------------------------------------------------------------

    @staticmethod
    def list(project_root: Path) -> list[DlcModelProject]:
        root = project_root / MODELS_DIR
        if not root.exists():
            return []
        found = []
        for folder in sorted(root.iterdir()):
            registry = _read_registry(folder)
            if registry is not None:
                found.append(DlcModelProject(folder, registry))
        return found

    @staticmethod
    def open(project_root: Path, model_id: str) -> DlcModelProject:
        if not model_id or "/" in model_id or "\\" in model_id or model_id.startswith("."):
            raise KeyError(f"model {model_id}")
        folder = project_root / MODELS_DIR / model_id
        registry = _read_registry(folder)
        if registry is None:
            raise KeyError(f"model {model_id}")
        return DlcModelProject(folder, registry)

    @staticmethod
    def create(
        project_root: Path,
        *,
        name: str,
        backend: str,
        keypoints: list[str],
        edges: list[list[str]],
    ) -> DlcModelProject:
        """A new, empty model. Its folder is the name as a slug (numbered if taken)."""
        if not keypoints:
            raise ValueError("a model needs at least one keypoint")
        root = project_root / MODELS_DIR
        root.mkdir(parents=True, exist_ok=True)
        base = slug(name)
        with _locks_guard:
            model_id, n = base, 1
            while True:
                try:
                    (root / model_id).mkdir()
                    break
                except FileExistsError:
                    n += 1
                    model_id = f"{base}_{n}"
        folder = root / model_id
        registry = ModelRegistry(
            model_id=model_id,
            name=name.strip() or model_id,
            backend=backend,
            keypoints=keypoints,
            edges=[list(e) for e in edges],
        )
        for sub in ("labeled-data", "videos", "training-datasets", "dlc-models-pytorch"):
            (folder / sub).mkdir()
        model = DlcModelProject(folder, registry)
        model._write_config(
            dlc_config(
                task=model_id,
                scorer="human",
                date=datetime.now().strftime("%b%d"),
                project_path=str(folder.resolve()),
                video_sets={},
                bodyparts=keypoints,
                skeleton=[list(e) for e in edges],
                training_fractions=[],
            )
        )
        model.save()
        return model

    @staticmethod
    def default_for(
        project_root: Path, project_name: str, backend: str, keypoints: list[str], edges: list
    ) -> DlcModelProject:
        """The model a run goes into when none is named: the most recently used compatible
        model of this backend, else a new ``<project>_<backend>``."""
        candidates = [
            m
            for m in DlcModelProject.list(project_root)
            if m.registry.backend == backend and not m.incompatibility(keypoints, edges)
        ]
        if candidates:
            return max(
                candidates,
                key=lambda m: m.registry.last_used_at or m.registry.created_at,
            )
        return DlcModelProject.create(
            project_root,
            name=f"{slug(project_name)}_{backend}",
            backend=backend,
            keypoints=keypoints,
            edges=edges,
        )

    def incompatibility(self, keypoints: list[str], edges: list) -> str | None:
        """Why a snapshot with these keypoints and edges can't train in this model (or None)."""
        if keypoints != self.registry.keypoints:
            return (
                f"The model {self.registry.name} has keypoints {', '.join(self.registry.keypoints)}; "
                f"the snapshot has {', '.join(keypoints)}. Train it in a new model."
            )
        if sorted(map(list, edges)) != sorted(map(list, self.registry.edges)):
            return (
                f"The model {self.registry.name} has a different skeleton than the snapshot. "
                "Train it in a new model."
            )
        return None

    def rename(self, name: str) -> None:
        self.registry.name = name.strip() or self.registry.model_id
        self.save()

    # -- state ---------------------------------------------------------------------------------

    @property
    def lock(self) -> threading.Lock:
        with _locks_guard:
            return _locks[str(self.path.resolve())]

    def save(self) -> None:
        atomic_write_text(self.path / REGISTRY_FILE, self.registry.model_dump_json(indent=2))

    def config(self) -> dict:
        return yaml.safe_load((self.path / "config.yaml").read_text(encoding="utf-8"))

    def _write_config(self, config: dict) -> None:
        atomic_write_text(self.path / "config.yaml", yaml.safe_dump(config, sort_keys=False))

    def iteration_of(self, snapshot_id: str) -> int | None:
        for entry in self.registry.iterations:
            if entry.snapshot_id == snapshot_id:
                return entry.iteration
        return None

    def run_entry(self, run_id: str) -> RunEntry | None:
        return next((r for r in self.registry.runs if r.run_id == run_id), None)

    # -- staging (call with self.lock held) ----------------------------------------------------

    def stage(self, snapshot_id: str, export: Path, run_id: str) -> RunEntry:
        """Put the snapshot's labels in the project as its iteration (the next one if new),
        give the run the next shuffle in it, and set ``config.yaml``'s iteration."""
        export = export.resolve()
        export_config = yaml.safe_load((export / "config.yaml").read_text(encoding="utf-8"))
        problem = self.incompatibility(
            list(export_config["bodyparts"]), export_config.get("skeleton") or []
        )
        if problem:
            raise ModelIncompatible(problem)
        iteration = self.iteration_of(snapshot_id)
        if iteration is None:
            iteration = max((e.iteration for e in self.registry.iterations), default=-1) + 1
            self.registry.iterations.append(
                IterationEntry(iteration=iteration, snapshot_id=snapshot_id)
            )
        shuffle = 1 + max(
            (r.shuffle for r in self.registry.runs if r.iteration == iteration), default=0
        )
        entry = RunEntry(run_id=run_id, iteration=iteration, shuffle=shuffle)
        self.registry.runs.append(entry)
        self.registry.last_used_at = utc_now()
        video_sets = {}
        for key, value in export_config["video_sets"].items():
            source = Path(key)
            link = self.path / "videos" / source.name
            if link.is_symlink() or link.exists():
                link.unlink()
            target = os.readlink(source) if source.is_symlink() else str(source)
            os.symlink(target, link)
            video_sets[str(link)] = value
        for folder in sorted((export / "labeled-data").iterdir()):
            dest = self.path / "labeled-data" / folder.name
            dest.mkdir(parents=True, exist_ok=True)
            for old in dest.glob("CollectedData_*"):
                old.unlink()  # the .h5 is rebuilt from the CSV by the worker
            for src in sorted(folder.iterdir()):
                target = dest / src.name
                if src.suffix.lower() == ".png":
                    if not target.exists():
                        try:
                            os.link(src, target)
                        except OSError:
                            shutil.copyfile(src, target)
                elif src.name not in _NOT_DLC:
                    shutil.copyfile(src, target)
        config = self.config()
        config["video_sets"] = video_sets
        config["iteration"] = iteration
        config["project_path"] = str(self.path.resolve())
        self._write_config(config)
        self.save()
        return entry

    def select(self, entry: RunEntry) -> None:
        """Point ``config.yaml`` at a run's iteration (for work on an earlier run)."""
        config = self.config()
        config["iteration"] = entry.iteration
        self._write_config(config)


def _read_registry(folder: Path) -> ModelRegistry | None:
    path = folder / REGISTRY_FILE
    if not path.exists():
        return None
    try:
        registry = ModelRegistry.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except ValueError:
        return None
    registry.name = registry.name or registry.model_id
    return registry
