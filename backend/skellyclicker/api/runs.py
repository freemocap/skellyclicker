"""Training runs (03 §Runs, 07).

``POST /runs`` plans the run (config validation + pre-flight checks): errors refuse it (422
``preflight_failed``), warnings need ``confirm_warnings: true`` (409 ``preflight_warnings``),
both with the warnings in ``details``. Otherwise the run starts as a ``train`` job on the
``gpu`` queue (one run at a time). Live progress goes out as ``run.*`` events on topics
``runs`` and ``run:<id>``; ``GET /runs/{id}/metrics?after_seq=`` gives the history.
"""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
from skellyclicker.datasets.export import export_snapshot
from skellyclicker.datasets.models import ExportOptions
from skellyclicker.datasets.snapshot import load_snapshot
from skellyclicker.jobs.runner import Job, JobCancelled, JobContext
from skellyclicker.runs import runner as runs
from skellyclicker.runs import store
from skellyclicker.runs.models import HealthWarning, MetricPoint, RunRecord

router = APIRouter(tags=["runs"])

# Held from saving a new run's record until its job is submitted, so that listing runs in
# between doesn't take the new run for one interrupted by a restart.
_starting = threading.Lock()


class TrainingConfigInfo(BaseModel):
    backend: str
    display_name: str
    json_schema: dict[str, Any]
    defaults: dict[str, Any]


class StartRunRequest(BaseModel):
    snapshot_id: str
    backend: str = "dlc"
    name: str = ""
    config: dict[str, Any] = {}
    confirm_warnings: bool = False
    model_id: str | None = None  # None: the most recently used compatible model, or a new one


class RunStarted(BaseModel):
    run: RunRecord
    job: Job
    warnings: list[HealthWarning]


@router.get("/backends/{name}/training-config", response_model=TrainingConfigInfo)
def get_training_config(name: str, state: StateDep):
    """The backend's training parameters: JSON Schema (drives the form) and defaults."""
    t = runs.trainer(name, state.envs)
    return TrainingConfigInfo(
        backend=name,
        display_name=t.display_name,
        json_schema=t.config_model.model_json_schema(),
        defaults=t.config_model().model_dump(),
    )


@router.post("/runs/preflight", response_model=list[HealthWarning])
def preflight_run(body: StartRunRequest, state: StateDep):
    """The checks ``POST /runs`` would make, without starting anything."""
    with state.lock:
        project = state.require_project()
        _, warnings = runs.plan_run(
            project,
            state.envs,
            snapshot_id=body.snapshot_id,
            backend=body.backend,
            config=body.config,
            name=body.name,
            model_id=body.model_id,
        )
    return warnings


@router.post("/runs", response_model=RunStarted, status_code=202)
def start_run(body: StartRunRequest, state: StateDep):
    with state.lock:
        project = state.require_project()
        record, warnings = runs.plan_run(
            project,
            state.envs,
            snapshot_id=body.snapshot_id,
            backend=body.backend,
            config=body.config,
            name=body.name,
            model_id=body.model_id,
        )
        try:
            runs.check_preflight(warnings, confirmed=body.confirm_warnings)
        except runs.PreflightError as e:
            details = {"warnings": [w.model_dump(mode="json") for w in e.warnings]}
            if e.blocking:
                raise ApiError(422, "preflight_failed", str(e), details) from None
            raise ApiError(409, "preflight_warnings", str(e), details) from None
        record.warnings = list(warnings)
        runs.assign_run_id(project, record)
        frames = state.frames
        t = runs.trainer(body.backend, state.envs)

    run_id = record.run_id
    topics = ["runs", f"run:{run_id}"]

    def publish(event: str, data: dict[str, Any]) -> None:
        state.bus.publish(event, topics, {"run_id": run_id, **data})

    def export() -> None:
        assert frames is not None
        export_snapshot(
            project,
            load_snapshot(project, record.snapshot_id),
            t.dataset_format,
            ExportOptions(),
            lambda vid, i: frames.reader(vid).get(i),
        )
        state.bus.publish(
            "dataset.exported",
            ["project"],
            {"snapshot_id": record.snapshot_id, "backend": t.dataset_format},
        )

    def run(ctx: JobContext) -> dict:
        record.job_id = ctx.job_id  # this thread is the only one writing the record now
        execution = runs.RunExecution(
            project,
            state.envs,
            record,
            publish=publish,
            export=export,
            job_progress=lambda f, m: ctx.progress(f, m) if not ctx.cancel_event.is_set() else None,
            job_log=ctx.log,
            cancelled=ctx.cancel_event.is_set,
        )
        done = execution.run()
        if done.state == "cancelled":
            raise JobCancelled()
        if done.state == "failed" and done.error is not None:
            raise ApiError(422, done.error.code, done.error.message)
        return {"run_id": run_id, "state": done.state, "message": done.message}

    started = record.model_copy(deep=True)  # before the job thread starts changing it
    with _starting:
        store.save_record(project, record)
        job = _submit(state, run, record, body.backend)
    started.job_id = job.job_id
    state.bus.publish("run.created", ["runs"], {"run_id": run_id})
    return RunStarted(run=started, job=job, warnings=warnings)


def _submit(state, run, record: RunRecord, backend: str) -> Job:
    return state.jobs.submit(
        "train",
        run,
        params={"run_id": record.run_id, "snapshot_id": record.snapshot_id, "backend": backend},
        resource="gpu",
        message=f"Training {record.name}",
    )


def _active(state) -> set[str]:
    with _starting:
        return {
            j.params.get("run_id", "")
            for j in state.jobs.list()
            if j.kind == "train" and j.state in ("queued", "running")
        }


@router.get("/runs", response_model=list[RunRecord])
def list_runs(state: StateDep):
    return store.list_runs(state.require_project(), active=_active(state))


@router.get("/runs/{run_id}", response_model=RunRecord)
def get_run(run_id: str, state: StateDep):
    return store.load_record(state.require_project(), run_id, active=_active(state))


@router.get("/runs/{run_id}/metrics", response_model=list[MetricPoint])
def get_run_metrics(run_id: str, state: StateDep, after_seq: int = -1):
    """Metric history; with ``after_seq``, only newer points (to fill a gap after reconnecting)."""
    project = state.require_project()
    store.load_record(project, run_id)
    return store.read_metrics(project, run_id, after_seq=after_seq)


@router.get("/runs/{run_id}/log", response_model=list[str])
def get_run_log(run_id: str, state: StateDep, lines: int = Query(200, ge=1, le=10_000)):
    project = state.require_project()
    store.load_record(project, run_id)
    return store.log_tail(project, run_id, lines)


@router.post("/runs/{run_id}/cancel", response_model=RunRecord)
def cancel_run(run_id: str, state: StateDep):
    """Ask the run to stop: at the end of the current epoch, or forcibly after a grace period."""
    project = state.require_project()
    record = store.load_record(project, run_id)
    if record.job_id:
        try:
            state.jobs.cancel(record.job_id)
        except KeyError:
            pass
    return store.load_record(project, run_id, active=_active(state))
