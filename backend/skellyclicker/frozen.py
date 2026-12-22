"""The packaged desktop app (docs/rewrite/components/11 §Packaging): the backend frozen by
PyInstaller. Resources a source checkout finds next to the code are put in the bundle
instead (see ``desktop/build_backend.py``):

- ``frontend/``: the built frontend (``frontend/dist`` in a checkout);
- ``workers/``: the worker projects, from which worker envs are built (``backend/workers``);
- ``tools/uv``: the uv that builds those envs (a checkout uses the one on PATH).
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path | None:
    """The bundle's resource folder (PyInstaller's ``_internal``), or None from source."""
    if not is_frozen():
        return None
    return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))


def bundled(*parts: str) -> Path | None:
    """A bundled resource, if running frozen and it exists."""
    root = bundle_dir()
    if root is None:
        return None
    path = root.joinpath(*parts)
    return path if path.exists() else None
