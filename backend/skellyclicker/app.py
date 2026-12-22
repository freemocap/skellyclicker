"""Application factory (docs/rewrite/components/03), built on the FreeMoCap SDK server.

The SDK composes the FastAPI app and owns the WebSocket (``/websocket/connect``); SkellyClicker
supplies routers, the lifespan, the event handler and the loopback guard.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from freemocap_sdk.logs import LogHub
from freemocap_sdk.server import create_app as sdk_create_app
from pydantic import BaseModel

import skellyclicker
from skellyclicker.api import (
    backends,
    calibration,
    datasets,
    debug,
    errors,
    fs,
    groups,
    imports,
    inference,
    jobs,
    labels,
    models,
    projects,
    runs,
    settings,
    videos,
    ws,
)
from skellyclicker.api.security import LoopbackGuard
from skellyclicker.api.state import AppState
from skellyclicker.frozen import bundled


class Health(BaseModel):
    ok: bool = True
    version: str
    project: str | None
    log_session: str
    """``LogHub`` identity for this backend process; the frontend log store keys on it."""


def operation_id(route: APIRoute) -> str:
    """OpenAPI operationId = the handler's name (``list_groups``), so generated client hooks
    read ``useListGroupsQuery``. Handler names must stay unique across routers."""
    return route.name


def default_frontend_dir() -> Path | None:
    """The desktop bundle's frontend, or ``frontend/dist`` of a source checkout if built."""
    packaged = bundled("frontend")
    if packaged is not None:
        return packaged
    candidate = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    return candidate if candidate.is_dir() else None


def mount_frontend(app: FastAPI, root: Path) -> None:
    """Serve the single-page app: real files as-is, any other non-API path gets index.html."""
    root = root.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith(("api/", "websocket/")):
            raise HTTPException(status_code=404)
        target = (root / path).resolve()
        if path and target.is_file() and target.is_relative_to(root):
            return FileResponse(target)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


def create_app(
    *,
    home: Path | None = None,
    project: Path | None = None,
    extra_hosts: Sequence[str] = (),
    state: AppState | None = None,
    frontend: Path | None = None,
) -> FastAPI:
    """``home``: per-user settings folder. ``project``: open this project at startup.
    ``frontend``: a built frontend (``index.html`` + assets) to serve at ``/``; by default
    ``frontend/dist`` of a source checkout, if it has been built."""

    app_state = state or AppState(home)
    log_hub = LogHub()
    root_logger = logging.getLogger()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        root_logger.addHandler(log_hub)
        if project is not None:
            app_state.open_project(project)
        try:
            yield
        finally:
            app_state.shutdown()
            root_logger.removeHandler(log_hub)

    app = sdk_create_app(
        title="SkellyClicker",
        lifespan=lifespan,
        websocket_handler=ws.make_handler(app_state, log_hub),
    )
    app.version = skellyclicker.__version__
    app.state.skellyclicker = app_state
    app.state.log_hub = log_hub
    errors.install(app)
    modules = (
        projects,
        settings,
        groups,
        calibration,
        videos,
        labels,
        imports,
        datasets,
        backends,
        models,
        inference,
        runs,
        jobs,
        fs,
        debug,
    )
    for module in modules:
        app.include_router(
            module.router,
            prefix="/api",
            responses=errors.ERROR_RESPONSES,
            generate_unique_id_function=operation_id,
        )

    @app.get("/api/health", tags=["meta"], response_model=Health, operation_id="health")
    def health() -> Health:
        return Health(
            version=skellyclicker.__version__,
            project=str(app_state.project.root) if app_state.project else None,
            log_session=log_hub.session_id,
        )

    if frontend is None:
        frontend = default_frontend_dir()
    if frontend is not None and (frontend / "index.html").is_file():
        mount_frontend(app, frontend)

    app.add_middleware(LoopbackGuard, extra_hosts=frozenset(extra_hosts))
    return app
