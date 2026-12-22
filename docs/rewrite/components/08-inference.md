# 08 · Inference

[← Plan overview](../README.md)

## Status

**On-the-fly inference and accept (built).**
- **Sessions** (`backend/skellyclicker/inference/sessions.py`): one resident worker (`serve`) per run, one session at a time, closed after 20 min idle or with the project. `visible` requests go before `lookahead`, and a client's waiting request is dropped once it asks for something newer.
- **Frames:** the worker decodes them itself with `skellyclicker_frames` from a numpy copy of our frame index (`<index>-<version>.npz`, `save_npz`/`load_npz`), so frame identity holds by construction. On legacy_import, live DLC predictions equal DLC's own predictions from the exported PNGs (0 px).
- **Worker protocol:** a long-lived command reads requests with `Context.next_command()` and answers with `reply`/`reply_error` messages matched by id.
- **Live cache** (`inference/predictions.py`): `predictions/live/<run_id>/<video_id>.parquet`, dropped if the video's index version changes.
- **API** (`api/inference.py`): `GET/POST /inference/sessions`, `DELETE /inference/sessions/{run_id}`, `POST /predictions/query` (cache first, then the session if ready; `missing` and `superseded` in the reply), `GET /predictions/frames`, `POST /predictions/accept`.
- **Accepting:** one `accept_predictions` action. Existing labels win unless `overwrite`. `min_confidence` (default 0.6, DLC's pcutoff) applies unless a dragged position is given. `origin=accepted_prediction`, `source_ref=run:<id>`.
- **Label tab:** "Predict with" picks a succeeded run (remembered per project in the browser). Predictions are diamonds in the keypoint's color: dashed below the threshold, faded where a label exists. The look-ahead covers the next 4 frames. `v` accepts the active view, `Shift+V` all views of the moment, `p` shows or hides. Dragging a diamond accepts it at the drop point.
- **Speed** (DLC ResNet-50, 1920×1080, Apple MPS): about 10 s to load, about 0.3 s per frame (decoding about 45 ms of it). Batching (`batch_size=8`) was slower here.
- **Tests:** `backend/tests/api/test_inference.py`, e2e `frontend/tests/e2e/m2-predictions.spec.ts`.
- **Whole videos in the background** (`inference/background.py`, `POST /inference/background {run_id, video_ids, stride, pace}`, job kind `predict_batch` on its own one-thread `background` pool):
  - Runs through the live session (one model in memory) at `background` priority, below visible and lookahead. Each request is sized to about 1 s of model time, so a frame you step to waits at most about that long.
  - Rests between requests by pace: `low` = model busy 25% of the time, `medium` 50% (the default), `full` 100%.
  - Pauses while a training job runs.
  - Skips frames already predicted, so Stop then Start carries on; `stride` predicts every n-th frame. Writes the cache every 10 s, plus `predictions.saved` events.
  - Stops when cancelled, when predictions are turned off (`DELETE /inference/sessions/{run_id}` cancels it), or when the model is unloaded. It never starts by itself.
  - On a CPU, the model gets half the cores (`cpu_threads`).
  - Measured on legacy_import (DLC, MPS): requests for the frame on screen took at most 0.86 s (mean 0.63 s, including their own inference) while it ran at `medium`.
- **Confidence strip** under the timeline (`GET /predictions/summary`): for the active view, each predicted frame colored by the share of keypoints at least the accept threshold (green all, amber at least half, red fewer).
- **Export** (`inference/export.py`, `POST /predictions/export {run_id, video_ids, format}`, `GET /predictions/coverage?run_id`; "Export predictions…" on the run page and in the Label tab's predictions bar):
  - A permanent copy in `predictions/exports/<run_id>/<timestamp>_<format>/`, which re-indexing doesn't drop, with keypoint and camera names.
  - `manifest.json` records the run, model, checkpoint and backend, the keypoints (id ↔ name), each video (id, camera, path, frame count, frames predicted, index version, file) and the pixel convention.
  - Formats: `csv_long` (tidy, one file), `parquet` (the same table), `csv_wide` (one file per video, a row per predicted frame), `dlc_csv` and `dlc_h5` (one file per video in DLC's `analyze_videos` layout, a row for every frame, `likelihood`).
  - `.h5` uses key `df_with_missing` and the PyTables "fixed" layout. pandas 2 (DLC 3.0's envs) can't read "table" files written by our pandas 3; checked by reading an export in the DLC env.
  - Coordinates are not converted: DLC uses our convention.
- **Frame suggestions** (`inference/suggestions.py`, `POST /inference/suggestions`; "Suggest frames…" in the predictions bar):
  - A preview computed from the run's saved predictions in the group, restricted to the shared range for synchronized groups. Signals:
    - `low_confidence`: share of keypoints below the threshold
    - `jump`: a confident keypoint moving more than k× its median speed and at least 15 px between predicted frames up to 10 apart
    - `disagreement`: with another run, more than N px
  - Signals are taken in turn, skipping labeled and queued frames and keeping `spacing` frames between suggestions in a video.
  - "Add to queue" uses `POST /labels/queue` (source = the signal, priority = rank): one undo step. Then `Enter` and the new `Shift+F` / `Shift+G` (previous / next queued) step through them.
  - Not built: multi-view reprojection (needs calibration, 05), diversity (k-means), and running suggestions as a job over unpredicted frames (predict whole videos first).
- **Not built yet:** the legacy "machine labels" CSV, annotated videos, pipelines, sessions sharing the GPU lease with training (background pauses instead).

## Purpose

1. **On-the-fly inference**: while labeling, see model predictions on the frames being viewed right away, without processing the whole video first. This is used to check model quality, to pre-fill labels to correct, and to find frames worth labeling.
2. **Batch inference**: process whole videos or groups (replaces `analyze_videos_dlc.py` and the multi-model `process_recording.py` pipeline), with outputs that align exactly with our frame indices.
3. **Accept/correct**: turn predictions into labels deliberately, with provenance.

## On-the-fly inference

### Session model

```
Frontend                       Backend                               Worker (framework env)
 select model ───────► POST /inference/sessions ──► spawn/attach ──► load checkpoint to GPU, warm up
 view frames  ───────► POST …/predict {video, frames[]}                 │
                         │ cache hit? → return                          │
                         └ decode via FrameReader (shared LRU) ───────► predict(batch of arrays)
                         ◄─────────────── predictions ◄─────────────────┘
                         store in live cache (PredictionSet kind=live_cache)
 overlay ◄─────────────  response + WS "predictions.ready"
```

- **One resident session per model** (usually just one active). The worker keeps the model in GPU memory and handles `predict` requests in batches.
- **Requests are frame windows**: the frontend asks for the visible frame(s) at high priority and a look-ahead window at low priority (e.g. the next 16 frames in the stepping direction, all views of a synchronized moment). The backend coalesces requests into GPU batches and **drops stale low-priority work** when the user jumps elsewhere.
- **Frames come from our `FrameReader`**, not the framework's video reader. This gives exact frame alignment by construction ([02](02-video-and-frame-access.md#inference-time-alignment)). Decoded arrays are shared with the frame server's decoded LRU when it's the same process, or passed through shared memory to the worker.
- **Live cache** is stored as a PredictionSet (`kind=live_cache`) per (model, video). Re-visiting frames is instant, and the cache survives restarts. Cleared when the model changes.
- **Latency target:** < 150 ms from frame display to predictions for one 1080p frame on a mid-range GPU with a ResNet-50-class model. YOLO-pose should be well under that. On CPU it is "best effort". The UI shows a spinner badge per view and never blocks labeling.

### Coexistence with training

- The GPU scheduler ([03 §Jobs](03-backend-api.md#jobs-and-events)) gives sessions a shared lease. If training is running, live inference can still run when VRAM allows. Otherwise the UI offers "run on CPU" or "pause until training finishes".
- **Checkpoint preview during training**: load the latest checkpoint into a session to look at predictions mid-training ([07](07-training-and-monitoring.md#live-ui)).

### Frame suggestions

Uses predictions to answer "which frames should I label next?". Results go into the **to-label queue** ([01](01-project-and-data-model.md#large-dataset-management)) with a reason:

| Signal | How |
|--------|-----|
| Low confidence | Mean/min keypoint confidence under a threshold |
| Temporal jump | A keypoint moves more than k× its median frame-to-frame speed (likely a swap or error) |
| Multi-view disagreement | Calibrated groups: reprojection error of triangulated predictions above a threshold ([05](05-calibration-and-multiview-geometry.md)) |
| Diversity | k-means on backbone features (if the backend exposes them) or downsampled frames, picking clusters with few labels |
| Disagreement between models | Two models (e.g. the last two iterations) differ by more than N px |

Suggestions run as a job over a range or a whole video, using the batch path below. The live session handles ad-hoc "suggest in this window" requests.

## Batch inference

- `POST /inference/batch` with `{model_id, video_ids | group_ids | tag, options}` → one job per video (on the GPU queue), each producing a PredictionSet.
- **Inference configs**: `options` (batch size, confidence threshold, device, which outputs to write) can be saved as `configs/inference/<name>.toml` and reused, in the same human-readable TOML form as training configs ([07](07-training-and-monitoring.md#training-config-files)). Pipelines refer to them by name.
- The worker decodes **with our FrameReader** and predicts in batches. Output: `predictions/<id>.parquet` (`frame_index, keypoint_id, x, y, confidence`, plus `box_*` for detection), canonical pixel convention.
- **Framework-native fallback** (e.g. DLC `analyze_videos`), when the array path isn't available: after it runs, **verify the row count** against our index's `frame_count` and spot-check frame identity by re-predicting 5 random frames through the array path. If they disagree, mark the set `misaligned` ([02](02-video-and-frame-access.md#inference-time-alignment)).
- **Outputs for downstream use** (opt-in per job):
  - Framework-native files (DLC `.h5/.csv` with its multi-row header) for existing analysis scripts.
  - The current SkellyClicker "machine labels" merged CSV format (`merge_csvs_for_skellyclicker`) so the old tools keep working.
  - Annotated video render (port of the custom annotate path from `main`), with point colors from the skeleton.
- **Multi-model pipelines** (replaces `process_recording.py --skip-eye/--skip-body/--skip-toy`): a saved **pipeline** = an ordered list of `(model_id, video selector, options)`. For example, "eye model on `eye*` cameras, body model on the rest, toy model on everything". It can be run from the UI or the CLI ([11 §CLI](11-packaging-testing-and-migration.md#cli)) on any recording folder, which is registered as a group on the fly.
- **Post-processing hooks** (optional, per pipeline): filtering (median/Kalman), triangulation of predictions for calibrated groups into 3D outputs (anipose/FreeMoCap-compatible). These are later items, but the pipeline format should allow steps after prediction.

## Accept & correct

- `v` (current shortcut) accepts all predictions for the current frame and view into observations (`origin=accepted_prediction, source_ref=prediction_set_id`). Only keypoints above the confidence threshold are accepted, and only those **without** an existing human observation (humans always win). An option allows overwriting.
- Dragging a prediction diamond accepts that one keypoint at the dropped location (still `accepted_prediction`, so we know it started from the model. A separate `moved_from_prediction` flag in history records the edit distance, which is useful for measuring model quality).
- **Range accept** (from the labeled-frame list or the timeline): accept predictions for frames N..M. This needs a confirm dialog with the count.
- **Predictions are never labels until a person copies them over** (as `v` did in the old version). A prediction set on its own changes no frame's status and never reaches a dataset. Once accepted, an `accepted_prediction` observation is a label like any other: it counts toward a frame being complete ([01 §LabeledFrame](01-project-and-data-model.md#labeledframe)) and dataset snapshots include it by default. `origin` still records where it came from, so a snapshot can leave accepted predictions out, and the progress stats show the human/accepted mix.

## Overlay data loading

- `GET /predictions?video_id&model_id&start&stop` returns a compact columnar payload (CBOR or Arrow IPC) for the visible range. The timeline gets a confidence strip from a downsampled per-frame summary.
- Several prediction sets can be shown at once (e.g. compare iterations), each with its own glyph style. Default is one.

## Module layout

```
backend/skellyclicker/inference/
  sessions.py        # live sessions, priority queue, batching, stale-drop
  batch.py           # batch jobs, alignment verification
  predictions.py     # PredictionSet storage (parquet), slicing, summaries
  suggestions.py     # frame suggestion signals → queue
  pipelines.py       # multi-model pipeline definitions + runner
  render.py          # annotated video output
frontend/src/features/inference/
  ModelPicker.tsx  useLivePredictions.ts  PredictionLayer.tsx  SuggestionsPanel.tsx  BatchInferenceDialog.tsx  PipelineEditor.tsx
```

## Testing

- A fake backend that "predicts" the barcode's bright-pixel location → overlays land exactly on the pixel at all zooms and for all videos in the barcode suite. This tests the end-to-end alignment of the live and batch paths.
- Stale-drop: rapid scrubbing doesn't grow the queue without limit. Visible-frame latency stays bounded under load.
- Accept rules: humans win, thresholds are respected, provenance is recorded, and undo works as one operation.
- A misaligned fallback output (synthetic off-by-one) is detected.

## Open questions

- Should live inference also run **during playback**, or only when paused or stepping? This plan says paused/stepping only by default. Playback overlays use the cache when it's warm.
- Is there value in exporting predictions in FreeMoCap's data format for direct use there (calibrated groups → 3D)? It would be a natural pipeline step later on.
