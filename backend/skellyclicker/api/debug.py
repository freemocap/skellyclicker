"""Debug report (03 §Meta): a read-only snapshot of the backend for bug reports.

``GET /api/debug`` gathers what someone helping with a problem asks for first: versions and
platform, the open project's groups and videos (and whether their files are still there),
recent jobs, training runs, models, worker environments, inference sessions and the latest
log lines. It changes nothing and never fails: a section that can't be read is left empty
and its error listed in ``errors``.

It holds file paths (they are what usually goes wrong) but not the author name.
"""

from __future__ import annotations

import logging
import os
import platform
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from queue import Empty
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

import skellyclicker
from skellyclicker.api.deps import StateDep
from skellyclicker.api.state import AppState
from skellyclicker.backends.dlc.model_project import DlcModelProject
from skellyclicker.core.models import utc_now
from skellyclicker.core.settings import user_home
from skellyclicker.frozen import bundle_dir, is_frozen
from skellyclicker.runs import store as run_store

logger = logging.getLogger(__name__)
router = APIRouter(tags=["meta"])

_STARTED = time.time()
MAX_JOBS = 50
MAX_LOG_LINES = 300
MAX_TRACEBACK = 4000
LOCK_TIMEOUT_S = 2.0


class DebugReport(BaseModel):
    generated_at: datetime
    app: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    project: dict[str, Any] | None = None
    jobs: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    models: list[dict[str, Any]] = []
    environments: list[dict[str, Any]] = []
    inference_sessions: list[dict[str, Any]] = []
    logs: list[str] = []
    errors: list[str] = []
    """Sections that could not be read, as ``"<section>: <error>"``."""


def _tail(text: str | None, limit: int = MAX_TRACEBACK) -> str | None:
    if text is None or len(text) <= limit:
        return text
    return "[…]\n" + text[-limit:]


