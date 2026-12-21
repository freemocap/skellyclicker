"""Models of the open project (07, ``backends/dlc/model_project.py``): named DLC projects in
``models/``, each with its runs grouped by snapshot (iteration). A run goes into the most
recently used compatible model unless it names one; a new model is for separate development."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
from skellyclicker.backends.dlc.adapter import bodyparts_of
from skellyclicker.backends.dlc.model_project import DlcModelProject, ModelRegistry
from skellyclicker.runs import runner as runs
from skellyclicker.runs import store
from skellyclicker.runs.models import RunRecord, RunState

router = APIRouter(tags=["models"])


class ModelRun(BaseModel):
    run_id: str
    name: str
    state: RunState
    iteration: int | None
    shuffle: int | None
    snapshot_id: str
    created_at: datetime
    net_type: str | None = None
    epochs: int | None = None
    test_rmse_px: float | None = None
    train_rmse_px: float | None = None


class ModelInfo(BaseModel):
    model_id: str
    name: str
    backend: str
    path: str
    keypoints: list[str]
    edges: list[list[str]]
    created_at: datetime
    last_used_at: datetime | None
    iterations: list[dict]  # [{iteration, snapshot_id, staged_at}]
    runs: list[ModelRun]  # newest first


class CreateModelRequest(BaseModel):
    name: str
    backend: str = "dlc"
    # Default: the project's active keypoints, in order (what a default snapshot exports).
    keypoint_ids: list[str] | None = None


class RenameModelRequest(BaseModel):
    name: str


def _run_summary(r: RunRecord) -> ModelRun:
    splits = r.evaluation.splits if r.evaluation else {}
    return ModelRun(
        run_id=r.run_id,
        name=r.name,
        state=r.state,
        iteration=r.iteration,
        shuffle=r.shuffle,
        snapshot_id=r.snapshot_id,
        created_at=r.created_at,
        net_type=r.config.get("net_type"),
        epochs=r.config.get("epochs"),
        test_rmse_px=splits["test"].rmse_px if "test" in splits else None,
        train_rmse_px=splits["train"].rmse_px if "train" in splits else None,
    )


def _info(model: DlcModelProject, records: list[RunRecord]) -> ModelInfo:
    reg: ModelRegistry = model.registry
    mine = [r for r in records if r.model_id == reg.model_id]
    return ModelInfo(
        model_id=reg.model_id,
        name=reg.name,
        backend=reg.backend,
        path=str(model.path),
        keypoints=reg.keypoints,
        edges=reg.edges,
        created_at=reg.created_at,
        last_used_at=reg.last_used_at,
        iterations=[e.model_dump(mode="json") for e in reg.iterations],
        runs=[_run_summary(r) for r in mine],
    )


def _records(state) -> list[RunRecord]:
    from skellyclicker.api.runs import _active

    return store.list_runs(state.require_project(), active=_active(state))


@router.get("/models", response_model=list[ModelInfo])
def list_models(state: StateDep):
    project = state.require_project()
    records = _records(state)
    models = DlcModelProject.list(project.root)
    return sorted(
        (_info(m, records) for m in models),
        key=lambda i: i.last_used_at or i.created_at,
        reverse=True,
    )


@router.get("/models/{model_id}", response_model=ModelInfo)
def get_model(model_id: str, state: StateDep):
    project = state.require_project()
    return _info(DlcModelProject.open(project.root, model_id), _records(state))


@router.post("/models", response_model=ModelInfo, status_code=201)
def create_model(body: CreateModelRequest, state: StateDep):
    """A new model for separate development (its own DLC project)."""
    with state.lock:
        project = state.require_project()
        runs.trainer(body.backend, state.envs)  # 404 for an unknown backend
        skeleton = project.skeleton
        ids = body.keypoint_ids or [k.keypoint_id for k in skeleton.active]
        unknown = [k for k in ids if not any(kp.keypoint_id == k for kp in skeleton.keypoints)]
        if unknown:
            raise ApiError(422, "invalid_request", f"unknown keypoints: {', '.join(unknown)}")
        keypoints, edges = bodyparts_of(skeleton, ids)
        model = DlcModelProject.create(
            project.root, name=body.name, backend=body.backend, keypoints=keypoints, edges=edges
        )
    state.bus.publish("models.changed", ["project"], {"model_id": model.registry.model_id})
    return _info(model, [])


@router.patch("/models/{model_id}", response_model=ModelInfo)
def rename_model(model_id: str, body: RenameModelRequest, state: StateDep):
    project = state.require_project()
    model = DlcModelProject.open(project.root, model_id)
    with model.lock:
        model.rename(body.name)
    state.bus.publish("models.changed", ["project"], {"model_id": model_id})
    return _info(model, _records(state))
