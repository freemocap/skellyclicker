"""Calibration import and camera ↔ video matching (docs/rewrite/components/05, 03 §Calibration & geometry)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
from skellyclicker.api.labels import ActionResponse, _changed
from skellyclicker.api.state import AppState
from skellyclicker.core.models import Observation
from skellyclicker.geometry.calibration import (
    Calibration,
    CameraAssignment,
    CameraState,
    auto_assign,
)
from skellyclicker.geometry.calibration_io import SourceFormat, Units, read_calibration
from skellyclicker.geometry.camera import CameraModel, scale_intrinsics, uniform_scale
from skellyclicker.geometry.matching import collect_points, score_assignments
from skellyclicker.geometry.moment import MomentGeometry, moment_geometry
from skellyclicker.geometry.qa import histogram_max, reprojection_qa

router = APIRouter(tags=["calibration"])


class CalibrationView(BaseModel):
    video_id: str
    camera_id: str | None
    state: CameraState
    rescale: bool
    matched_by: Literal["name", "user", "test"] | None
    camera: CameraModel | None
    """The camera at the video's own size (intrinsics scaled if ``rescale``), when ``calibrated``."""


class CalibrationInfo(BaseModel):
    calibration_id: str
    source_path: str
    source_format: SourceFormat
    units: Units
    imported_at: datetime
    reprojection_error_px: float | None
    cameras: list[CameraModel]  # as calibrated (their own image size)
    views: list[CalibrationView]  # one per active video, display order
    unassigned_cameras: list[str]
    active: bool
    """Geometry is on only in synchronized groups."""


class ImportCalibrationRequest(BaseModel):
    path: str


class AssignmentChoice(BaseModel):
    camera_id: str
    rescale: bool = False
    matched_by: Literal["user", "test"] = "user"


class SetAssignmentRequest(BaseModel):
    assignment: dict[str, AssignmentChoice | None]
    """video_id → camera, or null to unassign. Videos not named keep their camera."""


class AssignmentCandidate(BaseModel):
    assignment: dict[str, str]
    rescaled: list[str]
    median_error_px: float | None  # None: most points failed (behind a camera)
    mean_error_px: float | None
    points: int
    failed_points: int


class MatchTestResponse(BaseModel):
    candidates: list[AssignmentCandidate]  # best first
    ambiguous: bool
    """The best two are within 2× of each other: label more points before trusting the test."""


def _finite(x: float) -> float | None:
    return x if x != float("inf") else None


def calibration_info(state: AppState, group_id: str) -> CalibrationInfo | None:
    p = state.require_project()
    gf = p.groups[group_id]
    cal = p.calibrations.get(group_id)
    if cal is None:
        return None
    views = []
    for v in gf.active_videos():
        a = cal.assignment.get(v.video_id)
        st = cal.camera_state(v)
        cam = None
        if st == "calibrated" and a is not None:
            model = cal.camera(a.camera_id)
            size = (v.width, v.height)
            if tuple(model.image_size) != size:
                s = uniform_scale(model.image_size, size)
                assert s is not None
                model = model.model_copy(
                    update={"image_size": size, "K": scale_intrinsics(model.K, s).tolist()}
                )
            cam = model
        views.append(
            CalibrationView(
                video_id=v.video_id,
                camera_id=a.camera_id if a else None,
                state=st,
                rescale=a.rescale if a else False,
                matched_by=a.matched_by if a else None,
                camera=cam,
            )
        )
    used = (
        {a.camera_id for vid, a in cal.assignment.items() if gf.videos[vid].is_active}
        if cal.assignment
        else set()
    )
    return CalibrationInfo(
        calibration_id=cal.calibration_id,
        source_path=cal.source_path,
        source_format=cal.source_format,
        units=cal.units,
        imported_at=cal.imported_at,
        reprojection_error_px=cal.reprojection_error_px,
        cameras=cal.cameras,
        views=views,
        unassigned_cameras=[c.camera_id for c in cal.cameras if c.camera_id not in used],
        active=gf.group.kind == "synchronized",
    )


def _publish(state: AppState, group_id: str) -> None:
    state.bus.publish("calibration.changed", [f"group:{group_id}"], {"group_id": group_id})


@router.get("/groups/{group_id}/calibration", response_model=CalibrationInfo | None)
def get_calibration(group_id: str, state: StateDep):
    with state.lock:
        return calibration_info(state, group_id)


@router.post("/groups/{group_id}/calibration", response_model=CalibrationInfo, status_code=201)
def import_calibration(group_id: str, body: ImportCalibrationRequest, state: StateDep):
    """Import a FreeMoCap or anipose TOML. Replaces an earlier calibration; cameras that keep
    their id keep their video. New matches are by name."""
    path = Path(body.path).expanduser()
    parsed = read_calibration(path)  # outside the lock: file I/O
    with state.lock:
        p = state.require_project()
        gf = p.groups[group_id]
        if gf.group.kind != "synchronized":
            raise ApiError(409, "not_synchronized", "calibration needs a synchronized group")
        previous = p.calibrations.get(group_id)
        cal = Calibration(
            source_path=str(path.resolve()),
            source_hash=parsed.source_hash,
            source_format=parsed.source_format,
            units=parsed.units,
            reprojection_error_px=parsed.reprojection_error_px,
            cameras=parsed.cameras,
        )
        cal.assignment = auto_assign(
            cal, gf.active_videos(), keep=previous.assignment if previous else None
        )
        p.set_calibration(group_id, cal)
        _publish(state, group_id)
        info = calibration_info(state, group_id)
        assert info is not None
        return info