def _git_head(repo: Path) -> str | None:
    """HEAD's commit of a source checkout, read from ``.git`` (no subprocess)."""
    git = repo / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head[:12]
        ref = head.split(" ", 1)[1].strip()
        ref_file = git / ref
        if ref_file.is_file():
            return f"{ref.removeprefix('refs/heads/')} {ref_file.read_text().strip()[:12]}"
        for line in (git / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return f"{ref.removeprefix('refs/heads/')} {line[:12]}"
    except OSError:
        pass
    return None


def _app(state: AppState) -> dict[str, Any]:
    info: dict[str, Any] = {
        "version": skellyclicker.__version__,
        "frozen": is_frozen(),
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "pid": os.getpid(),
        "uptime_s": round(time.time() - _STARTED, 1),
        "cwd": os.getcwd(),
        "argv": list(sys.argv),
        "home": str(state.home or user_home()),
        "environments_root": str(state.envs.root),
    }
    if is_frozen():
        info["bundle"] = str(bundle_dir())
    else:
        info["git"] = _git_head(Path(__file__).resolve().parents[3])
    return info


def _settings(state: AppState) -> dict[str, Any]:
    settings = state.settings().model_dump(mode="json")
    settings["author"] = "(set)" if settings.get("author") else None
    return settings


def _file(path: str) -> dict[str, Any]:
    p = Path(path)
    try:
        return {"exists": True, "size_bytes": p.stat().st_size}
    except FileNotFoundError:
        return {"exists": False}
    except OSError as e:
        return {"exists": None, "stat_error": str(e)}


def _project(state: AppState) -> dict[str, Any] | None:
    project = state.project
    if project is None:
        return None
    session = project.session
    groups = []
    for gid, gf in project.groups.items():
        group = gf.group
        try:
            problems = project.group_problems(gid)
        except Exception as e:  # noqa: BLE001 - the report must not fail
            problems = [f"(could not check: {e})"]
        videos = []
        for vid in group.video_ids:
            v = gf.videos[vid]
            videos.append(
                {
                    "video_id": vid,
                    "camera_id": v.camera_id,
                    "path": v.path,
                    **_file(v.path),
                    "size": f"{v.width}x{v.height}",
                    "rotation": v.rotation,
                    "frame_count": v.frame_count,
                    "fps_nominal": v.fps_nominal,
                    "is_vfr": v.is_vfr,
                    "codec": v.codec,
                    "index_status": v.index_status,
                    "index_warnings": v.index_warnings,
                    "removed": v.removed_at is not None,
                    "include_in_datasets": v.include_in_datasets,
                }
            )
        groups.append(
            {
                "group_id": gid,
                "name": group.name,
                "kind": group.kind,
                "include_in_datasets": group.include_in_datasets,
                "calibrated": gid in project.calibrations,
                "problems": problems,
                "videos": videos,
            }
        )
    skeleton = project.skeleton
    return {
        "root": str(project.root),
        "name": project.file.name,
        "project_id": project.file.project_id,
        "schema_version": project.file.schema_version,
        "session": None
        if session is None
        else {
            "session_id": session.session_id,
            "started_at": session.started_at.isoformat(),
            "app_version": session.app_version,
        },
        "keypoints": [
            {"keypoint_id": k.keypoint_id, "name": k.name, "archived": k.archived}
            for k in skeleton.keypoints
        ],
        "groups": groups,
    }


def _jobs(state: AppState) -> list[dict[str, Any]]:
    jobs = sorted(state.jobs.list(), key=lambda j: j.created_at, reverse=True)[:MAX_JOBS]
    out = []
    for job in jobs:
        row = job.model_dump(mode="json", exclude={"result"})
        if job.error is not None:
            row["error"]["traceback"] = _tail(job.error.traceback)
        out.append(row)
    return out


def _runs(state: AppState) -> list[dict[str, Any]]:
    if state.project is None:
        return []
    keep = {"run_id", "name", "snapshot_id", "backend", "state", "job_id", "created_at",
            "started_at", "finished_at", "progress", "message", "device", "model_id",
            "model_path", "iteration", "shuffle", "environment", "app_version", "latest",
            "warnings", "error"}  # fmt: skip
    active = {j.job_id for j in state.jobs.list() if j.state in ("queued", "running")}
    records = run_store.list_runs(state.project, active=active)
    return [r.model_dump(mode="json", include=keep) for r in records]


def _models(state: AppState) -> list[dict[str, Any]]:
    if state.project is None:
        return []
    out = []
    for model in DlcModelProject.list(state.project.root):
        reg = model.registry
        out.append(
            {
                "model_id": reg.model_id,
                "name": reg.name,
                "path": str(model.path),
                "iterations": [e.model_dump(mode="json") for e in reg.iterations],
                "runs": [r.model_dump(mode="json") for r in reg.runs],
            }
        )
    return out


def _logs(request: Request) -> list[str]:
    hub = getattr(request.app.state, "log_hub", None)
    if hub is None:
        return []
    lines: list[str] = []
    with hub.subscribe() as queue:  # starts with the hub's history
        while True:
            try:
                record = queue.get_nowait()
            except Empty:
                break
            lines.append(record.get("formatted_message", str(record)))
    return lines[-MAX_LOG_LINES:]


@router.get("/debug", response_model=DebugReport)
def get_debug_report(request: Request, state: StateDep):
    """Read-only snapshot of the backend for bug reports (versions, project, jobs, runs,
    environments, logs). Never fails: unreadable sections are listed in ``errors``."""
    report = DebugReport(generated_at=utc_now())

    def section(name: str, build: Callable[[], Any]) -> None:
        try:
            setattr(report, name, build())
        except Exception as e:  # the report must not fail
            logger.debug("debug report: %s failed", name, exc_info=True)
            report.errors.append(f"{name}: {type(e).__name__}: {e}")

    section("app", lambda: _app(state))
    section("settings", lambda: _settings(state))
    # Project data is read under the app lock so it isn't caught mid-change, but a report
    # is still wanted when something holds the lock for long (that may be the bug).
    locked = state.lock.acquire(timeout=LOCK_TIMEOUT_S)
    if not locked:
        report.errors.append(
            f"project: the app lock was busy for {LOCK_TIMEOUT_S:g} s; read without it"
        )
    try:
        section("project", lambda: _project(state))
        section("runs", lambda: _runs(state))
        section("models", lambda: _models(state))
    finally:
        if locked:
            state.lock.release()
    section("jobs", lambda: _jobs(state))
    section("environments", lambda: [s.model_dump(mode="json") for s in state.envs.statuses()])
    section(
        "inference_sessions", lambda: [s.model_dump(mode="json") for s in state.inference.list()]
    )
    section("logs", lambda: _logs(request))
    return report
