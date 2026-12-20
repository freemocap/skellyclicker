from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from skellyclicker.api.deps import StateDep
from skellyclicker.jobs.runner import Job, JobState

router = APIRouter(tags=["jobs"])


@router.get("/jobs", response_model=list[Job])
def list_jobs(state: StateDep, state_filter: JobState | None = None):
    return state.jobs.list(state_filter)


@router.get("/jobs/{job_id}", response_model=Job)
def get_job(job_id: str, state: StateDep):
    return state.jobs.get(job_id)


@router.post("/jobs/{job_id}/cancel", response_model=Job)
def cancel_job(job_id: str, state: StateDep):
    return state.jobs.cancel(job_id)


@router.get("/jobs/{job_id}/log", response_class=PlainTextResponse)
def job_log(job_id: str, state: StateDep):
    state.jobs.get(job_id)  # 404 for unknown jobs
    path = state.jobs.log_path(job_id)
    return path.read_text() if path and path.exists() else ""