@router.delete("/groups/{group_id}/calibration", status_code=204)
def delete_calibration(group_id: str, state: StateDep):
    with state.lock:
        state.require_project().remove_calibration(group_id)
        _publish(state, group_id)


@router.put("/groups/{group_id}/calibration/assignment", response_model=CalibrationInfo)
def set_calibration_assignment(group_id: str, body: SetAssignmentRequest, state: StateDep):
    with state.lock:
        p = state.require_project()
        gf = p.groups[group_id]
        cal = p.calibrations.get(group_id)
        if cal is None:
            raise ApiError(404, "no_calibration", "the group has no calibration")
        assignment = dict(cal.assignment)
        for vid, choice in body.assignment.items():
            if vid not in gf.videos or not gf.videos[vid].is_active:
                raise ApiError(404, "not_found", f"video {vid} is not in the group")
            if choice is None:
                assignment.pop(vid, None)
                continue
            cal.camera(choice.camera_id)  # KeyError → 404
            # A camera moves: whichever video had it loses it.
            assignment = {k: a for k, a in assignment.items() if a.camera_id != choice.camera_id}
            assignment[vid] = CameraAssignment(
                camera_id=choice.camera_id, rescale=choice.rescale, matched_by=choice.matched_by
            )
        cal.assignment = assignment
        p.save_calibration(group_id)
        _publish(state, group_id)
        info = calibration_info(state, group_id)
        assert info is not None
        return info


@router.post("/groups/{group_id}/calibration/match-test", response_model=MatchTestResponse)
def test_calibration_assignment(group_id: str, state: StateDep):
    """Score every camera ↔ video assignment by the reprojection error of the group's labels.
    Changes nothing; apply the chosen one with ``PUT …/assignment``."""
    with state.lock:
        p = state.require_project()
        gf = p.groups[group_id]
        cal = p.calibrations.get(group_id)
        if cal is None:
            raise ApiError(404, "no_calibration", "the group has no calibration")
        assert p.store is not None
        videos = gf.active_videos()
        offsets = gf.group.sync.offsets if gf.group.sync else {}
        points = collect_points(p.store.rows(group_id, "labels"), videos, offsets)
        cal = cal.model_copy(deep=True)
    scores = score_assignments(cal, videos, points)  # outside the lock: can take a moment
    candidates = [
        AssignmentCandidate(
            assignment=s.assignment,
            rescaled=s.rescaled,
            median_error_px=_finite(s.median_error_px),
            mean_error_px=_finite(s.mean_error_px),
            points=s.points,
            failed_points=s.failed_points,
        )
        for s in scores
    ]
    ambiguous = len(scores) > 1 and not (
        scores[1].median_error_px > 2 * max(scores[0].median_error_px, 0.5)
    )
    return MatchTestResponse(candidates=candidates, ambiguous=ambiguous)


# ---------------------------------------------------------------------------
# Geometry at a moment: projections, reprojection errors, accepting projections
# ---------------------------------------------------------------------------


class ViewGeometryOut(BaseModel):
    video_id: str
    frame_index: int
    has_observation: bool
    independent: bool
    projection: tuple[float, float] | None
    outside: bool
    error_px: float | None
    loo_error_px: float | None
    others_error_px: float | None
    suspect: bool


class KeypointGeometryOut(BaseModel):
    keypoint_id: str
    point: tuple[float, float, float] | None
    independent_views: int
    views: list[ViewGeometryOut]


class MomentGeometryResponse(BaseModel):
    frame: int
    calibrated: list[str]
    threshold_px: float
    keypoints: list[KeypointGeometryOut]


class AcceptProjectionsRequest(BaseModel):
    frame: int
    """Shared frame index of the moment (synchronized groups)."""
    video_ids: list[str] | None = None
    """Views to fill; default all calibrated views."""
    keypoint_ids: list[str] | None = None
    """Keypoints to accept; default all with a projection."""


class AcceptProjectionsResponse(ActionResponse):
    accepted: int
    skipped_existing: int


def _moment(state: AppState, group_id: str, frame: int) -> MomentGeometry:
    p = state.require_project()
    gf = p.groups[group_id]
    cal = p.calibrations.get(group_id)
    if cal is None:
        raise ApiError(404, "no_calibration", "the group has no calibration")
    if gf.group.kind != "synchronized":
        raise ApiError(409, "not_synchronized", "geometry needs a synchronized group")
    assert p.store is not None
    offsets = gf.group.sync.offsets if gf.group.sync else {}
    labels_at = {}
    for v in gf.active_videos():
        rows = p.store.frame_rows(
            group_id, "labels", v.video_id, frame + offsets.get(v.video_id, 0)
        )
        labels_at[v.video_id] = {key[2]: row for key, row in rows.items()}
    keypoints = [k.keypoint_id for k in p.skeleton.active]
    threshold = p.file.settings.reprojection_threshold_px
    return moment_geometry(gf, cal, labels_at, frame, keypoints, threshold)


