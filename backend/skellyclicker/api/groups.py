from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError
from skellyclicker.api.state import AppState
from skellyclicker.core.models import GroupKind, SyncInfo, Video, VideoGroup
from skellyclicker.core.project import Project
from skellyclicker.jobs.runner import Job, JobContext
from skellyclicker.video.indexer import verify_video_index

router = APIRouter(tags=["groups"])


class GroupSummary(BaseModel):
    group: VideoGroup
    videos: list[Video]  # active videos, display order
    removed_videos: list[Video]  # removed with "ignore its data"
    problems: list[str]
    missing_video_ids: list[str]  # active videos whose file or folder isn't at its path
    shared_frame_range: tuple[int, int] | None  # synchronized groups only
    labeled_frames: int
    complete_frames: int


class CreateGroupRequest(BaseModel):
    name: str | None = None
    """Default: "Group N", the first number not already used."""
    kind: GroupKind
    tags: list[str] = []
    sync: SyncInfo | None = None
    allow_length_mismatch: bool = False


class PatchGroupRequest(BaseModel):
    name: str | None = None
    tags: list[str] | None = None
    notes: str | None = None
    include_in_datasets: bool | None = None
    kind: GroupKind | None = None
    sync: SyncInfo | None = None
    allow_length_mismatch: bool | None = None


class AddVideosRequest(BaseModel):
    paths: list[str]
    camera_ids: list[str | None] | None = None
    previous_data: Literal["ask", "restore", "start_fresh"] = "ask"


class AddVideosResponse(BaseModel):
    job: Job
    videos: list[Video]  # as planned; frame counts final once the job succeeds


def summarize(state: AppState, group_id: str) -> GroupSummary:
    p = state.require_project()
    gf = p.groups[group_id]
    progress = state.require_labeling().progress(group_id) if gf.group.removed_at is None else []
    return GroupSummary(
        group=gf.group,
        videos=gf.active_videos(),
        removed_videos=[v for v in gf.videos.values() if not v.is_active],
        problems=p.group_problems(group_id),
        missing_video_ids=[v.video_id for v in p.missing_videos(group_id)],
        shared_frame_range=p.shared_frame_range(group_id)
        if gf.group.kind == "synchronized"
        else None,
        labeled_frames=sum(x.labeled_frames for x in progress),
        complete_frames=sum(x.complete_frames for x in progress),
    )


@router.get("/groups", response_model=list[GroupSummary])
def list_groups(
    state: StateDep,
    tag: Annotated[list[str], Query()] = [],  # noqa: B006
    include_removed: bool = False,
):
    with state.lock:
        p = state.require_project()
        groups = p.groups.values() if include_removed else p.active_groups()
        return [summarize(state, g.group.group_id) for g in groups if set(tag) <= set(g.group.tags)]


def default_group_name(project: Project) -> str:
    taken = {g.group.name for g in project.groups.values()}
    n = 1
    while f"Group {n}" in taken:
        n += 1
    return f"Group {n}"


@router.post("/groups", response_model=GroupSummary, status_code=201)
def create_group(body: CreateGroupRequest, state: StateDep):
    with state.lock:
        project = state.require_project()
        g = project.create_group(
            body.name.strip() if body.name and body.name.strip() else default_group_name(project),
            body.kind,
            tags=body.tags,
            sync=body.sync,
            allow_length_mismatch=body.allow_length_mismatch,
        )
        return summarize(state, g.group_id)


@router.get("/groups/{group_id}", response_model=GroupSummary)
def get_group(group_id: str, state: StateDep):
    with state.lock:
        return summarize(state, group_id)


@router.patch("/groups/{group_id}", response_model=GroupSummary)
def patch_group(group_id: str, body: PatchGroupRequest, state: StateDep):
    with state.lock:
        p = state.require_project()
        gf = p.groups[group_id]
        if body.kind is not None and body.kind != gf.group.kind:
            p.set_group_kind(group_id, body.kind)  # runs the sync check
        if body.sync is not None or body.allow_length_mismatch is not None:
            p.set_sync(
                group_id,
                body.sync or gf.group.sync or SyncInfo(),
                allow_length_mismatch=body.allow_length_mismatch,
            )
        changed = False
        for field in ("name", "tags", "notes"):
            value = getattr(body, field)
            if value is not None:
                setattr(gf.group, field, value)
                changed = True
        if changed:
            p.save_group(group_id)
        if body.include_in_datasets is not None:
            p.set_included(group_id, body.include_in_datasets)
        return summarize(state, group_id)


@router.delete("/groups/{group_id}", status_code=204)
def delete_group(group_id: str, state: StateDep, data: Literal["ignore", "delete"] = "ignore"):
    with state.lock:
        p = state.require_project()
        video_ids = list(p.groups[group_id].videos)
        p.remove_group(group_id, data=data)
        if state.frames:
            for vid in video_ids:
                state.frames.forget(vid)


@router.post("/groups/{group_id}/videos", response_model=AddVideosResponse, status_code=202)
def add_videos(group_id: str, body: AddVideosRequest, state: StateDep):
    """Checks run now (``needs_choice``, ``sync_check_failed``); indexing runs as a job."""
    on_match = {"ask": "ask", "restore": "restore", "start_fresh": "fresh"}[body.previous_data]
    with state.lock:
        project = state.require_project()
        plan = project.prepare_add_videos(
            group_id, body.paths, camera_ids=body.camera_ids, on_match=on_match
        )

    def run(ctx: JobContext) -> dict:
        try:
            project.index_add_plan(
                plan, progress=lambda i, n: ctx.progress(i / n, f"indexed {i}/{n} videos")
            )
            ctx.check_cancelled()
            with state.lock:
                if state.project is not project:
                    raise ApiError(409, "project_changed", "the project was closed while indexing")
                videos = project.commit_add_plan(plan)
        except BaseException:
            plan.discard(project)
            raise
        for v in plan.new:
            state.bus.publish(
                "video.indexed",
                ["videos", f"group:{group_id}"],
                {"video_id": v.video_id, "group_id": group_id, "status": v.index_status},
            )
            submit_verify(state, project, v.video_id)
        return {"video_ids": [v.video_id for v in videos]}

    job = state.jobs.submit("index", run, params={"group_id": group_id, "paths": body.paths})
    return AddVideosResponse(job=job, videos=plan.videos)


def submit_verify(state: AppState, project: Project, video_id: str) -> Job:
    def run(ctx: JobContext) -> dict:
        video = project.video(video_id)
        ctx.progress(None, f"verifying {video.camera_id or video.path}")
        report = verify_video_index(video.path, project.index_path(video_id))
        with state.lock:
            if state.project is not project:
                raise ApiError(409, "project_changed", "the project was closed while verifying")
            project.apply_verification(video_id, report)
            if state.frames:
                state.frames.forget(video_id)
            status = project.video(video_id).index_status
        state.bus.publish(
            "video.indexed",
            ["videos", f"group:{video.group_id}"],
            {"video_id": video_id, "group_id": video.group_id, "status": status, "verified": True},
        )
        return {"video_id": video_id, "rebuilt": report.rebuilt, "status": status}

    return state.jobs.submit("verify", run, params={"video_id": video_id})


@router.delete("/groups/{group_id}/videos/{video_id}", status_code=204)
def remove_video(
    group_id: str, video_id: str, state: StateDep, data: Literal["ignore", "delete"] = "ignore"
):
    with state.lock:
        state.require_project().remove_video(group_id, video_id, data=data)
        if state.frames:
            state.frames.forget(video_id)
