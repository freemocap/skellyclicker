"""Labeling rules on top of the label store (docs/rewrite/components/01 §Observations, §LabeledFrame).

Each public method is one user action: one history action, one undo step.

Frame status rules:

- A frame gets a row (``in_progress``) with its first observation.
- ``complete`` means every non-archived keypoint has an observation (any visibility). It is
  set automatically when the last one is placed, and by hand only when that holds.
- A ``complete`` frame that loses an observation goes back to ``in_progress``.
- ``skipped`` and ``flagged`` are only set by hand and never changed automatically.
- When the skeleton changes, a complete frame whose policy hash no longer matches shows as
  "complete (skeleton changed)"; it is not rewritten.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from skellyclicker.core.labels.store import ActionResult, Change
from skellyclicker.core.models import (
    BoundingBox,
    FrameStatus,
    LabeledFrame,
    Observation,
    Origin,
    QueueEntry,
    Visibility,
)
from skellyclicker.core.project import Project


class LabelingError(ValueError):
    pass


class AuthorRequiredError(LabelingError):
    pass


class GroupBlockedError(LabelingError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("group can't be labeled: " + "; ".join(problems))
        self.problems = problems


@dataclass
class VideoProgress:
    video_id: str
    camera_id: str | None
    included: bool
    labeled_frames: int = 0  # frames with at least one observation
    complete_frames: int = 0
    stale_complete_frames: int = 0  # complete under an older skeleton
    skipped_frames: int = 0
    flagged_frames: int = 0
    queued_frames: int = 0
    observations_by_keypoint: dict[str, int] = field(default_factory=dict)
    observations_by_origin: dict[str, int] = field(default_factory=dict)


class Labeling:
    def __init__(self, project: Project) -> None:
        self.project = project

    @property
    def _store(self):
        assert self.project.store is not None
        return self.project.store

    # -- checks -------------------------------------------------------------------

    def _check_writable(self, group_id: str, video_id: str, frame_index: int) -> None:
        p = self.project
        if p.file.settings.require_author and not p.author:
            raise AuthorRequiredError("this project requires an author before labeling")
        gf = p.groups.get(group_id)
        if gf is None or gf.group.removed_at is not None:
            raise LabelingError(f"no such group: {group_id}")
        video = gf.videos.get(video_id)
        if video is None or not video.is_active:
            raise LabelingError(f"video {video_id} is not in group {group_id}")
        if not 0 <= frame_index < video.frame_count:
            raise LabelingError(f"frame {frame_index} out of range 0..{video.frame_count - 1}")
        problems = p.group_problems(group_id)
        if problems:
            raise GroupBlockedError(problems)

    def _check_point(self, group_id: str, video_id: str, x: float, y: float) -> None:
        video = self.project.groups[group_id].videos[video_id]
        # Canonical convention: the image spans [-0.5, W-0.5] x [-0.5, H-0.5].
        if not (-0.5 <= x <= video.width - 0.5 and -0.5 <= y <= video.height - 0.5):
            raise LabelingError(
                f"point ({x}, {y}) is outside the {video.width}x{video.height} image"
            )

    def _active_keypoint(self, keypoint_id: str) -> None:
        try:
            kp = self.project.skeleton.by_id(keypoint_id)
        except KeyError:
            raise LabelingError(f"unknown keypoint {keypoint_id}") from None
        if kp.archived:
            raise LabelingError(f"keypoint {keypoint_id} is archived")

    # -- observations -------------------------------------------------------------

    @staticmethod
    def _label_key(video_id: str, frame_index: int, keypoint_id: str) -> dict:
        return {"video_id": video_id, "frame_index": frame_index, "keypoint_id": keypoint_id}

    def _with_status(self, group_id: str, changes: list[Change]) -> list[Change]:
        """Add the frame-status changes that follow from label ``changes`` (any number of frames)."""
        by_frame: dict[tuple[str, int], list[Change]] = {}
        for ch in changes:
            if ch.table == "labels":
                by_frame.setdefault((ch.key["video_id"], ch.key["frame_index"]), []).append(ch)
        extra = []
        for (video_id, frame_index), frame_changes in by_frame.items():
            status_change = self._status_change(group_id, video_id, frame_index, frame_changes)
            if status_change is not None:
                extra.append(status_change)
        return [*changes, *extra]

    def _status_change(
        self, group_id: str, video_id: str, frame_index: int, changes: list[Change]
    ) -> Change | None:
        present = {k[2] for k in self._store.frame_rows(group_id, "labels", video_id, frame_index)}
        for ch in changes:
            if ch.after is None:
                present.discard(ch.key["keypoint_id"])
            else:
                present.add(ch.key["keypoint_id"])
        skeleton = self.project.skeleton
        complete = bool(skeleton.active) and {k.keypoint_id for k in skeleton.active} <= present
        fkey = {"video_id": video_id, "frame_index": frame_index}
        row = self._store.get(group_id, "frames", fkey)
        status = row["status"] if row else None
        note = row["note"] if row else None
        if status is None and not present:
            return None
        if status in (None, "in_progress") and complete:
            after = {
                "status": "complete",
                "complete_policy_hash": skeleton.policy_hash(),
                "note": note,
            }
        elif status is None:
            after = {"status": "in_progress", "complete_policy_hash": None, "note": None}
        elif status == "complete" and not complete:
            after = {"status": "in_progress", "complete_policy_hash": None, "note": note}
        else:
            return None
        return Change("frames", fkey, after)

    def put_observations(
        self, group_id: str, observations: Iterable[Observation]
    ) -> ActionResult | None:
        """Write several observations (place, move or mark absent) as one action."""
        changes = []
        new = False
        for obs in observations:
            self._check_writable(group_id, obs.video_id, obs.frame_index)
            self._active_keypoint(obs.keypoint_id)
            if obs.x is not None and obs.y is not None:
                self._check_point(group_id, obs.video_id, obs.x, obs.y)
            key = self._label_key(obs.video_id, obs.frame_index, obs.keypoint_id)
            new = new or self._store.get(group_id, "labels", key) is None
            after = obs.model_dump(include={"x", "y", "visibility", "origin", "source_ref"})
            changes.append(Change("labels", key, after))
        if not changes:
            return None
        if all(c.after["visibility"] == "absent" for c in changes):
            action = "set_visibility"
        else:
            action = "place" if new else "move"
        return self._store.apply(group_id, action, self._with_status(group_id, changes))

    def import_observations(
        self, group_id: str, observations: Iterable[Observation]
    ) -> ActionResult | None:
        """Write imported observations as one ``import`` action (one undo step).

        Checks run once per video, not per observation: imports can be large."""
        obs_list = list(observations)
        checked: set[str] = set()
        changes = []
        for obs in obs_list:
            if obs.video_id not in checked:
                self._check_writable(group_id, obs.video_id, 0)
                checked.add(obs.video_id)
            video = self.project.groups[group_id].videos[obs.video_id]
            if not 0 <= obs.frame_index < video.frame_count:
                raise LabelingError(
                    f"frame {obs.frame_index} out of range 0..{video.frame_count - 1}"
                )
            self._active_keypoint(obs.keypoint_id)
            if obs.x is not None and obs.y is not None:
                self._check_point(group_id, obs.video_id, obs.x, obs.y)
            key = self._label_key(obs.video_id, obs.frame_index, obs.keypoint_id)
            after = obs.model_dump(include={"x", "y", "visibility", "origin", "source_ref"})
            changes.append(Change("labels", key, after))
        if not changes:
            return None
        return self._store.apply(group_id, "import", self._with_status(group_id, changes))

    def accept_predictions(
        self, group_id: str, observations: Iterable[Observation], *, overwrite: bool = False
    ) -> tuple[ActionResult | None, int]:
        """Copy predictions into labels as one ``accept_predictions`` action (08 §Accept).
        A keypoint that already has a label keeps it unless ``overwrite``: people win.
        Returns the action (None if nothing was written) and how many were skipped."""
        return self._accept(group_id, "accept_predictions", observations, overwrite=overwrite)

    def accept_projections(
        self, group_id: str, observations: Iterable[Observation]
    ) -> tuple[ActionResult | None, int]:
        """Write accepted projections (05) as one ``accept_projections`` action. Never over a
        label that exists: projections only fill views without one."""
        return self._accept(group_id, "accept_projections", observations, overwrite=False)

    def _accept(
        self, group_id: str, action: str, observations: Iterable[Observation], *, overwrite: bool
    ) -> tuple[ActionResult | None, int]:
        changes = []
        skipped = 0
        for obs in observations:
            self._check_writable(group_id, obs.video_id, obs.frame_index)
            self._active_keypoint(obs.keypoint_id)
            assert obs.x is not None and obs.y is not None
            self._check_point(group_id, obs.video_id, obs.x, obs.y)
            key = self._label_key(obs.video_id, obs.frame_index, obs.keypoint_id)
            if not overwrite and self._store.get(group_id, "labels", key) is not None:
                skipped += 1
                continue
            after = obs.model_dump(include={"x", "y", "visibility", "origin", "source_ref"})
            changes.append(Change("labels", key, after))
        if not changes:
            return None, skipped
        result = self._store.apply(group_id, action, self._with_status(group_id, changes))
        return result, skipped

    def clear_observations(
        self, group_id: str, keys: Iterable[tuple[str, int, str]]
    ) -> ActionResult | None:
        """Remove observations, given as (video_id, frame_index, keypoint_id), as one action."""
        changes = []
        for video_id, frame_index, keypoint_id in keys:
            self._check_writable(group_id, video_id, frame_index)
            changes.append(
                Change("labels", self._label_key(video_id, frame_index, keypoint_id), None)
            )
        if not changes:
            return None
        return self._store.apply(group_id, "clear", self._with_status(group_id, changes))

    def place(
        self,
        group_id: str,
        video_id: str,
        frame_index: int,
        keypoint_id: str,
        x: float,
        y: float,
        *,
        visibility: Visibility = "visible",
        origin: Origin = "human",
        source_ref: str | None = None,
    ) -> ActionResult | None:
        """Place or move a point (canonical pixel coordinates)."""
        if visibility == "absent":
            raise LabelingError("use mark_absent for absent points")
        obs = Observation(
            video_id=video_id, frame_index=frame_index, keypoint_id=keypoint_id, x=x, y=y,
            visibility=visibility, origin=origin, source_ref=source_ref,
        )  # fmt: skip
        return self.put_observations(group_id, [obs])

    def mark_absent(
        self, group_id: str, video_id: str, frame_index: int, keypoint_id: str
    ) -> ActionResult | None:
        """The point is not in this view (different from not yet labeled)."""
        obs = Observation(
            video_id=video_id, frame_index=frame_index, keypoint_id=keypoint_id, x=None, y=None,
            visibility="absent",
        )  # fmt: skip
        return self.put_observations(group_id, [obs])

    def set_visibility(
        self,
        group_id: str,
        video_id: str,
        frame_index: int,
        keypoint_id: str,
        visibility: Visibility,
    ) -> ActionResult | None:
        """Switch a placed point between visible and occluded, keeping its position."""
        if visibility == "absent":
            return self.mark_absent(group_id, video_id, frame_index, keypoint_id)
        self._check_writable(group_id, video_id, frame_index)
        key = self._label_key(video_id, frame_index, keypoint_id)
        row = self._store.get(group_id, "labels", key)
        if row is None or row["x"] is None:
            raise LabelingError("place the point before changing its visibility")
        after = {c: row[c] for c in ("x", "y", "origin", "source_ref")} | {"visibility": visibility}
        return self._store.apply(group_id, "set_visibility", [Change("labels", key, after)])

    def clear(
        self, group_id: str, video_id: str, frame_index: int, keypoint_ids: Iterable[str]
    ) -> ActionResult | None:
        """Remove observations on one frame (back to "not yet labeled")."""
        return self.clear_observations(group_id, [(video_id, frame_index, k) for k in keypoint_ids])

    # -- frame status -------------------------------------------------------------

    def set_status(
        self,
        group_id: str,
        video_id: str,
        frame_index: int,
        status: FrameStatus | Literal["auto"],
        *,
        note: str | None = None,
    ) -> ActionResult | None:
        return self.set_statuses(group_id, [(video_id, frame_index, status, note)])

    def set_statuses(
        self,
        group_id: str,
        items: Iterable[tuple[str, int, FrameStatus | Literal["auto"], str | None]],
    ) -> ActionResult | None:
        """Set several frames' status as one action (e.g. flag every view of a moment).

        ``"auto"`` gives the frame the status its observations imply (complete or in
        progress), or removes its row if it has no observations and no note: used to
        unflag or unskip.
        """
        changes = []
        for video_id, frame_index, status, note in items:
            self._check_writable(group_id, video_id, frame_index)
            changes.append(self._status_row(group_id, video_id, frame_index, status, note))
        if not changes:
            return None
        return self._store.apply(group_id, "set_status", changes)

    def _status_row(
        self,
        group_id: str,
        video_id: str,
        frame_index: int,
        status: FrameStatus | Literal["auto"],
        note: str | None,
    ) -> Change:
        fkey = {"video_id": video_id, "frame_index": frame_index}
        row = self._store.get(group_id, "frames", fkey)
        note = note if note is not None else (row["note"] if row else None)
        present = {k[2] for k in self._store.frame_rows(group_id, "labels", video_id, frame_index)}
        missing = [k.name for k in self.project.skeleton.active if k.keypoint_id not in present]
        complete = bool(self.project.skeleton.active) and not missing
        if status == "auto":
            if not present and not note:
                return Change("frames", fkey, None)
            status = "complete" if complete else "in_progress"
        if status == "complete" and not complete:
            raise LabelingError(f"frame is missing: {', '.join(missing)}")
        policy = self.project.skeleton.policy_hash() if status == "complete" else None
        return Change(
            "frames", fkey, {"status": status, "complete_policy_hash": policy, "note": note}
        )

    def set_note(
        self, group_id: str, video_id: str, frame_index: int, note: str
    ) -> ActionResult | None:
        self._check_writable(group_id, video_id, frame_index)
        fkey = {"video_id": video_id, "frame_index": frame_index}
        row = self._store.get(group_id, "frames", fkey)
        after = {
            "status": row["status"] if row else "in_progress",
            "complete_policy_hash": row["complete_policy_hash"] if row else None,
            "note": note,
        }
        return self._store.apply(group_id, "set_note", [Change("frames", fkey, after)])

    # -- boxes and queue ----------------------------------------------------------

    def put_box(self, group_id: str, box: BoundingBox) -> ActionResult | None:
        self._check_writable(group_id, box.video_id, box.frame_index)
        if box.class_name not in self.project.skeleton.bbox_classes:
            raise LabelingError(f"unknown box class {box.class_name!r}")
        for x, y in ((box.x_min, box.y_min), (box.x_max, box.y_max)):
            self._check_point(group_id, box.video_id, x, y)
        key = {"video_id": box.video_id, "frame_index": box.frame_index, "box_id": box.box_id}
        after = box.model_dump(
            include={"class_name", "x_min", "y_min", "x_max", "y_max", "origin", "source_ref"}
        )
        return self._store.apply(group_id, "boxes", [Change("boxes", key, after)])

    def delete_box(
        self, group_id: str, video_id: str, frame_index: int, box_id: str
    ) -> ActionResult | None:
        self._check_writable(group_id, video_id, frame_index)
        key = {"video_id": video_id, "frame_index": frame_index, "box_id": box_id}
        return self._store.apply(group_id, "boxes", [Change("boxes", key, None)])

    def enqueue(self, group_id: str, entries: Iterable[QueueEntry]) -> ActionResult | None:
        changes = []
        for e in entries:
            self._check_writable(group_id, e.video_id, e.frame_index)
            key = {"video_id": e.video_id, "frame_index": e.frame_index}
            changes.append(Change("queue", key, {"source": e.source, "priority": e.priority}))
        return self._store.apply(group_id, "queue", changes)

    def dequeue(self, group_id: str, frames: Iterable[tuple[str, int]]) -> ActionResult | None:
        changes = [Change("queue", {"video_id": v, "frame_index": f}, None) for v, f in frames]
        return self._store.apply(group_id, "queue", changes)

    # -- queries (ignored videos and archived keypoints left out) ----------------------

    def _active_video_ids(self, group_id: str) -> set[str]:
        return {v.video_id for v in self.project.groups[group_id].active_videos()}

    def observations(
        self, group_id: str, video_id: str | None = None, frame_range: tuple[int, int] | None = None
    ) -> list[Observation]:
        """Observations of active videos, optionally one video and frames [start, stop)."""
        active = self._active_video_ids(group_id)
        out = []
        for (vid, frame, kp), row in self._store.rows(group_id, "labels").items():
            if vid not in active or (video_id and vid != video_id):
                continue
            if frame_range and not frame_range[0] <= frame < frame_range[1]:
                continue
            out.append(Observation(video_id=vid, frame_index=frame, keypoint_id=kp, **row))
        return sorted(out, key=lambda o: (o.video_id, o.frame_index, o.keypoint_id))

    def frames(self, group_id: str, video_id: str | None = None) -> list[LabeledFrame]:
        active = self._active_video_ids(group_id)
        out = [
            LabeledFrame(video_id=vid, frame_index=frame, **{**row, "note": row["note"] or ""})
            for (vid, frame), row in self._store.rows(group_id, "frames").items()
            if vid in active and (video_id is None or vid == video_id)
        ]
        return sorted(out, key=lambda f: (f.video_id, f.frame_index))

    def is_stale(self, frame: LabeledFrame) -> bool:
        return (
            frame.status == "complete"
            and frame.complete_policy_hash != self.project.skeleton.policy_hash()
        )

    def progress(self, group_id: str) -> list[VideoProgress]:
        gf = self.project.groups[group_id]
        active_kps = {k.keypoint_id for k in self.project.skeleton.active}
        by_video = {
            v.video_id: VideoProgress(v.video_id, v.camera_id, gf.video_included(v.video_id))
            for v in gf.active_videos()
        }
        labeled: dict[str, set[int]] = {v: set() for v in by_video}
        kp_counts: dict[str, Counter] = {v: Counter() for v in by_video}
        origin_counts: dict[str, Counter] = {v: Counter() for v in by_video}
        for (vid, frame, kp), row in self._store.rows(group_id, "labels").items():
            if vid in by_video and kp in active_kps:
                labeled[vid].add(frame)
                kp_counts[vid][kp] += 1
                origin_counts[vid][row["origin"]] += 1
        policy = self.project.skeleton.policy_hash()
        for (vid, _frame), row in self._store.rows(group_id, "frames").items():
            if vid not in by_video:
                continue
            p = by_video[vid]
            status = row["status"]
            if status == "complete":
                p.complete_frames += 1
                p.stale_complete_frames += row["complete_policy_hash"] != policy
            elif status == "skipped":
                p.skipped_frames += 1
            elif status == "flagged":
                p.flagged_frames += 1
        for vid, _frame in self._store.rows(group_id, "queue"):
            if vid in by_video:
                by_video[vid].queued_frames += 1
        for vid, p in by_video.items():
            p.labeled_frames = len(labeled[vid])
            p.observations_by_keypoint = dict(kp_counts[vid])
            p.observations_by_origin = dict(origin_counts[vid])
        return [by_video[v.video_id] for v in gf.active_videos()]
