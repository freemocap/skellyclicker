# SkellyClicker Rewrite Plan

Status: **draft, first round of decisions made** (§10) · Written 2026-12-18 · Branch: `philip/full_rewrite`

This is the overall plan for rewriting SkellyClicker. It sets the goals, the architecture, the contracts every component must keep, and the order of work. Each component has its own document in [`components/`](components/) with the detailed design.

---

## 1. Why rewrite

The current app (Tkinter control panel + OpenCV labeling window + DeepLabCut-only pipeline) works, but:

- It is tied to DeepLabCut. Lightning Pose, SLEAP and YOLO-style detectors can't be used without new code paths everywhere.
- Labels are a dense `(video, frame) × point` DataFrame stored as one CSV per session. This does not scale to large datasets that span many recordings, and there is no idea of a "video group" (one video, synchronized multi-camera, or a loose collection).
- Training is a black box until it finishes. There is no live loss, no warnings, and failures like NaN mAP appear only after the fact.
- You have to run inference on whole videos before you can see how the model is doing.
- The OpenCV window limits the UI: no real panels, no progress views, fixed keybindings, and threading problems that depend on the platform.
- Nobody checks that the pixels and frame numbers the user labels are exactly the ones the training code reads.

## 2. Goals

| # | Goal | Primary component |
|---|------|-------------------|
| G1 | Support several model frameworks: DeepLabCut, SLEAP, Lightning Pose, YOLO (pose + bounding box), through one adapter interface | [06 Model backends](components/06-model-backends.md) |
| G2 | Make video groups first-class: single video, synchronized multi-camera, unsynchronized collection | [01 Project & data model](components/01-project-and-data-model.md) |
| G3 | Manage large training datasets across many groups: selection, splits, versioned snapshots | [01](components/01-project-and-data-model.md), [09 Dataset review](components/09-dataset-export-and-review.md) |
| G4 | Optional calibration for synchronized groups. Show epipolar guides and triangulated label suggestions | [05 Calibration & multi-view geometry](components/05-calibration-and-multiview-geometry.md) |
| G5 | Live training feedback: loss/metric plots, logs, automatic health warnings | [07 Training & monitoring](components/07-training-and-monitoring.md) |
| G6 | On-the-fly inference while labeling, without processing whole videos | [08 Inference](components/08-inference.md) |
| G7 | New React frontend built on FreeMoCap styles and the FreeMoCap SDK | [10 Frontend shell](components/10-frontend-shell-and-design-system.md) |
| G8 | **Exact agreement on pixels and frames** between frontend, backend, exported datasets and model loaders, including under zoom and brightness/contrast changes | [02 Video & frame access](components/02-video-and-frame-access.md), [04 Labeling workspace](components/04-labeling-workspace.md) |
| G9 | A FastAPI backend that handles all app operations | [03 Backend API](components/03-backend-api.md) |
| G10 | User-settable keyboard shortcuts, with the current defaults kept | [04](components/04-labeling-workspace.md) |
| G11 | Labeling progress: what is labeled, where, and how much is left | [04](components/04-labeling-workspace.md) |
| G12 | A viewer that shows labeled data **exactly as the model will receive it**, read back from the exported files | [09](components/09-dataset-export-and-review.md) |

### Non-goals (for this rewrite)

