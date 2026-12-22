"""Per-user settings and remembered state (docs/rewrite/components/01 §User settings).

Stored in ``~/.skellyclicker/`` (override with ``SKELLYCLICKER_HOME``), not in projects,
so people sharing a project folder keep their own.
"""

from __future__ import annotations

import getpass
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError, field_validator

from skellyclicker.core.atomic import atomic_write_json


def user_home() -> Path:
    return Path(os.environ.get("SKELLYCLICKER_HOME", Path.home() / ".skellyclicker"))


class DefaultPaths(BaseModel):
    projects_root: str | None = None
    recordings_root: str | None = None
    exports_root: str | None = None
    start_in_last_used: bool = True


class UserSettings(BaseModel):
    author: str | None = None
    # action id → chords (e.g. "Shift+KeyA"), overrides only; defaults live in the frontend (04)
    keybindings: dict[str, list[str]] = {}
    display: dict[str, Any] = {}
    environments: dict[str, str] = {}  # backend name → env location (06)
    default_paths: DefaultPaths = DefaultPaths()

    @field_validator("keybindings", mode="before")
    @classmethod
    def _one_key_is_a_list(cls, value: Any) -> Any:
        # Early builds stored one key per action as a string.
        if isinstance(value, dict):
            return {k: [v] if isinstance(v, str) else v for k, v in value.items()}
        return value

    @staticmethod
    def suggested_author() -> str | None:
        """Pre-fill for the "Who's labeling?" prompt."""
        try:
            return getpass.getuser()
        except (KeyError, OSError):
            return None


class ProjectPosition(BaseModel):
    last_group_id: str | None = None
    last_video_id: str | None = None
    last_frame_index: int | None = None
    last_run_id: str | None = None
    last_training_config: str | None = None


class UserState(BaseModel):
    recent_projects: list[str] = []
    last_dirs: dict[str, str] = {}  # "projects" | "recordings" | "exports" → folder
    projects: dict[str, ProjectPosition] = {}  # project_id → position
    author_asked: bool = False  # the "Who's labeling?" prompt was answered or dismissed (01)

    def note_project_opened(self, path: str, limit: int = 20) -> None:
        self.recent_projects = [path, *[p for p in self.recent_projects if p != path]][:limit]


def _load(model: type[BaseModel], path: Path) -> Any:
    if not path.exists():
        return model()
    try:
        return model.model_validate_json(path.read_text())
    except (ValidationError, ValueError):
        # Convenience data: a damaged file must not stop the app. Keep it for inspection.
        path.replace(path.with_suffix(".json.bad"))
        return model()


def load_settings(home: Path | None = None) -> UserSettings:
    return _load(UserSettings, (home or user_home()) / "settings.json")


def save_settings(settings: UserSettings, home: Path | None = None) -> None:
    atomic_write_json((home or user_home()) / "settings.json", settings.model_dump(mode="json"))


def load_state(home: Path | None = None) -> UserState:
    return _load(UserState, (home or user_home()) / "state.json")


def save_state(state: UserState, home: Path | None = None) -> None:
    atomic_write_json((home or user_home()) / "state.json", state.model_dump(mode="json"))
