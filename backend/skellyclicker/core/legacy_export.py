"""Write a group's labels in the original app's wide CSV format (01 §Storage, "Legacy export").

``labels_export/<group name>.csv``: ``video, frame, {name}_x, {name}_y`` for the active
keypoints in export order, one row per labeled (video, frame), videos by file name in sorted
order like the original app. Absent points and frames without coordinates are empty cells.
Write-only: existing scripts read it, the app never does. Only frames with at least one point
are written (the original app wrote every frame of every video).
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.project import Project

EXPORT_DIR = "labels_export"


def legacy_csv_text(project: Project, group_id: str) -> str:
    store = project.store
    assert store is not None
    gf = project.groups[group_id]
    keypoints = project.skeleton.active
    names = {v.video_id: Path(v.path).name for v in gf.active_videos()}
    rows: dict[tuple[str, int], dict[str, tuple[float, float]]] = {}
    for (vid, frame, kp), row in store.rows(group_id, "labels").items():
        if vid in names and row.get("x") is not None and row.get("y") is not None:
            rows.setdefault((names[vid], frame), {})[kp] = (row["x"], row["y"])
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        ["video", "frame", *[f"{k.name}_{axis}" for k in keypoints for axis in ("x", "y")]]
    )
    for (video, frame), points in sorted(rows.items()):
        cells: list[str] = []
        for k in keypoints:
            xy = points.get(k.keypoint_id)
            cells += [repr(xy[0]), repr(xy[1])] if xy else ["", ""]
        if any(cells):
            writer.writerow([video, frame, *cells])
    return out.getvalue()


def export_path(project: Project, group_id: str) -> Path:
    name = re.sub(r"[^\w.-]+", "_", project.groups[group_id].group.name).strip("._") or group_id
    return project.root / EXPORT_DIR / f"{name}.csv"


def write_legacy_export(project: Project, group_id: str) -> Path:
    path = export_path(project, group_id)
    path.parent.mkdir(exist_ok=True)
    atomic_write_text(path, legacy_csv_text(project, group_id))
    return path
