from __future__ import annotations

from typing import Annotated

import numpy as np
from fastapi import APIRouter, Header, Query, Response
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.api.errors import no_project
from skellyclicker.core.models import Video
from skellyclicker.video.indexer import read_index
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
