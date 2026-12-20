from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from skellyclicker.api.deps import StateDep
from skellyclicker.core.models import SessionRecord
from skellyclicker.core.settings import UserSettings, UserState

router = APIRouter(tags=["settings"])


@router.get("/settings/user", response_model=UserSettings)
def get_user_settings(state: StateDep):
    return state.settings()


@router.put("/settings/user", response_model=UserSettings)
def put_user_settings(body: UserSettings, state: StateDep):
    """Changing ``author`` while a project is open ends the session and starts a new one."""
    state.save_settings(body)
    return state.settings()


class AuthorSuggestion(BaseModel):
    author: str | None


@router.get("/settings/author-suggestion", response_model=AuthorSuggestion)
def get_author_suggestion():
    """Pre-fill for "Who's labeling?": the OS login name (01 §Author)."""
    return AuthorSuggestion(author=UserSettings.suggested_author())


@router.get("/state/user", response_model=UserState)
def get_user_state(state: StateDep):
    return state.user_state()


@router.patch("/state/user", response_model=UserState)
def patch_user_state(body: dict, state: StateDep):
    """Shallow merge; ``projects`` entries merge per project id (e.g. the last frame viewed)
    and ``last_dirs`` per key (e.g. ``{"last_dirs": {"recordings": "/data"}}``)."""
    current = state.user_state().model_dump()
    for key, value in body.items():
        if key == "projects" and isinstance(value, dict):
            for pid, pos in value.items():
                current["projects"][pid] = {**current["projects"].get(pid, {}), **pos}
        elif key == "last_dirs" and isinstance(value, dict):
            current["last_dirs"] = {**current["last_dirs"], **value}
        else:
            current[key] = value
    new = UserState.model_validate(current)
    state.save_user_state(new)
    return new


class SessionPatch(BaseModel):
    label: str


@router.get("/session", response_model=SessionRecord)
def get_session(state: StateDep):
    session = state.require_project().session
    assert session is not None
    return session


@router.patch("/session", response_model=SessionRecord)
def patch_session(body: SessionPatch, state: StateDep):
    with state.lock:
        p = state.require_project()
        p.set_session_label(body.label)
        assert p.session is not None
        return p.session
