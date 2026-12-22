"""Health rules (07 §Health rules): pre-flight checks before a run starts, and rules on the
live metric stream. Each produces :class:`HealthWarning`; a rule fires once per run."""

from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

from skellyclicker.datasets.models import CheckResult
from skellyclicker.runs.models import HealthWarning, MetricPoint

DIVERGENCE_FACTOR = 10.0
DIVERGENCE_MIN_STEPS = 3
OOM = re.compile(
    r"out of memory|CUDA error: out of memory|MPS backend out of memory", re.IGNORECASE
)


def preflight(
    checks: list[CheckResult], *, env_state: str, env_error: str | None, run_folder: Path
) -> list[HealthWarning]:
    """Before anything starts: the export's dataset checks, the environment, disk space."""
    found: list[HealthWarning] = []
    for c in checks:
        if c.level == "info":
            continue
        found.append(
            HealthWarning(
                code=f"dataset_{c.check}",
                severity="error" if c.level == "error" else "warn",
                message=c.message,
                suggestion="Review the dataset snapshot and its export checks.",
            )
        )
    if env_state not in ("ready", "outdated"):
        found.append(
            HealthWarning(
                code="env_not_ready",
                severity="error",
                message=f"The training environment is {env_state}"
                + (f": {env_error}" if env_error else "."),
                suggestion="Install or repair it on the Models page.",
            )
        )
    elif env_state == "outdated":
        found.append(
            HealthWarning(
                code="env_outdated",
                severity="info",
                message="The training environment is from an older SkellyClicker version.",
                suggestion="Repair it on the Models page when convenient.",
            )
        )
    folder = run_folder
    while not folder.exists():
        folder = folder.parent
    free_gb = shutil.disk_usage(folder).free / 1e9
    if free_gb < 2:
        found.append(
            HealthWarning(
                code="disk_low",
                severity="warn",
                message=f"Only {free_gb:.1f} GB free for checkpoints.",
            )
        )
    return found


class LiveRules:
    """Rules on the metric stream of one run."""

    def __init__(self) -> None:
        self.fired: set[str] = set()
        self.min_loss: float | None = None
        self.steps_seen = 0

    def _once(self, code: str, warning: HealthWarning) -> list[HealthWarning]:
        if code in self.fired:
            return []
        self.fired.add(code)
        return [warning]

    def on_metric(self, point: MetricPoint) -> list[HealthWarning]:
        out: list[HealthWarning] = []
        is_loss = point.name == "loss" or point.name.startswith("loss/")
        if is_loss and (point.nan or point.value is None):
            out += self._once(
                "nan_loss",
                HealthWarning(
                    code="nan_loss",
                    severity="error",
                    step=point.step,
                    message=f"The {point.split} loss is NaN at epoch {point.step}.",
                    suggestion="Lower the learning rate; check the dataset checks for labels "
                    "outside the image.",
                ),
            )
        if point.name in ("rmse_px", "map") and (point.nan or point.value is None):
            out += self._once(
                "nan_eval_metric",
                HealthWarning(
                    code="nan_eval_metric",
                    severity="warn",
                    step=point.step,
                    message=f"{point.name} on the {point.split} images is NaN.",
                    suggestion="Usually an empty test split, or test images missing every "
                    "keypoint: see the snapshot's split report.",
                ),
            )
        if (
            point.name == "loss"
            and point.split == "train"
            and point.value is not None
            and math.isfinite(point.value)
        ):
            self.steps_seen += 1
            if self.min_loss is None or point.value < self.min_loss:
                self.min_loss = point.value
            elif (
                self.steps_seen >= DIVERGENCE_MIN_STEPS
                and self.min_loss > 0
                and point.value > DIVERGENCE_FACTOR * self.min_loss
            ):
                out += self._once(
                    "loss_divergence",
                    HealthWarning(
                        code="loss_divergence",
                        severity="warn",
                        step=point.step,
                        message=f"The training loss rose to {point.value:.4g}, "
                        f"{point.value / self.min_loss:.0f}× its lowest.",
                        suggestion="The learning rate may be too high.",
                    ),
                )
        return out

    def on_device(self, resolved: str, available: dict) -> list[HealthWarning]:
        if resolved != "cpu":
            return []
        has_gpu = available.get("kind") in ("cuda", "mps")
        return self._once(
            "cpu_training",
            HealthWarning(
                code="cpu_training",
                severity="warn" if has_gpu else "info",
                message="Training on the CPU"
                + (f" although {available.get('name')} is available." if has_gpu else "."),
                suggestion="Training is much faster on a GPU. "
                + (
                    "On Apple GPUs DeepLabCut trains ResNet models only."
                    if available.get("kind") == "mps"
                    else "Check the environment's device on the Models page."
                ),
            ),
        )


def error_warning(message: str, log_tail: list[str]) -> HealthWarning | None:
    text = message + "\n" + "\n".join(log_tail)
    if OOM.search(text):
        return HealthWarning(
            code="gpu_oom",
            severity="error",
            message="The GPU ran out of memory.",
            suggestion="Lower the batch size (halve it), or use a smaller model.",
        )
    return None
