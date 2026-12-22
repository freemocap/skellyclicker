"""Job runner: background execution, persistence, cancellation, events.

Jobs run in a thread pool per resource class: ``cpu``, ``io``, and ``gpu`` (training runs, one
at a time, 07). A job function receives a :class:`JobContext` to report progress and logs and
to check for cancellation; what it returns becomes the job's ``result``.

Job records are written to ``<project>/jobs/<job_id>.json`` (and logs to ``.log``) so they
show after a restart; a record left ``queued`` or ``running`` at startup becomes
``failed (backend restarted)``.

Jobs submitted with ``scope="user"`` (installing a worker environment) don't belong to a
project: they keep running and stay listed when projects open and close, and aren't persisted.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
import traceback
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.ids import uuid7
from skellyclicker.core.models import utc_now
from skellyclicker.jobs.events import EventBus

# Job logs and state changes also go to Python logging, so the SDK LogHub forwards them to
# the frontend log panel (03 §Use of the FreeMoCap SDK server).
logger = logging.getLogger("skellyclicker.jobs")

JobKind = Literal[
    "index",
    "verify",
    "import",
    "relink",
    "sample",
    "export",
    "train",
    "evaluate",
    "predict_batch",
    "env_install",
    "proxy",
]
JobState = Literal["queued", "running", "succeeded", "failed", "cancelled"]
JobScope = Literal["project", "user"]
Resource = Literal["cpu", "io", "gpu", "background"]
TERMINAL: frozenset[str] = frozenset({"succeeded", "failed", "cancelled"})
PROGRESS_PERSIST_INTERVAL = (
    2.0  # s; progress events are always sent, records written at most this often
)


class ErrorInfo(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = {}
    traceback: str | None = None


class Job(BaseModel):
    job_id: str
    kind: JobKind
    state: JobState = "queued"
    progress: float | None = None
    message: str = ""
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    params: dict[str, Any] = {}
    result: dict[str, Any] | None = None
    error: ErrorInfo | None = None


class JobCancelled(Exception):
    pass


class JobContext:
    def __init__(self, runner: JobRunner, job: Job) -> None:
        self._runner = runner
        self.job = job
        self.cancel_event = threading.Event()

    @property
    def job_id(self) -> str:
        return self.job.job_id

    def progress(self, fraction: float | None, message: str = "") -> None:
        self.check_cancelled()
        self._runner._progress(self.job, fraction, message)

    def log(self, text: str, level: str = "info") -> None:
        self._runner._log(self.job, text, level)

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise JobCancelled()


JobFn = Callable[[JobContext], dict[str, Any] | None]
ErrorMapper = Callable[[BaseException], tuple[str, str, dict[str, Any]]]


def _default_error(exc: BaseException) -> tuple[str, str, dict[str, Any]]:
    return "internal_error", str(exc) or type(exc).__name__, {}


class JobRunner:
    def __init__(
        self, bus: EventBus, *, cpu_workers: int = 2, error_mapper: ErrorMapper = _default_error
    ) -> None:
        self._bus = bus
        self._error_mapper = error_mapper
        self._executors: dict[Resource, ThreadPoolExecutor] = {
            "cpu": ThreadPoolExecutor(max_workers=cpu_workers, thread_name_prefix="job-cpu"),
            "io": ThreadPoolExecutor(max_workers=1, thread_name_prefix="job-io"),
            # Training: one at a time (each run's worker process gets the whole GPU).
            "gpu": ThreadPoolExecutor(max_workers=1, thread_name_prefix="job-gpu"),
            # Whole-video prediction (08): long and polite, so it never holds up the others.
            "background": ThreadPoolExecutor(max_workers=1, thread_name_prefix="job-bg"),
        }
        self._jobs: dict[str, Job] = {}
        self._contexts: dict[str, JobContext] = {}
        self._futures: dict[str, Future] = {}
        self._lock = threading.RLock()
        self._jobs_dir: Path | None = None
        self._user_scoped: set[str] = set()
        self._last_persist: dict[str, float] = {}

    # -- project binding ----------------------------------------------------------

    def attach(self, jobs_dir: Path | None) -> None:
        """Bind to a project's jobs folder (None when no project is open) and load its records."""
        with self._lock:
            self._jobs_dir = jobs_dir
            self._jobs = {jid: j for jid, j in self._jobs.items() if jid in self._user_scoped}
            if jobs_dir is None or not jobs_dir.exists():
                return
            for path in sorted(jobs_dir.glob("*.json")):
                try:
                    job = Job.model_validate_json(path.read_text())
                except ValueError:
                    continue
                if job.state not in TERMINAL:
                    job.state = "failed"
                    job.finished_at = utc_now()
                    job.error = ErrorInfo(
                        code="backend_restarted", message="the backend stopped while this job ran"
                    )
                    self._jobs[job.job_id] = job
                    self._persist(job, force=True)
                self._jobs[job.job_id] = job

    def cancel_all(self, timeout: float = 10.0, *, scope: JobScope | None = "project") -> None:
        """Cancel every unfinished job of ``scope`` (None: all) and wait for them. Closing a
        project cancels the project's jobs; user-scoped ones keep running."""
        with self._lock:
            futures = [
                (jid, f)
                for jid, f in self._futures.items()
                if not f.done()
                and (scope is None or (jid in self._user_scoped) == (scope == "user"))
            ]
        for jid, _ in futures:
            self.cancel(jid)
        deadline = time.monotonic() + timeout
        for _, f in futures:
            with contextlib.suppress(Exception):  # the outcome is recorded on the job
                f.result(timeout=max(0.0, deadline - time.monotonic()))

    def shutdown(self) -> None:
        self.cancel_all(scope=None)
        for ex in self._executors.values():
            ex.shutdown(wait=True, cancel_futures=True)

    # -- queries ------------------------------------------------------------------

    def get(self, job_id: str) -> Job:
        with self._lock:
            return self._jobs[job_id].model_copy(deep=True)

    def list(self, state: JobState | None = None) -> list[Job]:
        with self._lock:
            jobs = [
                j.model_copy(deep=True)
                for j in self._jobs.values()
                if state is None or j.state == state
            ]
        return sorted(jobs, key=lambda j: j.created_at, reverse=True)

    def log_path(self, job_id: str) -> Path | None:
        if job_id in self._user_scoped:
            return None
        return self._jobs_dir / f"{job_id}.log" if self._jobs_dir else None

    # -- running ------------------------------------------------------------------

    def submit(
        self,
        kind: JobKind,
        fn: JobFn,
        *,
        params: dict[str, Any] | None = None,
        resource: Resource = "cpu",
        message: str = "",
        scope: JobScope = "project",
    ) -> Job:
        job = Job(
            job_id=uuid7(), kind=kind, created_at=utc_now(), params=params or {}, message=message
        )
        ctx = JobContext(self, job)
        with self._lock:
            if scope == "user":
                self._user_scoped.add(job.job_id)
            self._jobs[job.job_id] = job
            self._contexts[job.job_id] = ctx
            self._persist(job, force=True)
            self._futures[job.job_id] = self._executors[resource].submit(self._run, job, ctx, fn)
        self._state_event(job)
        return job.model_copy(deep=True)

    def cancel(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
            ctx = self._contexts.get(job_id)
            future = self._futures.get(job_id)
            if job is None:  # from a project that has since been closed (records unloaded)
                if ctx is None:
                    raise KeyError(job_id)
                ctx.cancel_event.set()
                return ctx.job.model_copy(deep=True)
            if job.state in TERMINAL:
                return job.model_copy(deep=True)
            if ctx:
                ctx.cancel_event.set()
            if job.state == "queued" and future is not None and future.cancel():
                self._finish(job, "cancelled")
            return job.model_copy(deep=True)

    def wait(self, job_id: str, timeout: float | None = None) -> Job:
        future = self._futures.get(job_id)
        if future is not None:
            with contextlib.suppress(Exception):  # the outcome is recorded on the job
                future.result(timeout=timeout)
        return self.get(job_id)

    def _run(self, job: Job, ctx: JobContext, fn: JobFn) -> None:
        with self._lock:
            if ctx.cancel_event.is_set():
                self._finish(job, "cancelled")
                return
            job.state = "running"
            job.started_at = utc_now()
            self._persist(job, force=True)
        self._state_event(job)
        try:
            result = fn(ctx)
        except JobCancelled:
            self._finish(job, "cancelled")
        except BaseException as exc:  # noqa: BLE001 - every failure is reported on the job
            code, message, details = self._error_mapper(exc)
            self._log(job, traceback.format_exc(), "error")
            self._finish(
                job,
                "failed",
                error=ErrorInfo(
                    code=code, message=message, details=details, traceback=traceback.format_exc()
                ),
            )
        else:
            if ctx.cancel_event.is_set():
                self._finish(job, "cancelled")
            else:
                self._finish(job, "succeeded", result=result or {})

    def _finish(
        self,
        job: Job,
        state: JobState,
        *,
        result: dict | None = None,
        error: ErrorInfo | None = None,
    ) -> None:
        with self._lock:
            job.state = state
            job.finished_at = utc_now()
            if state == "succeeded":
                job.progress = 1.0
            job.result = result
            job.error = error
            self._persist(job, force=True)
            self._contexts.pop(job.job_id, None)
        self._state_event(job)

    def _progress(self, job: Job, fraction: float | None, message: str) -> None:
        with self._lock:
            job.progress = fraction
            job.message = message
            self._persist(job)
        self._bus.publish(
            "job.progress",
            self._topics(job),
            {"progress": fraction, "message": message},
            job_id=job.job_id,
        )

    def _log(self, job: Job, text: str, level: str) -> None:
        logger.log(
            logging.getLevelNamesMapping().get(level.upper(), logging.INFO),
            "%s %s: %s",
            job.kind,
            job.job_id[-8:],
            text,
        )
        path = self.log_path(job.job_id)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{utc_now().isoformat()} {level.upper()} {text}\n")
        self._bus.publish(
            "job.log",
            self._topics(job),
            {"level": level, "text": text, "source": "backend"},
            job_id=job.job_id,
        )

    def _state_event(self, job: Job) -> None:
        data: dict[str, Any] = {"state": job.state, "kind": job.kind}
        level = logging.WARNING if job.state == "failed" else logging.INFO
        detail = f" ({job.error.code}: {job.error.message})" if job.error else ""
        logger.log(level, "%s %s %s%s", job.kind, job.job_id[-8:], job.state, detail)
        if job.error:
            data["error"] = job.error.model_dump(exclude={"traceback"})
        if job.result is not None:
            data["result"] = job.result
        self._bus.publish("job.state", self._topics(job), data, job_id=job.job_id)

    @staticmethod
    def _topics(job: Job) -> list[str]:
        return ["jobs", f"job:{job.job_id}"]

    def _persist(self, job: Job, *, force: bool = False) -> None:
        if self._jobs_dir is None or job.job_id in self._user_scoped:
            return
        now = time.monotonic()
        if not force and now - self._last_persist.get(job.job_id, 0.0) < PROGRESS_PERSIST_INTERVAL:
            return
        self._last_persist[job.job_id] = now
        atomic_write_text(self._jobs_dir / f"{job.job_id}.json", job.model_dump_json(indent=2))
