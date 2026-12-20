# 08 · Inference

[← Plan overview](../README.md)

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
