"""Structured errors: ``{"error": {"code", "message", "details"}}`` with stable codes."""

from __future__ import annotations

import errno
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from skellyclicker_frames.reader import FrameIdentityError

from skellyclicker.backends.envs import EnvError
from skellyclicker.backends.worker import WorkerError
from skellyclicker.core.labeling import AuthorRequiredError, GroupBlockedError, LabelingError
from skellyclicker.core.labels.store import UndoNeedsConfirmation
from skellyclicker.core.lock import ProjectLockedError
from skellyclicker.core.migrations import SchemaTooNewError
from skellyclicker.core.project import ReAddDecisionNeeded, SyncCheckError
from skellyclicker.geometry.calibration_io import CalibrationFormatError
from skellyclicker.geometry.matching import MatchTestError

log = logging.getLogger("skellyclicker.api")

# Plain-language reasons for filesystem errors users hit when choosing folders.
_OS_REASONS = {
    errno.EROFS: "the location is read-only",
    errno.EACCES: "permission denied",
    errno.EPERM: "permission denied",
    errno.ENOSPC: "the disk is full",
    errno.ENOTDIR: "part of the path is a file, not a folder",
    errno.ENAMETOOLONG: "the path is too long",
}


def _os_message(exc: OSError) -> str:
    reason = _OS_REASONS.get(exc.errno or -1) or exc.strerror or type(exc).__name__
    where = exc.filename if exc.filename is not None else None
    return f"can't write to {where}: {reason}" if where else reason


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = {}


class ErrorResponse(BaseModel):
    error: ErrorBody


def no_project() -> ApiError:
    return ApiError(409, "no_project", "no project is open")


def classify(exc: BaseException) -> tuple[int, str, str, dict[str, Any]]:
    """(HTTP status, code, message, details) for any exception. Also used for job errors."""
    msg = str(exc) or type(exc).__name__
    match exc:
        case ApiError():
            return exc.status, exc.code, exc.message, exc.details
        case ProjectLockedError():
            return 409, "project_locked", msg, {}
        case SchemaTooNewError():
            return 409, "schema_too_new", msg, {}
        case SyncCheckError():
            return 422, "sync_check_failed", msg, {"problems": exc.problems}
        case ReAddDecisionNeeded():
            return 409, "needs_choice", msg, {"matches": exc.matches}
        case AuthorRequiredError():
            return 403, "author_required", msg, {}
        case GroupBlockedError():
            return 409, "group_blocked", msg, {"problems": exc.problems}
        case LabelingError():
            return 422, "invalid_label", msg, {}
        case CalibrationFormatError():
            return 422, "calibration_invalid", msg, {}
        case MatchTestError():
            return 422, exc.code, msg, {}
        case UndoNeedsConfirmation():
            return (
                409,
                "confirm_required",
                msg,
                {
                    "session_id": exc.session_id,
                    "author": exc.author,
                    "started_at": exc.started_at,
                },
            )
        case EnvError():
            return _ENV_STATUS.get(exc.code, 422), exc.code, msg, {}
        case WorkerError():
            details = {"error_type": exc.error_type, "log_tail": exc.stderr_tail[-20:]}
            return 500, exc.code, msg, details
        case FrameIdentityError():
            return 500, "frame_identity_mismatch", msg, {}
        case IndexError():
            return 404, "out_of_range", msg, {}
        case KeyError():
            return 404, "not_found", f"not found: {exc.args[0] if exc.args else ''}", {}
        case FileNotFoundError():
            return 404, "file_not_found", msg, {}
        case FileExistsError():
            return 409, "already_exists", msg, {}
        case OSError():
            details = {
                "errno": exc.errno,
                "path": None if exc.filename is None else str(exc.filename),
            }
            return 422, "filesystem_error", _os_message(exc), details
        case ValidationError():
            return (
                422,
                "invalid_request",
                msg,
                {"errors": exc.errors(include_url=False, include_context=False)},
            )
        case ValueError():
            return 422, "invalid_request", msg, {}
    return 500, "internal_error", msg, {}


_ENV_STATUS = {
    "busy": 409,
    "unknown_backend": 404,
    "missing": 404,
    "env_not_ready": 409,
    "uv_missing": 503,
    "worker_sources_missing": 503,
}

HANDLED: tuple[type[BaseException], ...] = (
    ApiError, EnvError, WorkerError, ProjectLockedError, SchemaTooNewError, SyncCheckError, ReAddDecisionNeeded, LabelingError,
    CalibrationFormatError, MatchTestError,
    UndoNeedsConfirmation, FrameIdentityError, IndexError, KeyError, FileNotFoundError, FileExistsError,
    OSError, ValidationError, ValueError,
)  # fmt: skip


def _response(status: int, code: str, message: str, details: dict[str, Any]) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "details": details}},
    )


def install(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{k: v for k, v in e.items() if k in ("loc", "msg", "type")} for e in exc.errors()]
        log.warning("%s %s -> 422 invalid_request: %s", request.method, request.url.path, errors)
        return _response(422, "invalid_request", "request validation failed", {"errors": errors})

    async def _known(request: Request, exc: Exception) -> JSONResponse:
        status, code, message, details = classify(exc)
        # Every failed request reaches the log panel (via the SDK LogHub); bugs with a traceback.
        where = f"{request.method} {request.url.path}"
        if status >= 500:
            log.error("%s -> %d %s: %s", where, status, code, message, exc_info=exc)
        else:
            log.warning("%s -> %d %s: %s", where, status, code, message)
        return _response(status, code, message, details)

    # Specific classes, not Exception: Starlette re-raises whatever reaches the catch-all
    # handler (after answering 500), which is right only for real bugs.
    for exc_type in HANDLED:
        app.add_exception_handler(exc_type, _known)
    app.add_exception_handler(Exception, _known)


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (403, 404, 409, 422, 500)
}
