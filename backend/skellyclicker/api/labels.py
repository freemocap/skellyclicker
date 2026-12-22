from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
from skellyclicker.api.state import AppState
from skellyclicker.core.labeling import VideoProgress
from skellyclicker.core.labels.store import ActionResult, RevertReport, SessionSummary
from skellyclicker.core.models import (
    FrameStatus,
    LabeledFrame,
    Observation,
    Origin,
    QueueEntry,
    Visibility,
)
from skellyclicker.geometry.qa import reprojection_qa

router = APIRouter(tags=["labels"])


class ObservationIn(BaseModel):
    video_id: str
    frame_index: int
    keypoint_id: str
    x: float | None = None
    y: float | None = None
    visibility: Visibility = "visible"
    origin: Origin = "human"
    source_ref: str | None = None


class ObservationKey(BaseModel):
    video_id: str
    frame_index: int
    keypoint_id: str


class PutObservationsRequest(BaseModel):
    observations: list[ObservationIn]


class ClearObservationsRequest(BaseModel):
    keys: list[ObservationKey]


class FrameStatusRequest(BaseModel):
    """``auto``: the status the frame's observations give (unflag / unskip), see
    ``Labeling.set_statuses``."""

    status: FrameStatus | Literal["auto"]
    note: str | None = None


class FrameStatusItem(FrameStatusRequest):
    video_id: str
    frame_index: int


class PutFrameStatusesRequest(BaseModel):
    frames: list[FrameStatusItem]


class FrameSummary(LabeledFrame):
    """A row of the labeled-frame list (04 §Labeling progress)."""

    labeled_keypoints: int  # active keypoints with an observation (any visibility)
    origins: list[Origin]  # distinct origins of those observations
    stale: bool  # complete under an older skeleton
    # Calibrated synchronized groups (05 §QA uses): the frame's largest reprojection error over
    # its independent labels, and whether one of them is the likely wrong view of its moment.
    reprojection_error_px: float | None = None
    reprojection_suspect: bool = False


class ActionResponse(BaseModel):
    """``action_id`` is None when the request changed nothing."""

    action_id: str | None
    action: str | None
    lines: int
    changed: list[dict[str, Any]]

    @classmethod
    def of(cls, r: ActionResult | None) -> ActionResponse:
        if r is None:
            return cls(action_id=None, action=None, lines=0, changed=[])
        return cls(
            action_id=r.action_id,
            action=r.action,
            lines=r.lines,
            changed=[{"table": t, **k} for t, k in r.changed],
        )


class LabelsResponse(BaseModel):
    observations: list[Observation]
    frames: list[LabeledFrame]


class MomentView(BaseModel):
    video_id: str
    camera_id: str | None
    frame_index: int  # this video's own frame index for the shared moment
    observations: list[Observation]
    frame: LabeledFrame | None


class MomentResponse(BaseModel):
    group_id: str
    shared_frame: int
    views: list[MomentView]


class RevertRequest(BaseModel):
    dry_run: bool = True
    conflicts: Literal["skip", "overwrite"] | list[str] = "skip"  # or the item_ids to overwrite


class QueueUpdate(BaseModel):
    add: list[QueueEntry] = []
    remove: list[tuple[str, int]] = []  # (video_id, frame_index)


def _group_of(state: AppState, video_ids: set[str]) -> str:
    p = state.require_project()
    groups = {p.video(v).group_id for v in video_ids}
    if len(groups) != 1:
        raise ApiError(422, "invalid_request", "all keys in one request must belong to one group")
    return groups.pop()


def _changed(state: AppState, group_id: str, result: ActionResult | None) -> ActionResponse:
    if result is not None:
        state.note_edit(group_id)
        frames = sorted({(k["video_id"], k["frame_index"]) for _, k in result.changed})
        state.bus.publish("labels.changed", [f"labels:{group_id}"], {
            "group_id": group_id, "action_id": result.action_id, "action": result.action,
            "frames": [{"video_id": v, "frame_index": f} for v, f in frames],
        })  # fmt: skip
    return ActionResponse.of(result)


