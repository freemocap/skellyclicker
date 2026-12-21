"""Training runs (07 §Run model). A run trains one backend on one dataset snapshot's export, with
its record in ``runs/<run_id>/``. The framework's files (training set, checkpoints) are in
the model project the run trained in (``models/<project>_dlc/``, iteration and shuffle in
the record):

    run.json               RunRecord (state, config, device, checkpoints, evaluation, warnings)
    training_config.toml   the exact config used, human-readable, never edited after the start
    events.jsonl           every metric / warning / state change, in order (the replayable record)
    worker.log             the worker's full output
    split.json             the snapshot's train/test/val image lists
    labels.json            what the framework's own data loader read (checked against ours)
    predictions.json       the final checkpoint's predictions on every labeled image
    evaluation.json        our metrics from those predictions and our labels
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from skellyclicker.core.models import utc_now

RunState = Literal[
    "queued", "preparing", "training", "evaluating", "succeeded", "failed", "cancelled"
]
RUN_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
Severity = Literal["info", "warn", "error"]
MetricSplit = Literal["train", "val", "test"]


class HealthWarning(BaseModel):
    code: str
    severity: Severity
    message: str
    suggestion: str = ""
    step: int | None = None
    at: datetime = Field(default_factory=utc_now)


class MetricPoint(BaseModel):
    seq: int  # per run, increasing: clients append live points after the history without gaps
    step: int | None  # DLC: the epoch
    name: str  # canonical: loss, loss/<part>, rmse_px, map, ...
    split: MetricSplit
    value: float | None  # None when the framework reported NaN or ±Inf
    nan: bool = False
    raw_name: str
    ts: float


class Checkpoint(BaseModel):
    path: str
    epochs: int | None = None
    best: bool = False


class KeypointError(BaseModel):
    name: str
    count: int  # labeled points with a prediction
    rmse_px: float | None
    median_px: float | None


class SplitEvaluation(BaseModel):
    images: int
    points: int
    rmse_px: float | None
    median_px: float | None
    pck: dict[str, float | None]  # "5px" → fraction of points within 5 px
    keypoints: list[KeypointError]


class Evaluation(BaseModel):
    """Our own metrics (07 §Evaluation): the same numbers for every framework."""

    checkpoint: str
    splits: dict[str, SplitEvaluation]
    missing_predictions: int = 0
    computed_at: datetime = Field(default_factory=utc_now)


class RunError(BaseModel):
    code: str
    message: str
    log_tail: list[str] = []


class RunRecord(BaseModel):
    run_id: str
    name: str
    snapshot_id: str
    backend: str
    config: dict[str, Any]
    state: RunState = "queued"
    job_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    progress: float | None = None
    message: str = ""
    device: str | None = None
    # Where it trained: the framework project shared by runs on the same keypoint set.
    model_id: str | None = None
    model_path: str | None = None
    iteration: int | None = None
    shuffle: int | None = None
    environment: dict[str, Any] = {}  # framework version, python, platform from the hello
    app_version: str = ""
    checkpoints: list[Checkpoint] = []
    latest: dict[str, float | None] = {}  # "<split>/<name>" → last value
    evaluation: Evaluation | None = None
    warnings: list[HealthWarning] = []
    error: RunError | None = None
