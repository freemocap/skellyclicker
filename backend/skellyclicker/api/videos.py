from __future__ import annotations

from pathlib import Path
from typing import Annotated

import numpy as np
from fastapi import APIRouter, Header, Query, Response
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import ApiError, no_project
from skellyclicker.core.models import Video
from skellyclicker.jobs.runner import Job, JobContext
from skellyclicker.video.indexer import read_index
from skellyclicker.video.relink import RelinkCheck, RelinkHow, check_relink, find_moved
from skellyclicker.video.server import ImageFormat

router = APIRouter(tags=["videos"])


class PatchVideoRequest(BaseModel):
    include_in_datasets: bool | None = None
    camera_id: str | None = None


class IndexSummary(BaseModel):
    frame_count: int
    is_vfr: bool
    keyframes: int
    mean_keyframe_spacing: float | None
    method: str
    verified: bool
    time_base: str
    duration_s: float
    index_version: str
    warnings: list[str]


@router.get("/videos/{video_id}", response_model=Video)
def get_video(video_id: str, state: StateDep):
    return state.require_project().video(video_id)


@router.patch("/videos/{video_id}", response_model=Video)
def patch_video(video_id: str, body: PatchVideoRequest, state: StateDep):
    with state.lock:
        p = state.require_project()
        video = p.video(video_id)
        if body.include_in_datasets is not None:
            video.include_in_datasets = body.include_in_datasets
        if body.camera_id is not None:
            video.camera_id = body.camera_id
        p.save_group(video.group_id)
        return video


@router.get("/videos/{video_id}/index", response_model=IndexSummary)
def get_index(video_id: str, state: StateDep):
    p = state.require_project()
    video = p.video(video_id)
    stored = read_index(p.index_path(video_id))
    idx = stored.index
    keyframes = int(np.count_nonzero(idx.is_keyframe))
    times = idx.time_s
    return IndexSummary(
        frame_count=idx.frame_count,
        is_vfr=idx.is_vfr(),
        keyframes=keyframes,
        mean_keyframe_spacing=idx.frame_count / keyframes if keyframes else None,
        method=idx.method,
        verified=stored.verified,
        time_base=str(idx.time_base),
        duration_s=float(times[-1] - times[0]) if len(times) else 0.0,
        index_version=state.frames.index_version(video_id) if state.frames else "",
        warnings=video.index_warnings,
    )


FRAME_RESPONSES = {
    200: {
        "content": {"image/webp": {}, "image/jpeg": {}, "image/png": {}},
        "description": "The decoded frame, encoded as requested",
    }
}


@router.get(
    "/videos/{video_id}/frames/{frame_index}", response_class=Response, responses=FRAME_RESPONSES
)
def get_frame(
    video_id: str,
    frame_index: int,
    state: StateDep,
    format: ImageFormat = "jpeg",
    quality: Annotated[int, Query(ge=1, le=100)] = 92,
    max_dim: Annotated[int, Query(ge=0)] = 0,
    if_none_match: Annotated[str | None, Header()] = None,
    v: str | None = None,
):
    """Exactly frame ``frame_index`` of the video (docs/rewrite/components/02).

    Check ``X-Frame-Index`` against the request before placing labels on the image. Pass
    ``v=<X-Index-Version>`` (also in ``GET /videos/{id}/index``) to let the browser cache the
    image for good; without it, or after the index changes, the browser revalidates.
    """
    frames = state.frames
    if frames is None:
        raise no_project()
    encoded = frames.frame(video_id, frame_index, fmt=format, quality=quality, max_dim=max_dim)
    headers = {
        "X-Frame-Index": str(encoded.frame_index),
        "X-Frame-PTS": str(encoded.pts),
        "X-Source-Width": str(encoded.source_width),
        "X-Source-Height": str(encoded.source_height),
        "X-Index-Version": encoded.index_version,
        "ETag": encoded.etag,
        "Cache-Control": (
            "private, max-age=31536000, immutable"
            if v == encoded.index_version
            else "private, no-cache"
        ),
        "Access-Control-Expose-Headers": (
            "X-Frame-Index, X-Frame-PTS, X-Source-Width, X-Source-Height, X-Index-Version, ETag"
        ),
    }
    if if_none_match == encoded.etag:
        return Response(status_code=304, headers=headers)
    return Response(content=encoded.data, media_type=encoded.media_type, headers=headers)


# -- relinking (01 §Project, video/relink.py) ----------------------------------------


class RelinkRequest(BaseModel):
    paths: dict[str, str] = {}
    """video_id -> its new path (a file, or a folder for an image set): checked, and applied
    unless ``dry_run``."""
    roots: list[str] = []
    """Dry run: folders to search for the missing videos not in ``paths`` (besides the
    project's ``video_root_hints``). Applying adds them to the hints."""
    dry_run: bool = True


