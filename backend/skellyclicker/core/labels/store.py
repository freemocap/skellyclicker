"""LabelStore: the one interface for label I/O (docs/rewrite/components/01 §Storage).

Write path:

1. :meth:`LabelStore.apply` appends the action's lines to the group's history file for the
   current session (fsync) and only then changes the in-memory tables.
2. :meth:`LabelStore.flush` rewrites the group's CSVs atomically, then
   ``flush_state.json`` with the last seq they include. The caller decides when (about
   1 s after the last edit, on group switch, on close).
3. :meth:`LabelStore.load_group` reads the CSVs and replays every history line after
   ``flush_state``. Lines set absolute values, so replay is idempotent and a crash at any
   point loses nothing that was acknowledged.

Undo, redo and session revert are per group and work from the group's history alone.
The store is generic over tables and does not know labeling rules (see
:mod:`skellyclicker.core.labeling`). It keeps rows of ignored videos (they stay in the
CSVs); callers filter them out of queries.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from skellyclicker.core.atomic import atomic_write_json
from skellyclicker.core.ids import uuid7
from skellyclicker.core.labels import history as hist
from skellyclicker.core.labels.csv_io import Row, read_table, write_table
from skellyclicker.core.labels.tables import TABLES, Key, TableName, Values, WriteContext
from skellyclicker.core.models import iso_ms, utc_now

FLUSH_STATE = "flush_state.json"


@dataclass(frozen=True)
class Change:
    """Set one row to ``after`` (value columns), or delete it with ``after=None``."""

    table: TableName
    key: dict[str, Any]
    after: dict[str, Any] | None


@dataclass(frozen=True)
class SessionContext:
    session_id: str
    author: str | None
    started_at: str  # iso_ms
    app_version: str


@dataclass(frozen=True)
class ActionResult:
    action_id: str
    action: str
    lines: int
    changed: list[tuple[TableName, dict[str, Any]]]  # (table, key) of each line


class UndoNeedsConfirmation(Exception):
    """Undo would reach into an earlier session; call again with ``confirm=True``."""

    def __init__(self, session_id: str, author: str | None, started_at: str) -> None:
        super().__init__(
            f"undo reaches into session {session_id} ({author or 'no author'}, {started_at})"
        )
        self.session_id = session_id
        self.author = author
        self.started_at = started_at


@dataclass
class SessionSummary:
    session_id: str
    author: str | None
    started_at: str
    actions: int
    lines: int
    first_ts: str | None
    last_ts: str | None
    label: str = ""  # from sessions.jsonl, filled in by the project layer


@dataclass
class RevertItem:
    table: TableName
    key: dict[str, Any]
    original: Values | None  # before the session first touched the key
    session_value: Values | None  # what the session left
    current: Values | None
    changed_later_by: list[str] = field(default_factory=list)  # session ids

    @property
    def item_id(self) -> str:
        return f"{self.table}:{json.dumps(self.key, sort_keys=True)}"


@dataclass
class RevertReport:
    session_id: str
    clean: list[RevertItem]
    conflicts: list[RevertItem]
    unchanged: int  # keys the session left as it found them
    applied: ActionResult | None = None


@dataclass
class _GroupState:
    group_id: str
    dir: Path
    tables: dict[TableName, dict[Key, Row]]
    flushed_seq: int
    last_seq: int
    dirty: bool = False
    writer: hist.HistoryWriter | None = None
    # (video_id, frame_index) → keys of rows on that frame, per table
    by_frame: dict[TableName, dict[tuple[str, int], set[Key]]] = field(default_factory=dict)
    # Undo state; built from the full history on first use.
    history_loaded: bool = False
    actions: dict[str, hist.Action] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)  # action ids in seq order
    headers: dict[str, hist.HistoryHeader] = field(default_factory=dict)
    undo_stack: list[str] = field(default_factory=list)
    redo_stack: list[str] = field(default_factory=list)
    # action id → session that last applied its effect (made it, or redid it)
    applied_in: dict[str, str] = field(default_factory=dict)
    confirmed_earlier_sessions: bool = False


def _values(row: Row | None) -> Values | None:
    if row is None:
        return None
    return {k: v for k, v in row.items() if k != "updated_at"}


class LabelStore:
    def __init__(
        self,
        project_dir: Path,
        session: SessionContext,
        *,
        write_context: Callable[[str], WriteContext],
        known_videos: Callable[[str], set[str]],
    ) -> None:
        """
        ``write_context(group_id)`` gives display names and sort order for CSV writing.
        ``known_videos(group_id)`` gives the video ids in the group's ``group.json``
        (active and ignored); undo, redo and revert skip keys of other (deleted) videos.
        """
        self.project_dir = Path(project_dir)
        self._session = session
        self._write_context = write_context
        self._known_videos = known_videos
        self._groups: dict[str, _GroupState] = {}
        self._lock = threading.RLock()

    # -- sessions -----------------------------------------------------------------

    @property
    def session(self) -> SessionContext:
        return self._session

    def set_session(self, session: SessionContext) -> None:
        """Start writing to a new session (e.g. after an author change)."""
        with self._lock:
            self._session = session
            for gs in self._groups.values():
                gs.writer = None
                gs.confirmed_earlier_sessions = False

    # -- loading ------------------------------------------------------------------

    def group_dir(self, group_id: str) -> Path:
        return self.project_dir / "groups" / group_id

    def load_group(self, group_id: str) -> None:
        with self._lock:
            self._state(group_id)

    def is_loaded(self, group_id: str) -> bool:
        return group_id in self._groups

    def _state(self, group_id: str) -> _GroupState:
        gs = self._groups.get(group_id)
        if gs is not None:
            return gs
        gdir = self.group_dir(group_id)
        tables = {name: read_table(gdir / spec.filename, spec) for name, spec in TABLES.items()}
        state_path = gdir / FLUSH_STATE
        flushed = json.loads(state_path.read_text())["last_seq"] if state_path.exists() else 0
        gs = _GroupState(group_id, gdir, tables, flushed_seq=flushed, last_seq=flushed)
        for name, rows in tables.items():
            index = gs.by_frame.setdefault(name, {})
            for key in rows:
                index.setdefault((key[0], key[1]), set()).add(key)
        replayed = 0
        for action in hist.iter_actions(gdir, after_seq=flushed):
            for line in action.lines:
                if line["seq"] > flushed:
                    self._apply_line(gs, line)
                    replayed += 1
        gs.last_seq = max(flushed, hist.max_seq(gdir))
        gs.dirty = replayed > 0
        self._groups[group_id] = gs
        return gs

    @staticmethod
    def _apply_line(gs: _GroupState, line: dict[str, Any]) -> None:
        spec = TABLES[line["table"]]
        key = spec.key_of(line["key"])
        table = gs.tables[spec.name]
        frame = gs.by_frame.setdefault(spec.name, {})
        fkey = (key[0], key[1])  # every table's key starts with video_id, frame_index
        if line["after"] is None:
            table.pop(key, None)
            keys = frame.get(fkey)
            if keys is not None:
                keys.discard(key)
                if not keys:
                    del frame[fkey]
        else:
            table[key] = {**spec.normalize_values(line["after"]), "updated_at": line["ts"]}
            frame.setdefault(fkey, set()).add(key)

    # -- queries ------------------------------------------------------------------

    def rows(self, group_id: str, table: TableName) -> Mapping[Key, Row]:
        """Read-only view of a table (includes rows of ignored videos)."""
        with self._lock:
            return MappingProxyType(self._state(group_id).tables[table])

    def get(self, group_id: str, table: TableName, key: dict[str, Any]) -> Row | None:
        with self._lock:
            spec = TABLES[table]
            row = self._state(group_id).tables[table].get(spec.key_of(key))
            return dict(row) if row is not None else None

    def frame_rows(
        self, group_id: str, table: TableName, video_id: str, frame_index: int
    ) -> dict[Key, Row]:
        """Rows of one table on one frame (copies)."""
        with self._lock:
            gs = self._state(group_id)
            keys = gs.by_frame.get(table, {}).get((video_id, frame_index), set())
            return {k: dict(gs.tables[table][k]) for k in keys}

    def frames_with_rows(self, group_id: str, table: TableName) -> set[tuple[str, int]]:
        """(video_id, frame_index) pairs that have at least one row in ``table``."""
        with self._lock:
            return set(self._state(group_id).by_frame.get(table, {}))

    # -- writing ------------------------------------------------------------------

    def apply(
        self, group_id: str, action: str, changes: Iterable[Change], **extra: str
    ) -> ActionResult | None:
        """Apply one user action. Returns None if it changes nothing."""
        with self._lock:
            return self._apply(
                self._state(group_id), action, list(changes), extra, keep_noops=False
            )

    def _apply(
        self,
        gs: _GroupState,
        action: str,
        changes: list[Change],
        extra: dict[str, str],
        *,
        keep_noops: bool,
    ) -> ActionResult | None:
        if action not in hist.ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        # Merge repeated keys: first before, last after.
        merged: dict[tuple[TableName, Key], tuple[Values | None, Values | None]] = {}
        for ch in changes:
            spec = TABLES[ch.table]
            key = spec.key_of(ch.key)
            after = spec.normalize_values(ch.after) if ch.after is not None else None
            slot = (ch.table, key)
            before = merged[slot][0] if slot in merged else _values(gs.tables[ch.table].get(key))
            merged[slot] = (before, after)
        items = [(s, b, a) for s, (b, a) in merged.items() if keep_noops or b != a]
        if not items:
            return None

        action_id = uuid7()
        ts = iso_ms(utc_now())
        lines = []
        for i, ((table, key), before, after) in enumerate(items):
            line = {
                "seq": gs.last_seq + 1 + i,
                "action_id": action_id,
                "action": action,
                "ts": ts,
                "n": len(items),
                "table": table,
                "key": TABLES[table].key_dict(key),
                "before": before,
                "after": after,
            }
            line.update(extra)
            lines.append(line)

        if gs.writer is None:
            s = self._session
            gs.writer = hist.HistoryWriter(
                gs.dir, hist.HistoryHeader(s.session_id, s.author, s.started_at, s.app_version)
            )
        gs.writer.append(lines)  # durable before memory changes or the caller is answered
        gs.last_seq += len(lines)
        for line in lines:
            self._apply_line(gs, line)
        gs.dirty = True

        record = hist.Action(action_id, action, self._session.session_id, ts, lines, dict(extra))
        if gs.history_loaded:
            gs.headers.setdefault(self._session.session_id, gs.writer.header)
            self._track(gs, record)
        return ActionResult(
            action_id, action, len(lines), [(ln["table"], ln["key"]) for ln in lines]
        )

    # -- flushing -----------------------------------------------------------------

    def flush(self, group_id: str | None = None) -> None:
        with self._lock:
            targets = [self._groups[group_id]] if group_id else list(self._groups.values())
            for gs in targets:
                if gs.dirty:
                    self._flush(gs)

    def _flush(self, gs: _GroupState) -> None:
        ctx = self._write_context(gs.group_id)
        gs.dir.mkdir(parents=True, exist_ok=True)
        for name, spec in TABLES.items():
            path = gs.dir / spec.filename
            rows = gs.tables[name]
            if rows or path.exists():
                write_table(path, spec, rows, ctx)
        atomic_write_json(gs.dir / FLUSH_STATE, {"last_seq": gs.last_seq})
        gs.flushed_seq = gs.last_seq
        gs.dirty = False

    def is_dirty(self, group_id: str) -> bool:
        gs = self._groups.get(group_id)
        return bool(gs and gs.dirty)

    def unload(self, group_id: str) -> None:
        with self._lock:
            if group_id in self._groups:
                self.flush(group_id)
                del self._groups[group_id]

    def close(self) -> None:
        with self._lock:
            self.flush()
            self._groups.clear()

    # -- undo / redo --------------------------------------------------------------

    def _ensure_history(self, gs: _GroupState) -> None:
        if gs.history_loaded:
            return
        for path in hist.files_in_seq_order(gs.dir):
            f = hist.read_history_file(path)
            gs.headers[f.header.session_id] = f.header
            for action in f.actions:
                self._track(gs, action)
        gs.history_loaded = True

    def _track(self, gs: _GroupState, action: hist.Action) -> None:
        gs.actions[action.action_id] = action
        gs.order.append(action.action_id)
        if action.action == "undo":
            target = action.extra["undoes"]
            if target in gs.undo_stack:
                gs.undo_stack.remove(target)
            gs.redo_stack.append(target)
        elif action.action == "redo":
            target = action.extra["redoes"]
            if target in gs.redo_stack:
                gs.redo_stack.remove(target)
            gs.undo_stack.append(target)
            gs.applied_in[target] = action.session_id
        else:
            gs.redo_stack.clear()
            if action.action not in hist.NOT_UNDOABLE:
                gs.undo_stack.append(action.action_id)
                gs.applied_in[action.action_id] = action.session_id

    def _known_lines(self, gs: _GroupState, action: hist.Action) -> list[dict[str, Any]]:
        known = self._known_videos(gs.group_id)
        return [ln for ln in action.lines if ln["key"]["video_id"] in known]

    def _next_target(self, gs: _GroupState, stack: list[str]) -> hist.Action | None:
        while stack:
            action = gs.actions[stack[-1]]
            if self._known_lines(gs, action):
                return action
            stack.pop()  # only touches deleted videos: nothing to undo/redo
        return None

    def can_undo(self, group_id: str) -> bool:
        with self._lock:
            gs = self._state(group_id)
            self._ensure_history(gs)
            return self._next_target(gs, gs.undo_stack) is not None

    def can_redo(self, group_id: str) -> bool:
        with self._lock:
            gs = self._state(group_id)
            self._ensure_history(gs)
            return self._next_target(gs, gs.redo_stack) is not None

    def undo(self, group_id: str, *, confirm: bool = False) -> ActionResult | None:
        with self._lock:
            gs = self._state(group_id)
            self._ensure_history(gs)
            target = self._next_target(gs, gs.undo_stack)
            if target is None:
                return None
            applied_in = gs.applied_in.get(target.action_id, target.session_id)
            if applied_in != self._session.session_id and not gs.confirmed_earlier_sessions:
                if not confirm:
                    h = gs.headers.get(applied_in)
                    raise UndoNeedsConfirmation(
                        applied_in, h.author if h else None, h.started_at if h else ""
                    )
                gs.confirmed_earlier_sessions = True
            changes = [
                Change(ln["table"], ln["key"], ln["before"]) for ln in self._known_lines(gs, target)
            ]
            return self._apply(gs, "undo", changes, {"undoes": target.action_id}, keep_noops=True)

    def redo(self, group_id: str) -> ActionResult | None:
        with self._lock:
            gs = self._state(group_id)
            self._ensure_history(gs)
            target = self._next_target(gs, gs.redo_stack)
            if target is None:
                return None
            changes = [
                Change(ln["table"], ln["key"], ln["after"]) for ln in self._known_lines(gs, target)
            ]
            return self._apply(gs, "redo", changes, {"redoes": target.action_id}, keep_noops=True)

    # -- sessions and revert ------------------------------------------------------

    def sessions(self, group_id: str) -> list[SessionSummary]:
        """Sessions that edited this group, oldest first."""
        with self._lock:
            gs = self._state(group_id)
            self._ensure_history(gs)
            summaries: dict[str, SessionSummary] = {}
            for sid, h in gs.headers.items():
                summaries[sid] = SessionSummary(sid, h.author, h.started_at, 0, 0, None, None)
            for aid in gs.order:
                a = gs.actions[aid]
                s = summaries.setdefault(
                    a.session_id, SessionSummary(a.session_id, None, "", 0, 0, None, None)
                )
                s.actions += 1
                s.lines += len(a.lines)
                s.first_ts = s.first_ts or a.ts
                s.last_ts = a.ts
            return [s for s in summaries.values() if s.actions]

    def revert_session(
        self,
        group_id: str,
        session_id: str,
        *,
        dry_run: bool = True,
        overwrite: bool | set[str] = False,
    ) -> RevertReport:
        """Remove a session's changes from this group.

        Keys the session changed and nobody changed since are **clean** and go back to
        their value before the session. Keys changed later are **conflicts**: kept unless
        ``overwrite`` is True or contains the conflict's ``item_id``.
        """
        with self._lock:
            gs = self._state(group_id)
            self._ensure_history(gs)
            known = self._known_videos(group_id)
            first_before: dict[tuple[TableName, Key], Values | None] = {}
            last_after: dict[tuple[TableName, Key], Values | None] = {}
            last_seq_in_session = 0
            for aid in gs.order:
                a = gs.actions[aid]
                if a.session_id != session_id:
                    continue
                for ln in a.lines:
                    if ln["key"]["video_id"] not in known:
                        continue
                    slot = (ln["table"], TABLES[ln["table"]].key_of(ln["key"]))
                    first_before.setdefault(slot, ln["before"])
                    last_after[slot] = ln["after"]
                    last_seq_in_session = max(last_seq_in_session, ln["seq"])

            later: dict[tuple[TableName, Key], list[str]] = {}
            for aid in gs.order:
                a = gs.actions[aid]
                if a.session_id == session_id or a.first_seq < last_seq_in_session:
                    continue
                for ln in a.lines:
                    slot = (ln["table"], TABLES[ln["table"]].key_of(ln["key"]))
                    if slot in first_before and a.session_id not in later.setdefault(slot, []):
                        later[slot].append(a.session_id)

            clean: list[RevertItem] = []
            conflicts: list[RevertItem] = []
            unchanged = 0
            for slot, original in first_before.items():
                table, key = slot
                current = _values(gs.tables[table].get(key))
                item = RevertItem(
                    table,
                    TABLES[table].key_dict(key),
                    original,
                    last_after[slot],
                    current,
                    later.get(slot, []),
                )
                if current == last_after[slot]:
                    if original == current:
                        unchanged += 1
                    else:
                        clean.append(item)
                elif current != original:
                    conflicts.append(item)
                # else: a later change already restored the original value

            report = RevertReport(session_id, clean, conflicts, unchanged)
            if dry_run:
                return report
            chosen = clean + [
                c
                for c in conflicts
                if overwrite is True or (isinstance(overwrite, set) and c.item_id in overwrite)
            ]
            changes = [Change(i.table, i.key, i.original) for i in chosen]
            report.applied = self._apply(
                gs, "revert_session", changes, {"reverts": session_id}, keep_noops=False
            )
            return report