- The ZED/SVO stereo, FoundationPose, STL mesh, and point-cloud work on `sfn26`. The data model leaves room for rigid targets later (see [01 §Targets](components/01-project-and-data-model.md#targets-and-future-rigid-objects)), but none of it is built here.
- Cloud or multi-user deployment. This is a local single-user app. The backend binds to loopback.
- Writing our own pose models. We wrap existing frameworks.
- Collaborative or remote labeling.
- Multi-animal (multi-instance) labeling. One animal per frame for now. The file formats can gain an `instance_id` column later ([01 §Skeleton](components/01-project-and-data-model.md#skeleton)).
- Suggesting labels on neighboring frames in time (optical flow / tracking). Label suggestions come only from other camera views of the same moment ([05](components/05-calibration-and-multiview-geometry.md)).
- A packaged desktop app before M6. Until then the app runs in the browser (`skellyclicker serve`).

## 3. Architecture

```
┌─────────────────────────────── Frontend (React + TS, Vite) ───────────────────────────────┐
│  App shell (@freemocap/ui styles, layout, logs)                                            │
│  ├─ Project / group browser      ├─ Labeling workspace (canvas, overlays, shortcuts)       │
│  ├─ Dataset builder & review     ├─ Training dashboard (live charts)                       │
│  └─ Model / inference panel      └─ Settings (keybindings, display, environments)          │
│        │ typed REST client (generated from OpenAPI)        │ WebSocket (events, metrics, logs)
└────────┼───────────────────────────────────────────────────┼───────────────────────────────┘
         ▼                                                   ▼
┌────────────────────────────── Backend (FastAPI, Python 3.12) ─────────────────────────────┐
│  api/        routers (projects, groups, videos, frames, labels, calibration, datasets,     │
│              models, jobs, inference, settings) + SDK WS event hub                         │
│  core/       Project, Skeleton, VideoGroup, Video, Labels (CSV file store)                 │
│  video/      frame indexer, frame server, decode cache   ◄── the frame/pixel contract      │
│  geometry/   calibration I/O, undistort, triangulate, epipolar (reference implementation)  │
│  datasets/   selection, splits, snapshot, per-framework exporters + readers                │
│  jobs/       job runner, subprocess workers, metric normalizer, health rules               │
│  backends/   ModelBackend interface (no framework imports in this process)                 │
└───────────────┬────────────────────────────────────────────────────────────────────────────┘
                │ JSON-lines RPC over stdio / local socket
                ▼
┌──────────── Framework workers (one isolated Python env each) ────────────┐
│  dlc-worker   sleap-worker   lightning-pose-worker   yolo-worker          │
│  train · evaluate · predict(batch) · serve(on-the-fly, model kept in RAM) │
└───────────────────────────────────────────────────────────────────────────┘
```

Key decisions (each is argued in its component doc):

1. **The backend decodes all frames.** Labeling always happens on a frame the backend decoded and identified by `(video_id, frame_index)`. Exported training images are written from that same decoded frame. The browser `<video>` element may be used for smooth playback, but never for picking which frame gets a label. ([02](components/02-video-and-frame-access.md))
2. **One pixel convention, held everywhere.** Coordinates are stored in source-image pixels, floating point, **with pixel centers at integer coordinates** (OpenCV/DLC convention). Every exporter converts explicitly and has a round-trip test. ([02 §Pixel convention](components/02-video-and-frame-access.md#pixel-coordinate-convention))
3. **The main backend process never imports a deep-learning framework.** Each framework runs in its own environment as a worker subprocess that speaks a small RPC protocol. Their dependencies conflict (torch/TF/numpy pins), and a crash in a worker must not take the app down. ([06](components/06-model-backends.md))
4. **Labels are plain CSV files, one set per video group.** Every click is appended right away to an append-only history log, one file per labeling session (crash-safe autosave), and the group's CSVs are rewritten atomically a moment later. The history is never cleared, so undo survives restarts and a whole session's changes can be reverted. "What is labeled" queries come from indexes in memory. All label I/O goes through one interface, so the storage can be changed later without touching the rest of the app. ([01 §Storage](components/01-project-and-data-model.md#storage-plain-files))
5. **Human labels, accepted suggestions, and model predictions are stored separately** and carry their origin. Predictions never silently become training data. ([01](components/01-project-and-data-model.md), [08](components/08-inference.md))
6. **Dataset review reads the exported files back from disk** using each framework's own loader where we can. It does not reuse the labeling overlay, so a bug in one path shows up as a disagreement in the other. ([09](components/09-dataset-export-and-review.md))

## 4. Cross-cutting contracts

These hold across all components. A change to any of them needs a schema version bump and a migration.

| Contract | Definition | Owner doc |
|----------|------------|-----------|
| Frame identity | `frame_index` = 0-based position in **presentation order** of the decoded video stream, as produced by the project's frame indexer (PyAV). PTS is stored alongside for verification. For an **image set** (a folder of still images used like a video, schema 2) it is the position in the file list fixed when the set was indexed. | [02](components/02-video-and-frame-access.md#frame-identity) |
| Pixel coordinates | Float `(x, y)` in source resolution; the center of the top-left pixel is `(0.0, 0.0)`; x right, y down. Display transforms (zoom, pan, rotation for display) never reach storage. | [02](components/02-video-and-frame-access.md#pixel-coordinate-convention) |
| Image content | Labels refer to **unmodified decoded pixels**. Brightness, contrast, gamma and CLAHE are display-only and never baked into exports. | [04](components/04-labeling-workspace.md#image-adjustments) |
| Observation origin | `human`, `accepted_prediction`, `accepted_projection`, `imported`. Predictions and live projections are separate tables or derived values, never labels. | [01](components/01-project-and-data-model.md#observations) |
| Point identity | Points are referenced by stable `keypoint_id`, not by name or list index. Renaming or reordering a point never corrupts labels. | [01](components/01-project-and-data-model.md#skeleton) |
| Schema versioning | Every project and group file has `schema_version`. Migrations are explicit, tested, and back up the old file first. | [01](components/01-project-and-data-model.md#versioning-and-migration) |
| Job events | Every long operation is a Job with a normalized event stream (`progress`, `log`, `metric`, `warning`, `artifact`, `state`). | [03](components/03-backend-api.md#jobs-and-events), [07](components/07-training-and-monitoring.md) |

## 5. Component index

| # | Document | Summary |
|---|----------|---------|
| 01 | [Project & data model](components/01-project-and-data-model.md) | Projects, skeletons, video groups, labels store, frame sets, dataset snapshots, migration from current CSVs |
| 02 | [Video & frame access](components/02-video-and-frame-access.md) | Frame indexing, frame-accurate decoding, frame server and cache, pixel convention, verification suite |
| 03 | [Backend API](components/03-backend-api.md) | FastAPI layout, resources, jobs, WebSocket events, typed client generation, SDK server use |
| 04 | [Labeling workspace](components/04-labeling-workspace.md) | Canvas, zoom/pan, image adjustments, multi-view layouts, glyphs, keyboard shortcuts, progress and labeled-frame list |
| 05 | [Calibration & multi-view geometry](components/05-calibration-and-multiview-geometry.md) | Calibration import, camera matching, epipolar guides, triangulation and reprojection suggestions |
| 06 | [Model backends](components/06-model-backends.md) | Adapter interface, isolated worker environments, DLC / SLEAP / Lightning Pose / YOLO specifics |
| 07 | [Training & monitoring](components/07-training-and-monitoring.md) | Job runner, metric normalization, live plots, health rules, checkpoints, evaluation |
| 08 | [Inference](components/08-inference.md) | On-the-fly inference sessions, batch inference, prediction storage, accept/correct, frame suggestions |
| 09 | [Dataset export & review](components/09-dataset-export-and-review.md) | Snapshots, splits, exporters, independent read-back viewer, automated dataset checks |
| 10 | [Frontend shell & design system](components/10-frontend-shell-and-design-system.md) | React app structure, FreeMoCap SDK/UI use, state management, what to port from `sfn26` |
| 11 | [Packaging, testing & migration](components/11-packaging-testing-and-migration.md) | Repo layout, environments, desktop packaging, test strategy, migration from the current app, CLI |

## 6. Dependency graph between components

```
01 data model ──┬──► 02 video/frames ──► 04 labeling ◄── 05 geometry
                │          │                 ▲
                │          ▼                 │
                ├──► 09 datasets ──► 06 backends ──► 07 training
                │                        │
                │                        └──────► 08 inference ──► 04 (prediction overlay)
                └──► 03 API (exposes everything) ◄── 10 frontend shell (consumes everything)
```

## 7. Milestones

Each milestone ends with something usable and a written acceptance walkthrough. Later milestones can overlap once the contracts in §4 are fixed.

### M0: Foundations (contracts first)
- New repo layout; legacy app moved to `legacy/` and still runnable ([11](components/11-packaging-testing-and-migration.md)).
- Pydantic domain models + file formats and `LabelStore` (CSV + per-session history log, with persistent undo and session revert) for project, skeleton, groups, videos, observations ([01](components/01-project-and-data-model.md)).
- Start fresh from `main`: move the current app to `legacy/` and port only the selected `sfn26` files listed in §8.
- Video registration + frame indexer + frame server ([02](components/02-video-and-frame-access.md)).
- **Frame/pixel verification suite** using synthetic barcode videos (constant and variable frame rate, B-frames, odd resolutions). Must pass before any labeling UI is built. ([02 §Verification](components/02-video-and-frame-access.md#verification-suite))
- FastAPI app skeleton, OpenAPI → TS client generation, WebSocket hub ([03](components/03-backend-api.md)).
- Frontend shell with FreeMoCap styles, project open/create, log panel ([10](components/10-frontend-shell-and-design-system.md)).

**Acceptance:** open a project, register a group of 3 videos, scrub to frame N in the browser, and see that the frame's burned-in barcode reads N in every view.

### M1: Labeling at parity
- Labeling canvas with zoom/pan, brightness/contrast, autosave ([04](components/04-labeling-workspace.md)).
- Keyboard shortcuts with the current defaults, user-remappable.
- Single, synchronized and unsynchronized group layouts.
- Progress panel and labeled-frame list.
- Import current SkellyClicker CSVs + `tracked_points.json` ([11 §Migration](components/11-packaging-testing-and-migration.md#migration-from-the-current-app)).

**Acceptance:** an existing lab user labels 50 frames across 2 groups at least as fast as in the old app, closes, reopens, and everything is restored.

### M2: DeepLabCut end to end
- Worker environment manager + DLC worker ([06](components/06-model-backends.md)).
- Dataset snapshot + DLC exporter + read-back review viewer ([09](components/09-dataset-export-and-review.md)).
- Training with live loss plot, logs, health warnings ([07](components/07-training-and-monitoring.md)).
- Batch inference → predictions → overlay → accept/correct ([08](components/08-inference.md)).

**Acceptance:** reproduce the current label → train → analyze → correct → retrain loop on a real lab dataset (e.g. the mouse eye/body/toy data used by `process_recording.py`), with live plots and a read-back check of the exported dataset.

### M3: Multi-view geometry
- Calibration import (FreeMoCap TOML, anipose TOML), camera matching ([05](components/05-calibration-and-multiview-geometry.md)).
- Epipolar guides; triangulate-and-reproject suggestions; accept projection.
- Reprojection-error QA on labels.

**Acceptance:** the three-camera walkthrough from `sfn26`'s `docs/skellyclicker-multicamera-handoff.md`: click a point in 2 views, see a projection in the third, reopen, and the projection is still shown as a projection.

### M4: On-the-fly inference
- Persistent inference session in a worker, frame-window prediction with caching ([08](components/08-inference.md)).
- "Suggest frames to label" from confidence, temporal jumps and multi-view disagreement.

**Acceptance:** with a trained model loaded, scrubbing an unseen video shows predictions within ~150 ms per frame on GPU, without a batch job.

### M5: More frameworks
- Lightning Pose, SLEAP, YOLO pose, YOLO detection ([06](components/06-model-backends.md)).
- Hand-drawn bounding-box tool in the labeling workspace ([04 §Bounding-box tool](components/04-labeling-workspace.md#bounding-box-tool)).
- Per-framework exporter + read-back tests.

**Acceptance:** the same project and snapshot trains with every installed backend, and each export passes read-back review.

### M6: Distribution
- Packaged desktop app (Tauri + SDK `freemocap-desktop`), on-demand worker environment installs, docs site ([11](components/11-packaging-testing-and-migration.md)).

## 8. Reuse map

| Source | What to reuse | Where |
|--------|---------------|-------|
| `main`: `video_viewer.py` | Keybinding set (defaults), auto-advance, jump-to-labeled-frame behavior | [04](components/04-labeling-workspace.md#keyboard-shortcuts) |
| `main`: `deeplabcut_handler/` | DLC config generation, `labeled-data` filling, iteration bumping, `merge_csvs_for_skellyclicker`, the custom annotate-videos path | [06](components/06-model-backends.md#deeplabcut) |
| `main`: `scripts/process_recording.py`, `process_folder.py` | Multi-model batch pipeline. Becomes a CLI on the new backend | [08](components/08-inference.md#batch-inference), [11](components/11-packaging-testing-and-migration.md#cli) |
| `sfn26`: `skellyclicker-ui/src/labeling/` | `camera-geometry.ts` (distortion-aware projection, triangulation, epipolar polylines), `LabelImageOverlay.tsx` (screen↔image mapping via `getScreenCTM`, glyphs), `useLabelDrag.ts`, `labels.ts` (point-file parsing, observation model) | [04](components/04-labeling-workspace.md), [05](components/05-calibration-and-multiview-geometry.md) |
| `sfn26`: `TrainingDashboard.tsx`, `KeypointTraining.tsx`, `training-state.ts` | Run state machine, SDK `MetricSeriesChart`/`PipelinePanel` use, checkpoint browser | [07](components/07-training-and-monitoring.md) |
| `sfn26`: `ProjectPanel.tsx`, `AppShell.tsx`, `main.tsx` | SDK `RecordingBrowser`, `BottomLogPanel`/`LogStore`, `ServerConnectionStatus`, `ResizablePanels` composition | [10](components/10-frontend-shell-and-design-system.md) |
| `sfn26`: `docs/mockups/skellyclicker-multicamera/` | Workspace layout (Grid/Focus/Single), observation glyph semantics, camera-match and frame-mismatch states | [04](components/04-labeling-workspace.md), [05](components/05-calibration-and-multiview-geometry.md) |
| `sfn26`: `backend/skellyclicker_app/workers/train_dlc.py`, `gpu_runtime.py`, `worker_failure.py` | Isolated-environment DLC training worker, traceback reporting | [06](components/06-model-backends.md), [07](components/07-training-and-monitoring.md) |
| `sfn26`: `native/`, `tools/desktop.mjs`, `backend_bundle.py` | Tauri shell + SDK backend bundling | [11](components/11-packaging-testing-and-migration.md) |
| `freemocap/sdk` | `@freemocap/ui` (styles, `ResizablePanels`, `BottomLogPanel`, `MetricSeriesChart`, controls), `@freemocap/client` (transport, CBOR, image decode), `freemocap-sdk-server` (server factory, `LogHub`), `freemocap-desktop` | [03](components/03-backend-api.md), [10](components/10-frontend-shell-and-design-system.md) |
| `freemocap-ui/design-system` | Tokens, "Skull" theme, utility-class conventions, copy style | [10](components/10-frontend-shell-and-design-system.md) |

**Not reused from `sfn26`:** ZED/SVO preparation, FoundationPose, STL/authored geometry, point clouds, preparation retention, target crops, viewpoint-quality and STL selection. They are out of scope (§2).

## 9. Risks

| Risk | Impact | Mitigation |
|------|--------|------------|
| Frame-accurate decoding differs between PyAV, OpenCV and the frameworks' own video readers | Labels attached to the wrong frame; models trained on mismatched pixels | Train only from images we extract ourselves. Barcode verification suite. At inference time, compare each framework's frame count against our index ([02](components/02-video-and-frame-access.md)) |
| Framework environments are heavy and conflict with each other | Install pain, broken envs | One env per framework, managed by uv, created on demand, with a health check ([06](components/06-model-backends.md)) |
| Frameworks change their APIs (DLC 3 PyTorch engine, SLEAP → `sleap-nn`, Lightning Pose versions) | Adapters break | Pin worker env versions. Adapter conformance tests run per env. Each adapter declares which versions it supports |
| Frame serving latency makes labeling feel slow | Users go back to the old tool | Prefetch window, decoded-frame LRU, keyframe-aware seeking, optional proxy (all-intra) transcode for slow codecs ([02](components/02-video-and-frame-access.md#performance)) |
| Scope creep from `sfn26` features | Rewrite never lands | §2 non-goals; data model only leaves extension points |
| SDK is pre-release and linked via `file:` paths | Builds depend on sibling checkouts | Pin SDK by tarball + SHA, per SDK `PACKAGES.md` ([10](components/10-frontend-shell-and-design-system.md#sdk-dependency-management)) |

## 10. Decisions

Made 2026-12-18:

| # | Question | Decision |
|---|----------|----------|
| 1 | Base branch | **Start fresh from `main`.** Port only the pieces of `sfn26` listed in §8 |
| 2 | Desktop vs browser | **Browser first.** The packaged desktop app waits until M6 |
| 3 | Multi-animal | **Not needed now.** One animal per frame. Removed from the schema; can be added later |
| 4 | "Suggest labels on other frames" | **Other camera views at the same moment** (epipolar guides + triangulation). No suggestions across time |
| 5 | Label storage | **Plain files (CSV + kept per-session history log), no SQLite.** The history log gives persistent undo and "revert this session". Revisit only if projects reach millions of observations, need several writing processes, or need history queries beyond undo/revert ([01 §Storage](components/01-project-and-data-model.md#storage-plain-files)) |
| 6 | Bounding boxes for YOLO | **Drawn by hand.** Never derived from keypoints |

The remaining open questions are in each component doc.
