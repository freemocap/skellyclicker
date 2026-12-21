"""Run folders: ``runs/<run_id>/`` with ``run.json`` and an append-only ``events.jsonl``."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import tomlkit
from pydantic import BaseModel

from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.models import utc_now
from skellyclicker.core.project import Project
from skellyclicker.runs.models import RUN_TERMINAL, MetricPoint, RunError, RunRecord

RUNS_DIR = "runs"
RECORD_FILE = "run.json"
EVENTS_FILE = "events.jsonl"
CONFIG_FILE = "training_config.toml"
LOG_FILE = "worker.log"

_events_lock = threading.Lock()


def run_dir(project: Project, run_id: str) -> Path:
    if not run_id or "/" in run_id or "\\" in run_id or run_id.startswith("."):
        raise KeyError(run_id)
    return project.root / RUNS_DIR / run_id


def save_record(project: Project, record: RunRecord) -> None:
    folder = run_dir(project, record.run_id)
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_text(folder / RECORD_FILE, record.model_dump_json(indent=2))


def load_record(project: Project, run_id: str, *, active: set[str] | None = None) -> RunRecord:
    path = run_dir(project, run_id) / RECORD_FILE
    if not path.exists():
        raise KeyError(f"run {run_id}")
    record = RunRecord.model_validate_json(path.read_text(encoding="utf-8"))
    if active is not None and record.state not in RUN_TERMINAL and run_id not in active:
        # The backend stopped while it ran; its worker went with it (the protocol pipe broke).
        record.state = "failed"
        record.finished_at = record.finished_at or utc_now()
        record.error = RunError(
            code="backend_restarted", message="SkellyClicker stopped while this run was going."
        )
        save_record(project, record)
    return record


def list_runs(project: Project, *, active: set[str] | None = None) -> list[RunRecord]:
    root = project.root / RUNS_DIR
    if not root.exists():
        return []
    records = []
    for folder in root.iterdir():
        if (folder / RECORD_FILE).exists():
            try:
                records.append(load_record(project, folder.name, active=active))
            except ValueError:
                continue
    return sorted(records, key=lambda r: r.created_at, reverse=True)


def append_event(project: Project, run_id: str, kind: str, data: dict[str, Any]) -> None:
    line = json.dumps({"kind": kind, "ts": utc_now().isoformat(), **data}, allow_nan=False)
    with _events_lock, open(run_dir(project, run_id) / EVENTS_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def read_metrics(project: Project, run_id: str, *, after_seq: int = -1) -> list[MetricPoint]:
    path = run_dir(project, run_id) / EVENTS_FILE
    if not path.exists():
        return []
    points = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                event = json.loads(line)
            except ValueError:
                continue  # a line cut short by a crash
            if event.get("kind") == "metric" and event["seq"] > after_seq:
                points.append(MetricPoint.model_validate(event))
    return points


def log_tail(project: Project, run_id: str, lines: int = 200) -> list[str]:
    path = run_dir(project, run_id) / LOG_FILE
    if not path.exists():
        return []
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()[-lines:]


def write_config_toml(path: Path, backend: str, config: BaseModel) -> None:
    """The run's config as TOML, each parameter with its description as a comment above it."""
    doc = tomlkit.document()
    doc.add(tomlkit.comment("Training config of this run. Written at start; never edited."))
    doc.add("backend", backend)
    fields = type(config).model_fields
    for key, value in config.model_dump().items():
        description = fields[key].description
        doc.add(tomlkit.nl())
        if description:
            doc.add(tomlkit.comment(description))
        if value is None:
            doc.add(tomlkit.comment(f"{key} = (default)"))
        else:
            doc.add(key, value)
    atomic_write_text(path, tomlkit.dumps(doc))
