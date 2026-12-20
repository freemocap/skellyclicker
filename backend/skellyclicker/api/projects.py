from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.core.models import ProjectSettings, SessionRecord, Skeleton
from skellyclicker.core.project import Project

router = APIRouter(tags=["projects"])


class ProjectInfo(BaseModel):
    path: str
    project_id: str
    name: str
    created_at: datetime
    schema_version: int
    skeleton: Skeleton
    settings: ProjectSettings
    video_root_hints: list[str]
    session: SessionRecord | None

    @classmethod
    def of(cls, p: Project) -> ProjectInfo:
        f = p.file
        return cls(
            path=str(p.root), project_id=f.project_id, name=f.name, created_at=f.created_at,
            schema_version=f.schema_version, skeleton=f.skeleton, settings=f.settings,
            video_root_hints=f.video_root_hints, session=p.session,
        )  # fmt: skip


class CreateProjectRequest(BaseModel):
    path: str
    name: str
    skeleton: Skeleton | None = None
    keypoint_names: list[str] | None = None  # shortcut instead of a full skeleton
    settings: ProjectSettings | None = None


class OpenProjectRequest(BaseModel):
    path: str
    session_label: str = ""


class PatchProjectRequest(BaseModel):
    name: str | None = None
    settings: ProjectSettings | None = None
    video_root_hints: list[str] | None = None


class SkeletonUpdate(BaseModel):
    skeleton: Skeleton
    stale_complete_frames: int  # frames marked complete under the previous keypoint set


class RecentProject(BaseModel):
    path: str
    exists: bool


@router.get("/projects/recent", response_model=list[RecentProject])
def recent_projects(state: StateDep):
    return [
        RecentProject(path=p, exists=(Path(p) / "skellyclicker_project.json").exists())
        for p in state.user_state().recent_projects
    ]


@router.post("/projects", response_model=ProjectInfo, status_code=201)
def create_project(body: CreateProjectRequest, state: StateDep):
    if body.skeleton and body.keypoint_names:
        raise ValueError("give skeleton or keypoint_names, not both")
    skeleton = body.skeleton or (
        Skeleton.from_names(body.keypoint_names) if body.keypoint_names else None
    )
    return ProjectInfo.of(
        state.create_project(body.path, body.name, skeleton=skeleton, settings=body.settings)
    )


@router.post("/projects/open", response_model=ProjectInfo)
def open_project(body: OpenProjectRequest, state: StateDep):
    return ProjectInfo.of(state.open_project(body.path, session_label=body.session_label))


@router.post("/projects/close", status_code=204)
def close_project(state: StateDep):
    state.close_project()


@router.get("/project", response_model=ProjectInfo)
def get_project(state: StateDep):
    return ProjectInfo.of(state.require_project())


@router.patch("/project", response_model=ProjectInfo)
def patch_project(body: PatchProjectRequest, state: StateDep):
    with state.lock:
        p = state.require_project()
        if body.name is not None:
            p.file.name = body.name
        if body.settings is not None:
            p.file.settings = body.settings
        if body.video_root_hints is not None:
            p.file.video_root_hints = body.video_root_hints
        p.save_project()
        return ProjectInfo.of(p)


@router.get("/project/skeleton", response_model=Skeleton)
def get_skeleton(state: StateDep):
    return state.require_project().skeleton


@router.put("/project/skeleton", response_model=SkeletonUpdate)
def put_skeleton(body: Skeleton, state: StateDep):
    with state.lock:
        p = state.require_project()
        p.update_skeleton(body)
        labeling = state.require_labeling()
        stale = sum(
            pr.stale_complete_frames
            for gf in p.active_groups()
            for pr in labeling.progress(gf.group.group_id)
        )
        return SkeletonUpdate(skeleton=p.skeleton, stale_complete_frames=stale)