@router.get("/labels", response_model=LabelsResponse)
def get_labels(
    state: StateDep,
    video_id: str,
    start: Annotated[int, Query(ge=0)] = 0,
    stop: int | None = None,
):
    with state.lock:
        group_id = state.require_project().video(video_id).group_id
        lab = state.require_labeling()
        stop = stop if stop is not None else 2**62
        obs = lab.observations(group_id, video_id, (start, stop))
        frames = [f for f in lab.frames(group_id, video_id) if start <= f.frame_index < stop]
        return LabelsResponse(observations=obs, frames=frames)


@router.get("/labels/moment", response_model=MomentResponse)
def get_moment(state: StateDep, group_id: str, frame: int):
    """Every view of one moment. In synchronized groups ``frame`` is the shared index (offsets applied)."""
    with state.lock:
        p = state.require_project()
        gf = p.groups[group_id]
        lab = state.require_labeling()
        offsets = gf.group.sync.offsets if gf.group.sync else {}
        views = []
        for v in gf.active_videos():
            fi = frame + offsets.get(v.video_id, 0)
            obs = (
                lab.observations(group_id, v.video_id, (fi, fi + 1))
                if 0 <= fi < v.frame_count
                else []
            )
            status = next(
                (f for f in lab.frames(group_id, v.video_id) if f.frame_index == fi), None
            )
            views.append(
                MomentView(
                    video_id=v.video_id,
                    camera_id=v.camera_id,
                    frame_index=fi,
                    observations=obs,
                    frame=status,
                )
            )
        return MomentResponse(group_id=group_id, shared_frame=frame, views=views)


@router.put("/labels/observations", response_model=ActionResponse)
def put_observations(body: PutObservationsRequest, state: StateDep):
    """Upsert observations as one action (one undo step)."""
    if not body.observations:
        return ActionResponse.of(None)
    with state.lock:
        group_id = _group_of(state, {o.video_id for o in body.observations})
        obs = [Observation(**o.model_dump()) for o in body.observations]
        return _changed(state, group_id, state.require_labeling().put_observations(group_id, obs))


@router.delete("/labels/observations", response_model=ActionResponse)
def clear_observations(body: ClearObservationsRequest, state: StateDep):
    if not body.keys:
        return ActionResponse.of(None)
    with state.lock:
        group_id = _group_of(state, {k.video_id for k in body.keys})
        keys = [(k.video_id, k.frame_index, k.keypoint_id) for k in body.keys]
        return _changed(
            state, group_id, state.require_labeling().clear_observations(group_id, keys)
        )


@router.put("/labels/frames/{video_id}/{frame_index}", response_model=ActionResponse)
def put_frame_status(video_id: str, frame_index: int, body: FrameStatusRequest, state: StateDep):
    with state.lock:
        group_id = state.require_project().video(video_id).group_id
        result = state.require_labeling().set_status(
            group_id, video_id, frame_index, body.status, note=body.note
        )
        return _changed(state, group_id, result)


@router.put("/labels/frames", response_model=ActionResponse)
def put_frame_statuses(body: PutFrameStatusesRequest, state: StateDep):
    """Set several frames' status as one action (one undo step), all in one group."""
    if not body.frames:
        return ActionResponse.of(None)
    with state.lock:
        group_id = _group_of(state, {f.video_id for f in body.frames})
        result = state.require_labeling().set_statuses(
            group_id, [(f.video_id, f.frame_index, f.status, f.note) for f in body.frames]
        )
        return _changed(state, group_id, result)