class RelinkItem(BaseModel):
    video_id: str
    group_id: str
    group_name: str
    name: str  # camera id or file name
    media: str
    old_path: str
    missing: bool
    new_path: str | None = None
    how: RelinkHow | None = None
    problem: str | None = None
    tried: list[str] = []  # candidates refused while searching
    applied: bool = False


class RelinkReport(BaseModel):
    items: list[RelinkItem]
    searched: list[str]
    truncated: bool = False  # the search stopped early: name a folder closer to the videos
    applied: bool = False


class RelinkStarted(BaseModel):
    job: Job


@router.post("/videos/relink", response_model=RelinkStarted, status_code=202)
def relink_videos(body: RelinkRequest, state: StateDep):
    """Point moved videos (and image sets) at their new place (job ``relink``). A path is
    accepted when it has the video's fingerprint, or its frames show the same pictures as the
    verified index; never a different video. A dry run also searches ``roots`` and the
    project's video folders for missing videos. Report: ``GET /videos/relink/{job_id}/report``."""
    with state.lock:
        project = state.require_project()
        for video_id in body.paths:
            project.video(video_id)  # 404 for an unknown video
        hints = list(project.file.video_root_hints)

    def stored(video_id: str):
        return read_index(project.index_path(video_id))

    def item(video: Video, **kw) -> RelinkItem:
        gf = project.groups[video.group_id]
        return RelinkItem(
            video_id=video.video_id,
            group_id=video.group_id,
            group_name=gf.group.name,
            name=video.camera_id or Path(video.path).name,
            media=video.media,
            old_path=video.path,
            missing=not Path(video.path).exists(),
            **kw,
        )

    def run(ctx: JobContext) -> dict:
        with state.lock:
            chosen = [project.video(v).model_copy() for v in body.paths]
            missing = [
                v.model_copy() for v in project.missing_videos() if v.video_id not in body.paths
            ]
        items: dict[str, RelinkItem] = {}
        checks: dict[str, tuple[Path, RelinkCheck]] = {}
        for video in chosen:
            path = Path(body.paths[video.video_id]).expanduser()
            check = check_relink(video, path, stored(video.video_id))
            checks[video.video_id] = (path, check)
            items[video.video_id] = item(
                video, new_path=str(path), how=check.how, problem=check.problem
            )
        roots = [Path(r).expanduser() for r in [*body.roots, *hints]]
        truncated = False
        if body.dry_run and missing:
            ctx.progress(None, f"searching for {len(missing)} missing video(s)")
            moved = find_moved(
                missing,
                roots,
                stored,
                progress=lambda i, n: ctx.progress(i / max(n, 1), f"checking {i + 1} of {n}"),
            )
            truncated = moved.truncated
            for video in missing:
                hit = moved.found.get(video.video_id)
                items[video.video_id] = item(
                    video,
                    new_path=str(hit[0]) if hit else None,
                    how=hit[1].how if hit else None,
                    problem=None if hit else "not found",
                    tried=moved.tried.get(video.video_id, [])[:5],
                )
        elif missing:
            for video in missing:
                items[video.video_id] = item(video)
        applied = False
        if not body.dry_run:
            with state.lock:
                if state.project is not project:
                    raise ApiError(409, "project_changed", "the project was closed")
                for video_id, (path, check) in checks.items():
                    if not check.ok or check.fingerprint is None:
                        continue
                    video = project.relink_video(video_id, path, check.fingerprint)
                    if state.frames is not None:
                        state.frames.forget(video_id)
                    items[video_id].applied = applied = True
                    items[video_id].new_path = video.path
                    state.bus.publish(
                        "video.relinked",
                        ["videos", f"group:{video.group_id}"],
                        {"video_id": video_id, "group_id": video.group_id, "path": video.path},
                    )
                if applied:
                    for root in body.roots:
                        if Path(root).expanduser().is_dir():
                            project.add_video_root_hint(root)
        report = RelinkReport(
            items=list(items.values()),
            searched=[str(r) for r in roots if r.is_dir()],
            truncated=truncated,
            applied=applied,
        )
        return report.model_dump(mode="json")

    params = {"dry_run": body.dry_run, "videos": len(body.paths)}
    return RelinkStarted(job=state.jobs.submit("relink", run, params=params))


@router.get("/videos/relink/{job_id}/report", response_model=RelinkReport)
def relink_report(job_id: str, state: StateDep):
    job = state.jobs.get(job_id)
    if job.kind != "relink":
        raise ApiError(404, "not_found", f"job {job_id} is not a relink job")
    if job.result is None:
        raise ApiError(409, "not_ready", f"relink job {job_id} is {job.state}")
    return RelinkReport.model_validate(job.result)
