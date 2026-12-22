"""Live inference and predictions (08): start a run's model as a resident session, ask for
predictions on the frames being viewed (cached per run and video), and accept them into labels.

Predictions are never labels until accepted: ``POST /predictions/accept`` copies them as one
``accept_predictions`` action (one undo step), ``origin=accepted_prediction``, keeping any label
that's already there unless ``overwrite``."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
from skellyclicker.api.labels import ActionResponse, _changed
from skellyclicker.api.state import AppState
from skellyclicker.backends.dlc.model_project import DlcModelProject
from skellyclicker.core.models import Observation, utc_now
from skellyclicker.core.project import Project
from skellyclicker.inference import suggestions as suggest
from skellyclicker.inference.background import BackgroundVideo, Pace, predict_videos
from skellyclicker.inference.export import (
    ExportFormat,
    ExportRun,
    ExportVideo,
    export_folder,
    export_predictions,
)
from skellyclicker.inference.predictions import Point
from skellyclicker.inference.sessions import (
    InferenceSession,
    SessionError,
    SessionInfo,
    Superseded,
    VideoInput,
)
from skellyclicker.jobs.runner import Job, JobContext
from skellyclicker.runs import runner as runs
from skellyclicker.runs import store as run_store
from skellyclicker.runs.models import RunRecord

router = APIRouter(tags=["inference"])

MAX_FRAMES_PER_REQUEST = 32


class StartSessionRequest(BaseModel):
    run_id: str


class FrameRef(BaseModel):
    video_id: str
    frame_index: int


class PredictedPoint(BaseModel):
    keypoint_id: str
    x: float
    y: float
    confidence: float


class FramePrediction(BaseModel):
    video_id: str
    frame_index: int
    points: list[PredictedPoint]


class PredictionsQuery(BaseModel):
    run_id: str
    items: list[FrameRef] = Field(max_length=256)
    predict: bool = True  # ask the session for frames not in the cache (if it's ready)
    priority: Literal["visible", "lookahead"] = "visible"
    client: str = ""  # a newer visible request from the same client drops this one


class PredictionsResponse(BaseModel):
    items: list[FramePrediction]
    missing: list[FrameRef]  # not cached and not predicted (no session, superseded, failed)
    superseded: bool = False
    error: str | None = None


class BackgroundRequest(BaseModel):
    run_id: str
    video_ids: list[str] = Field(min_length=1)
    stride: int = Field(1, ge=1, le=1000)  # every n-th frame
    pace: Pace = "medium"


class PredictionSummary(BaseModel):
    """Predicted frames of a video and, per frame, the share of keypoints at least
    ``min_confidence`` (the timeline's confidence strip)."""

    frame_count: int
    frames: list[int]
    confident: list[float]


class VideoCoverage(BaseModel):
    video_id: str
    group_id: str
    camera: str
    frame_count: int
    predicted: int  # frames with predictions from this run


class ExportPredictionsRequest(BaseModel):
    run_id: str
    video_ids: list[str] = Field(min_length=1)
    format: ExportFormat = "csv_long"


class ExportStarted(BaseModel):
    job: Job
    path: str  # where the export will be


class SuggestRequest(BaseModel):
    run_id: str
    group_id: str
    signals: list[suggest.Signal] = ["low_confidence", "jump"]
    min_confidence: float = Field(0.6, ge=0, le=1)
    jump_factor: float = Field(5.0, gt=1)
    jump_min_px: float = Field(15.0, ge=0)
    compare_run_id: str | None = None  # for "disagreement"
    disagreement_px: float = Field(10.0, gt=0)
    max_count: int = Field(50, ge=1, le=1000)
    spacing: int = Field(10, ge=0, le=100_000)  # frames between suggestions in one video


class SuggestReason(BaseModel):
    signal: suggest.Signal
    score: float
    keypoint_id: str | None = None
    value: float | None = None
    ratio: float | None = None
    count: int | None = None
    total: int | None = None
    gap: int | None = None


class FrameSuggestion(BaseModel):
    video_id: str
    frame_index: int
    priority: float
    reasons: list[SuggestReason]


class SuggestResponse(BaseModel):
    suggestions: list[FrameSuggestion]
    predicted: dict[str, int]  # video_id -> frames with predictions (what was looked at)
    frame_counts: dict[str, int]  # video_id -> frames on the group's timeline
    candidates: dict[str, int]  # signal -> frames it flagged (before choosing)


class AcceptItem(BaseModel):
    video_id: str
    frame_index: int
    keypoint_ids: list[str] | None = None  # None: every keypoint over the threshold
    # A dragged prediction: accept it at this position instead (08 §Accept & correct).
    x: float | None = None
    y: float | None = None


class AcceptRequest(BaseModel):
    run_id: str
    group_id: str
    items: list[AcceptItem]
    min_confidence: float = Field(0.6, ge=0, le=1)  # DLC's default pcutoff
    overwrite: bool = False


class AcceptResponse(ActionResponse):
    accepted: int = 0
    skipped_existing: int = 0
    below_threshold: int = 0
    outside_image: int = 0


# -- helpers ------------------------------------------------------------------------------


def _record(project: Project, run_id: str) -> RunRecord:
    return run_store.load_record(project, run_id)


def checkpoint_of(record: RunRecord) -> Path:
    """The checkpoint we evaluated, else the best, else the last one."""
    cps = record.checkpoints
    if not cps:
        raise ApiError(409, "no_checkpoint", f"run {record.run_id} has no checkpoint")
    if record.evaluation is not None:
        for c in cps:
            if Path(c.path).name == Path(record.evaluation.checkpoint).name:
                return Path(c.path)
    best = [c for c in cps if c.best]
    return Path((best or cps)[-1].path)


def model_keypoints(project: Project, record: RunRecord) -> list[str]:
    if record.model_id:
        try:
            return DlcModelProject.open(project.root, record.model_id).registry.keypoints
        except KeyError:
            pass
    labels = run_store.run_dir(project, record.run_id) / "labels.json"
    if labels.exists():
        import json

        return list(json.loads(labels.read_text(encoding="utf-8")).get("bodyparts") or [])
    raise ApiError(409, "unknown_keypoints", f"can't tell run {record.run_id}'s keypoints")


def _video_input(state: AppState, video_id: str) -> tuple[VideoInput, str]:
    """The video and a numpy copy of its frame index for the worker; the index version."""
    from skellyclicker_frames.index import save_npz

    project = state.require_project()
    assert state.frames is not None
    video = project.video(video_id)
    reader = state.frames.reader(video_id)
    version = state.frames.index_version(video_id)
    npz = project.index_path(video_id).with_name(f"{video_id}-{version}.npz")
    if not npz.exists():
        for old in npz.parent.glob(f"{video_id}-*.npz"):
            old.unlink(missing_ok=True)
        save_npz(reader.index, npz)
    return VideoInput(path=Path(video.path), index_npz=npz), version


def _make_session(state: AppState, project: Project, record: RunRecord) -> InferenceSession:
    t = runs.trainer(record.backend, state.envs)
    python = state.envs.python_for(t.env)
    names = model_keypoints(project, record)
    by_name = {k.name: k.keypoint_id for k in project.skeleton.keypoints if not k.archived}
    return InferenceSession(
        run_id=record.run_id,
        model_id=record.model_id,
        checkpoint=checkpoint_of(record),
        python=python,
        module=t.module,
        request={
            "device": record.config.get("device", "auto"),
            "bodyparts": names,
            # On a CPU, leave half the cores for the app and everything else.
            "cpu_threads": max(1, (os.cpu_count() or 2) // 2),
        },
        keypoint_ids=[by_name.get(n) for n in names],
        log_path=run_store.run_dir(project, record.run_id) / "inference.log",
        on_change=lambda info: state.bus.publish(
            "inference.session", ["inference"], info.model_dump(mode="json")
        ),
    )


def _points(points: list[Point]) -> list[PredictedPoint]:
    return [
        PredictedPoint(keypoint_id=p.keypoint_id, x=p.x, y=p.y, confidence=p.confidence)
        for p in points
    ]


# -- sessions -----------------------------------------------------------------------------


@router.get("/inference/sessions", response_model=list[SessionInfo])
def list_inference_sessions(state: StateDep):
    return state.inference.list()


@router.post("/inference/sessions", response_model=SessionInfo, status_code=202)
def start_inference_session(body: StartSessionRequest, state: StateDep):
    """Load the run's checkpoint in a resident worker (closing any other session)."""
    project = state.require_project()
    record = _record(project, body.run_id)
    if record.backend == "fake" and not state.envs.include_testing:
        raise ApiError(404, "unknown_backend", "the fake backend is not enabled")
    checkpoint_of(record)  # 409 before starting anything
    session = state.inference.start(record.run_id, lambda: _make_session(state, project, record))
    return session.info


@router.delete("/inference/sessions/{run_id}", status_code=204)
def stop_inference_session(run_id: str, state: StateDep):
    """Unload the run's model; whole-video prediction with it stops too (cancelled)."""
    for job in state.jobs.list():
        if (
            job.kind == "predict_batch"
            and job.state in ("queued", "running")
            and job.params.get("run_id") == run_id
        ):
            state.jobs.cancel(job.job_id)
    state.inference.close(run_id)


# -- predictions --------------------------------------------------------------------------


@router.post("/predictions/query", response_model=PredictionsResponse)
def query_predictions(body: PredictionsQuery, state: StateDep):
    """Predictions for these frames: from the cache, else from the run's session if it's
    ready (and ``predict``). Frames neither has come back in ``missing``."""
    project = state.require_project()
    assert state.predictions is not None
    _record(project, body.run_id)
    by_video: dict[str, list[int]] = {}
    for item in body.items:
        frames = by_video.setdefault(item.video_id, [])
        if item.frame_index not in frames:
            frames.append(item.frame_index)
    session = state.inference.get(body.run_id) if body.predict else None
    found: list[FramePrediction] = []
    missing: list[FrameRef] = []
    superseded = False
    error: str | None = None
    for video_id, frames in by_video.items():
        try:
            video = project.video(video_id)
        except KeyError:
            raise ApiError(404, "not_found", f"no video {video_id}") from None
        bad = [f for f in frames if not 0 <= f < video.frame_count]
        if bad:
            raise ApiError(422, "invalid_request", f"frames out of range: {bad[:5]}")
        vin, version = _video_input(state, video_id)
        have = state.predictions.get(body.run_id, video_id, version, frames)
        todo = [f for f in frames if f not in have]
        if todo and session is not None and session.info.state == "ready" and not superseded:
            for start in range(0, len(todo), MAX_FRAMES_PER_REQUEST):
                chunk = todo[start : start + MAX_FRAMES_PER_REQUEST]
                try:
                    got = session.predict(vin, chunk, client=body.client, priority=body.priority)
                except Superseded:
                    superseded = True
                    break
                except SessionError as e:
                    error = str(e)
                    break
                state.predictions.put(body.run_id, video_id, version, got)
                have.update(got)
        for f in frames:
            if f in have:
                found.append(
                    FramePrediction(video_id=video_id, frame_index=f, points=_points(have[f]))
                )
            else:
                missing.append(FrameRef(video_id=video_id, frame_index=f))
    return PredictionsResponse(items=found, missing=missing, superseded=superseded, error=error)


# -- whole videos in the background ------------------------------------------------------


def _training_running(state: AppState) -> bool:
    return any(j.kind == "train" for j in state.jobs.list("running"))


@router.post("/inference/background", response_model=Job, status_code=202)
def start_background_prediction(body: BackgroundRequest, state: StateDep):
    """Predict entire videos with a run's model, gently, in the background (08). Loads the
    model if it isn't; replaces any background prediction already going. Frames already
    predicted are skipped, so starting again carries on where it stopped."""
    project = state.require_project()
    assert state.predictions is not None
    record = _record(project, body.run_id)
    if record.backend == "fake" and not state.envs.include_testing:
        raise ApiError(404, "unknown_backend", "the fake backend is not enabled")
    checkpoint_of(record)
    videos: list[BackgroundVideo] = []
    for video_id in dict.fromkeys(body.video_ids):
        try:
            video = project.video(video_id)
        except KeyError:
            raise ApiError(404, "not_found", f"no video {video_id}") from None
        vin, version = _video_input(state, video_id)
        videos.append(
            BackgroundVideo(
                video_id=video_id,
                name=video.camera_id or Path(video.path).stem,
                input=vin,
                version=version,
                frame_count=video.frame_count,
            )
        )
    for job in state.jobs.list():
        if job.kind == "predict_batch" and job.state in ("queued", "running"):
            state.jobs.cancel(job.job_id)
    state.inference.start(record.run_id, lambda: _make_session(state, project, record))
    store = state.predictions

    def run(ctx: JobContext) -> dict:
        return predict_videos(
            ctx,
            run_id=record.run_id,
            videos=videos,
            stride=body.stride,
            pace=body.pace,
            store=store,
            session_of=lambda: state.inference.get(record.run_id),
            training_running=lambda: _training_running(state),
            on_saved=lambda video_id: state.bus.publish(
                "predictions.saved",
                ["inference"],
                {"run_id": record.run_id, "video_id": video_id},
            ),
        )

    return state.jobs.submit(
        "predict_batch",
        run,
        params=body.model_dump(),
        resource="background",
        message=f"Predicting {len(videos)} video(s) with {record.name or record.run_id}",
    )


@router.get("/predictions/summary", response_model=PredictionSummary)
def prediction_summary(run_id: str, video_id: str, state: StateDep, min_confidence: float = 0.6):
    project = state.require_project()
    assert state.predictions is not None and state.frames is not None
    _record(project, run_id)
    try:
        video = project.video(video_id)
    except KeyError:
        raise ApiError(404, "not_found", f"no video {video_id}") from None
    frames, confident = state.predictions.summary(
        run_id, video_id, state.frames.index_version(video_id), min_confidence
    )
    return PredictionSummary(frame_count=video.frame_count, frames=frames, confident=confident)


# -- export -------------------------------------------------------------------------------


def _camera_names(videos) -> dict[str, str]:
    """A file-safe, unique name per video: its camera id, else its file name."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for v in videos:
        base = "".join(
            c if c.isalnum() or c in "-_." else "_" for c in (v.camera_id or Path(v.path).stem)
        )
        name, n = base or "video", 2
        while name in used:
            name, n = f"{base}_{n}", n + 1
        used.add(name)
        out[v.video_id] = name
    return out


@router.get("/predictions/coverage", response_model=list[VideoCoverage])
def prediction_coverage(run_id: str, state: StateDep):
    """How much of each video this run has predicted (for choosing what to export)."""
    project = state.require_project()
    assert state.predictions is not None and state.frames is not None
    _record(project, run_id)
    out = []
    for gf in project.active_groups():
        group = gf.group
        videos = [v for v in gf.active_videos() if v.index_status == "ready"]
        names = _camera_names(videos)
        for v in videos:
            version = state.frames.index_version(v.video_id)
            out.append(
                VideoCoverage(
                    video_id=v.video_id,
                    group_id=group.group_id,
                    camera=names[v.video_id],
                    frame_count=v.frame_count,
                    predicted=len(state.predictions.frames(run_id, v.video_id, version)),
                )
            )
    return out


@router.post("/predictions/export", response_model=ExportStarted, status_code=202)
def export_run_predictions(body: ExportPredictionsRequest, state: StateDep):
    """Write this run's predictions for these videos to a permanent folder with keypoint
    and camera names, in the chosen format (``inference/export.py``)."""
    project = state.require_project()
    assert state.predictions is not None and state.frames is not None
    record = _record(project, body.run_id)
    chosen = []
    for video_id in dict.fromkeys(body.video_ids):
        try:
            chosen.append(project.video(video_id))
        except KeyError:
            raise ApiError(404, "not_found", f"no video {video_id}") from None
    names = _camera_names(chosen)
    videos = [
        ExportVideo(
            video_id=v.video_id,
            camera=names[v.video_id],
            path=v.path,
            frame_count=v.frame_count,
            version=state.frames.index_version(v.video_id),
        )
        for v in chosen
    ]
    if not any(state.predictions.frames(body.run_id, v.video_id, v.version) for v in videos):
        raise ApiError(409, "no_predictions", "these videos have no predictions from this run")
    keypoints = [(k.keypoint_id, k.name) for k in project.skeleton.keypoints if not k.archived]
    run = ExportRun(
        run_id=record.run_id,
        name=record.name or record.run_id,
        backend=record.backend,
        model_id=record.model_id,
        checkpoint=str(checkpoint_of(record)) if record.checkpoints else "",
    )
    folder = export_folder(project.root, record.run_id, body.format, utc_now())
    store = state.predictions
    job = state.jobs.submit(
        "export",
        lambda ctx: export_predictions(
            ctx,
            store=store,
            run=run,
            videos=videos,
            keypoints=keypoints,
            fmt=body.format,
            folder=folder,
        ),
        params=body.model_dump(),
        resource="io",
        message=f"Exporting predictions of {run.name}",
    )
    return ExportStarted(job=job, path=str(folder))


# -- frame suggestions --------------------------------------------------------------------


@router.post("/inference/suggestions", response_model=SuggestResponse)
def suggest_frames(body: SuggestRequest, state: StateDep):
    """Which frames of a group to label next, from this run's predictions (a preview: add
    them to the to-label queue with ``POST /labels/queue``)."""
    project = state.require_project()
    assert state.predictions is not None and state.frames is not None
    _record(project, body.run_id)
    if "disagreement" in body.signals:
        if not body.compare_run_id or body.compare_run_id == body.run_id:
            raise ApiError(422, "invalid_request", "disagreement needs another run to compare")
        _record(project, body.compare_run_id)
    gf = project.groups.get(body.group_id)
    if gf is None:
        raise ApiError(404, "not_found", f"no group {body.group_id}")
    videos = [v for v in gf.active_videos() if v.index_status == "ready"]
    # Synchronized: only frames on the shared timeline can be shown.
    if gf.group.kind == "synchronized":
        start, stop = project.shared_frame_range(body.group_id)
        offsets = gf.group.sync.offsets if gf.group.sync else {}
        ranges = {
            v.video_id: (start + offsets.get(v.video_id, 0), stop + offsets.get(v.video_id, 0))
            for v in videos
        }
    else:
        ranges = {v.video_id: (0, v.frame_count) for v in videos}
    with state.lock:
        assert project.store is not None
        labeled = {(k[0], k[1]) for k in project.store.rows(body.group_id, "labels")}
        labeled |= {(k[0], k[1]) for k in project.store.rows(body.group_id, "frames")}
        queued = [(k[0], k[1]) for k in project.store.rows(body.group_id, "queue")]
    candidates: dict[suggest.Signal, dict[tuple[str, int], suggest.Reason]] = {
        s: {} for s in suggest.SIGNALS if s in body.signals
    }
    predicted: dict[str, int] = {}
    for v in videos:
        version = state.frames.index_version(v.video_id)
        lo, hi = ranges[v.video_id]

        def load(run_id: str, v=v, version=version, lo=lo, hi=hi) -> dict[int, list[Point]]:
            frames = [
                f for f in state.predictions.frames(run_id, v.video_id, version) if lo <= f < hi
            ]
            return state.predictions.get(run_id, v.video_id, version, frames)

        mine = load(body.run_id)
        predicted[v.video_id] = len(mine)
        found: dict[suggest.Signal, dict[int, suggest.Reason]] = {}
        if "low_confidence" in candidates:
            found["low_confidence"] = suggest.low_confidence(mine, body.min_confidence)
        if "jump" in candidates:
            found["jump"] = suggest.jumps(
                mine, body.min_confidence, body.jump_factor, body.jump_min_px
            )
        if "disagreement" in candidates:
            assert body.compare_run_id is not None
            found["disagreement"] = suggest.disagreement(
                mine, load(body.compare_run_id), body.min_confidence, body.disagreement_px
            )
        for signal, by_frame in found.items():
            for f, reason in by_frame.items():
                candidates[signal][(v.video_id, f)] = reason
    chosen = suggest.choose(
        candidates,
        exclude=labeled | set(queued),
        queued=queued,
        max_count=body.max_count,
        spacing=body.spacing,
    )
    return SuggestResponse(
        suggestions=[
            FrameSuggestion(
                video_id=c.video_id,
                frame_index=c.frame_index,
                priority=c.priority,
                reasons=[SuggestReason(**vars(r)) for r in c.reasons],
            )
            for c in chosen
        ],
        predicted=predicted,
        frame_counts={v.video_id: ranges[v.video_id][1] - ranges[v.video_id][0] for v in videos},
        candidates={s: len(c) for s, c in candidates.items()},
    )


@router.get("/predictions/frames", response_model=list[int])
def predicted_frames(run_id: str, video_id: str, state: StateDep):
    """Frames of a video that have cached predictions from this run."""
    project = state.require_project()
    assert state.predictions is not None and state.frames is not None
    _record(project, run_id)
    project.video(video_id)
    return state.predictions.frames(run_id, video_id, state.frames.index_version(video_id))


@router.post("/predictions/accept", response_model=AcceptResponse)
def accept_predictions(body: AcceptRequest, state: StateDep):
    """Copy cached predictions into labels as one undo step."""
    with state.lock:
        project = state.require_project()
        assert state.predictions is not None and state.labeling is not None
        _record(project, body.run_id)
        observations: list[Observation] = []
        below = outside = 0
        for item in body.items:
            video = project.video(item.video_id)
            version = state.frames.index_version(item.video_id) if state.frames else ""
            cached = state.predictions.get(body.run_id, item.video_id, version, [item.frame_index])
            points = cached.get(item.frame_index)
            if points is None:
                raise ApiError(
                    409,
                    "no_predictions",
                    f"no predictions for {item.video_id} frame {item.frame_index}",
                )
            wanted = set(item.keypoint_ids) if item.keypoint_ids is not None else None
            for p in points:
                if wanted is not None and p.keypoint_id not in wanted:
                    continue
                moved = item.x is not None and item.y is not None
                if not moved and p.confidence < body.min_confidence:
                    below += 1
                    continue
                x, y = (item.x, item.y) if moved else (p.x, p.y)
                assert x is not None and y is not None
                if not (-0.5 <= x <= video.width - 0.5 and -0.5 <= y <= video.height - 0.5):
                    outside += 1
                    continue
                observations.append(
                    Observation(
                        video_id=item.video_id,
                        frame_index=item.frame_index,
                        keypoint_id=p.keypoint_id,
                        x=x,
                        y=y,
                        visibility="visible",
                        origin="accepted_prediction",
                        source_ref=f"run:{body.run_id}",
                    )
                )
        result, skipped = state.labeling.accept_predictions(
            body.group_id, observations, overwrite=body.overwrite
        )
        response = _changed(state, body.group_id, result)
    return AcceptResponse(
        **response.model_dump(),
        accepted=len(observations) - skipped,
        skipped_existing=skipped,
        below_threshold=below,
        outside_image=outside,
    )
