# 06 · Model Backends

[← Plan overview](../README.md)

## Purpose

Support several model frameworks (DeepLabCut, SLEAP, Lightning Pose, YOLO and other detection/bounding-box trackers) behind **one interface**, so the rest of the app (datasets, training UI, inference, overlays) has no framework-specific logic.

## Architecture: isolated workers

```
main backend (no torch/tf)                       worker env (one per framework)
┌──────────────────────────┐   spawn + JSON-RPC  ┌──────────────────────────────────┐
│ backends/registry.py      │ ─────────────────► │ skellyclicker_worker (tiny pkg)   │
│ backends/<name>/adapter.py│ ◄───────────────── │  + skellyclicker-frames (02)       │
│   (export, config schema, │   events: log,     │  + <framework> pinned version      │
│    metric parsing rules)  │   metric, progress,│  handlers: train, evaluate,        │
└──────────────────────────┘   result, error    │  predict_batch, serve              │
                                                  └──────────────────────────────────┘
```

**Why subprocesses in separate environments:**
- DLC, SLEAP, Lightning Pose and Ultralytics pin conflicting versions of torch, numpy, opencv and (for older SLEAP) TensorFlow.
- GPU crashes, CUDA OOMs and segfaults must not kill the app.
- Cancelling a run means killing a process tree, which is reliable.
- `sfn26` already proved the pattern (`backend/skellyclicker_app/gpu/training/pyproject.toml`, `workers/train_dlc.py`, `gpu_runtime.py`).

**Adapter vs worker split:**
- The **adapter** (main process, no heavy imports) knows: the framework's dataset format (export + read-back, [09](09-dataset-export-and-review.md)), the training config schema, capability flags, how to spawn the worker, and how to turn the framework's logs and files into normalized metrics ([07](07-training-and-monitoring.md)).
- The **worker** (framework env) does only things that need the framework: train, evaluate, predict, serve.

## Interface

```python
class Capabilities(BaseModel):
    task: set[Literal["keypoints", "bbox", "keypoints+bbox"]]
    multi_view: bool                 # framework-native multi-view (e.g. Lightning Pose multiview)
    supports_visibility: Literal["none", "binary", "ternary"]   # how absent/occluded export
    live_inference: bool             # can keep a model resident and predict on arrays
    min_labeled_frames: int          # readiness hint for the UI
    uses_unlabeled_video: bool       # e.g. LP semi-supervised losses
    resumable_training: bool
    fine_tune_from_checkpoint: bool

class ModelBackend(Protocol):
    name: str
    display_name: str
    capabilities: Capabilities
    env_spec: EnvSpec                                  # how to build the worker env

    # dataset (main process)
    def export(self, snapshot: DatasetSnapshot, out_dir: Path, options: ExportOptions) -> ExportManifest: ...
    def read_back(self, export_dir: Path) -> Iterator[ReviewItem]: ...       # framework's own loader where possible
    def training_config_schema(self) -> dict: ...                           # JSON Schema → generated form
    def default_training_config(self, snapshot: DatasetSnapshot) -> dict: ...
    def validate_training_config(self, cfg: dict, snapshot: DatasetSnapshot) -> list[Issue]: ...

    # runs (delegated to worker)
    def train(self, run: RunSpec) -> WorkerHandle: ...
    def evaluate(self, run: RunSpec, checkpoint: str) -> WorkerHandle: ...
    def predict_batch(self, model: ModelRef, videos: list[VideoRef], opts) -> WorkerHandle: ...
    def serve(self, model: ModelRef) -> LiveSession: ...                   # on-the-fly (08)

    # monitoring (main process)
    def metric_sources(self, run_dir: Path) -> list[MetricSource]: ...     # files to tail + parsers (07)
    def health_rules(self) -> list[HealthRule]: ...                        # framework-specific additions (07)
```

### Worker protocol

