"""Importers (03 §Imports): each runs as an ``import`` job, as a dry run first, then applied."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

from fastapi import APIRouter
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
from skellyclicker.importers.dlc import (
    DlcImportReport,
    DlcImportRequest,
    project_root,
    run_dlc_import,
)
from skellyclicker.importers.legacy import (
    LegacyImportReport,
    LegacyImportRequest,
    read_legacy_csv,
    read_tracked_points,
    run_legacy_import,
)
from skellyclicker.jobs.runner import Job, JobContext

router = APIRouter(tags=["imports"])


class ImportStarted(BaseModel):
    job: Job


@router.post("/imports/legacy-csv", response_model=ImportStarted, status_code=202)
def import_legacy_csv(body: LegacyImportRequest, state: StateDep):
    """Labels from the original app's CSV (+ ``tracked_points.json``). With ``dry_run`` (the
    default) nothing changes and the job's report (``GET /imports/{job_id}/report``) says what
    would. Applying writes one ``import`` action (one undo step) and may add keypoints."""
    with state.lock:
        project = state.require_project()
        labeling = state.require_labeling()
        frames = state.frames
        assert frames is not None
        if body.group_id not in project.groups:
            raise ApiError(404, "not_found", f"no such group: {body.group_id}")
    # Fail fast on files that can't be read, instead of in the job.
    read_legacy_csv(body.csv_path)
    if body.tracked_points_path:
        read_tracked_points(body.tracked_points_path)

    @contextlib.contextmanager
    def project_lock() -> Iterator[None]:
        with state.lock:
            if state.project is not project:
                raise ApiError(409, "project_changed", "the project was closed during the import")
            yield

    def run(ctx: JobContext) -> dict:
        report = run_legacy_import(
            project,
            labeling,
            body,
            ours=lambda video_id, i: frames.reader(video_id).get(i),
            lock=project_lock,
            progress=ctx.progress,
        )
        if report.applied:
            with project_lock():
                state.note_edit(body.group_id)
            if report.keypoints_added:
                state.bus.publish("project.changed", ["project"], {"skeleton": True})
            if report.action_id:
                state.bus.publish("labels.changed", [f"labels:{body.group_id}"], {
                    "group_id": body.group_id, "action_id": report.action_id, "action": "import",
                    "frames": [],  # many; clients refetch
                })  # fmt: skip
        return report.model_dump(mode="json")

    params = {"group_id": body.group_id, "csv_path": body.csv_path, "dry_run": body.dry_run}
    return ImportStarted(job=state.jobs.submit("import", run, params=params))


@router.get("/imports/{job_id}/report", response_model=LegacyImportReport)
def import_report(job_id: str, state: StateDep):
    job = state.jobs.get(job_id)
    if job.kind != "import":
        raise ApiError(404, "not_found", f"job {job_id} is not an import")
    if job.result is None:
        raise ApiError(409, "not_ready", f"import job {job_id} is {job.state}")
    return LegacyImportReport.model_validate(job.result)


@router.post("/imports/dlc", response_model=ImportStarted, status_code=202)
def import_dlc_project(body: DlcImportRequest, state: StateDep):
    """Labels (and the trained model) of a DeepLabCut project (01 §Importers). Each
    ``labeled-data`` folder goes on a matching video of the project, a video file found on disk
    (added to the group), or an image set of its images. With ``dry_run`` (the default) nothing
    changes and ``GET /imports/dlc/{job_id}/report`` says what would."""
    with state.lock:
        project = state.require_project()
        labeling = state.require_labeling()
        frames = state.frames
        assert frames is not None
    project_root(body.dlc_path)  # fail fast on a folder that isn't a DeepLabCut project

    @contextlib.contextmanager
    def project_lock() -> Iterator[None]:
        with state.lock:
            if state.project is not project:
                raise ApiError(409, "project_changed", "the project was closed during the import")
            yield

    def run(ctx: JobContext) -> dict:
        report = run_dlc_import(
            project,
            labeling,
            body,
            ours=lambda video_id, i: frames.reader(video_id).get(i),
            lock=project_lock,
            progress=ctx.progress,
        )
        if report.applied:
            from skellyclicker.api.groups import submit_verify

            with project_lock():
                for group_id in report.action_ids:
                    state.note_edit(group_id)
            for video_id in report.new_video_ids:
                video = project.video(video_id)
                state.bus.publish(
                    "video.indexed",
                    ["videos", f"group:{video.group_id}"],
                    {
                        "video_id": video_id,
                        "group_id": video.group_id,
                        "status": video.index_status,
                    },
                )
                submit_verify(state, project, video_id)
            state.bus.publish("project.changed", ["project"], {"skeleton": True})
            for group_id, action_id in report.action_ids.items():
                state.bus.publish("labels.changed", [f"labels:{group_id}"], {
                    "group_id": group_id, "action_id": action_id, "action": "import", "frames": [],
                })  # fmt: skip
            if report.model.model_id:
                for run in report.model.runs:
                    state.bus.publish("run.created", ["runs"], {"run_id": run.run_id})
                state.bus.publish(
                    "models.changed", ["project"], {"model_id": report.model.model_id}
                )
        return report.model_dump(mode="json")

    params = {"dlc_path": body.dlc_path, "dry_run": body.dry_run}
    return ImportStarted(job=state.jobs.submit("import", run, params=params))


@router.get("/imports/dlc/{job_id}/report", response_model=DlcImportReport)
def dlc_import_report(job_id: str, state: StateDep):
    job = state.jobs.get(job_id)
    if job.kind != "import" or "dlc_path" not in job.params:
        raise ApiError(404, "not_found", f"job {job_id} is not a DeepLabCut import")
    if job.result is None:
        raise ApiError(409, "not_ready", f"import job {job_id} is {job.state}")
    return DlcImportReport.model_validate(job.result)