@router.get("/labels/frames", response_model=list[FrameSummary])
def list_frames(
    state: StateDep,
    group_id: str,
    status: Annotated[list[FrameStatus], Query()] = [],  # noqa: B006
    keypoint_missing: str | None = None,
):
    with state.lock:
        p = state.require_project()
        lab = state.require_labeling()
        assert p.store is not None
        frames = lab.frames(group_id)
        if status:
            frames = [f for f in frames if f.status in status]
        labels = p.store.rows(group_id, "labels")
        if keypoint_missing:
            frames = [
                f for f in frames if (f.video_id, f.frame_index, keypoint_missing) not in labels
            ]
        active_kps = {k.keypoint_id for k in p.skeleton.active}
        worst = {}
        suspects: set[tuple[str, int]] = set()
        cal = p.calibrations.get(group_id)
        gf = p.groups[group_id]
        if cal is not None and gf.group.kind == "synchronized":
            qa = reprojection_qa(
                gf, cal, labels.items(), p.file.settings.reprojection_threshold_px, active_kps
            )
            worst = qa.by_frame()
            suspects = {(e.video_id, e.frame_index) for e in qa.errors if e.suspect}
        counts: dict[tuple[str, int], int] = {}
        origins: dict[tuple[str, int], set[str]] = {}
        for (vid, frame, kp), row in labels.items():
            if kp in active_kps:
                counts[vid, frame] = counts.get((vid, frame), 0) + 1
                origins.setdefault((vid, frame), set()).add(row["origin"])
        out = []
        for f in frames:
            key = (f.video_id, f.frame_index)
            out.append(
                FrameSummary(
                    **f.model_dump(),
                    labeled_keypoints=counts.get(key, 0),
                    origins=sorted(origins.get(key, ())),
                    stale=lab.is_stale(f),
                    reprojection_error_px=worst[key].error_px if key in worst else None,
                    reprojection_suspect=key in suspects,
                )
            )
        return out


@router.get("/labels/progress", response_model=list[VideoProgress])
def get_progress(state: StateDep, group_id: str):
    with state.lock:
        return state.require_labeling().progress(group_id)


@router.get("/labels/queue", response_model=list[QueueEntry])
def get_queue(state: StateDep, group_id: str):
    with state.lock:
        p = state.require_project()
        assert p.store is not None
        active = {v.video_id for v in p.groups[group_id].active_videos()}
        rows = p.store.rows(group_id, "queue")
        entries = [
            QueueEntry(video_id=v, frame_index=f, **row)
            for (v, f), row in rows.items()
            if v in active
        ]
        return sorted(entries, key=lambda e: (-e.priority, e.video_id, e.frame_index))


@router.post("/labels/queue", response_model=ActionResponse)
def update_queue(state: StateDep, group_id: str, body: QueueUpdate):
    with state.lock:
        lab = state.require_labeling()
        results = []
        if body.add:
            results.append(lab.enqueue(group_id, body.add))
        if body.remove:
            results.append(lab.dequeue(group_id, body.remove))
        done = [r for r in results if r is not None]
        response = ActionResponse.of(None)
        for r in done:
            response = _changed(state, group_id, r)
        return response


@router.post("/groups/{group_id}/undo", response_model=ActionResponse)
def undo(group_id: str, state: StateDep, confirm: bool = False):
    """``confirm_required`` (409) when undo would reach into an earlier session."""
    with state.lock:
        store = state.require_project().store
        assert store is not None
        return _changed(state, group_id, store.undo(group_id, confirm=confirm))


@router.post("/groups/{group_id}/redo", response_model=ActionResponse)
def redo(group_id: str, state: StateDep):
    with state.lock:
        store = state.require_project().store
        assert store is not None
        return _changed(state, group_id, store.redo(group_id))


@router.get("/groups/{group_id}/sessions", response_model=list[SessionSummary])
def group_sessions(group_id: str, state: StateDep):
    with state.lock:
        p = state.require_project()
        assert p.store is not None
        labels = {s.session_id: s.label for s in p.sessions()}
        summaries = p.store.sessions(group_id)
        for s in summaries:
            s.label = labels.get(s.session_id, "")
        return summaries


@router.post("/groups/{group_id}/sessions/{session_id}/revert", response_model=RevertReport)
def revert_session(group_id: str, session_id: str, body: RevertRequest, state: StateDep):
    with state.lock:
        store = state.require_project().store
        assert store is not None
        overwrite: bool | set[str] = (
            body.conflicts == "overwrite"
            if isinstance(body.conflicts, str)
            else set(body.conflicts)
        )
        report = store.revert_session(
            group_id, session_id, dry_run=body.dry_run, overwrite=overwrite
        )
        if report.applied is not None:
            _changed(state, group_id, report.applied)
        return report
