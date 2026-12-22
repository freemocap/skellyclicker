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

## Status

- **UI (built):** the **Models** tab (`frontend/src/features/models/`): the project's models with their runs grouped by iteration (state, network, epochs, test/train RMSE); a Train dialog (model, default the one viewed; snapshot, or a new one of the current labels with a live split preview; settings built from the backend's JSON schema; pre-flight errors block, warnings need "Start anyway"); the run page (state, progress, live metric charts from `run.metric` events, warnings, our evaluation per split and keypoint, checkpoints, the worker log, Cancel); the backend environment status line and its install/repair/check/use-existing/remove dialog. e2e: `frontend/tests/e2e/m2-training.spec.ts` with the fake backend.

**M2 step 3 (backend + CLI, built):** `runs/` (`models.py`, `store.py`, `runner.py`, `health.py`, `evaluate.py`), `api/runs.py`, `skellyclicker train PROJECT SNAPSHOT [--epochs …] [--yes]` and `skellyclicker runs list`.
- Run ids are readable, `<project>_<backend>_<n>` (e.g. `legacy_import_dlc_2`), numbered per project and backend, failed and cancelled runs included; the display name defaults to `<run id> (<snapshot name>)` and can change without moving the folder.
- **Models** are named DeepLabCut projects in `models/<model_id>/` (`backends/dlc/model_project.py`, API `/models`): **snapshot = iteration** (a new snapshot gets the next `iteration-N`; training it again reuses it), **run = shuffle** within the iteration. A project can have several models, also with the same keypoints: a new model is for separate development, and comparing settings is done with more runs (shuffles) in one model, the UI's default. A run names its model (`model_id`); without one it goes into the most recently used compatible model of the backend, or a new `<project>_<backend>`. A model's keypoints (names, order) and skeleton are fixed at creation (DLC can't change bodyparts under existing iterations): a mismatching snapshot is a `model_incompatible` pre-flight error. `skellyclicker_model.json` in it records the name, keypoints, snapshot ↔ iteration and run ↔ shuffle; the run record has `model_id`, `iteration`, `shuffle`. Staging a snapshot hardlinks its images into `labeled-data/` (images only add up), replaces the `CollectedData` files and `video_sets`, and sets `config.yaml`'s `iteration`; earlier iterations keep DLC's own frozen copy in `training-datasets/iteration-N/`. Staging through the end of training holds a per-model lock (the config and labeled-data are shared). The worker adds the shuffle's train fraction to `TrainingFraction` (DLC names folders by it but `create_training_dataset` doesn't register it). Exports are never written to. The run folder `runs/<id>/` keeps `run.json`, `training_config.toml` (each parameter's description as a comment), `events.jsonl` (metrics with `seq`, warnings, states, the labels check), `worker.log`, `split.json`, `labels.json` (what DLC's loader read), `predictions.json`, `evaluation.json`.
- Before training, the DLC worker builds the training set with **our split** (`create_training_dataset(trainIndices, testIndices)` by image path) and loads it with **DLC's own `DLCLoader`**; the app compares every coordinate and absent point with the export's read-back and stops the run (`framework_labels_mismatch`) if they differ.
- Live metrics: DLC 3.0's config accepts only its own logger types, so the worker wraps `CSVLogger.log` (called by the training runner after every epoch): each value goes out as a `metric` message (raw DLC names, mapped to canonical `loss`, `loss/<part>`, `rmse_px`, `rmse_px_pcutoff`, `map`, `mar`; DLC's "eval"/"valid" set is our test split). Cancel takes effect there, at the end of an epoch; SIGTERM after 30 s.
- Health rules built: pre-flight (`dataset_*` from snapshot + export checks, `env_not_ready`, `env_outdated`, `disk_low`), live `nan_loss`, `nan_eval_metric`, `loss_divergence` (train loss > 10× its minimum after 3 epochs), `cpu_training` (warn if a GPU exists: DLC uses MPS for ResNets only), `gpu_oom` (from the error text). Not yet: `loss_plateau_early`, `overfitting`, `no_val_metrics`, `slow_throughput`, `worker_unresponsive` as a warning (it is an error now), auto-stop on error.
- Evaluation by us: the final checkpoint (DLC's last = best if saved) predicts every labeled image; RMSE, median, PCK@2/5/10/20 px per split and per keypoint over labeled points.
- After a backend restart a run left running shows `failed (backend_restarted)`; re-attaching to a still-running worker is not built (the worker dies with the pipe).
- Tests: `backend/tests/api/test_runs.py` with the fake backend (DLC-format request, scripted metrics, predictions +1 px → RMSE exactly 1). Verified by hand with the real DLC env on MPS: 20 epochs of ResNet-50 on the `legacy_import` project.
- Not yet: the frontend (training form from the schema, run page with live charts, warnings, log, checkpoints), evaluating a chosen checkpoint, fine-tuning from a previous run, saved configs in `configs/training/`, system metrics (GPU memory/utilization).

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

**Adopted DeepLabCut models (built, `importers/dlc.py`).** Importing a DeepLabCut project with trained PyTorch shuffles copies it into `models/<task slug>/`: files of 1 MB or more (weights, images, videos) are hard-linked, the rest copied (falls back to copying across disks); symlinks stay links; TensorFlow `dlc-models/` is left out; `config.yaml`'s `project_path` is updated. The registry (`skellyclicker_model.json`) gets `imported_from`, the DeepLabCut bodyparts and skeleton, and every iteration the project used (`snapshot_id: null`: an imported iteration has no snapshot of ours), so the next training is the next iteration. Each shuffle with `snapshot-*.pt` (detector snapshots excluded) becomes a `succeeded` run (`snapshot_id: ""`, `config.imported_from`, checkpoints with epochs and `best`), which can predict at once. Training a new snapshot in it needs the snapshot's keypoints to be the bodyparts in order (the import report says whether they are); otherwise it trains in a new model as usual. Hard-linked files are never written in place: DeepLabCut adds new files per iteration and our staging replaces files.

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
