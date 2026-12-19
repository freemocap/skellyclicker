# 07 · Training & Monitoring

[← Plan overview](../README.md)

## Purpose

Make training **visible and trustworthy**: live loss and metric plots while training runs, readable logs, automatic warnings when things go wrong (NaN values, divergence, empty test sets, no GPU), and a clear record of every run afterwards.

Today training is a blocking call with output only in the terminal. Problems like NaN mAP show up only after training is done.

## Run model

```python
class RunSpec(BaseModel):
    run_id: str
    snapshot_id: str                 # immutable dataset (09)
    backend: str
    config: dict                     # parsed from training_config.toml, validated against backend JSON Schema
    parent: CheckpointRef | None     # fine-tune / iterate from a previous model
    device: Literal["auto", "cuda:0", "cuda:1", "mps", "cpu"]
    notes: str
```

Run directory (immutable inputs, append-only outputs):

```
runs/<run_id>/
  training_config.toml   # the exact training config this run used (human-readable, never edited after start)
  run.json               # RunSpec + resolved config + env versions + git/app version + hardware
  export -> ../../datasets/<sid>/exports/<backend>/   # link to the exact export used
  worker.log             # full stdout/stderr
  events.jsonl           # every normalized event (metric/warning/progress/state), the replayable record
  metrics.parquet        # compacted metrics (written at end + periodically)
  checkpoints/           # framework-native files, or a manifest pointing into the framework's own dir
  eval/<checkpoint>/     # per-keypoint errors, per-frame errors, predictions on the test split
  summary.json           # final state, best checkpoint, headline metrics, warnings raised
```

### Training config files

Training configs are stored as **TOML**, so people can read, diff and edit them by hand.

