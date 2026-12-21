"""Whole-video prediction in the background (08 §Batch inference, first step).

It runs as a job, through the run's live session: the model that's already loaded, so there is
never a second copy in memory. It's polite by construction:

- **Lowest priority.** Its requests are ``background``: they wait while anything on screen or
  looked-ahead is waiting, and each request is sized to take about ``TARGET_REQUEST_S``, so a
  frame you step to waits at most about that long behind it.
- **Pace.** After each request it rests in proportion to the work: at ``low`` the model works
  a quarter of the time, at ``medium`` half, at ``full`` all of it.
- **Training first.** While a training run is going it pauses (they'd share the GPU).
- **Only what's missing.** Frames already predicted are skipped, so stopping and starting again
  carries on where it stopped; ``stride`` predicts only every n-th frame.
- **Off is off.** Nothing starts it but the user; cancelling the job stops it after the request
  in flight; unloading the model (another run chosen, predictions off, project closed) stops it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from skellyclicker.api.errors import ApiError
from skellyclicker.inference.predictions import PredictionStore
from skellyclicker.inference.sessions import InferenceSession, VideoInput
from skellyclicker.jobs.runner import JobContext

Pace = Literal["low", "medium", "full"]
DUTY: dict[str, float] = {"low": 0.25, "medium": 0.5, "full": 1.0}
TARGET_REQUEST_S = 1.0
MAX_CHUNK = 32
FLUSH_S = 10.0
TRAINING_POLL_S = 5.0
READY_TIMEOUT_S = 600.0


@dataclass
class BackgroundVideo:
    video_id: str
    name: str
    input: VideoInput
    version: str
    frame_count: int


def predict_videos(
    ctx: JobContext,
    *,
    run_id: str,
    videos: list[BackgroundVideo],
    stride: int,
    pace: Pace,
    store: PredictionStore,
    session_of: Callable[[], InferenceSession | None],
    training_running: Callable[[], bool],
    on_saved: Callable[[str], None] = lambda video_id: None,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    duty = DUTY[pace]
    session = session_of()
    if session is None:
        raise ApiError(409, "session_closed", "the model isn't loaded")
    ctx.progress(None, "Waiting for the model to load")
    if not session.wait_ready(READY_TIMEOUT_S):
        raise ApiError(409, "session_failed", session.info.error or "the model couldn't load")

    todo = {
        v.video_id: sorted(
            set(range(0, v.frame_count, stride)) - set(store.frames(run_id, v.video_id, v.version))
        )
        for v in videos
    }
    total = sum(len(f) for f in todo.values())
    done = 0
    per_frame: float | None = None  # seconds of model time per frame (moving average)
    client = f"background:{ctx.job_id}"

    def rest(seconds: float) -> None:
        if seconds > 0 and ctx.cancel_event.wait(seconds):
            ctx.check_cancelled()

    def report(message: str) -> None:
        ctx.progress(done / total if total else 1.0, message)

    for video in videos:
        frames = todo[video.video_id]
        i = 0
        last_flush = clock()
        unsaved = False
        try:
            while i < len(frames):
                ctx.check_cancelled()
                while training_running():
                    report("Paused while a model trains")
                    rest(TRAINING_POLL_S)
                current = session_of()
                if current is not session or session.info.state != "ready":
                    raise ApiError(
                        409,
                        "session_closed",
                        "Stopped: the model was unloaded (another model was chosen, or "
                        "predictions were turned off)",
                    )
                size = 4 if per_frame is None else int(TARGET_REQUEST_S / max(per_frame, 1e-3))
                chunk = frames[i : i + max(1, min(MAX_CHUNK, size))]
                stats: dict[str, float] = {}
                got = session.predict(
                    video.input, chunk, client=client, priority="background", stats=stats
                )
                store.put(run_id, video.video_id, video.version, got, write=False)
                unsaved = True
                i += len(chunk)
                done += len(chunk)
                work = stats.get("seconds", 0.0)
                sample = work / len(chunk)
                per_frame = sample if per_frame is None else 0.7 * per_frame + 0.3 * sample
                if clock() - last_flush >= FLUSH_S:
                    store.flush(run_id, video.video_id, video.version)
                    on_saved(video.video_id)
                    last_flush, unsaved = clock(), False
                left = (total - done) * per_frame / duty
                report(
                    f"{video.name}: {i}/{len(frames)} frames"
                    + (f" · about {_duration(left)} left" if done < total else "")
                )
                rest(work * (1 / duty - 1))
        finally:
            if unsaved:
                store.flush(run_id, video.video_id, video.version)
                on_saved(video.video_id)
    return {"predicted": done, "frames": total, "videos": len(videos)}


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds))} s"
    if seconds < 90 * 60:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"
