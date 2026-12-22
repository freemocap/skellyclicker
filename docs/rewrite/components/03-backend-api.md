# 03 · Backend API

[← Plan overview](../README.md)

## Purpose

A FastAPI application that exposes every SkellyClicker operation to the frontend (and to scripts), runs long operations as observable jobs, and streams events over one WebSocket. It owns no domain logic itself. Routers are thin and call into `core/`, `video/`, `geometry/`, `datasets/`, `jobs/` and `backends/`.

## Principles

- **Pydantic models are the single source of truth** for request/response shapes. The frontend's TypeScript types and client are **generated from OpenAPI**, never written by hand.
- **Loopback only, single user, headless.** Bind `127.0.0.1` (a random free port in desktop mode). There is **no auth token**: the API is meant to be driven by scripts and notebooks as well as the frontend. What must not drive it is a web page in the user's browser, so requests are refused (`403 forbidden_origin`) when the `Host` header isn't a loopback name (DNS rebinding) or when an `Origin` header is present and isn't a loopback origin (cross-site pages). Scripts send no `Origin` and pass. `skellyclicker serve --host` can bind elsewhere, with a warning that anyone who can reach the address can read and change projects.
- **One open project per backend.** `/api/projects/open` and `POST /api/projects` close the current project first (releasing its lock).
- **Everything long is a Job.** Any operation that may take more than ~1 s (indexing, export, training, batch inference, environment installs, importing) returns `202 {job_id}` right away and reports progress through events.
- **Idempotent, resource-oriented REST.** Labels are written with `PUT` on natural keys, so retries are safe.
- **Errors are structured**: `{"error": {"code": "frame_identity_mismatch", "message": "...", "details": {...}}}`, with stable codes the UI can map to help text.

## Use of the FreeMoCap SDK server

`freemocap-sdk-server` (`freemocap_sdk.server`) provides the app factory (routers + lifespan + WebSocket handler), `LogHub` for log streaming, CBOR stream encoding, and desktop readiness/shutdown handling. `sfn26` used it this way (`backend/skellyclicker_app/app.py`, `desktop_entry.py`).

Plan:
- Build the app with the SDK factory and register SkellyClicker routers.
- Attach `LogHub` in lifespan, so backend logs (including worker stdout/stderr) reach the frontend's SDK `BottomLogPanel`.
- Use the SDK WebSocket for the event stream if its message envelope fits the job-event schema below. Otherwise mount our own `/ws` and contribute the envelope upstream.
- If the SDK server can't be used for packaging/timing reasons, the plan doesn't depend on it: plain FastAPI + uvicorn is a drop-in fallback.

**Status (M0, checked against SDK `fe06a81`):** the backend uses `freemocap_sdk.server.create_app` with our routers, lifespan and WebSocket handler, and a `LogHub` on the root logger. The envelope fits: the SDK socket (`/websocket/connect`) sends CBOR maps with `kind`, `version`, `timestamp`, `sequence`, and applications register their own kinds with the client (`TransportService` `kinds`). SkellyClicker events use kind `skellyclicker_event`. The SDK isn't on PyPI yet, so the workspace expects a sibling checkout at `../freemocap_sdk` (path sources in the root `pyproject.toml`); CI and packaging will pin a commit (11).

The SDK's `freemocap_sdk.pipeline` (run registry, cooperative cancel, progress phases, scalar metric series and sample previews streamed as `pipeline_snapshot`, matched by `OperationRow`/`MetricSeriesChart` in `@freemocap/ui`) fits training and inference monitoring. Evaluate it for jobs in M2/M3 ([07](07-training-and-monitoring.md)) before extending our own job events.

## Resource map

Prefix `/api`. (`{pid}` is implied by the single open project. The backend has one active project at a time, and `/api/projects/open` switches it.)

