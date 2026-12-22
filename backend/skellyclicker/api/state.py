"""Process-wide state behind the API: at most one open project at a time.

All project mutations happen under :attr:`AppState.lock`. Label writes are fast (an fsync'd
append), so one lock keeps the project, its group files and the label store consistent
without finer-grained locking. Slow work (indexing, verification) runs in jobs and takes
the lock only to commit its result.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from skellyclicker.api.errors import classify, no_project
from skellyclicker.backends.envs import EnvManager
from skellyclicker.core.labeling import Labeling
from skellyclicker.core.legacy_export import write_legacy_export
from skellyclicker.core.models import ProjectSettings, Skeleton
from skellyclicker.core.project import Project
from skellyclicker.core.settings import (
    ProjectPosition,
    UserSettings,
    UserState,
    load_settings,
    load_state,
    save_settings,
    save_state,
)
from skellyclicker.inference.predictions import PredictionStore
from skellyclicker.inference.sessions import SessionManager
from skellyclicker.jobs.events import EventBus
from skellyclicker.jobs.runner import JobRunner
from skellyclicker.video.server import FrameServer, VideoSource

FLUSH_QUIET_SECONDS = 1.0
log = logging.getLogger(__name__)


class AppState:
    def __init__(
        self, home: Path | None = None, *, flush_quiet_seconds: float = FLUSH_QUIET_SECONDS
    ) -> None:
        self.home = home  # per-user settings folder; None = ~/.skellyclicker
        self.envs = EnvManager(home)  # worker environments, shared by all projects
        self.bus = EventBus()
        self.jobs = JobRunner(self.bus, error_mapper=lambda e: classify(e)[1:])
        self.lock = threading.RLock()
        self.project: Project | None = None
        self.labeling: Labeling | None = None
        self.frames: FrameServer | None = None
        self.predictions: PredictionStore | None = None
        # Live inference (08): one resident model worker at a time.
        self.inference = SessionManager(
            on_change=lambda info: self.bus.publish(
                "inference.session", ["inference"], info.model_dump(mode="json")
            )
        )
        self._quiet = flush_quiet_seconds
        self._last_edit: dict[str, float] = {}
        self._stop = threading.Event()
        self._flusher = threading.Thread(target=self._flush_loop, name="label-flusher", daemon=True)
        self._flusher.start()

    # -- user settings ------------------------------------------------------------

    def settings(self) -> UserSettings:
        return load_settings(self.home)

    def save_settings(self, settings: UserSettings) -> None:
        save_settings(settings, self.home)
        with self.lock:
            if self.project is not None and settings.author != self.project.author:
                self.project.set_author(settings.author)

    def user_state(self) -> UserState:
        return load_state(self.home)

    def save_user_state(self, state: UserState) -> None:
        save_state(state, self.home)

    # -- project lifecycle --------------------------------------------------------

    def require_project(self) -> Project:
        if self.project is None:
            raise no_project()
        return self.project

    def require_labeling(self) -> Labeling:
        if self.labeling is None:
            raise no_project()
        return self.labeling

    def open_project(self, path: str | Path, *, session_label: str = "") -> Project:
        path = Path(path).expanduser().resolve()
        with self.lock:
            if self.project is not None and self.project.root == path:
                return self.project
            self.close_project()
            project = Project.open(path, author=self.settings().author, session_label=session_label)
            self._attach(project)
            return project

    def create_project(
        self,
        path: str | Path,
        name: str,
        *,
        skeleton: Skeleton | None = None,
        settings: ProjectSettings | None = None,
    ) -> Project:
        path = Path(path).expanduser().resolve()
        with self.lock:
            self.close_project()
            user = self.settings()
            hints = (
                [user.default_paths.recordings_root] if user.default_paths.recordings_root else []
            )
            project = Project.create(
                path,
                name,
                skeleton=skeleton,
                author=user.author,
                settings=settings,
                video_root_hints=hints,
            )
            self._attach(project)
            return project

    def _attach(self, project: Project) -> None:
        self.project = project
        self.labeling = Labeling(project)
        self.frames = FrameServer(self._video_source)
        self.predictions = PredictionStore(project)
        self.jobs.attach(project.root / "jobs")
        state = self.user_state()
        state.note_project_opened(str(project.root))
        state.last_dirs["projects"] = str(project.root.parent)
        state.projects.setdefault(project.file.project_id, ProjectPosition())
        self.save_user_state(state)
        log.info("opened project %s (%s)", project.file.name, project.root)
        self.bus.publish(
            "project.opened", ["project"], {"path": str(project.root), "name": project.file.name}
        )

    def close_project(self) -> None:
        if self.project is None:
            return
        # Cancel before taking the lock: running jobs may need it to finish (they then see
        # the cancel, or that the project is gone). Under the lock this only catches stragglers.
        self.jobs.cancel_all()
        self.inference.close_all()
        with self.lock:
            if self.project is None:
                return
            self.jobs.cancel_all()
            self.flush_due(force=True)
            self.jobs.attach(None)
            if self.frames is not None:
                self.frames.close()
            root = self.project.root
            self.project.close()
            self.project = self.labeling = self.frames = self.predictions = None
            self._last_edit.clear()
        log.info("closed project %s", root)
        self.bus.publish("project.closed", ["project"], {"path": str(root)})

    def _video_source(self, video_id: str) -> VideoSource:
        project = self.require_project()
        video = project.video(video_id)
        return VideoSource(Path(video.path), project.index_path(video_id), video.fingerprint)

    # -- label flushing -----------------------------------------------------------

    def note_edit(self, group_id: str) -> None:
        self._last_edit[group_id] = time.monotonic()

    def flush_due(self, *, force: bool = False) -> None:
        with self.lock:
            if self.project is None or self.project.store is None:
                return
            now = time.monotonic()
            for gid, t in list(self._last_edit.items()):
                if force or now - t >= self._quiet:
                    self.project.store.flush(gid)
                    del self._last_edit[gid]
                    self._export_legacy(gid)

    def _export_legacy(self, group_id: str) -> None:
        """Keep ``labels_export/`` current for scripts that read the original app's CSVs."""
        assert self.project is not None
        if group_id not in self.project.groups:
            return
        try:
            write_legacy_export(self.project, group_id)
        except Exception:
            log.exception("writing the legacy CSV export for group %s failed", group_id)

    def _flush_loop(self) -> None:
        while not self._stop.wait(0.25):
            try:
                self.flush_due()
            except Exception:
                log.exception("label flush failed")

    def shutdown(self) -> None:
        self._stop.set()
        self.inference.shutdown()
        self.close_project()
        self.jobs.shutdown()
