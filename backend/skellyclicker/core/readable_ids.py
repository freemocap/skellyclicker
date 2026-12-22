"""Human-readable ids for things people browse as folders: ``<project>_dataset_3``,
``<project>_dlc_2``. Numbered per project and kind, never reused while the folder exists;
allocated by creating the folder, so two concurrent creations can't take the same number."""

from __future__ import annotations

import re
from pathlib import Path


def slug(text: str) -> str:
    """Lower-case, with runs of anything but letters and digits turned into ``_``."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "project"


def allocate(parent: Path, prefix: str) -> str:
    """Create ``parent/<prefix>_<n>`` with the next free ``n`` (from 1) and return its name."""
    parent.mkdir(parents=True, exist_ok=True)
    pattern = re.compile(rf"^{re.escape(prefix)}_(\d+)$")
    taken = [int(m.group(1)) for p in parent.iterdir() if (m := pattern.match(p.name))]
    n = max(taken, default=0) + 1
    while True:
        name = f"{prefix}_{n}"
        try:
            (parent / name).mkdir()
        except FileExistsError:
            n += 1
            continue
        return name
