"""Per-group, per-session append-only edit history (docs/rewrite/components/01 §History log).

File: ``groups/<group_id>/history/<session_id>.jsonl`` (or ``.jsonl.gz`` once compressed).
Line 1 is a header ``{"session_id", "author", "started_at", "app_version"}``. Every other
line is one changed key::

    {"seq": 812, "action_id": "...", "action": "place", "ts": "...", "n": 2,
     "table": "labels", "key": {...}, "before": {...} | null, "after": {...} | null}

``n`` is the number of lines in the action. All lines of an action are written with one
write + fsync; if the process dies mid-write the action is incomplete (fewer than ``n``
lines, or a torn last line) and readers drop it. It was never acknowledged.
Undo/redo/revert lines add ``undoes`` / ``redoes`` / ``reverts``.
Files are never modified after they are written.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from skellyclicker.core.atomic import append_line_fsync

ACTIONS = (
    "place", "move", "clear", "set_visibility", "set_status", "set_note", "boxes", "queue",
    "accept_predictions", "accept_projections", "import", "remove_video_data", "undo", "redo", "revert_session",
)  # fmt: skip

# Actions that undo skips: their effects are final (see 01 §Removing videos).
NOT_UNDOABLE = frozenset({"remove_video_data"})


@dataclass
class HistoryHeader:
    session_id: str
    author: str | None
    started_at: str
    app_version: str


@dataclass
class Action:
    """One complete user action in one group: lines in seq order."""

    action_id: str
    action: str
    session_id: str
    ts: str
    lines: list[dict[str, Any]]
    extra: dict[str, str] = field(default_factory=dict)  # undoes / redoes / reverts

    @property
    def first_seq(self) -> int:
        return self.lines[0]["seq"]

    @property
    def last_seq(self) -> int:
        return self.lines[-1]["seq"]


@dataclass
class HistoryFile:
    path: Path
    header: HistoryHeader
    actions: list[Action]
    max_seq: int  # including any incomplete trailing action (its seqs are used up)


def history_dir(group_dir: Path) -> Path:
    return group_dir / "history"


def session_file(group_dir: Path, session_id: str) -> Path:
    return history_dir(group_dir) / f"{session_id}.jsonl"


def _open_text(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return open(path, encoding="utf-8")


def _session_id_of(path: Path) -> str:
    name = path.name
    for suffix in (".jsonl.gz", ".jsonl"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    raise ValueError(f"not a history file: {path}")


def list_history_files(group_dir: Path) -> list[Path]:
    d = history_dir(group_dir)
    if not d.exists():
        return []
    return [
        p
        for p in d.iterdir()
        if p.name.endswith((".jsonl", ".jsonl.gz")) and not p.name.startswith(".")
    ]


def read_history_file(path: Path) -> HistoryFile:
    header: HistoryHeader | None = None
    raw: list[dict[str, Any]] = []
    with _open_text(path) as f:
        for text in f:
            if not text.endswith("\n"):
                break  # torn final line: never acknowledged
            try:
                obj = json.loads(text)
            except json.JSONDecodeError:
                break
            if header is None:
                header = HistoryHeader(**obj)
                continue
            raw.append(obj)
    if header is None:
        header = HistoryHeader(_session_id_of(path), None, "", "")
    actions: list[Action] = []
    by_id: dict[str, Action] = {}
    for line in raw:
        act = by_id.get(line["action_id"])
        if act is None:
            extra = {k: line[k] for k in ("undoes", "redoes", "reverts") if k in line}
            act = Action(
                line["action_id"], line["action"], header.session_id, line["ts"], [], extra
            )
            by_id[line["action_id"]] = act
            actions.append(act)
        act.lines.append(line)
    complete = [a for a in actions if len(a.lines) == a.lines[0]["n"]]
    max_seq = max((line["seq"] for line in raw), default=0)
    return HistoryFile(path, header, complete, max_seq)


def first_seq_of(path: Path) -> int | None:
    """seq of the first edit line (reads two lines), or None for a file with no edits."""
    with _open_text(path) as f:
        f.readline()
        second = f.readline()
    if not second.endswith("\n"):
        return None
    try:
        return json.loads(second)["seq"]
    except (json.JSONDecodeError, KeyError):
        return None


def files_in_seq_order(group_dir: Path) -> list[Path]:
    """History files ordered by their first seq (sessions never overlap, so this is edit order)."""
    keyed = []
    for p in list_history_files(group_dir):
        s = first_seq_of(p)
        if s is not None:
            keyed.append((s, p.name, p))
    return [p for _, _, p in sorted(keyed)]


def iter_actions(group_dir: Path, *, after_seq: int = 0) -> Iterator[Action]:
    """Complete actions with any line after ``after_seq``, in seq order."""
    files = files_in_seq_order(group_dir)
    # Skip whole files that end before after_seq: a file's edits all precede the next file's.
    starts = [first_seq_of(p) or 0 for p in files]
    for i, path in enumerate(files):
        next_start = starts[i + 1] if i + 1 < len(starts) else None
        if next_start is not None and next_start <= after_seq + 1:
            continue
        for action in read_history_file(path).actions:
            if action.last_seq > after_seq:
                yield action


def max_seq(group_dir: Path) -> int:
    files = files_in_seq_order(group_dir)
    if not files:
        return 0
    return read_history_file(files[-1]).max_seq


class HistoryWriter:
    """Appends actions to the current session's file for one group."""

    def __init__(self, group_dir: Path, header: HistoryHeader) -> None:
        self.path = session_file(group_dir, header.session_id)
        self.header = header

    def append(self, lines: list[dict[str, Any]]) -> None:
        if not lines:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            append_line_fsync(self.path, json.dumps(self.header.__dict__, ensure_ascii=False))
        text = "\n".join(
            json.dumps(line, ensure_ascii=False, separators=(",", ":")) for line in lines
        )
        append_line_fsync(self.path, text)
