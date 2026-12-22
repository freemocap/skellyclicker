"""Create, store and load dataset snapshots (09 §Dataset snapshots).

A snapshot is ``datasets/<snapshot_id>/snapshot.json`` and never changes after creation.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.project import Project
from skellyclicker.core.readable_ids import allocate, slug
from skellyclicker.datasets.checks import reprojection_checks, snapshot_checks
from skellyclicker.datasets.models import (
    SPLITS,
    DatasetSnapshot,
    SnapshotItem,
    SnapshotSelection,
    SnapshotStats,
    SplitCount,
    SplitSpec,
)
from skellyclicker.datasets.selection import keypoint_ids, select
from skellyclicker.datasets.splits import assign_splits
from skellyclicker.video.indexer import read_index

DATASETS_DIR = "datasets"
SNAPSHOT_FILE = "snapshot.json"


def snapshot_dir(project: Project, snapshot_id: str) -> Path:
    if not snapshot_id or "/" in snapshot_id or "\\" in snapshot_id or snapshot_id.startswith("."):
        raise KeyError(snapshot_id)
    return project.root / DATASETS_DIR / snapshot_id


def load_snapshot(project: Project, snapshot_id: str) -> DatasetSnapshot:
    path = snapshot_dir(project, snapshot_id) / SNAPSHOT_FILE
    if not path.exists():
        raise KeyError(snapshot_id)
    return DatasetSnapshot.model_validate_json(path.read_text())


def list_snapshots(project: Project) -> list[DatasetSnapshot]:
    root = project.root / DATASETS_DIR
    found = [
        DatasetSnapshot.model_validate_json(p.read_text())
        for p in sorted(root.glob(f"*/{SNAPSHOT_FILE}"))
    ]
    return sorted(found, key=lambda s: s.created_at, reverse=True)


def _dhashes(project: Project, video_ids: set[str]) -> dict[str, object]:
    out = {}
    for vid in video_ids:
        try:
            stored = read_index(project.index_path(vid))
        except (OSError, ValueError):
            continue
        if stored.dhash is not None:
            out[vid] = stored.dhash
    return out


def stats_of(items: list[SnapshotItem]) -> SnapshotStats:
    by_split = {s: SplitCount() for s in SPLITS}
    moments: dict[str, set[str]] = defaultdict(set)
    by_group: dict[str, dict[str, int]] = {s: {} for s in SPLITS}
    by_video: dict[str, int] = {}
    for item in items:
        c = by_split[item.split]
        c.items += 1
        moments[item.split].add(item.moment)
        for o in item.observations:
            if o.visibility != "absent":
                c.visible_by_keypoint[o.keypoint_id] = (
                    c.visible_by_keypoint.get(o.keypoint_id, 0) + 1
                )
        by_group[item.split][item.group_id] = by_group[item.split].get(item.group_id, 0) + 1
        by_video[item.video_id] = by_video.get(item.video_id, 0) + 1
    for split, c in by_split.items():
        c.moments = len(moments[split])
    return SnapshotStats(
        items=len(items), by_split=by_split, by_split_and_group=by_group, by_video=by_video
    )


def build_snapshot(
    project: Project,
    name: str,
    selection: SnapshotSelection,
    split: SplitSpec,
    parent: DatasetSnapshot | None = None,
) -> DatasetSnapshot:
    """A new snapshot of the project's current labels (not saved; see :func:`save_snapshot`)."""
    candidates, videos = select(project, selection, split.unit)
    assigned = assign_splits(
        project, candidates, split, {i.key: i.split for i in parent.items} if parent else None
    )
    hashes = _dhashes(project, set(videos))
    items = []
    for c in candidates:
        dh = hashes.get(c.video_id)
        items.append(
            SnapshotItem(
                video_id=c.video_id,
                group_id=c.group_id,
                frame_index=c.frame_index,
                moment=c.moment,
                split=assigned[c.key],
                frame_dhash=int(dh[c.frame_index])
                if dh is not None and c.frame_index < len(dh)
                else None,
                observations=c.observations,
            )
        )
    snapshot = DatasetSnapshot(
        name=name.strip() or "Snapshot",
        selection=selection,
        split=split,
        skeleton=project.skeleton.model_copy(deep=True),
        keypoint_ids=keypoint_ids(project, selection),
        videos=videos,
        items=items,
        stats=stats_of(items),
        checks=[],
        parent_snapshot_id=parent.snapshot_id if parent else None,
    )
    snapshot.checks = snapshot_checks(snapshot) + reprojection_checks(project, snapshot)
    return snapshot


def save_snapshot(project: Project, snapshot: DatasetSnapshot) -> Path:
    """Save a new snapshot. Without an id it gets the next ``<project>_dataset_<n>``."""
    if not snapshot.snapshot_id:
        snapshot.snapshot_id = allocate(
            project.root / DATASETS_DIR, f"{slug(project.file.name)}_dataset"
        )
    folder = snapshot_dir(project, snapshot.snapshot_id)
    if (folder / SNAPSHOT_FILE).exists():
        raise FileExistsError(f"snapshot {snapshot.snapshot_id} exists and never changes")
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_text(folder / SNAPSHOT_FILE, snapshot.model_dump_json(indent=1))
    return folder


def stale_items(project: Project, snapshot: DatasetSnapshot) -> list[str]:
    """Items whose labels changed in the project since the snapshot (09 ``stale_labels``)."""
    store = project.store
    assert store is not None
    keep = set(snapshot.keypoint_ids)
    out = []
    for item in snapshot.items:
        if item.group_id not in project.groups:
            out.append(item.key)
            continue
        now = {
            k[2]: (r["x"], r["y"], r["visibility"])
            for k, r in store.frame_rows(
                item.group_id, "labels", item.video_id, item.frame_index
            ).items()
            if k[2] in keep and r["origin"] in snapshot.selection.origins
        }
        then = {o.keypoint_id: (o.x, o.y, o.visibility) for o in item.observations}
        if now != then:
            out.append(item.key)
    return out
