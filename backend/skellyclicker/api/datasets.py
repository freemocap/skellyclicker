"""Dataset snapshots, exports and read-back review (03 §Datasets, 09)."""

from __future__ import annotations

import threading
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
from skellyclicker.datasets.export import (
    export_dir,
    export_snapshot,
    list_exports,
    load_export,
    review_page,
)
from skellyclicker.datasets.models import (
    ExportOptions,
    ExportSummary,
    ReviewItem,
    SnapshotSelection,
    SnapshotSummary,
    SplitSpec,
)
from skellyclicker.datasets.snapshot import (
    build_snapshot,
    list_snapshots,
    load_snapshot,
    save_snapshot,
    stale_items,
)
from skellyclicker.jobs.runner import Job, JobContext

router = APIRouter(tags=["datasets"])

_exporting: set[tuple[str, str]] = set()
_exporting_lock = threading.Lock()


class CreateSnapshotRequest(BaseModel):
    name: str = ""
    selection: SnapshotSelection = SnapshotSelection()
    split: SplitSpec = SplitSpec()
    parent_snapshot_id: str | None = None
    """Extend this snapshot: its items keep their splits (09 §Splits)."""
    dry_run: bool = False
    """Preview: counts and checks, nothing saved."""


class SnapshotDetail(SnapshotSummary):
    stale_items: int  # items whose labels changed in the project since the snapshot


class StartExportRequest(BaseModel):
    backend: Literal["dlc"] = "dlc"
    options: ExportOptions = ExportOptions()


class ExportStarted(BaseModel):
    job: Job


class ReviewPage(BaseModel):
    total: int
    items: list[ReviewItem]


@router.post("/datasets", response_model=SnapshotSummary, status_code=201)
def create_dataset(body: CreateSnapshotRequest, state: StateDep):
    with state.lock:
        project = state.require_project()
        parent = (
            load_snapshot(project, body.parent_snapshot_id) if body.parent_snapshot_id else None
        )
        snapshot = build_snapshot(project, body.name, body.selection, body.split, parent)
        if not body.dry_run:
            save_snapshot(project, snapshot)
            state.bus.publish("dataset.created", ["project"], {"snapshot_id": snapshot.snapshot_id})
        return SnapshotSummary.of(snapshot)


@router.get("/datasets", response_model=list[SnapshotSummary])
def list_datasets(state: StateDep):
    project = state.require_project()
    return [
        SnapshotSummary.of(s, list_exports(project, s.snapshot_id)) for s in list_snapshots(project)
    ]


@router.get("/datasets/{snapshot_id}", response_model=SnapshotDetail)
def get_dataset(snapshot_id: str, state: StateDep):
    with state.lock:
        project = state.require_project()
        s = load_snapshot(project, snapshot_id)
        summary = SnapshotSummary.of(s, list_exports(project, snapshot_id))
        return SnapshotDetail(**summary.model_dump(), stale_items=len(stale_items(project, s)))


@router.post("/datasets/{snapshot_id}/exports", response_model=ExportStarted, status_code=202)
def export_dataset(snapshot_id: str, body: StartExportRequest, state: StateDep):
    """Export to a framework's format as a job; the result is ``GET .../exports/{backend}``."""
    project = state.require_project()
    snapshot = load_snapshot(project, snapshot_id)
    frames = state.frames
    assert frames is not None
    key = (snapshot_id, body.backend)
    with _exporting_lock:
        if key in _exporting:
            raise ApiError(409, "busy", f"{body.backend} export of {snapshot_id} is running")
        _exporting.add(key)

    def run(ctx: JobContext) -> dict:
        try:
            summary = export_snapshot(
                project,
                snapshot,
                body.backend,
                body.options,
                lambda vid, i: frames.reader(vid).get(i),
                ctx.progress,
            )
        finally:
            with _exporting_lock:
                _exporting.discard(key)
        state.bus.publish(
            "dataset.exported", ["project"], {"snapshot_id": snapshot_id, "backend": body.backend}
        )
        errors = [c.check for c in summary.checks if c.level == "error"]
        return {"path": summary.path, "items": len(summary.manifest.items), "errors": errors}

    try:
        job = state.jobs.submit(
            "export", run, params={"snapshot_id": snapshot_id, "backend": body.backend}
        )
    except BaseException:
        with _exporting_lock:
            _exporting.discard(key)
        raise
    return ExportStarted(job=job)


@router.get("/datasets/{snapshot_id}/exports/{backend}", response_model=ExportSummary)
def get_dataset_export(snapshot_id: str, backend: str, state: StateDep):
    return load_export(state.require_project(), snapshot_id, backend)


@router.get("/datasets/{snapshot_id}/exports/{backend}/review", response_model=ReviewPage)
def review_dataset_export(
    snapshot_id: str,
    backend: str,
    state: StateDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    split: Literal["train", "val", "test"] | None = None,
):
    """Labeled images read back from the exported files (09 §Review viewer)."""
    total, items = review_page(
        state.require_project(), snapshot_id, backend, offset=offset, limit=limit, split=split
    )
    return ReviewPage(total=total, items=items)


@router.get(
    "/datasets/{snapshot_id}/exports/{backend}/files/{path:path}",
    response_class=FileResponse,
    responses={200: {"content": {"image/png": {}}}},
)
def dataset_export_file(snapshot_id: str, backend: str, path: str, state: StateDep):
    """An exported image, as the framework will read it (not from the frame server)."""
    folder = export_dir(state.require_project(), snapshot_id, backend).resolve()
    target = (folder / path).resolve()
    if not target.is_relative_to(folder) or target.suffix.lower() != ".png":
        raise ApiError(404, "not_found", f"no exported image {path}")
    if not target.exists():
        raise ApiError(404, "not_found", f"no exported image {path}")
    return FileResponse(target, media_type="image/png")