- Transport: newline-delimited JSON over the child's stdout for events, and stdin for commands. Large arrays (frames for live inference, predictions) go over a local socket or shared memory as raw `uint8`/`float32` with a JSON header. The SDK's CBOR framing can be reused here.
- Messages: `{"type": "hello", "framework_version", "cuda": {...}}`, `progress`, `log`, `metric`, `artifact`, `result`, `error {traceback}`, `heartbeat`.
- A **heartbeat** every 10 s. A missing heartbeat for 60 s (configurable) gives the health warning "worker unresponsive".
- A worker prints a **hello** first. The adapter checks the framework version against `supported_versions` and refuses to run (with a clear error) when it doesn't match.
- Framework stdout/stderr noise (progress bars, TF logs) is captured, rate-limited, and forwarded as `log` events. It is also written to the run's `worker.log`.

### Environment management

```python
class EnvSpec(BaseModel):
    name: str                      # "dlc", "sleap", "lightning-pose", "yolo"
    python: str                    # "3.10" / "3.11" / "3.12"
    lockfile: Path                 # committed uv.lock per backend (backend/workers/<name>/)
    extras_by_platform: dict       # CUDA vs CPU vs MPS wheels
    post_install_check: str        # import + tiny forward pass on a dummy image
```

- Envs live in a user data dir (`~/.skellyclicker/envs/<name>-<lockhash>/`), are created with **uv** from a committed lockfile, and are shared across projects.
- `/backends` reports for each env: missing / installing / ready / broken, the framework version, device (CUDA x.y + GPU name / MPS / CPU), and the last check result. "Repair" rebuilds it.
- The user can also point to an **existing** env (e.g. a lab's working DLC conda env). Then we install only `skellyclicker_worker` + `skellyclicker-frames` into it, and the version check is required.

**Status (M2 step 2, built):** `backends/envs.py` (`EnvManager`), `backends/worker.py` (`WorkerProcess`), `api/backends.py`, `skellyclicker envs list|install|use|check|remove`; worker side in `backend/workers/common` (`skellyclicker-worker`: the protocol runtime), `workers/fake` and `workers/dlc` (each a uv project with its own `uv.lock`).
- Managed envs: `uv sync --frozen --no-dev --no-editable` of `backend/workers/<name>` into `~/.skellyclicker/envs/<name>-<hash>/`. The hash covers the lockfile, the pinned Python and the worker sources (handlers, protocol runtime, frame access), so an app update that changes any of them shows `outdated` (still usable); installing builds the new env beside the old one and deletes the old one only after the new one passes its check. `env.json` is written last, so an interrupted install shows as `broken`. Local worker packages declare `cache-keys` on their `.py` files, or uv would reuse a stale cached build. uv is found on `PATH` or via `SKELLYCLICKER_UV`; worker sources via `SKELLYCLICKER_WORKERS_DIR` (packaging must ship `backend/workers`, M6).
- Existing envs: `uv pip install --no-deps` of our worker packages only, plus `skellyclicker-frames` with its deps (PyAV if missing; satisfied requirements aren't touched). Python ≥ 3.10. Recorded in `envs/external/<name>.json`; an external registration wins over a managed env until removed.
- Check (`<module> check`): the worker imports the framework, picks the device (CUDA / MPS / CPU) and runs a small computation on it; the framework version must satisfy the spec's `supported_versions` (DLC: `>=3.0.0rc7,<3.1`). `python_for(name)` refuses envs that aren't ready/outdated.
- Protocol as above, version 1. Workers run in their own session/process group; stdout is moved off fd 1 at startup (framework prints and C-level writes become log lines, the protocol stays clean); NaN metrics are sent as `null` + `"nan": true`; exit codes 0 result / 1 error / 2 cancelled / 64 unknown command. The parent scrubs `PYTHONPATH`, `PYTHONHOME`, `VIRTUAL_ENV`, `CONDA_PREFIX` and sets `PYTHONNOUSERSITE`. Cancel: `{"type": "cancel"}` → SIGTERM to the group after the grace period → SIGKILL; a result followed by a hang on exit still counts.
- Tests (`backend/tests/api/test_backends.py`, fake backend in a real uv-built Python 3.10 env): install through the API surviving a project close and refusing a second install (409), outdated → reinstall replaces the env with the new code (not a cached build), broken and unsupported-version states, adopting a bare venv installs exactly our two packages, metrics/NaN/progress, stray stdout isolation, error tracebacks, a worker that can't start, cooperative cancel, escalation to SIGTERM taking a child process with it, unresponsive worker.
- The fake backend is listed only with `SKELLYCLICKER_FAKE_BACKEND=1`.
- Not yet: the frontend (a Backends section in settings), CUDA/CPU lockfile variants per platform (the DLC lock resolves PyPI torch: CPU/MPS on macOS, CUDA wheels on Linux; Windows needs the CUDA index), worker commands beyond `check`, refusing to delete an env a run is using.

## Framework specifics

### DeepLabCut

- **Target:** DLC 3.x, PyTorch engine (the current app already uses `resnet_50` defaults and a PyTorch-style config). TF engine not supported.
- **Export:** a DLC project skeleton: `config.yaml` (bodyparts in skeleton order, `skeleton` edges, video_sets pointing at the source videos), `labeled-data/<video_stem>/imgNNNNN.png` + `CollectedData_<scorer>.csv/.h5`, then `create_training_dataset` **with our split** (pass explicit train/test indices from the snapshot instead of DLC's random split, [09](09-dataset-export-and-review.md#splits)). Port from `main`: `create_deeplabcut_config.py`, `fill_in_labelled_data_folder`, `build_dlc_formatted_header`, `_bump_iteration`.
- **Projects (built):** one DLC project per keypoint set in `models/<project>_dlc/`, snapshot = iteration, run = shuffle ([07 §Status](07-training-and-monitoring.md#status)). The export itself stays a standalone DLC project too, never trained in.
- **Image names** keep the frame index (`img{frame_index:05d}.png`). The manifest maps each image ↔ `(video_id, frame_index, phash)`.
- **Training:** `deeplabcut.train_network(config, shuffle, epochs, save_epochs, batch_size, …)`, plus learning rate and augmentation (`hflip` from the current `DeeplabcutTrainingConfig`) via `pytorch_config.yaml` edits.
- **Metrics:** tail `learning_stats.csv` (loss per epoch) and evaluation output (RMSE, mAP/mAR) under `dlc-models-pytorch/iteration-*/…/train/`. Verify exact filenames per pinned version.
- **Known failure:** **NaN mAP** on evaluation, usually from an empty test split, test frames with every keypoint missing, or a keypoint never labeled in test. Caught **before training** by dataset checks ([09](09-dataset-export-and-review.md#automated-checks)) and by a health rule during evaluation ([07](07-training-and-monitoring.md#health-rules)).
- **Inference:** array-level API (DLC 3 PyTorch inference runner) fed by our `FrameReader`. `analyze_videos` is only a fallback, with alignment checks ([02](02-video-and-frame-access.md#inference-time-alignment)). Port the custom annotate-videos path from `main` for labeled-video rendering.
- **Single-animal projects only** for now (multi-animal DLC is out of scope, README §10).

### Lightning Pose

- **Export:** `labeled-data/<video>/imgNNNNN.png` + `CollectedData.csv` (DLC-style three-row header), and `videos/` (symlinks or transcodes of source videos) for semi-supervised losses, plus a generated `config.yaml` (`data.keypoint_names`, `data.columns_for_singleview_pca`, `training.train_frames`, `model.losses_to_use`, …).
- **Video requirement:** LP's unlabeled-video loader (DALI) needs specific codecs/containers. The exporter checks and **transcodes** if needed, recording the transcode hash and verifying frame counts against our index ([02](02-video-and-frame-access.md)).
- **Multi-view:** LP has multi-view support for synchronized cameras. For synchronized groups, offer a multi-view export with per-view CSVs and the same frame rows across views. The capability flag is `multi_view=True`. Verify against the pinned LP version.
- **Training:** LP CLI / Python entry point with the generated config. Metrics come from the Lightning CSV/TensorBoard logger (supervised loss, unsupervised losses, val loss per step/epoch).
- **Inference:** load the checkpoint in the worker and predict on arrays. Fallback: LP video prediction.

### SLEAP

- **Target:** the PyTorch `sleap-nn` training stack (SLEAP ≥ 1.5). The legacy TensorFlow SLEAP is not supported. Confirm the API at implementation time, since it is new.
- **Export:** a `.slp` written with **`sleap-io`** (pure Python, can run in the main env), with embedded frames (`.pkg.slp`) so training doesn't depend on SLEAP's video reader. Includes the skeleton with edges and symmetries.
- **Training:** `sleap-nn` single-instance config. Metrics come from its logger output.
- **Inference:** model loaded in the worker, predict on arrays.

### YOLO (Ultralytics) and other detectors

- **Tasks:** `pose` (keypoints + one box per frame) and `detect` (boxes only). Both need **hand-drawn** bounding boxes ([04 §Bounding-box tool](04-labeling-workspace.md#bounding-box-tool)). Boxes are never derived from keypoints. A frame with keypoints but no box fails the `missing_bbox` dataset check for YOLO pose exports ([09](09-dataset-export-and-review.md#automated-checks)).
- **Export:** `images/{train,val}/*.png`, `labels/{train,val}/*.txt` (`cls cx cy w h [px py v]*`, **normalized**, converted per [02 §Pixel convention](02-video-and-frame-access.md#pixel-coordinate-convention)), `data.yaml` with `kpt_shape: [K, 3]` and `flip_idx` from the skeleton symmetry pairs. Absent → `v=0` (with px=py=0), occluded → `v=1`, visible → `v=2`.
- **Training:** `YOLO(model).train(data=…, epochs=…, imgsz=…)` in the worker. Live metrics come from Ultralytics callbacks (`on_train_epoch_end`, `on_fit_epoch_end`), forwarded directly, with `results.csv` as the fallback source.
- **Inference:** `model.predict(np_array)`. Fast, so it is a good on-the-fly backend.
- **"Other object / bounding-box trackers":** also provide a **COCO keypoints/detection export** (`annotations.json` + images) as a generic format, which covers MMPose/MMDetection/RT-DETR/Detectron2 and others without a dedicated adapter. A full adapter (train/predict) is added only when someone needs it. The COCO export gives them an exact dataset and read-back review for free.
- License note: Ultralytics is AGPL-3.0, the same as SkellyClicker. There is no conflict, but keep it a separate optional env.

### Capability matrix (initial)

| | DLC | Lightning Pose | SLEAP (sleap-nn) | YOLO pose | YOLO detect | COCO export only |
|-|-----|----------------|------------------|-----------|-------------|------------------|
| Keypoints | ✓ | ✓ | ✓ | ✓ | — | ✓ |
| Boxes (hand-drawn) | — | — | — | ✓ | ✓ | ✓ |
| Native multi-view | — | ✓ | — | — | — | — |
| Visibility export | drop | drop | binary | ternary | — | ternary |
| Uses unlabeled video | — | ✓ | — | — | — | — |
| Live inference | ✓ | ✓ | ✓ | ✓ | ✓ | — |
| Fine-tune from checkpoint | ✓ | ✓ | ✓ | ✓ | ✓ | — |

Verify every cell against the pinned versions in M2/M5. The capability flags in code are the source of truth, and the UI hides options that aren't supported.

## Adding a backend (contributor checklist)

1. `backend/skellyclicker/backends/<name>/adapter.py` implementing `ModelBackend`.
2. `backend/workers/<name>/pyproject.toml` + `uv.lock` + handler module.
3. Exporter + `read_back` + the **conformance tests** (below).
4. Training config JSON Schema + defaults.
5. Metric sources + any framework-specific health rules.
6. Capability flags.

### Conformance tests (run for every backend in its env, in CI where a GPU isn't needed)

- Export a fixture snapshot (barcode videos, synthetic labels on single bright pixels) → `read_back` → identical coordinates and frame identity ([09](09-dataset-export-and-review.md)).
- Load the export with the **framework's own dataset loader** and check the coordinates. This is the real check that the framework sees what we think it sees.
- Train for 1–2 steps on CPU with a tiny model (smoke test). Metrics are emitted and parsed.
- Predict on 3 frames. The output shape and coordinate convention are right.
- Cancel mid-train → process tree exits within the grace period.

## Open questions

- Which frameworks are must-have for the first non-DLC release (M5)? This plan suggests Lightning Pose and YOLO pose first (both have active lab interest and stable APIs), then SLEAP once `sleap-nn` settles.
- Should training on a remote GPU machine (SSH/cluster) be supported? The worker protocol makes it possible (a remote worker over SSH stdio), but it is not in this plan's milestones.