### Projects & settings
| Method | Path | Purpose |
|--------|------|---------|
| GET | `/projects/recent` | Recents list |
| POST | `/projects` | Create (folder, name, skeleton) |
| POST | `/projects/open` | Open by path → triggers migrations if needed |
| GET/PATCH | `/project` | Current project metadata & settings |
| GET/PUT | `/project/skeleton` | Skeleton; PUT returns impact summary (frames now incomplete) |
| POST | `/project/skeleton/import` | From legacy `tracked_points.json`, DLC `config.yaml`, SLEAP skeleton |
| GET/PUT | `/settings/user` | User-level settings: author, keybindings, display defaults, env locations, default paths. Changing `author` while a project is open starts a new session ([01 §Storage](01-project-and-data-model.md#storage-plain-files)) |
| GET/PATCH | `/state/user` | Remembered state: recent projects, last-used dialog folders, and per project the last group/video/frame, last run and last training config ([01](01-project-and-data-model.md#user-settings-and-remembered-state)) |
| GET | `/session` | Current session: id, author, label, started_at |
| PATCH | `/session` | Set the session's optional label (e.g. "corrections after model v2") |

### Groups & videos
| Method | Path | Purpose |
|--------|------|---------|
| POST | `/discover` | Body `{path}` → `recording | parent{candidates[]} | folder_of_videos | error` (shape from the `sfn26` handoff doc) |
| GET/POST | `/groups` | List (with stats, filterable by tag) / create |
| GET/PATCH | `/groups/{gid}` | Detail incl. sync + calibration status and `missing_video_ids` (files not at their path). PATCH changes tags, `include_in_datasets`, offsets or kind; changing kind to `synchronized` runs the sync check |
| DELETE | `/groups/{gid}?data=ignore\|delete` | Remove a group, ignoring or deleting its data ([01](01-project-and-data-model.md#removing-videos)) |
| POST | `/groups/{gid}/videos` | Add videos. The fast checks run in the request: `409 needs_choice` if a video matches one whose data was ignored (call again with `previous_data=restore\|start_fresh`), `422 sync_check_failed` if container metadata already fails the sync check. Otherwise `202 {job, videos}`: an `index` job builds the frame indexes and re-runs the sync check on real frame counts (the job fails with `sync_check_failed` if the index disagrees with the container), then registers the videos and queues one `verify` job per video |
| DELETE | `/groups/{gid}/videos/{vid}?data=ignore\|delete` | Remove a video from the group, ignoring or deleting its data |
| GET/PATCH | `/videos/{vid}` | Metadata, index status, warnings, relink, `include_in_datasets` |
| POST | `/videos/relink` | Job (`relink`). `paths` (video_id → new file or folder) are checked and, unless `dry_run`, applied; a dry run also searches `roots` and the project's `video_root_hints` for the other missing videos. Accepted only with the same fingerprint or the same pictures as the verified index ([01](01-project-and-data-model.md#project)). Event `video.relinked` |
| GET | `/videos/relink/{job_id}/report` | Per missing or chosen video: where it was found, how (`fingerprint` / `pictures`), or why not, the candidates refused, whether applied |
| GET | `/videos/{vid}/frames/{i}` | Frame image (see [02](02-video-and-frame-access.md#frame-transport-to-the-frontend)) |
| GET | `/videos/{vid}/thumbnails?start&stop&step&max_dim` | Timeline strip (sprite sheet) |
| GET | `/videos/{vid}/index` | Frame index summary (count, VFR, keyframe spacing) |

### Labels
| Method | Path | Purpose |
|--------|------|---------|
| GET | `/labels?video_id=&start=&stop=` | Observations + LabeledFrame status in range |
| GET | `/labels/moment?group_id=&frame=` | All views of one synchronized moment |
| PUT | `/labels/observations` | Upsert one or more observations (atomic op → one undo entry) |
| DELETE | `/labels/observations` | Clear by key(s) |
| PUT | `/labels/frames/{vid}/{i}` | Set LabeledFrame status / note. Status `auto` = what the frame's observations give (complete / in progress, or no row if it has none and no note): unflag, unskip |
| PUT | `/labels/frames` | Set several frames' status in one group as one action (one undo step), e.g. flag every view of a moment |
| POST | `/groups/{gid}/undo`, `/groups/{gid}/redo` | Undo/redo the group's last action; per group, survives restarts ([01 §Storage](01-project-and-data-model.md#storage-plain-files)) |
| GET | `/groups/{gid}/sessions` | Sessions that edited this group, with start/end, label, author and edit count |
| POST | `/groups/{gid}/sessions/{sid}/revert` | Revert a session's changes in this group. `{dry_run, conflicts: "skip"\|"overwrite"}`. Dry run returns clean keys and conflicts; the real run is one undoable action |
| GET | `/labels/progress?group_id=&tag=` | Aggregates for the progress UI ([04](04-labeling-workspace.md#labeling-progress)) |
| GET | `/labels/frames?group_id=&status=&keypoint_missing=` | Labeled-frame list with filters; rows add `labeled_keypoints`, `origins`, `stale` |
| GET/POST | `/labels/queue` | To-label queue (sampled / suggested frames) |
| POST | `/labels/sample` | Job: frame sampling (uniform / k-means) into the queue |
| POST | `/imports` | Job: dry-run or apply importer ([01](01-project-and-data-model.md#importers)) |
| POST | `/imports/legacy-csv` | Job (`import`): the original app's CSV + `tracked_points.json` into one group. `dry_run` (default) changes nothing; video/keypoint matches, `on_conflict` (`keep`/`replace`), `use_corrections`, and the dry run's `frame_check` to reuse are passed back when applying. Applying is one `import` action; new keypoints are added to the skeleton (event `project.changed`) |
| GET | `/imports/{job_id}/report` | The import job's report: matches, counts (new / unchanged / conflicts / past the end / outside the image), frame check (matched, corrections, unchecked, rotated videos), warnings |
| POST | `/imports/dlc` | Job (`import`): a DeepLabCut project's labels, each `labeled-data` folder onto a checked matching video (of the project, or a file found on disk and added) or an image set; and its trained PyTorch model adopted. `dry_run` (default) changes nothing; `folder_targets`, `keypoint_map`, `group_id`, `unmatched`, `on_conflict`, `use_corrections`, `adopt_model`, `search_paths` and the dry run's `checks` are passed back when applying. One `import` action per group ([01](01-project-and-data-model.md#importers)) |
| GET | `/imports/dlc/{job_id}/report` | Its report: per folder the candidates with their check, the target and where the images go; bodyparts; edges added; counts; the model (adoptable, runs, size, retrainable); warnings |

### Calibration & geometry ([05](05-calibration-and-multiview-geometry.md))
| Method | Path | Purpose |
|--------|------|---------|
| POST | `/groups/{gid}/calibration` | Import TOML (FreeMoCap / anipose); replaces an earlier one, keeping assignments whose camera id remains, matching new ones by name |
| GET | `/groups/{gid}/calibration` | Cameras (intrinsics, distortion, extrinsics), per-view match state and camera at the video's size; `null` without calibration |
| DELETE | `/groups/{gid}/calibration` | Remove the group's calibration (backed up) |
| PUT | `/groups/{gid}/calibration/assignment` | Set or clear cameras per video (`rescale` for uniform rescales); a camera moved to another video leaves the first |
| POST | `/groups/{gid}/calibration/match-test` | Score every camera↔video assignment by the labels' reprojection error; changes nothing |
| GET | `/groups/{gid}/geometry/moment?frame=` | Triangulation at a shared frame: per keypoint the 3D point, projections into views without a label, reprojection / leave-one-out errors, `suspect` view |
| GET | `/groups/{gid}/geometry/qa?limit=` | Reprojection QA over the whole group: median error (calibration health), per-keypoint stats and error histograms, outliers worst first |
| POST | `/groups/{gid}/geometry/accept-projections` | Store the moment's projections as `accepted_projection` labels in views without one (one undo step) |

### Datasets ([09](09-dataset-export-and-review.md))
| Method | Path | Purpose |
|--------|------|---------|
| POST | `/datasets` | Create a snapshot (selection, split, `parent_snapshot_id`); `dry_run: true` is the preview: counts per split × group × keypoint and checks, nothing saved. Synchronous: no frames are decoded |
| GET | `/datasets`, `/datasets/{sid}` | List (summaries + exported backends) / one, with `stale_items` (labels changed since) |
| POST | `/datasets/{sid}/exports` | Export for a backend (`dlc`) as an `export` job; one at a time per snapshot and backend |
| GET | `/datasets/{sid}/exports/{backend}` | Manifest + check report (`checks.json`) |
| GET | `/datasets/{sid}/exports/{backend}/review?offset&limit&split` | Items read back from the exported files |
| GET | `/datasets/{sid}/exports/{backend}/files/{path}` | An exported PNG itself (paths outside the export refused) |

### Models, training, inference ([06](06-model-backends.md), [07](07-training-and-monitoring.md), [08](08-inference.md))
| Method | Path | Purpose |
|--------|------|---------|
| GET | `/backends`, `/backends/{name}` | Each backend's worker env: missing / installing / ready / outdated / broken, managed or existing, framework version, device, last check |
| POST | `/backends/{name}/install` | Job (`env_install`, user-scoped: survives closing the project): build the managed env from the lockfile (`repair: true` rebuilds), then check it |
| POST | `/backends/{name}/use-existing` | Job: adopt an existing env (`python`: interpreter or env folder); installs only our worker packages, then checks |
| POST | `/backends/{name}/check` | Job: run the env's check again |
| DELETE | `/backends/{name}/env` | Delete the managed env / forget an existing one (left untouched) |
| GET | `/backends/{name}/config-schema` | JSON Schema of training params (drives the settings form) |
| GET/POST/PUT/DELETE | `/configs/training`, `/configs/inference` | Saved TOML configs in `configs/` ([07](07-training-and-monitoring.md#training-config-files)). Read and write as parsed values, validated against the backend schema; the file on disk stays TOML |
| GET | `/backends/{name}/training-config` | JSON Schema of the training parameters + defaults (drives the form) |
| POST | `/runs/preflight` | The pre-flight warnings `POST /runs` would give, nothing started |
| POST | `/runs` | Start training (snapshot + backend + config). Errors → `422 preflight_failed`, warnings without `confirm_warnings` → `409 preflight_warnings` (both list them in `details.warnings`). Else `202 {run, job, warnings}`: a `train` job on the `gpu` queue (one at a time); exports the snapshot first if needed. Events `run.created/state/progress/metric/warning` on topics `runs`, `run:<id>` |
| GET | `/runs`, `/runs/{rid}` | Run records: state, config, device, environment, checkpoints, latest metrics, evaluation, warnings, error |
| GET | `/runs/{rid}/metrics?after_seq` | Metric history (canonical names, `seq` for gap-free live append) |
| GET | `/runs/{rid}/log?lines` | Tail of the worker's output |
| POST | `/runs/{rid}/cancel` | Stop at the end of the epoch, SIGTERM after 30 s |
| GET | `/runs/{rid}/checkpoints` | Checkpoints + eval summaries |
| POST | `/runs/{rid}/evaluate` | Job: evaluate a checkpoint on the held-out split |
| GET/POST | `/models` | Registered models (run + checkpoint) |
| POST | `/inference/sessions` | Start an on-the-fly session (model → worker loads it) |
| POST | `/inference/sessions/{sid}/predict` | `{video_id, frames[]}` → predictions (also cached) |
| DELETE | `/inference/sessions/{sid}` | Unload |
| POST | `/inference/batch` | Job: predict over videos/groups → PredictionSets |
| GET | `/predictions?video_id=&model_id=&start=&stop=` | Prediction slices for overlay |
| POST | `/predictions/accept` | Copy predictions to observations (frame / range / keypoints) |

### Jobs
| Method | Path | Purpose |
|--------|------|---------|
| GET | `/jobs?state=` | List |
| GET | `/jobs/{jid}` | Snapshot (state, progress, last events) |
| POST | `/jobs/{jid}/cancel` | Cooperative cancel → SIGTERM → SIGKILL after grace period |
| GET | `/jobs/{jid}/log` | Full log file |

### Meta
| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | Version, open project, `LogHub` session id (polled by the frontend) |
| GET | `/debug` | Debug report for bug reports (`api/debug.py`): versions and platform (git commit from a checkout), user settings without the author name, the open project's groups and videos (whether each file still exists, index status and warnings, sync problems), the last 50 jobs (tracebacks trimmed), runs, models, worker environments, inference sessions and the last 300 log lines. Read-only; project data is read under `AppState.lock` (waits up to 2 s, then reads anyway and says so). Never fails: an unreadable section stays empty and is listed in `errors`. Settings → "Copy debug report" copies it as JSON |

### Filesystem browsing

`GET /api/fs/browse?path=&show=folders|videos|all&hidden=false` lists a folder for the frontend's picker (the browser can't open native dialogs): entries with `is_dir`, `is_project`, size and mtime, plus `places` (home, common folders, roots, mounted volumes). A missing path lists its nearest existing ancestor (`exists: false`), so a picker can start at a folder that will be created. Read-only. `POST /api/groups` takes an optional `name` (default "Group N").

## Jobs and events

```python
class Job(BaseModel):
    job_id: str
    kind: Literal["index", "verify", "import", "sample", "export", "train", "evaluate",
                  "predict_batch", "env_install", "proxy"]
    state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    progress: float | None        # 0..1, None = indeterminate
    message: str
    created_at, started_at, finished_at
    params: dict
    result: dict | None
    error: ErrorInfo | None       # includes worker traceback (pattern from sfn26 worker_failure.py)
```

- Jobs are persisted as `jobs/<job_id>.json` in the project so they show after a restart. A job left `running` at startup becomes `failed (backend restarted)`. Training jobs whose worker is still alive are re-attached through the worker PID + run dir lock.
- **Scheduler:** one queue per resource class. `gpu` runs one at a time by default (training, batch inference; an on-the-fly session holds a shared lease). `cpu` gets N workers (indexing, export). `io` handles installs. The GPU lease lets on-the-fly inference run during training if VRAM allows, which is configurable.

**Event envelope (SDK WebSocket `/websocket/connect`, CBOR):** the SDK envelope plus our payload. Backend logs arrive separately as the SDK's own `log` kind.

```json
{ "kind": "skellyclicker_event", "version": 1, "timestamp": 1766140000.12, "sequence": 41,
  "type": "job.progress", "job_id": "…", "ts": "…", "topics": ["jobs", "job:…"], "data": { "progress": 0.42, "message": "epoch 21/50" } }
```

| type | data |
|------|------|
| `job.state` | `{state, error?}` |
| `job.progress` | `{progress, message}` |
| `job.log` | `{level, text, source: "backend"\|"worker"}` |
| `job.metric` | `{run_id, step, epoch, name, split, value}` ([07](07-training-and-monitoring.md#metric-normalization)) |
| `job.warning` | `{code, severity, message, suggestion}` ([07](07-training-and-monitoring.md#health-rules)) |
| `job.artifact` | `{kind: "checkpoint"\|"export"\|"prediction_set", ref}` |
| `labels.changed` | `{video_id, frame_index, keys[]}`: keeps multiple tabs in sync |
| `video.indexed` | `{video_id, status}` |

Clients subscribe with a JSON text message `{"op": "subscribe", "topics": ["jobs", "labels:<group_id>", "run:<run_id>"]}` and get a `subscribed` event back. Text `ping` gets `pong` (SDK heartbeat). Missed events after a reconnect are recovered from the REST snapshot endpoints, never by replaying the WS.

## Typed client generation

- `uv run skellyclicker openapi --out frontend/openapi.json` writes the schema from the app without starting a server.
- The frontend generates its RTK Query endpoints and types from it with `@rtk-query/codegen-openapi` (RTK Query was chosen to match FreeMoCap, [10](10-frontend-shell-and-design-system.md#stack)).
- A CI check fails when the committed generated files don't match the backend.

## Module layout

```
backend/skellyclicker/
  app.py              # factory (SDK server), lifespan, router registration
  api/
    state.py          # AppState: the one open project, labeling, frame server, jobs, label flusher
    security.py       # loopback Host/Origin guard (in place of a token)
    deps.py           # AppState dependency
    errors.py         # error codes + handlers
    projects.py groups.py videos.py frames.py labels.py calibration.py
    datasets.py backends.py runs.py inference.py jobs.py settings.py ws.py
  jobs/
    runner.py         # scheduler, resource leases, persistence
    events.py         # event bus (in-process pub/sub → ws)
```

## Testing

- `httpx.AsyncClient` + `TestClient` route tests against a temp project with barcode videos.
- Contract test: generated TS types compile against a set of frontend call sites (run `tsc` in CI).
- Job lifecycle tests: cancel during each state, backend restart with jobs in flight, worker crash → `failed` with traceback.
- WebSocket: subscribe/unsubscribe, reconnect, no event loss for metric streams (sequence numbers per run).

## Open questions

- ~~Several projects open at once?~~ Decided: no, one project per backend.
- ~~Headless use / auth token?~~ Decided: the API runs headless with no token (see Principles). A documented Python client for lab scripts is still a later item.
