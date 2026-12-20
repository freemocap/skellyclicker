"""Label table definitions: key columns, value columns, CSV column order and types."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

TableName = Literal["labels", "frames", "boxes", "queue"]
ColumnType = Literal["str", "int", "float"]

Key = tuple[Any, ...]
Values = dict[str, Any]  # value columns only (no key columns, no updated_at)


@dataclass(frozen=True)
class TableSpec:
    name: TableName
    filename: str
    key: tuple[str, ...]
    values: tuple[str, ...]
    # CSV column order, including key, value, display-only and updated_at columns.
    columns: tuple[str, ...]
    # Written for readability, ignored on read (derived from the project at write time).
    display: tuple[str, ...]
    types: dict[str, ColumnType]

    def key_of(self, key: dict[str, Any]) -> Key:
        try:
            return tuple(_coerce(self.types[c], key[c]) for c in self.key)
        except KeyError as e:
            raise ValueError(f"{self.name}: key is missing column {e}") from None

    def key_dict(self, key: Key) -> dict[str, Any]:
        return dict(zip(self.key, key, strict=True))

    def normalize_values(self, values: dict[str, Any]) -> Values:
        """Exactly the value columns, typed, with empty strings stored as None."""
        unknown = set(values) - set(self.values)
        if unknown:
            raise ValueError(f"{self.name}: unknown value columns {sorted(unknown)}")
        return {c: _coerce(self.types[c], values.get(c)) for c in self.values}


def _coerce(kind: ColumnType, value: Any) -> Any:
    if value is None or value == "":
        return None
    if kind == "int":
        if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
            raise ValueError(f"expected an integer, got {value!r}")
        return int(value)
    if kind == "float":
        f = float(value)
        if not math.isfinite(f):
            raise ValueError(f"coordinates must be finite, got {value!r}")
        return f
    return str(value)


_S, _I, _F = "str", "int", "float"

LABELS = TableSpec(
    name="labels",
    filename="labels.csv",
    key=("video_id", "frame_index", "keypoint_id"),
    values=("x", "y", "visibility", "origin", "source_ref"),
    columns=(
        "video_id", "camera_id", "frame_index", "keypoint_id", "keypoint_name",
        "x", "y", "visibility", "origin", "source_ref", "updated_at",
    ),
    display=("camera_id", "keypoint_name"),
    types={
        "video_id": _S, "frame_index": _I, "keypoint_id": _S, "x": _F, "y": _F,
        "visibility": _S, "origin": _S, "source_ref": _S, "updated_at": _S,
    },
)  # fmt: skip

FRAMES = TableSpec(
    name="frames",
    filename="frames.csv",
    key=("video_id", "frame_index"),
    values=("status", "complete_policy_hash", "note"),
    columns=(
        "video_id", "camera_id", "frame_index", "status", "complete_policy_hash", "note", "updated_at",
    ),
    display=("camera_id",),
    types={
        "video_id": _S, "frame_index": _I, "status": _S, "complete_policy_hash": _S,
        "note": _S, "updated_at": _S,
    },
)  # fmt: skip

BOXES = TableSpec(
    name="boxes",
    filename="boxes.csv",
    key=("video_id", "frame_index", "box_id"),
    values=("class_name", "x_min", "y_min", "x_max", "y_max", "origin", "source_ref"),
    columns=(
        "video_id", "camera_id", "frame_index", "box_id", "class_name",
        "x_min", "y_min", "x_max", "y_max", "origin", "source_ref", "updated_at",
    ),
    display=("camera_id",),
    types={
        "video_id": _S, "frame_index": _I, "box_id": _S, "class_name": _S, "x_min": _F,
        "y_min": _F, "x_max": _F, "y_max": _F, "origin": _S, "source_ref": _S, "updated_at": _S,
    },
)  # fmt: skip

QUEUE = TableSpec(
    name="queue",
    filename="queue.csv",
    key=("video_id", "frame_index"),
    values=("source", "priority"),
    columns=("video_id", "camera_id", "frame_index", "source", "priority", "updated_at"),
    display=("camera_id",),
    types={"video_id": _S, "frame_index": _I, "source": _S, "priority": _F, "updated_at": _S},
)

TABLES: dict[TableName, TableSpec] = {t.name: t for t in (LABELS, FRAMES, BOXES, QUEUE)}


@dataclass
class WriteContext:
    """Project facts needed to write display columns and to sort rows."""

    camera_id: Callable[[str], str | None]  # video_id → camera_id
    keypoint_name: Callable[[str], str | None]  # keypoint_id → name
    keypoint_position: Callable[[str], int]  # keypoint_id → sort position