- Saved configs live in `configs/training/<name>.toml` in the project. The training setup form loads one, and "Save as…" writes one. Each starts with `backend = "deeplabcut"` (or another backend) and holds that backend's parameters (`model_type`, `epochs`, `save_epochs`, `batch_size`, `learning_rate`, `hflip_augmentation`, … for DLC).
- Every file is validated against the backend's JSON Schema ([06](06-model-backends.md)) when loaded. A hand-edited file with an unknown key or a bad value is reported with the line, not silently ignored.
- New configs are written with every parameter present and the schema's description as a comment above each, so the file explains itself.
- Starting a run copies the chosen config to `runs/<run_id>/training_config.toml`. Editing a saved config later never changes a past run.
- Files are read and written with `tomlkit`, which keeps comments and ordering in files people have edited.
- The last config used is remembered per user ([01](01-project-and-data-model.md#user-settings-and-remembered-state)), and "New run" starts from it.

**Iteration** (replaces `iterate_model.py` / DLC iteration bumping): "Train again" starts a new run from a new snapshot (usually the old selection plus new labels), optionally fine-tuned from the previous best checkpoint. The run list shows the lineage.

## Lifecycle

```
queued → preparing (validate config, run dataset checks, check env/device)
       → training (metrics stream)
       → evaluating (per checkpoint or final)
       → succeeded | failed | cancelled
```

- **Pre-flight checks** run before the GPU is touched and block on errors: dataset checks ([09 §Automated checks](09-dataset-export-and-review.md#automated-checks)), the env health check, device availability, free disk space for checkpoints, and config validation. Warnings (e.g. "only 12 frames in the test split") need a confirm click.
- **Cancel:** cooperative first (the worker finishes the current step and saves a checkpoint if it can), then SIGTERM, then SIGKILL after a grace period.
- **Resume** where the framework supports it (`capabilities.resumable_training`).
- **Re-attach** after a backend restart: the worker keeps running. The backend finds it through the PID file + run dir lock and starts tailing `events.jsonl` again.

## Metric normalization

Each framework reports metrics differently (DLC `learning_stats.csv`, Lightning CSV/TensorBoard logs, Ultralytics callbacks and `results.csv`, sleap-nn logs). The adapter turns them into one shape:

```python
class MetricEvent(BaseModel):
    run_id: str
    seq: int                 # monotonic per run, for gap detection on the WS
    step: int | None         # optimizer step
    epoch: float | None
    name: str                # canonical name, see below
    split: Literal["train", "val", "test"]
    value: float             # NaN/Inf allowed and reported, never dropped
    raw_name: str            # framework's original name
    ts: datetime
```

Canonical names (backends map what they have; the UI plots whatever arrives):
`loss`, `loss/<component>` (e.g. `loss/heatmap`, `loss/temporal`, `loss/pca`), `lr`, `rmse_px`, `rmse_px/<keypoint>`, `pck@<thr>`, `map`, `mar`, `oks`, `box_map50`, `box_map50_95`, `grad_norm`, `gpu_mem_gb`, `throughput_img_s`.

Sources:
- **Push** (preferred): code in the worker sends `metric` messages directly (Ultralytics callbacks, Lightning callback, DLC hooks if available).
- **Tail** (fallback): `MetricSource(path, parser)` in the adapter tails framework CSV/log files and parses new rows.

Also: the worker samples **system metrics** every 5 s (GPU utilization, memory, temperature via NVML; CPU/RAM). They are plotted on a separate chart, since many "training is slow" problems are I/O or CPU-bound augmentation.

## Live UI

Built from SDK components (`MetricSeriesChart`, `PipelinePanel`, `RunActivity`, `ResizablePanels`) as `sfn26`'s `TrainingDashboard.tsx` did. That run-state machine (`training-state.ts`) and recover-on-reload behavior get ported.

```
┌ Run header: name · backend · snapshot · state · elapsed · ETA · [Cancel] [Open folder] ┐
├ Charts (grid, user can pin/add) ───────────────────────────────┬ Warnings ─────────────┤
│  loss (train/val, log-y toggle, EMA smoothing slider)          │ ⚠ val loss rising 5   │
│  rmse_px / map                                                 │   epochs (overfit?)   │
│  lr                                                            │ ⛔ NaN in loss @ 1830  │
│  GPU mem / util                                                │   → suggestions        │
├ Checkpoints table: epoch · val metrics · [Evaluate] [Preview] [Use for inference] ─────┤
├ Log panel (filtered to this run; level filter; search; copy) ──────────────────────────┤
└────────────────────────────────────────────────────────────────────────────────────────┘
```

- Charts update live over the WS `run:<id>` topic. On page load the full history comes from `GET /runs/{id}/metrics`, then live events are appended. Sequence numbers make it gap-free.
- **Compare runs**: overlay curves from several runs, aligned on epoch or step. This is useful when iterating.
- **Checkpoint preview**: run the checkpoint on a few held-out frames and show predictions next to ground truth. It reuses the on-the-fly inference path ([08](08-inference.md)) and the `sfn26` `CheckpointImages` idea.

## Health rules

Evaluated in the main process on the normalized event stream, plus pre-flight data. Each rule emits `job.warning {code, severity, message, suggestion, evidence}`. **Severity** `info` / `warn` / `error`. An `error` can **auto-pause or stop** the run if the user turned that on.

| Code | Trigger | Severity | Suggestion shown |
|------|---------|----------|------------------|
| `nan_loss` | any loss is NaN/Inf | error | Lower the learning rate. Check for labels outside the image or NaN coordinates (link to dataset checks). Disable mixed precision |
| `nan_eval_metric` | `map`/`rmse_px` is NaN at evaluation | warn | Usually an empty test split, or test frames missing every keypoint. Link to the split report |
| `loss_divergence` | train loss EMA > k× its minimum for N steps | warn | Learning rate too high, or a bad augmentation |
| `loss_plateau_early` | no improvement > ε for N epochs in the first 20% of training | info | The model may be too small, or the learning rate too low |
| `overfitting` | val loss rising while train loss falls for N evals | info | More labels, more augmentation, or stop early (the best checkpoint is marked) |
| `no_val_metrics` | no val/test metric after the expected eval interval | warn | The eval split may be empty |
| `cpu_training` | device resolved to CPU while a GPU was expected (or no GPU) | warn | Show what was detected. Link to env repair |
| `gpu_oom` | worker error matches OOM | error | Reduce batch size or image size. Suggested values are given |
| `worker_unresponsive` | no heartbeat for 60 s | warn → error | Show the last log lines |
| `slow_throughput` | img/s much lower than expected for this GPU + model | info | Possible data loading bottleneck. Show CPU utilization |
| `disk_low` | free space < 2× the expected checkpoint size | warn | — |
| `dataset_*` | pre-flight dataset checks ([09](09-dataset-export-and-review.md#automated-checks)) | per check | link to the dataset review |

Rules are plain functions on a rolling window. Backends can add their own (`ModelBackend.health_rules()`). Thresholds are configurable in settings. All warnings are persisted in `events.jsonl` and in the run summary.

## Evaluation

After training (and on demand per checkpoint), the worker predicts on the snapshot's **test split** and we compute metrics **ourselves** from those predictions and our labels, so the numbers are comparable across frameworks:

- Per-keypoint and overall pixel error (mean, median, p90), PCK at several thresholds, plus the framework's own metrics alongside.
- Per-frame error table → "worst frames" list with links to open them in the labeling workspace (often mislabels!).
- For synchronized calibrated groups: the reprojection consistency of predictions ([05](05-calibration-and-multiview-geometry.md)).

The **best checkpoint** is selected by a chosen metric (default: val `rmse_px`; options as in `sfn26`: mean px, p95 px). It is recorded in `summary.json` and offered by default for inference.

## Model registry

A finished run + chosen checkpoint can be **registered as a Model** (`models/<model_id>.json`: model_id, run_id, checkpoint, backend, skeleton hash, metrics, notes). Inference ([08](08-inference.md)) uses Models, not raw checkpoints. A skeleton hash mismatch with the current project skeleton is a warning when loading. Keypoints are mapped by `keypoint_id`, and missing ones are reported.

## Module layout

```
backend/skellyclicker/jobs/
  training.py        # RunSpec lifecycle, pre-flight, re-attach
  metrics.py         # MetricEvent, sources (push/tail), compaction to parquet
  health.py          # rule engine + built-in rules
  evaluation.py      # our metrics from predictions + labels
  registry.py        # models
frontend/src/features/training/
  TrainingSetup.tsx  # snapshot + backend + config form (JSON Schema → form)
  RunDashboard.tsx   # charts, warnings, checkpoints, logs
  RunCompare.tsx
  RunList.tsx        # lineage tree
```

## Testing

- Replay tests: recorded `events.jsonl` from real DLC/LP/YOLO runs (including a real NaN-loss run and a NaN-mAP run) → the health rules raise the expected warnings at the expected steps.
- Fake backend (a pure Python worker producing scripted metrics) for UI/WS end-to-end tests without a GPU.
- Re-attach: kill the backend during a fake training run, restart, and confirm metrics continue with no gaps.

## Open questions

- Auto-stop on `error` warnings: off by default (warn only) or on for `nan_loss`? This plan says **on for `nan_loss`** (after saving a checkpoint) and off for everything else.
- Should we provide hyperparameter sweeps (several runs from one snapshot with a parameter grid)? The design supports it (runs are independent), and a small "sweep" UI could come after M5.
