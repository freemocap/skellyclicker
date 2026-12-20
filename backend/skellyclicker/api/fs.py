"""Filesystem browsing for the frontend's folder/file picker.

The browser can't show native dialogs or read local paths, and the backend runs on the
user's machine, so it lists folders for the picker. Read-only: it never creates or
changes anything. Tauri mode (M6) can use native dialogs instead.
"""

from __future__ import annotations

import os
import string
import sys
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from skellyclicker.core.project import PROJECT_FILE

router = APIRouter(tags=["fs"])

VIDEO_EXTENSIONS = frozenset(
    {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm", ".mpg", ".mpeg", ".mts", ".m2ts", ".wmv"}
)
MAX_ENTRIES = 5000


class FsEntry(BaseModel):
    name: str
    path: str
    is_dir: bool
    is_project: bool = False
    """A SkellyClicker project folder."""
    size: int | None = None
    modified: float | None = None


class FsPlace(BaseModel):
    name: str
    path: str


class FsListing(BaseModel):
    path: str
    """The folder listed: the requested one, or its nearest existing ancestor."""
    requested: str
    exists: bool
    """Whether ``requested`` exists (False: ``path`` is the nearest existing ancestor)."""
    parent: str | None
    is_project: bool
    entries: list[FsEntry]
    truncated: bool
    places: list[FsPlace]
    """Home, filesystem roots and mounted volumes, for the picker's sidebar."""


def places() -> list[FsPlace]:
    home = Path.home()
    found = [FsPlace(name="Home", path=str(home))]
    for name in ("Desktop", "Documents", "Movies", "Videos"):
        if (home / name).is_dir():
            found.append(FsPlace(name=name, path=str(home / name)))
    if sys.platform == "win32":
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                found.append(FsPlace(name=drive, path=drive))
        return found
    found.append(FsPlace(name="/", path="/"))
    for mounts in (Path("/Volumes"), Path("/media") / home.name, Path("/mnt")):
        try:
            found += [
                FsPlace(name=p.name, path=str(p)) for p in sorted(mounts.iterdir()) if p.is_dir()
            ]
        except OSError:
            continue
    return found


def _nearest_existing(path: Path) -> Path:
    while not path.is_dir() and path != path.parent:
        path = path.parent
    return path


def _entry(item: os.DirEntry[str]) -> FsEntry | None:
    try:
        is_dir = item.is_dir()
        stat = item.stat()
    except OSError:  # broken link, vanished, no permission
        return None
    return FsEntry(
        name=item.name,
        path=item.path,
        is_dir=is_dir,
        is_project=is_dir and os.path.exists(os.path.join(item.path, PROJECT_FILE)),
        size=None if is_dir else stat.st_size,
        modified=stat.st_mtime,
    )


@router.get("/fs/browse", response_model=FsListing)
def browse(
    path: str | None = None,
    show: Annotated[Literal["folders", "videos", "all"], Query()] = "videos",
    hidden: bool = False,
) -> FsListing:
    """List a folder. ``show``: folders only, folders + video files, or everything.
    A missing path lists its nearest existing ancestor, so a picker can start from a
    folder that hasn't been created yet."""
    requested = Path(path).expanduser() if path else Path.home()
    if not requested.is_absolute():
        requested = Path.home() / requested
    folder = _nearest_existing(requested)
    entries: list[FsEntry] = []
    truncated = False
    with os.scandir(folder) as it:  # OSError (e.g. permission) -> 422 filesystem_error
        for item in it:
            if not hidden and item.name.startswith("."):
                continue
            entry = _entry(item)
            if entry is None:
                continue
            if not entry.is_dir:
                if show == "folders":
                    continue
                if show == "videos" and Path(entry.name).suffix.lower() not in VIDEO_EXTENSIONS:
                    continue
            if len(entries) >= MAX_ENTRIES:
                truncated = True
                break
            entries.append(entry)
    entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
    return FsListing(
        path=str(folder),
        requested=str(requested),
        exists=folder == requested,
        parent=None if folder.parent == folder else str(folder.parent),
        is_project=(folder / PROJECT_FILE).exists(),
        entries=entries,
        truncated=truncated,
        places=places(),
    )
