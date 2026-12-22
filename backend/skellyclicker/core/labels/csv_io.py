"""Read and write label CSV files.

Rules (docs/rewrite/components/01 §Storage): floats use Python ``repr`` (exact round
trip), empty cells are None, rows are sorted by video, frame and keypoint order so
diffs stay small, and loading then writing a file gives identical bytes.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.labels.tables import Key, TableSpec, WriteContext

Row = dict[str, Any]  # value columns + "updated_at"


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return repr(value)
    return str(value)


def sort_key(spec: TableSpec, key: Key, ctx: WriteContext) -> tuple:
    k = spec.key_dict(key)
    if spec.name == "labels":
        return (
            k["video_id"],
            k["frame_index"],
            ctx.keypoint_position(k["keypoint_id"]),
            k["keypoint_id"],
        )
    return key


def render_csv(spec: TableSpec, rows: dict[Key, Row], ctx: WriteContext) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(spec.columns)
    for key in sorted(rows, key=lambda k: sort_key(spec, k, ctx)):
        row = rows[key]
        full = {**spec.key_dict(key), **row}
        if "camera_id" in spec.display:
            full["camera_id"] = ctx.camera_id(full["video_id"])
        if "keypoint_name" in spec.display:
            full["keypoint_name"] = ctx.keypoint_name(full["keypoint_id"])
        writer.writerow([_cell(full.get(c)) for c in spec.columns])
    return buf.getvalue()


def write_table(path: Path, spec: TableSpec, rows: dict[Key, Row], ctx: WriteContext) -> None:
    atomic_write_text(path, render_csv(spec, rows, ctx))


def read_table(path: Path, spec: TableSpec) -> dict[Key, Row]:
    if not path.exists():
        return {}
    rows: dict[Key, Row] = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = set(spec.key) | set(spec.values)
        missing -= set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path}: missing columns {sorted(missing)}")
        for line in reader:
            key = spec.key_of(line)
            if key in rows:
                raise ValueError(f"{path}: duplicate row for {spec.key_dict(key)}")
            row = spec.normalize_values({c: line.get(c) for c in spec.values})
            row["updated_at"] = line.get("updated_at") or None
            rows[key] = row
    return rows
