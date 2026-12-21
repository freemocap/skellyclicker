"""Importers (03 §Imports): each runs as an ``import`` job, as a dry run first, then applied."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

from fastapi import APIRouter
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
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
