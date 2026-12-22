"""SnapshotSelection → candidate items (09 §Dataset snapshots).

Only groups and videos marked "include in datasets" (and not removed) are considered, before
any other rule. A frame is a candidate when its status is selected and, after filtering
origins and keypoints, it still has at least one observation.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from skellyclicker.core.models import GroupFile
from skellyclicker.core.project import Project
from skellyclicker.datasets.models import ItemObservation, SnapshotSelection, SnapshotVideo


@dataclass
class Candidate:
    video_id: str
    group_id: str
    frame_index: int
    moment: str
    observations: list[ItemObservation] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.video_id}:{self.frame_index}"


def selected_groups(project: Project, selection: SnapshotSelection) -> list[GroupFile]:
    out = []
    for gf in project.active_groups():
        g = gf.group
        if not g.include_in_datasets:
            continue
        if selection.group_ids is not None and g.group_id not in selection.group_ids:
            continue
        if selection.tags_include and not set(selection.tags_include) & set(g.tags):
            continue
        if set(selection.tags_exclude) & set(g.tags):
            continue
        out.append(gf)
    return out


def moment_of(gf: GroupFile, video_id: str, frame_index: int, unit: str) -> str:
    """Views of one instant share a moment: a synchronized group's shared index."""
    if unit == "moment" and gf.group.kind == "synchronized":
        offset = gf.group.sync.offsets.get(video_id, 0) if gf.group.sync else 0
        return f"{gf.group.group_id}@{frame_index - offset}"
    return f"{video_id}:{frame_index}"


def keypoint_ids(project: Project, selection: SnapshotSelection) -> list[str]:
    active = [k.keypoint_id for k in project.skeleton.active]
    if selection.keypoints is None:
        return active
    unknown = set(selection.keypoints) - set(active)
    if unknown:
        raise ValueError(f"not active keypoints: {sorted(unknown)}")
    return [k for k in active if k in selection.keypoints]


def select(
    project: Project, selection: SnapshotSelection, unit: str
) -> tuple[list[Candidate], dict[str, SnapshotVideo]]:
    store = project.store
    assert store is not None
    ordered = keypoint_ids(project, selection)
    kps = set(ordered)
    order = {k: i for i, k in enumerate(ordered)}
    statuses = set(selection.frame_status)
    origins = set(selection.origins)
    candidates: list[Candidate] = []
    videos: dict[str, SnapshotVideo] = {}
    for gf in selected_groups(project, selection):
        gid = gf.group.group_id
        included = {v.video_id: v for v in gf.active_videos() if gf.video_included(v.video_id)}
        by_frame: dict[tuple[str, int], list[ItemObservation]] = {}
        for (vid, frame, kp), row in store.rows(gid, "labels").items():
            if vid in included and kp in kps and row["origin"] in origins:
                by_frame.setdefault((vid, frame), []).append(
                    ItemObservation(
                        keypoint_id=kp,
                        x=row["x"],
                        y=row["y"],
                        visibility=row["visibility"],
                        origin=row["origin"],
                    )
                )
        per_video: dict[str, list[Candidate]] = {}
        for (vid, frame), row in store.rows(gid, "frames").items():
            if vid not in included or row["status"] not in statuses:
                continue
            obs = by_frame.get((vid, frame))
            if not obs:
                continue
            if selection.include_absent_as == "skip_frame" and any(
                o.visibility == "absent" for o in obs
            ):
                continue
            obs = sorted(obs, key=lambda o: order[o.keypoint_id])
            per_video.setdefault(vid, []).append(
                Candidate(vid, gid, frame, moment_of(gf, vid, frame, unit), obs)
            )
        for vid, items in per_video.items():
            items.sort(key=lambda c: c.frame_index)
            if selection.max_frames_per_video and len(items) > selection.max_frames_per_video:
                items = _evenly(items, selection.max_frames_per_video)
            candidates += items
            v = included[vid]
            videos[vid] = SnapshotVideo(
                video_id=vid,
                group_id=gid,
                group_name=gf.group.name,
                camera_id=v.camera_id,
                path=v.path,
                width=v.width,
                height=v.height,
                frame_count=v.frame_count,
            )
    candidates.sort(key=lambda c: (c.group_id, c.video_id, c.frame_index))
    return candidates, videos


def _evenly(items: list[Candidate], n: int) -> list[Candidate]:
    """``n`` items spread evenly over the list (deterministic)."""
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]
