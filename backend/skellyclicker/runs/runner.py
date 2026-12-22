"""Planning and executing a training run (07 §Lifecycle).

``plan_run`` validates the config, runs the pre-flight checks and returns the record plus its
warnings, without side effects. ``execute_run`` is the body of the run's job (resource
``gpu``): export the snapshot if needed, copy the export into the run folder (the framework
writes its training set and checkpoints there, so exports stay untouched and runs never share
state), start the worker, turn its messages into run state, metrics and warnings, stop it if
the framework's own loader doesn't see our labels, and evaluate its predictions ourselves.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

import skellyclicker
from skellyclicker.backends import get_backend
from skellyclicker.backends.dlc.adapter import bodyparts_of
from skellyclicker.backends.dlc.model_project import SPLIT_FILE, DlcModelProject
from skellyclicker.backends.dlc.training import (
    DlcTrainingConfig,
    canonical_metric,
    compare_framework_labels,
)
from skellyclicker.backends.envs import EnvError, EnvManager
from skellyclicker.backends.worker import WorkerCancelled, WorkerError, WorkerProcess
from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.models import utc_now
from skellyclicker.core.project import Project
from skellyclicker.core.readable_ids import allocate, slug
from skellyclicker.datasets.export import export_dir, load_export
from skellyclicker.datasets.models import CheckResult
from skellyclicker.datasets.snapshot import load_snapshot
from skellyclicker.runs import health, store
from skellyclicker.runs.evaluate import evaluate
from skellyclicker.runs.models import (
    Checkpoint,
    HealthWarning,
    MetricPoint,
    RunError,
    RunRecord,
    RunState,
)

log = logging.getLogger(__name__)

CANCEL_GRACE_S = 30.0  # an epoch can take a while; the worker stops at the epoch's end
UNRESPONSIVE_S = 180.0
RECORD_SAVE_INTERVAL_S = 2.0


@dataclass(frozen=True)
class Trainer:
    name: str
    display_name: str
    env: str  # worker environment (backends/envs.py)
    dataset_format: str  # which export it trains on
    module: str
    config_model: type[BaseModel]
    testing: bool = False


TRAINERS: dict[str, Trainer] = {
    "dlc": Trainer(
        "dlc", "DeepLabCut", "dlc", "dlc", "skellyclicker_worker_dlc", DlcTrainingConfig
    ),
    # Same dataset format and config as DLC; scripted metrics and predictions.
    "fake": Trainer(
        "fake",
        "Fake backend (tests)",
        "fake",
        "dlc",
        "skellyclicker_worker_fake",
        DlcTrainingConfig,
        testing=True,
    ),
}


def trainer(name: str, envs: EnvManager) -> Trainer:
    t = TRAINERS.get(name)
    if t is None or (t.testing and not envs.include_testing):
        raise KeyError(f"backend {name}")
    return t


class PreflightError(Exception):
    def __init__(self, warnings: list[HealthWarning], *, blocking: bool) -> None:
        super().__init__(
            "; ".join(w.message for w in warnings if blocking == (w.severity == "error"))
        )
        self.warnings = warnings
        self.blocking = blocking


def plan_run(
    project: Project,
    envs: EnvManager,
    *,
    snapshot_id: str,
    backend: str,
    config: dict[str, Any],
    name: str = "",
    model_id: str | None = None,
) -> tuple[RunRecord, list[HealthWarning]]:
    """``model_id``: the model to train in (KeyError if there's none); None: the most recently
    used compatible model of the backend, or a new one when the run starts."""
    t = trainer(backend, envs)
    cfg = t.config_model.model_validate(config)
    snapshot = load_snapshot(project, snapshot_id)
    try:
        checks: list[CheckResult] = load_export(project, snapshot_id, t.dataset_format).checks
    except KeyError:
        checks = []  # exported at the start of the run, which re-checks
    if any(c.level == "error" for c in checks):
        checks = []  # a failed export is made again when the run starts (see _run), and re-checked
    env = envs.status(t.env)
    record = RunRecord(
        run_id="",  # given when the run starts: assign_run_id
        name=name,
        snapshot_id=snapshot_id,
        backend=backend,
        config=cfg.model_dump(),
        app_version=skellyclicker.__version__,
        model_id=model_id,
    )
    warnings = health.preflight(
        snapshot.checks + checks,
        env_state=env.state,
        env_error=env.error,
        run_folder=project.root / store.RUNS_DIR,
    )
    if model_id is not None:
        model = DlcModelProject.open(project.root, model_id)
        if model.registry.backend != backend:
            raise ValueError(f"the model {model.registry.name} is for {model.registry.backend}")
        keypoints, edges = bodyparts_of(snapshot.skeleton, snapshot.keypoint_ids)
        problem = model.incompatibility(keypoints, edges)
        if problem:
            warnings.append(
                HealthWarning(code="model_incompatible", severity="error", message=problem)
            )
    # The same dataset check from the snapshot and its export: report it once.
    unique: dict[tuple[str, str], HealthWarning] = {}
    for w in warnings:
        unique.setdefault((w.code, w.message), w)
    return record, list(unique.values())


def assign_run_id(project: Project, record: RunRecord) -> None:
    """Give a planned run its id and folder, ``<project>_<backend>_<n>``, and its display name (the id, unless one was given)."""
    record.run_id = allocate(
        project.root / store.RUNS_DIR, f"{slug(project.file.name)}_{record.backend}"
    )
    if not record.name:
        record.name = record.run_id


def check_preflight(warnings: list[HealthWarning], *, confirmed: bool) -> None:
    if any(w.severity == "error" for w in warnings):
        raise PreflightError(warnings, blocking=True)
    if not confirmed and any(w.severity == "warn" for w in warnings):
        raise PreflightError(warnings, blocking=False)


RunEvent = Callable[[str, dict[str, Any]], None]  # (event type, data) → the event bus


class RunExecution:
    """The body of one run's job. ``publish`` sends ``run.*`` events; ``export`` exports the
    snapshot when it has no export yet; ``job_progress``/``job_log`` report to the job."""

    def __init__(
        self,
        project: Project,
        envs: EnvManager,
        record: RunRecord,
        *,
        publish: RunEvent,
        export: Callable[[], None],
        job_progress: Callable[[float | None, str], None],
        job_log: Callable[[str], None],
        cancelled: Callable[[], bool],
    ) -> None:
        self.project = project
        self.envs = envs
        self.record = record
        self.trainer = trainer(record.backend, envs)
        self.publish = publish
        self.export = export
        self.job_progress = job_progress
        self.job_log = job_log
        self.cancelled = cancelled
        self.folder = store.run_dir(project, record.run_id)
        self.rules = health.LiveRules()
        self.seq = 0
        self.worker: WorkerProcess | None = None
        self.failure: RunError | None = None
        self._last_save = 0.0

    # -- record ------------------------------------------------------------------------------

    def save(self, *, force: bool = True) -> None:
        now = time.monotonic()
        if not force and now - self._last_save < RECORD_SAVE_INTERVAL_S:
            return
        self._last_save = now
        store.save_record(self.project, self.record)

    def set_state(self, state: RunState, message: str = "") -> None:
        self.record.state = state
        if message:
            self.record.message = message
        if state in ("succeeded", "failed", "cancelled"):
            self.record.finished_at = utc_now()
        self.save()
        store.append_event(self.project, self.record.run_id, "state", {"state": state})
        self.publish("run.state", {"state": state, "message": self.record.message})

    def warn(self, warnings: list[HealthWarning]) -> None:
        for w in warnings:
            self.record.warnings.append(w)
            store.append_event(
                self.project, self.record.run_id, "warning", w.model_dump(mode="json")
            )
            self.publish("run.warning", w.model_dump(mode="json"))
            self.job_log(f"[{w.severity}] {w.code}: {w.message}")
        if warnings:
            self.save()

    # -- run ---------------------------------------------------------------------------------

    def run(self) -> RunRecord:
        record = self.record
        record.started_at = utc_now()
        self.set_state("preparing", "Preparing")
        try:
            self._run()
        except WorkerCancelled:
            if self.failure is not None:
                self._fail(self.failure)
            else:
                self.set_state("cancelled", "Cancelled")
        except WorkerError as e:
            warning = health.error_warning(str(e), e.stderr_tail)
            if warning is not None:
                self.warn([warning])
            self._fail(RunError(code=e.code, message=str(e), log_tail=e.stderr_tail[-30:]))
        except BaseException as e:
            if self.cancelled():
                self.set_state("cancelled", "Cancelled")
            else:
                code = getattr(e, "code", None) or type(e).__name__
                self._fail(RunError(code=str(code), message=str(e) or type(e).__name__))
                raise
        return record

    def _fail(self, error: RunError) -> None:
        self.record.error = error
        self.set_state("failed", error.message)

    def _run(self) -> None:
        record, t = self.record, self.trainer
        python = self.envs.python_for(t.env)
        try:
            cached = load_export(self.project, record.snapshot_id, t.dataset_format)
        except KeyError:
            cached = None
        # A cached export that failed its checks is made again: it may predate a fix to the
        # exporter, and an export is always reproducible from the snapshot.
        if cached is None or any(c.level == "error" for c in cached.checks):
            self._progress(None, "Exporting the dataset")
            self.export()
        source = export_dir(self.project, record.snapshot_id, t.dataset_format)
        errors = [
            c
            for c in load_export(self.project, record.snapshot_id, t.dataset_format).checks
            if c.level == "error"
        ]
        if errors:
            raise EnvError(
                "the export failed its checks: " + "; ".join(c.message for c in errors),
                code="export_checks_failed",
            )
        if self.cancelled():
            raise WorkerCancelled()
        self.items = list(get_backend(t.dataset_format).read_back(source))
        config = t.config_model.model_validate(record.config)
        store.write_config_toml(self.folder / store.CONFIG_FILE, record.backend, config)
        shutil.copyfile(source / SPLIT_FILE, self.folder / "split.json")

        if record.model_id:
            model = DlcModelProject.open(self.project.root, record.model_id)
        else:
            snapshot = load_snapshot(self.project, record.snapshot_id)
            keypoints, edges = bodyparts_of(snapshot.skeleton, snapshot.keypoint_ids)
            model = DlcModelProject.default_for(
                self.project.root, self.project.file.name, record.backend, keypoints, edges
            )
        self._progress(None, f"Waiting for {model.registry.model_id}")
        # config.yaml's iteration and labeled-data are shared: one run at a time per model.
        with model.lock:
            self._progress(None, f"Adding the snapshot to {model.registry.model_id}")
            entry = model.stage(record.snapshot_id, source, record.run_id)
            record.model_id = model.registry.model_id
            record.model_path = str(model.path)
            record.iteration, record.shuffle = entry.iteration, entry.shuffle
            self.save()
            self.job_log(
                f"{model.registry.model_id}: iteration {entry.iteration}, shuffle {entry.shuffle}"
            )
            self.worker = WorkerProcess(
                python,
                t.module,
                "train",
                {
                    "project": str(model.path),
                    "split": str(self.folder / "split.json"),
                    "shuffle": entry.shuffle,
                    "out_dir": str(self.folder),
                    "config": record.config,
                },
                cwd=self.folder,
                log_path=self.folder / store.LOG_FILE,
                on_message=self._on_message,
                on_stderr=self.job_log,
                unresponsive_s=UNRESPONSIVE_S,
                cancel_grace_s=CANCEL_GRACE_S,
            )
            outcome = self.worker.run(cancel_check=self.cancelled)

        self.set_state("evaluating", "Evaluating on the held-out images")
        predictions = json.loads(Path(outcome.result["predictions"]).read_text(encoding="utf-8"))
        evaluation = evaluate(self.items, predictions)
        atomic_write_text(self.folder / "evaluation.json", evaluation.model_dump_json(indent=2))
        record.evaluation = evaluation
        record.progress = 1.0
        test = evaluation.splits.get("test")
        summary = (
            f"test RMSE {test.rmse_px:.1f} px" if test and test.rmse_px is not None else "done"
        )
        self.set_state("succeeded", f"Finished: {summary}")

    def _progress(self, fraction: float | None, message: str) -> None:
        self.record.progress = fraction
        self.record.message = message
        self.job_progress(fraction, message)
        self.publish("run.progress", {"progress": fraction, "message": message})
        self.save(force=False)

    # -- worker messages ---------------------------------------------------------------------

    def _on_message(self, m: dict[str, Any]) -> None:
        kind = m.get("type")
        if kind == "hello":
            self.record.environment = {
                k: m.get(k) for k in ("framework", "framework_version", "python", "platform")
            }
            self.save()
        elif kind == "progress":
            fraction = m.get("fraction")
            if fraction is not None and self.record.state == "preparing":
                self.set_state("training", "Training")
            self._progress(fraction, m.get("message", ""))
        elif kind == "log":
            self.job_log(m.get("text", ""))
        elif kind == "metric":
            self._metric(m)
        elif kind == "artifact":
            self._artifact(m)

    def _metric(self, m: dict[str, Any]) -> None:
        name, split = canonical_metric(m["name"])
        self.seq += 1
        point = MetricPoint(
            seq=self.seq,
            step=m.get("step"),
            name=name,
            split=split if split in ("train", "val", "test") else "train",  # type: ignore[arg-type]
            value=m.get("value"),
            nan=bool(m.get("nan")),
            raw_name=m["name"],
            ts=float(m.get("ts") or time.time()),
        )
        data = point.model_dump(mode="json")
        store.append_event(self.project, self.record.run_id, "metric", data)
        self.record.latest[f"{point.split}/{point.name}"] = point.value
        self.publish("run.metric", data)
        self.warn(self.rules.on_metric(point))
        self.save(force=False)

    def _artifact(self, m: dict[str, Any]) -> None:
        kind, path, info = m.get("kind"), m.get("path", ""), m.get("info") or {}
        if kind == "device":
            self.record.device = path
            available = self.envs.status(self.trainer.env).device
            self.warn(self.rules.on_device(path, available))
            self.save()
        elif kind == "checkpoint":
            self.record.checkpoints.append(
                Checkpoint(path=path, epochs=info.get("epochs"), best=bool(info.get("best")))
            )
            self.save()
        elif kind == "labels":
            self._check_labels(Path(path))

    def _check_labels(self, path: Path) -> None:
        """The framework's own loader read the training set: stop before training unless it
        sees exactly our labels."""
        problems = compare_framework_labels(self.items, json.loads(path.read_text("utf-8")))
        if not problems:
            self.job_log("DeepLabCut's data loader sees exactly the exported labels")
            store.append_event(self.project, self.record.run_id, "labels_checked", {"ok": True})
            return
        self.failure = RunError(
            code="framework_labels_mismatch",
            message=f"The framework reads different labels than were exported: {problems[0]}",
            log_tail=problems[:30],
        )
        store.append_event(
            self.project, self.record.run_id, "labels_checked", {"ok": False, "problems": problems}
        )
        if self.worker is not None:
            self.worker.cancel()