@router.get("/groups/{group_id}/geometry/moment", response_model=MomentGeometryResponse)
def get_moment_geometry(group_id: str, frame: int, state: StateDep):
    """Triangulated keypoints at shared frame ``frame``: projections into views without a
    label, reprojection and leave-one-out errors for independent labels."""
    with state.lock:
        m = _moment(state, group_id, frame)
        threshold = state.require_project().file.settings.reprojection_threshold_px
    return MomentGeometryResponse(
        frame=m.shared_index,
        calibrated=m.calibrated,
        threshold_px=threshold,
        keypoints=[
            KeypointGeometryOut(
                keypoint_id=k.keypoint_id,
                point=k.point,
                independent_views=k.independent_views,
                views=[ViewGeometryOut(**vars(v)) for v in k.views],
            )
            for k in m.keypoints
        ],
    )


@router.post(
    "/groups/{group_id}/geometry/accept-projections", response_model=AcceptProjectionsResponse
)
def accept_projections(group_id: str, body: AcceptProjectionsRequest, state: StateDep):
    """Store the moment's projections as labels (``origin=accepted_projection``) in views that
    have none: one undo step. Computed here from the stored labels, not sent by the client."""
    with state.lock:
        p = state.require_project()
        m = _moment(state, group_id, body.frame)
        cal = p.calibrations[group_id]
        videos = set(body.video_ids) if body.video_ids is not None else None
        keypoints = set(body.keypoint_ids) if body.keypoint_ids is not None else None
        observations = [
            Observation(
                video_id=v.video_id,
                frame_index=v.frame_index,
                keypoint_id=k.keypoint_id,
                x=v.projection[0],
                y=v.projection[1],
                visibility="visible",
                origin="accepted_projection",
                source_ref=f"calibration:{cal.calibration_id}",
            )
            for k in m.keypoints
            if keypoints is None or k.keypoint_id in keypoints
            for v in k.views
            if v.projection is not None and (videos is None or v.video_id in videos)
        ]
        assert state.labeling is not None
        result, skipped = state.labeling.accept_projections(group_id, observations)
        response = _changed(state, group_id, result)
    return AcceptProjectionsResponse(
        **response.model_dump(), accepted=len(observations) - skipped, skipped_existing=skipped
    )


class PointErrorOut(BaseModel):
    video_id: str
    frame_index: int
    shared_index: int
    keypoint_id: str
    error_px: float
    suspect: bool


class KeypointErrorStats(BaseModel):
    keypoint_id: str
    count: int
    median_px: float
    p95_px: float
    max_px: float
    over_threshold: int
    bins: list[int]
    """Equal-width bins over ``[0, histogram_max_px)``."""
    overflow: int
    """Errors of ``histogram_max_px`` or more."""


class GroupReprojectionQA(BaseModel):
    threshold_px: float
    median_error_px: float | None
    """Over every independent label in a triangulated point: the calibration's health. High
    everywhere means the calibration or the camera assignment is probably wrong."""
    labels: int
    points: int
    moments: int
    calibrated_views: int
    over_threshold: int
    histogram_max_px: float
    by_keypoint: list[KeypointErrorStats]
    """In skeleton order."""
    outliers: list[PointErrorOut]
    """Worst first, at most ``limit``."""


@router.get("/groups/{group_id}/geometry/qa", response_model=GroupReprojectionQA)
def get_reprojection_qa(group_id: str, state: StateDep, limit: int = 100):
    with state.lock:
        p = state.require_project()
        gf = p.groups[group_id]
        cal = p.calibrations.get(group_id)
        if cal is None:
            raise ApiError(404, "no_calibration", "the group has no calibration")
        assert p.store is not None
        active = {k.keypoint_id for k in p.skeleton.active}
        order = {k.keypoint_id: i for i, k in enumerate(p.skeleton.keypoints)}
        qa = reprojection_qa(
            gf,
            cal,
            list(p.store.rows(group_id, "labels").items()),
            p.file.settings.reprojection_threshold_px,
            active,
        )
    outliers = qa.outliers()
    return GroupReprojectionQA(
        threshold_px=qa.threshold_px,
        median_error_px=qa.median_error_px,
        labels=len(qa.errors),
        points=qa.points,
        moments=qa.moments,
        calibrated_views=qa.calibrated_views,
        over_threshold=len(outliers),
        histogram_max_px=histogram_max(qa.threshold_px),
        by_keypoint=sorted(
            (KeypointErrorStats(**vars(k)) for k in qa.by_keypoint()),
            key=lambda k: order.get(k.keypoint_id, len(order)),
        ),
        outliers=[PointErrorOut(**vars(e)) for e in outliers[: max(0, limit)]],
    )
