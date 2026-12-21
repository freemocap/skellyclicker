"""Live inference sessions (08 §Session model).

A session is one resident worker (``serve``) holding one run's checkpoint. Requests are frame
lists for one video; the worker decodes them itself with ``skellyclicker_frames`` from a
numpy copy of our frame index, so its frames are ours by construction (02 §Inference-time
alignment). One request runs at a time. ``visible`` requests (what is on screen) go before
``lookahead`` ones, which go before ``background`` ones (whole-video prediction, which only
gets the model while nobody is waiting for it). A client's request is dropped once that client
has asked for something newer (stale-drop), so scrubbing never builds a queue.

Only one session runs at a time (GPU memory): starting one closes the others. A session
closes itself after ``IDLE_S`` without requests.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from skellyclicker.backends.worker import WorkerCancelled, WorkerError, WorkerProcess
from skellyclicker.core.models import utc_now
from skellyclicker.inference.predictions import Point

log = logging.getLogger(__name__)

IDLE_S = 20 * 60.0
REPLY_TIMEOUT_S = 180.0  # the first request can include the device's warm-up
UNRESPONSIVE_S = 120.0

SessionState = Literal["starting", "ready", "failed", "closed"]
Priority = Literal["visible", "lookahead", "background"]
_RANK: dict[str, int] = {"visible": 0, "lookahead": 1, "background": 2}


class SessionInfo(BaseModel):
    run_id: str
    model_id: str | None
    checkpoint: str
    state: SessionState
    message: str = ""
    device: str | None = None
    error: str | None = None
    started_at: datetime
    served_frames: int = 0


class SessionError(Exception):
    def __init__(self, message: str, code: str = "inference_failed") -> None:
        super().__init__(message)
        self.code = code


class Superseded(Exception):
    """The client asked for something newer before this request ran."""


@dataclass
class VideoInput:
    path: Path  # the video file
    index_npz: Path  # numpy copy of our frame index (skellyclicker_frames.index.save_npz)


class InferenceSession:
    def __init__(
        self,
        *,
        run_id: str,
        model_id: str | None,
        checkpoint: Path,
        python: Path,
        module: str,
        request: dict[str, Any],
        keypoint_ids: list[str | None],
        log_path: Path,
        on_change: Callable[[SessionInfo], None] = lambda info: None,
    ) -> None:
        self.keypoint_ids = keypoint_ids  # the model's keypoint order -> our ids (None: unknown)
        self.info = SessionInfo(
            run_id=run_id,
            model_id=model_id,
            checkpoint=str(checkpoint),
            state="starting",
            message="Starting",
            started_at=utc_now(),
        )
        self._on_change = on_change
        self._replies: dict[int, Future] = {}
        self._ids = itertools.count(1)
        self._cond = threading.Condition()
        self._busy = False
        self._waiting = [0, 0, 0]  # waiting requests per priority rank
        self._latest: dict[str, int] = {}  # client -> newest ticket
        self.last_used = time.monotonic()
        self._ready = threading.Event()
        self.worker = WorkerProcess(
            python,
            module,
            "serve",
            {**request, "checkpoint": str(checkpoint)},
            cwd=checkpoint.parent,
            log_path=log_path,
            on_message=self._on_message,
            unresponsive_s=UNRESPONSIVE_S,
            cancel_grace_s=5.0,
        )
        self._thread = threading.Thread(target=self._run, name=f"inference-{run_id}", daemon=True)

    # -- lifecycle ------------------------------------------------------------------------

    def start(self) -> InferenceSession:
        self._thread.start()
        return self

    def _set(self, **changes: Any) -> None:
        for k, v in changes.items():
            setattr(self.info, k, v)
        self._on_change(self.info.model_copy())

    def _run(self) -> None:
        try:
            self.worker.start()
            outcome = self.worker.wait()
            log.info("inference session %s ended: %s", self.info.run_id, outcome.result)
            self._set(state="closed", message="Closed")
        except WorkerCancelled:
            self._set(state="closed", message="Closed")
        except WorkerError as e:
            tail = "\n".join(e.stderr_tail[-5:])
            self._set(
                state="failed", error=str(e) + (f"\n{tail}" if tail else ""), message="Failed"
            )
        except Exception as e:
            log.exception("inference session %s", self.info.run_id)
            self._set(state="failed", error=str(e), message="Failed")
        finally:
            self._ready.set()
            for future in list(self._replies.values()):
                if not future.done():
                    future.set_exception(SessionError(self.info.error or "the session ended"))

    def close(self) -> None:
        if self.info.state in ("starting", "ready"):
            self.worker.cancel()
        self._thread.join(timeout=15)

    def wait_ready(self, timeout: float) -> bool:
        self._ready.wait(timeout)
        return self.info.state == "ready"

    def _on_message(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "reply":
            future = self._replies.pop(message.get("id"), None)
            if future is None:
                return
            if "error" in message:
                future.set_exception(
                    SessionError(f"{message.get('error_type', 'Error')}: {message['error']}")
                )
            else:
                future.set_result(message.get("data") or {})
        elif kind == "progress":
            if message.get("fraction") == 1.0 and self.info.state == "starting":
                self._set(state="ready", message=message.get("message") or "Ready")
                self._ready.set()
            else:
                self._set(message=message.get("message") or self.info.message)
        elif kind == "artifact" and message.get("kind") == "device":
            self._set(device=str(message.get("path")))

    # -- requests -------------------------------------------------------------------------

    def predict(
        self,
        video: VideoInput,
        frames: list[int],
        *,
        client: str = "",
        priority: Priority = "visible",
        stats: dict[str, float] | None = None,
    ) -> dict[int, list[Point]]:
        """Predict ``frames`` of one video (raises Superseded, SessionError). ``stats`` gets
        ``seconds``: how long the model took, not counting the wait for its turn."""
        self.last_used = time.monotonic()
        rank = _RANK[priority]
        with self._cond:
            ticket = next(self._ids)
            if priority == "visible":
                self._latest[client] = ticket
            self._waiting[rank] += 1
            try:
                while self._busy or any(self._waiting[:rank]):
                    self._cond.wait(timeout=1.0)
                    if self._latest.get(client, 0) > ticket:
                        raise Superseded()
                if self._latest.get(client, 0) > ticket:
                    raise Superseded()
                self._busy = True
            finally:
                self._waiting[rank] -= 1
        started = time.monotonic()
        try:
            return self._send(video, frames)
        finally:
            if stats is not None:
                stats["seconds"] = time.monotonic() - started
            with self._cond:
                self._busy = False
                self._cond.notify_all()

    def _send(self, video: VideoInput, frames: list[int]) -> dict[int, list[Point]]:
        if self.info.state != "ready":
            raise SessionError(f"the session is {self.info.state}", code="session_not_ready")
        rid = next(self._ids)
        future: Future = Future()
        self._replies[rid] = future
        self.worker.send(
            {
                "type": "predict",
                "id": rid,
                "video": str(video.path),
                "index": str(video.index_npz),
                "frames": frames,
            }
        )
        try:
            data = future.result(timeout=REPLY_TIMEOUT_S)
        except TimeoutError:
            self._replies.pop(rid, None)
            raise SessionError("the model took too long to answer") from None
        found: dict[int, list[Point]] = {}
        for frame, points in zip(frames, data.get("frames") or [], strict=False):
            found[frame] = [
                Point(kid, float(p[0]), float(p[1]), float(p[2]))
                for kid, p in zip(self.keypoint_ids, points, strict=False)
                if kid is not None
            ]
        self.info.served_frames += len(found)  # no event: it changes on every request
        return found


class SessionManager:
    """The app's sessions (one running at a time)."""

    def __init__(self, on_change: Callable[[SessionInfo], None] = lambda info: None) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, InferenceSession] = {}
        self._on_change = on_change
        self._stop = threading.Event()
        threading.Thread(target=self._reap, name="inference-reaper", daemon=True).start()

    def get(self, run_id: str) -> InferenceSession | None:
        with self._lock:
            return self._sessions.get(run_id)

    def list(self) -> list[SessionInfo]:
        with self._lock:
            return [s.info.model_copy() for s in self._sessions.values()]

    def start(self, run_id: str, make: Callable[[], InferenceSession]) -> InferenceSession:
        with self._lock:
            current = self._sessions.get(run_id)
            if current is not None and current.info.state in ("starting", "ready"):
                return current
            others = list(self._sessions.values())
            self._sessions.clear()
        for s in others:
            s.close()
        session = make()
        with self._lock:
            self._sessions[run_id] = session
        session.start()
        return session

    def close(self, run_id: str) -> None:
        with self._lock:
            session = self._sessions.pop(run_id, None)
        if session is not None:
            session.close()
            self._on_change(session.info.model_copy())

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.close()

    def shutdown(self) -> None:
        self._stop.set()
        self.close_all()

    def _reap(self) -> None:
        while not self._stop.wait(30):
            now = time.monotonic()
            with self._lock:
                idle = [rid for rid, s in self._sessions.items() if now - s.last_used > IDLE_S]
            for rid in idle:
                log.info("closing idle inference session %s", rid)
                self.close(rid)
