"""Numbered schema migrations (docs/rewrite/components/01 §Versioning and migration).

``MIGRATIONS[n]`` upgrades a project from schema n-1 to n, in place. Before running any,
the project's JSON and CSV files are copied to ``backups/v{from}-{timestamp}/``.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path

from skellyclicker.core.atomic import atomic_write_json
from skellyclicker.core.models import PROJECT_SCHEMA_VERSION, utc_now

Migration = Callable[[Path], None]


def _set_version(path: Path, version: int) -> None:
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["schema_version"] = version
    atomic_write_json(path, raw)


def _to_2(root: Path) -> None:
    """2: videos gain ``media`` ("video" or "images", for image sets). Every existing video is
    a video file, which is the default, so only the version numbers change."""
    for group_file in root.glob("groups/*/group.json"):
        _set_version(group_file, 2)
    _set_version(root / "skellyclicker_project.json", 2)


MIGRATIONS: dict[int, Migration] = {2: _to_2}


class SchemaTooNewError(RuntimeError):
    pass


def backup_label_files(root: Path, tag: str) -> Path:
    dest = root / "backups" / f"{tag}-{utc_now().strftime('%Y%m%dT%H%M%S%fZ')}"
    dest.mkdir(parents=True)
    for path in [
        root / "skellyclicker_project.json",
        *root.glob("groups/*/*.json"),
        *root.glob("groups/*/*.csv"),
    ]:
        if path.exists():
            target = dest / path.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    return dest


def migrate(
    root: Path,
    from_version: int,
    *,
    migrations: dict[int, Migration] | None = None,
    target: int = PROJECT_SCHEMA_VERSION,
) -> list[int]:
    """Run migrations from ``from_version`` up to ``target``. Returns the versions applied."""
    migrations = MIGRATIONS if migrations is None else migrations
    if from_version > target:
        raise SchemaTooNewError(
            f"project schema {from_version} is newer than this app supports ({target}); update SkellyClicker"
        )
    if from_version == target:
        return []
    missing = [v for v in range(from_version + 1, target + 1) if v not in migrations]
    if missing:
        raise RuntimeError(f"no migration to schema {missing[0]}")
    backup_label_files(root, f"v{from_version}")
    applied = []
    for version in range(from_version + 1, target + 1):
        migrations[version](root)
        applied.append(version)
    return applied
