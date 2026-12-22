# 01 · Project & Data Model

[← Plan overview](../README.md)

## Purpose

Define what SkellyClicker stores and how: projects, skeletons, video groups, videos, labels (observations), frame sets, predictions and dataset snapshots. Every other component reads from or writes to this model. It must:

- Treat a **video group** as the unit of organization: a single video, a set of synchronized videos (one moment = one frame index in every camera), or a set of unsynchronized videos (which simply belong together).
- Scale to **large datasets**: tens of groups, hundreds of videos, thousands of labeled frames, made over months.
- Keep **human labels, accepted suggestions, imported labels and model predictions** apart, with provenance.
- Survive renames, reordering, moved video files and version upgrades without corrupting labels.

## Current state (what we're replacing)

- `DataHandler` holds a **dense** `pandas` DataFrame indexed by `(video, frame)` with `{point}_x/{point}_y` columns, one row for every frame of every video, mostly NaN. It is saved as one CSV per labeling session.
- Points are identified by **name** and order in `tracked_points.json`. Renaming a point breaks old CSVs.
- Videos are identified by **file stem**, so two cameras with the same file name in different folders collide.
- "Session" = a folder of videos. There is no explicit grouping, sync, or calibration metadata.
- No distinction between a frame that was looked at and left empty, and a frame that was never looked at.

## Domain model

```
Project
 ├─ Skeleton (1)            ordered keypoints, edges, symmetry pairs, bbox classes
 ├─ VideoGroup (n)          kind ∈ {single, synchronized, unsynchronized}
 │   ├─ Video (n)           file reference, probe metadata, frame index, camera_id
 │   ├─ Calibration (0..1)  only for synchronized groups → see 05
 │   └─ SyncInfo (0..1)     per-video frame offset / timestamps
 ├─ LabeledFrame (n)        (video, frame_index) the user has worked on, with status
 │   └─ Observation (n)     keypoint → x, y, visibility, origin
 ├─ BoundingBox (n)         (video, frame_index) → hand-drawn box, class, origin
 ├─ Model (n)               trained model registered from a training run → see 06/07
 ├─ PredictionSet (n)       output of one model on one video (batch or on-the-fly cache) → see 08
 └─ DatasetSnapshot (n)     frozen selection + split + export manifests → see 09
```

### Project

A folder on disk. The project **references** videos in place by default and never copies them unless the user asks.

```
my_project/
  skellyclicker_project.json     # identity, schema_version, settings, skeleton
  .skellyclicker.lock            # held by the one process that writes to this project (see Storage)
  groups/<group_id>/
    group.json                   # VideoGroup + its Videos + sync + camera assignment
    calibration.json             # canonical calibration, optional (see 05)
    labels.csv                   # observations, long format: the authoritative label store
    frames.csv                   # LabeledFrame status per (video, frame)
    boxes.csv                    # hand-drawn bounding boxes (detection backends)
    queue.csv                    # to-label queue (sampled / suggested frames)
    flush_state.json             # last history op included in the CSVs (crash recovery)
    history/<session_id>.jsonl   # append-only edit log for this group, one file per session; never cleared
  sessions.jsonl                 # one line per labeling session: id, start/end, label, author
  labels_export/                 # legacy wide-format CSVs for old scripts, write-only
  video_index/                   # per-video frame index files (see 02)
  cache/                         # frame thumbnails, proxy transcodes (safe to delete)
  datasets/<snapshot_id>/        # immutable dataset snapshots + framework exports (see 09)
  runs/<run_id>/                 # training runs: config, logs, metrics, checkpoints (see 07)
  models/<model_id>.json         # registered models (see 07)
  configs/training/<name>.toml   # saved training configs, human-readable (see 07)
  configs/inference/<name>.toml  # saved inference configs, human-readable (see 08)
  predictions/index.json         # list of prediction sets
  predictions/<prediction_set_id>.parquet
  jobs/<job_id>.json             # job records, so jobs show after a restart (see 03)
  backups/                       # automatic copies of label files before migrations and on a schedule
```

`skellyclicker_project.json`:

```json
{
  "schema_version": 1,
  "project_id": "uuid",
  "name": "mouse_eye_2026",
  "created_at": "...",
  "skeleton": { "...": "see below" },
  "video_root_hints": ["/Volumes/lab/recordings"],
  "settings": { "default_backend": "deeplabcut", "require_author": false }
}
```

`video_root_hints` drive **relinking**. When a video path is missing, the backend searches these roots for a file with the same content fingerprint (see Video) and offers to relink it.

**Relinking (built, `video/relink.py`).** A video (or image set) whose file isn't at its path is listed in its group's `missing_video_ids`; the Project page says how many and offers "Find moved videos…", and the video row "Relink…". Frames from a missing file are a 404 `file_not_found`; labels and predictions are untouched. A new path is accepted only if it holds the same frames, since labels are tied to the frame index:
- **same file**: the fingerprint matches (for an image set: the index's images, by name and size, are all in the folder);
- **same frames**: the fingerprint differs (remuxed, metadata changed, padded, an image set copied next to other images), but the size matches, the stored index decodes on it (exact PTS), and 8 sampled frames show the stored verified `dhash` (≤ 2 bits apart). An unverified video can only be relinked to the same file.

Anything else is refused with the reason. The search (dry run) walks the named folder and the `video_root_hints` (6 levels, hidden folders skipped, 200 000 entries at most): same file or folder name first, then the moved parent of a video already found (`/Volumes/old/a/c.mp4` → `/Volumes/new/a/c.mp4`), then the fingerprint of up to 300 video files (renamed files). The report lists each missing video with where it was found and how, or the candidates refused; applying sets `path` and `fingerprint` (index, labels and predictions stay), drops the frame server's readers, and adds the searched folder to `video_root_hints`. `POST /videos/relink`, `GET /videos/relink/{job}/report`; tests `backend/tests/api/test_relink.py`, e2e `m2-relink.spec.ts`.

### User settings and remembered state

Some things belong to the person, not the project. They live in `~/.skellyclicker/` and are read and written through `/settings/user` and `/state/user` ([03](03-backend-api.md#projects--settings)). Two people sharing a project folder each keep their own.

**`settings.json`** holds the author (see Storage), keybindings ([04](04-labeling-workspace.md)), display defaults, environment locations ([06](06-model-backends.md)) and **default paths**, so file dialogs open where the user keeps their data:

```python
class DefaultPaths(BaseModel):
    projects_root: str | None = None     # where "New project…" and "Open project…" start
    recordings_root: str | None = None   # where "Add recording…" starts
    exports_root: str | None = None      # where exports outside the project start (legacy CSVs, annotated videos, montages)
    start_in_last_used: bool = True      # start each dialog in the folder it used last, falling back to the defaults above
```

- Set in Settings → Paths. All are optional. An unset path falls back to the user's home folder.
- Last-used folders are remembered per kind of dialog (projects, recordings, exports), so adding a recording doesn't move where the projects dialog opens.
- `recordings_root` is added to a new project's `video_root_hints`, so relinking looks there first.

**`state.json`** holds what the app remembers between launches, so reopening a project puts the user back where they were:

```json
{
  "recent_projects": ["/data/mouse_eye_2026", "..."],
  "last_dirs": {"projects": "...", "recordings": "...", "exports": "..."},
  "projects": {
    "<project_id>": {
      "last_group_id": "...", "last_video_id": "...", "last_frame_index": 1284,
      "last_run_id": "...", "last_training_config": "configs/training/resnet50_long.toml"
    }
  }
}
```

- On open, the Label workspace opens the last group at the last frame. If that group or video has since been removed, the project browser opens instead.
- The Train workspace opens on the last run (running or finished), and "New run" starts from the last training config used.
- This is convenience state only. Deleting the file loses nothing but the position.

### Skeleton

```python
class Keypoint(BaseModel):
    keypoint_id: str          # stable slug or uuid, never reused
    name: str                 # display name, may change
    color: str | None
    order: int                # export order; changing it changes the export, not stored labels

class Skeleton(BaseModel):
    keypoints: list[Keypoint]
    edges: list[tuple[str, str]]            # keypoint_id pairs, for drawing + SLEAP/YOLO skeleton
    symmetry_pairs: list[tuple[str, str]]   # left/right pairs for flip augmentation (DLC/LP/SLEAP/YOLO flip_idx)
    bbox_classes: list[str] = []            # for detection backends
```

One animal (instance) per frame. Multi-animal labeling is out of scope for now. If it is added later, observations and boxes gain an `instance_id` column, with existing rows taking `0`.

Rules:
- Labels reference `keypoint_id`. Renaming changes only `name`.
- Removing a keypoint is a soft delete (`archived=True`). Its observations stay in `labels.csv` and are excluded from exports. Restoring it brings them back.
- Adding a keypoint marks all existing labeled frames as **incomplete** for the new point (see LabeledFrame status). It does not invalidate them.
- Import/export of the legacy `{"tracked_point_names": [...]}` format is supported, with names converted to ids.

### Targets and future rigid objects

`sfn26` explored rigid/STL targets. To leave room without building it: the skeleton lives under `project.skeleton` now. If multiple targets are added later, this becomes `project.targets[]`, each with its own skeleton and a `kind` (`points` | `rigid` | `mesh`). Observations already carry `keypoint_id`, and keypoint ids are unique project-wide, so the migration only adds a `target_id` column to the label files.

### VideoGroup

```python
class VideoGroup(BaseModel):
    group_id: str
    name: str
    kind: Literal["single", "synchronized", "unsynchronized"]
    video_ids: list[str]                 # display order
    tags: list[str] = []                 # e.g. "session:2026-03-01", "animal:M12", "condition:dark"
    include_in_datasets: bool = True     # include/exclude switch for everything model-related; see below
    notes: str = ""
    calibration_id: str | None = None    # synchronized only
    sync: SyncInfo | None = None         # synchronized only
    allow_length_mismatch: bool = False  # synchronized only; see "Synchronized means checked"
    removed_at: datetime | None = None   # set when the group is removed with "ignore its data"
```

**Include / exclude.** `include_in_datasets` is a yes/no switch, on both groups and videos, that says whether their labels are used for anything to do with building models. It says nothing about *which split* they land in: train, val and test are chosen per snapshot ([09](09-dataset-export-and-review.md#splits)), and only from included data.

- The group browser shows it as an "Include in datasets" toggle on each group and each video, with a bulk action for a selection. New groups and videos are included by default.
- A video counts as included only if both it and its group are. Excluding a group excludes all its videos, without changing their own settings.
- Excluded labels never appear in dataset snapshots, exports, split previews or training. A snapshot's selection can't bring them back; the user has to include the group or video again.
- Excluding changes nothing else. The group or video can still be labeled, run through inference, and shown in progress stats, which show excluded items separately. Existing snapshots and runs keep what they had (they are frozen).
- It is a field, not a tag, so it can't be confused with a free-text tag or with the `train` split, and it works the same way on videos and groups.

Semantics:

| kind | Frame navigation | Multi-view geometry | Split unit (see 09) |
|------|------------------|---------------------|---------------------|
| `single` | per video | none | video |
| `synchronized` | **one shared frame index** across all videos (after applying offsets) | when calibrated | **moment** (all views of one frame index stay in the same split) |
| `unsynchronized` | per video; the group is only organizational | none | video |

`SyncInfo`:
```python
class SyncInfo(BaseModel):
    method: Literal["frame_index", "offsets", "timestamps"]
    offsets: dict[str, int] = {}                 # video_id → frame offset: shared index i ↔ video frame i + offset
    timestamps_path: str | None = None           # optional per-frame timestamps (e.g. FreeMoCap/skellycam timestamps)
```

- The default is `frame_index` (frame i in every video is the same moment). This matches FreeMoCap's `synchronized_videos/`.
- Offsets shift the frame index. Frames are never padded: the shared timeline covers only the shared indices every video has (the **intersection**).

**Synchronized means checked.** Choosing `synchronized` says the videos line up frame for frame, and the app checks this so videos aren't grouped as synchronized by mistake. Creating a synchronized group, adding a video to one, or changing a group's kind to `synchronized` is **refused** unless every video:

- covers the same range of shared frame indices after offsets (with no offsets: the same frame count),
- has the same nominal frame rate, and
- when timestamps are given, has per-frame timestamps that agree within half a frame.

The error names the video and the mismatch ("cam_2: 9,812 frames, others 9,840") and offers: set offsets, add as `unsynchronized` instead, or cancel.

- The check runs twice: when videos are added, from container metadata (fast), and again when each video's frame index is ready ([02](02-video-and-frame-access.md)), because container frame counts can be wrong. If the index shows a mismatch, the group shows an error and labeling it is blocked until the user sets offsets, changes the kind, or removes the video.
- `allow_length_mismatch` (off by default, set per group) turns off the frame-count check for recordings known to drop frames at the ends. The frame-rate and timestamp checks still apply. The timeline then covers the intersection, and the frontend shows a frame-mismatch banner naming the stream (state taken from the `sfn26` mockup `V_FrameMismatch`).

**Group discovery.** "Add recording…" recognizes:
- FreeMoCap layouts: `synchronized_videos/` + `*_camera_calibration.toml`, or `videos/synchronized/` + `*_calibration.toml` → synchronized group with calibration.
- A folder of videos → the user picks single-per-video, synchronized, or unsynchronized.
- A parent folder of recordings → list candidates with camera count, frame counts and calibration state, as in the `sfn26` `ParentFolder` mockup, then bulk-add.

### Video

```python
class Video(BaseModel):
    video_id: str                  # uuid; never the file stem
    group_id: str
    camera_id: str | None          # stable camera name within a synchronized group (e.g. "cam_0")
    path: str                      # absolute or project-relative; an image set's folder
    media: Literal["video", "images"]  # "images": an image set, a folder of stills used like a video (02 §Image sets); schema 2
    fingerprint: str               # hash of size + first/last 4 MB + container duration (fast, stable)
    width: int
    height: int
    frame_count: int               # from the frame index (02), NOT from container metadata
    fps_nominal: float
    is_vfr: bool
    codec: str
    rotation: int                  # container display rotation; see 02 for handling
    index_status: Literal["pending", "indexing", "ready", "error"]
    removed_at: datetime | None = None   # set when removed with "ignore its data"; see Removing videos
    include_in_datasets: bool = True     # see VideoGroup "Include / exclude"; counts only if the group is included too
```

### Removing videos

Removing a video from a group asks what to do with its data:

- **Ignore its data** (default). The video disappears from the frontend: group view, timeline, progress stats, queues, suggestions, dataset snapshots and exports. Its rows stay in the group's CSVs and its prediction sets stay on disk, but they are skipped on load (not indexed, not counted, never exported). The video keeps its entry in `group.json`, with `removed_at` set.
- **Delete its data.** The video's rows are removed from `labels.csv`, `frames.csv`, `boxes.csv` and `queue.csv` right away, as one history action (`remove_video_data`), its prediction sets are deleted, and its entry is removed from `group.json`.

Ignoring is reversed by re-adding the video (below). Deleting happens in the app, on disk, right away, and it can't be undone: undo skips `remove_video_data` actions, and session revert skips keys of videos that are no longer in the group. Prediction sets can only be recreated by running inference again. The confirm dialog says so. The deleted label values stay in the history files, like every edit, until history is compacted.

**Re-adding a video.** When a video is added to a group and its fingerprint matches a video in that group whose data was ignored, the app asks:

- **Restore the old data**: the existing entry comes back (`removed_at` cleared, same `video_id`), with its labels, frame statuses and predictions as they were.
- **Start fresh**: the old rows and prediction sets are deleted as in "Delete its data", and the video is added with no labels.

If its data was deleted, or it is added to a different group, re-adding is the same as adding a new video.

- **Removing a group** asks the same question for all its videos. With "Delete its data", the group's folder (CSVs and history) is deleted. This can't be undone, and the confirm dialog says so.
- Removing a video from a synchronized group leaves the other views' labels unchanged and re-runs the sync check on the remaining videos. A calibration camera assigned to the removed video becomes unassigned ([05](05-calibration-and-multiview-geometry.md)).

### Observations

The core label record. It is **sparse**: only things that exist get stored.

```python
class Observation(BaseModel):
    video_id: str
    frame_index: int
    keypoint_id: str
    x: float | None                # None when visibility == "absent"
    y: float | None
    visibility: Literal["visible", "occluded", "absent"]
    origin: Literal["human", "accepted_prediction", "accepted_projection", "imported"]
    source_ref: str | None         # model_id / prediction_set_id / import file for non-human origins
    updated_at: datetime
```

- `visible`: the point is seen and placed.
- `occluded`: placed at its best-guess location but not visible. Exported as visible or skipped per framework capability (YOLO has `v=1`; DLC/LP drop it). The default policy is set per snapshot.
- `absent`: the user explicitly says the point isn't in this view (off-frame, or not visible enough to place). This is different from "no observation", which means *not yet labeled*.
- **Derived projections are never stored** (they are recomputed from calibration + observations). Only an *accepted* projection becomes an Observation.

### LabeledFrame

Answers "what has been labeled" without scanning observations, and separates "looked at" from "untouched".

```python
class LabeledFrame(BaseModel):
    video_id: str
    frame_index: int
    status: Literal["in_progress", "complete", "skipped", "flagged"]
    complete_policy_hash: str     # skeleton keypoint set at the time it became complete
    note: str = ""
    updated_at: datetime
```

- A frame is created as `in_progress` on the first observation.
- `complete` = every non-archived keypoint has an observation (any visibility). It is set automatically when the last one is placed, and can be set by hand only when that is true. A `complete` frame that loses an observation goes back to `in_progress` (in the same action, so one undo restores both). If the skeleton changes, `complete_policy_hash` no longer matches and the frame shows as "complete (skeleton changed)".
- `flagged` = the user wants to come back to it. `skipped` = looked at and deliberately not labeled (blurry and so on), and excluded from training.
- Only `complete` frames (and optionally `in_progress` frames, as a per-snapshot option) go into datasets.

### BoundingBox

For detection backends ([06](06-model-backends.md#yolo-ultralytics-and-other-detectors)). **Boxes are drawn by hand** in the labeling workspace ([04](04-labeling-workspace.md#bounding-box-tool)) and are never derived from keypoints. Stored in `boxes.csv` with `video_id, camera_id, frame_index, box_id, class_name, x_min, y_min, x_max, y_max, origin, source_ref, updated_at` (`box_id` identifies a box, since a frame can have several; `camera_id` is display-only, as in `labels.csv`), in the same pixel convention as keypoints. `x_min/y_min` and `x_max/y_max` are the outer edges of the box (corner coordinates in the canonical convention, so a box that covers exactly pixel (0,0) is `(-0.5, -0.5, 0.5, 0.5)`). LabeledFrame status covers boxes too: a frame for a detection project is `complete` when every visible object has a box.

### Predictions

Kept apart from the label files so they can't leak into training by accident ([08](08-inference.md)):

- `predictions/index.json` lists prediction sets: `prediction_set_id, model_id, video_id, kind (batch|live_cache), created_at, frame_range, path`.
- Data in `predictions/<id>.parquet`: columns `frame_index, keypoint_id, x, y, confidence` (plus `box_*` columns for detection). It is columnar and fast to slice by frame range.
- "Accept prediction" copies values into the group's `labels.csv` with `origin=accepted_prediction, source_ref=prediction_set_id`.

## Storage: plain files

Labels are stored as plain CSV files per group. There is no database. The files are readable with pandas or a spreadsheet, can be diffed, and are easy for lab scripts to use.

**`labels.csv`** (long format, one row per observation; the authoritative store):

```
video_id,camera_id,frame_index,keypoint_id,keypoint_name,x,y,visibility,origin,source_ref,updated_at
3f2a…,cam_0,1284,kp_nose,nose,612.25,388.5,visible,human,,2026-12-18T10:22:03Z
```

- `keypoint_name` is written for readability and ignored on read (`keypoint_id` is authoritative, so renames are safe).
- Floats are written with round-trip precision (Python `repr`), so writing and reading a file never changes a coordinate.
- Rows are sorted by `(video_id, frame_index, keypoint order)`, so diffs between versions are small and readable.
- `frames.csv`, `boxes.csv` and `queue.csv` follow the same rules.

**Sessions.** A labeling session runs from opening a project to closing it in one backend process. On open, the backend creates a `session_id` (a time-ordered UUIDv7) and adds a line to `sessions.jsonl` (`session_id, started_at, ended_at, label, author, app_version`). `ended_at` is filled in on a clean close (the small file is rewritten atomically); a session without it ended in a crash. The lock (below) means sessions never overlap.

**Author.** Every session has exactly one author: a free-text name for the person labeling (`philip`, `PQ`).

- The name is a **user-level setting** (`author` in `~/.skellyclicker/settings.json`, via `/settings/user`), not a project setting. It follows the person across projects, and people sharing a project folder each keep their own.
- On first launch the app asks "Who's labeling?", pre-filled with the OS login name (`GET /settings/author-suggestion`). Answering or dismissing it sets `author_asked` in user state, so it is asked once. The current author is shown in the app header; clicking it changes it.
- **Changing the author ends the current session and starts a new one**, so one session never mixes two people. People taking turns on a shared lab computer get one session each, and each person's work can be reverted on its own.
- `settings.require_author` (project-level, default off) blocks labeling until an author is set, for labs that want attribution enforced. With it off, an unset author is stored as `null`.
- Author is an **attribution label, not authentication**. Anyone who can write the project folder can type any name or edit the files. It answers "who did this?" and enables per-person revert; it is not access control.
- Labels are attributed through their session: every history line belongs to a session, and every session has an author. `labels.csv` has no `author` column. If per-label attribution is needed later (e.g. per-labeler agreement stats from the CSV alone), the column can be filled in from history.

**History log.** History is **per video group**. Every edit is appended to `groups/<group_id>/history/<session_id>.jsonl`, one line per changed key, with fsync. A session that never touches a group writes no file there. The first line of each file is a header, `{"session_id", "author", "started_at", "app_version"}`, so a group's history names its authors without reading `sessions.jsonl`. History files are **never cleared or rewritten**. They are the record that undo, crash recovery and session revert all read from, and each group's history is complete on its own: nothing about one group's undo, replay or revert reads another group's files.

```json
{"seq": 812, "action_id": "a-0193…", "action": "place", "ts": "2026-12-18T10:22:03.114Z", "n": 1,
 "table": "labels", "key": {"video_id": "3f2a…", "frame_index": 1284, "keypoint_id": "kp_nose"},
 "before": {"x": 610.0, "y": 390.25, "visibility": "visible", "origin": "human", "source_ref": null},
 "after":  {"x": 612.25, "y": 388.5, "visibility": "visible", "origin": "human", "source_ref": null}}
```

- `seq` increases by one per line **within the group**, continuing across sessions (the next session starts at the group's last `seq` + 1). Sorting a group's lines by `seq` gives the full order of its edits. A crash in the middle of writing an action can leave a gap: its seqs are used up but the action is dropped.
- `n` is the number of lines in the action. All lines of an action are written with one write and one fsync. If the process dies mid-write, the file ends with fewer than `n` lines of that action (or a torn last line). Readers drop such an action: it was never acknowledged, and applying part of it would leave, say, a label without its frame row.
- `action_id` groups the lines of one user action. An action never spans groups: an operation over several groups (an import, say) writes one action per group. Moving a point is one line; "accept all predictions on frame" is many lines with one `action_id`. Undo, redo and revert work on whole actions.
- `action` is `place`, `move`, `clear`, `set_visibility`, `set_status`, `set_note`, `boxes`, `queue`, `accept_predictions`, `accept_projections`, `import`, `remove_video_data`, `undo`, `redo` or `revert_session`.
- `table` is `labels`, `frames`, `boxes` or `queue` (queue edits are logged too, so the to-label queue is crash-safe like everything else). `before`/`after` hold the row's value columns, or `null` when the row did not exist or was removed. `updated_at` is not stored in them: a row's `updated_at` is the `ts` of the line that last set it, so replay reproduces it exactly.
- Each line sets a key to an absolute value (`after`). It is not a delta, so replaying a line twice gives the same result.
- Skeleton, group and project-settings changes are not in this log. They live in the JSON files, which are backed up before every change.

**Write path.** One backend process owns the project's files and takes `.skellyclicker.lock` when it opens the project. Other processes (e.g. the CLI) go through the running server's API, or refuse to write while the lock is held.

1. Every edit is applied to the in-memory tables and **appended to the session's history file** with fsync before the API acknowledges it. That is one short line per changed key, so autosave on every click is cheap.
2. The group's CSVs are **rewritten atomically** (write a temp file, then rename over the old one) after a short quiet period (about 1 s), on group switch, and on close. Then `flush_state.json` is rewritten atomically with the group's last `seq` included.
3. On open, the backend loads the CSVs and **replays every history op after `flush_state`**. Replay is idempotent, so a crash at any point (between history append and CSV rewrite, between two CSV renames, or before `flush_state` is updated) loses nothing that was acknowledged and leaves `labels.csv`, `frames.csv` and `boxes.csv` consistent with each other.

**Scale.** Files are per group, so each rewrite stays small. Labels are sparse, so 10,000 observations is about 1 MB of CSV and rewrites in milliseconds. A project with hundreds of groups loads everything into memory in a few seconds. History lines are about 375 bytes (340 for a new point, 440 for a move, which stores the full row before and after) and gzip about 7.5×. A large project (3,000 labeled moments × 3 cameras × 15 keypoints = 135,000 observations, half of them corrected once, about 200,000 lines) has about 76 MB of history uncompressed or 10 MB gzipped, next to about 15 MB of `labels.csv`. That is small next to the videos. History is read only for undo, recovery and revert, never on normal load beyond the unflushed tail.

**Progress queries** ("labeled frames per group per keypoint", "next unlabeled frame") come from in-memory indexes built on load and updated on each edit. No file scans at query time.

**Undo/redo.** Undo is **per video group**: each group has its own undo and redo stacks, built from its own history. `Ctrl/Cmd+Z` acts on the group being viewed, so switching groups and undoing never changes labels in another group. Undo reverses the group's most recent action that has not already been undone, by writing its `before` values as a new action (`action: "undo"`, with `undoes: <action_id>`). Redo writes the `after` values again (`action: "redo"`). The log stays append-only, and undo/redo are themselves recorded and recoverable.

- Undo survives restarts and crashes: after reopening, `Ctrl/Cmd+Z` in a group undoes the last action made in that group, even if it was weeks and several sessions ago.
- Undo past the start of the current session asks for confirmation once per group ("Undo changes from the session of 18 Dec, 10:02?"). An action that was redone in the current session counts as the current session's, so undoing it again doesn't ask.
- A group's redo stack is cleared by any new edit in that group, as usual.

**Revert a session.** "Remove all changes from session X" works **per video group**, on that group's history file for X, and always as dry-run first:

1. For each key session X changed, take the `before` of X's **first** op on that key (the value before X touched it) and the `after` of X's **last** op (the value X left).
2. Compare with the current value. If they match, the key is **clean**: revert sets it back to the first `before`. If they differ, a later session changed it, and the key is a **conflict**.
3. The report lists clean keys and conflicts (per keypoint and frame, with the session that changed them later). The user picks per conflict, or for all of them: **skip** (keep the later value, the default) or **overwrite** (revert anyway).
4. The revert is written as one new action in the group's current-session history (`action: "revert_session"`, `reverts: <session_id>`). It can be undone like any other action in that group. Session X's history file is not touched.

Undo and redo actions inside session X count as normal edits: what matters is the value X left behind, compared with the value before X started.

**Retention.** History files are kept forever by default. Files from sessions older than 90 days are gzipped (`<session_id>.jsonl.gz`) and are still readable for undo and revert. A "compact history" command can delete history older than a chosen date after writing a backup; sessions before that date then can't be undone or reverted, and the UI says so.

**Legacy export.** `labels_export/<group_name>.csv` is also written in the current app's wide format (`video, frame, {p}_x, {p}_y`), so existing scripts keep working. The app never reads it back. Built (`core/legacy_export.py`): written after each label flush (about 1 s after the last edit) and on close, with the active keypoints in export order and only frames that have a point (the current app wrote a row for every frame); absent points are empty cells.

**When to revisit.** All label I/O goes through one `LabelStore` interface (`load_group`, `apply`, `flush`, `rows`/`get`/`frame_rows`, `undo`, `redo`, `sessions`, `revert_session(dry_run)`; `backend/skellyclicker/core/labels/store.py`). Labeling rules (frame status, validation) sit on top of it in `core/labeling.py`. If projects grow to millions of observations, several processes need to write at the same time, or history queries grow beyond undo and revert (audit views, per-labeler stats), the store can be swapped for SQLite behind that interface without touching the rest of the app. The history files map one-to-one onto an `edits` table, so the migration is direct.

## Large dataset management

Features specific to G3:

- **Tags and filters** on groups (`animal:M12`, `session:…`, `condition:…`). The project browser filters and aggregates by tag. Groups and videos can be filtered by "Include in datasets" (see VideoGroup).
- **Per-group and per-tag stats:** labeled frames, complete frames, per-keypoint coverage, label-origin mix (human vs accepted). See [04 §Progress](04-labeling-workspace.md#labeling-progress).
- **Frame sampling to pick what to label** (replaces DLC's `extract_frames`): uniform, k-means on downsampled frames (as DLC does), or "frames the model is unsure about" ([08](08-inference.md#frame-suggestions)). Sampled frames become a **to-label queue** (rows in the group's `queue.csv`), not labels.
- **Dataset snapshots** ([09](09-dataset-export-and-review.md)) pick by group/tag/status, always from included groups and videos only, so a dataset can be "all complete frames from groups tagged `animal:M12` + 20% of `session:2026-05`".
- **Relinking** when videos move (by fingerprint, or by picture), with a search that follows a moved drive. Built: see §Project above.
- **No copying** of videos. Disk use grows only with frame caches (bounded, deletable) and dataset exports.

## Versioning and migration

- `schema_version` in `skellyclicker_project.json` and in every `group.json`. The group's version covers its CSV files' columns.
- Migrations are numbered Python functions (`migrations/0002_add_target_id.py`) run on project open. Before running one, the affected files are copied to `backups/v{N}-{timestamp}/`.
- Each migration has a test fixture: a project at version N-1 → migrate → assert invariants.

## Importers

| Source | Mapping |
|--------|---------|
| Current SkellyClicker CSV (wide: `video, frame, {p}_x, {p}_y`) + `tracked_points.json` | Video names → Video by stem match within a chosen group (the user confirms). Non-NaN pairs → `visible` observations, `origin=imported`. Frames with any value → `LabeledFrame(in_progress)`, or `complete` if all points are present |
| Current machine-labels CSV (from `merge_csvs_for_skellyclicker`) | PredictionSet with `model_id = imported:<file>` |
| DLC project (`labeled-data/*/CollectedData_*.csv`) | Each folder goes on a matching video (of the project, or a file found on disk), or becomes an image set when the video is gone. Images map to frames via `imgNNNN.png` naming, verified by picture. Built: see below |
| SLEAP `.slp` | Read with `sleap-io` (in the main env; it is lightweight). Videos matched by path or fingerprint |
| Lightning Pose `CollectedData.csv` | Same as DLC CSV |
| YOLO `labels/*.txt` | Needs image→video mapping. Only supported for datasets that SkellyClicker exported itself (the manifest holds the mapping) |

All importers run as dry-run first, then show a report (matched videos, frames, conflicts with existing labels) before writing.

**Status (M1, legacy CSV built):** `importers/legacy.py`, `POST /imports/legacy-csv`, the group's "Import labels…" dialog, and `skellyclicker import legacy-csv`. Videos match by file stem (or camera id) among the group's active videos; points by name, then by slug (`Left Ear` → `left_ear`); unmatched points become new keypoints (in `tracked_points.json` order, which also brings points that have no labels yet). Every match can be changed or set to "don't import". Points the group already has at the same place count as unchanged; elsewhere they are conflicts, kept by default. Points past the video's end or outside the image are left out and counted. Imported observations are `visible`, `origin=imported`, `source_ref=legacy:<csv name>`, coordinates unchanged (the current app stored integer pixel indices, which are pixel centers here). Frame status follows from the points as for any edit. Applying is one `import` action, so one undo takes it back; keypoints it added stay. Not yet: the generic `/imports` endpoint, machine-label CSVs, SLEAP/LP/YOLO importers.

**Status (DLC project, built):** `importers/dlc.py`, `POST /imports/dlc` + `GET /imports/dlc/{job}/report`, "Import DeepLabCut project…" on the Project page. The DeepLabCut project is only read. Single-animal projects only (multi-animal is refused); labels from `CollectedData_<scorer>.h5` (the table DeepLabCut trains from; pandas + PyTables, fixed or table format, the image path as one index column or three), else `CollectedData_<scorer>.csv` (parsed without pandas' guessing). With both, the .h5 is read, the CSV is the fallback when the .h5 can't be read, and a difference between them is a warning; `<video>_labeled` folders ignored.
- **Where each `labeled-data` folder goes.** Candidates by name (the folder is the video's stem, or our export's `<group>_<stem>`): the project's videos, `video_sets` paths, the DeepLabCut project's `videos/`, and folders the user names (searched 3 levels deep). Each candidate is checked by picture, with the legacy importer's frame check (02 thumbnails, ±5 frames, rotation): a labeled image `img<N>` against frame N. The best candidate with at least half of the images matching is chosen; otherwise the folder becomes an **image set** of all its images (02 §Image sets). The user can pick another candidate, any video of the project, a video file, an image set, or "don't import". A video file is added to the target group.
- Images that show a neighboring frame get the corrected number (on by default); labeled images that match no frame of the chosen video become an image set of their own (or are left out).
- New videos and image sets go to one group: a new unsynchronized group named after the task, or a chosen group (not synchronized when there are image sets).
- Bodyparts map to keypoints like the legacy importer's points (name, slug, chosen, or added); DeepLabCut's skeleton edges between mapped keypoints are added. A bodypart left empty on a labeled image imports as `absent` (DeepLabCut trained on it as "not there"). `origin=imported`, `source_ref=dlc:<task>/<folder>/<image>`, coordinates unchanged (pixel centers at integers in both). One `import` action per group.
- **Trained model** (PyTorch only): adopted as a Model, see [07](07-training-and-monitoring.md) §Adopted DeepLabCut models.
- A dry run's frame checks (`checks`) are sent back when applying, so nothing is decoded twice. Tests: `backend/tests/api/test_import_dlc.py`, e2e `m2-dlc-import.spec.ts`; checked by hand on a project trained here (matched both folders to their recordings through `video_sets`, 19/19 images) and on the same labels with the videos unreachable (two image sets).

## API surface (summary; full list in 03)

`/projects`, `/projects/{id}/skeleton`, `/settings/user`, `/state/user`, `/groups`, `/groups/{id}/videos` (add, remove with `data=ignore|delete`), `/videos/{id}`, `/labels?video_id&frame_range`, `PUT /labels/observation`, `POST /labels/batch` (accept-all and similar), `/labels/frames` (LabeledFrame list + status), `/groups/{id}/undo`, `/groups/{id}/redo`, `/groups/{id}/sessions`, `/groups/{id}/sessions/{sid}/revert`, `/imports`.

## Testing

- Property tests: random sequences of create/move/delete/undo yield the same state as replaying the history.
- Rename/reorder/archive keypoint → exports change as expected, stored labels unchanged.
- Legacy CSV importer round trip: import → export legacy CSV → byte-compare (up to float formatting).
- Concurrency: rapid label writes from two browser tabs don't lose updates (last-write-wins per `(video, frame, keypoint)`, with every edit in the history log).
- Crash safety: kill the backend between history append and CSV rewrite, between the `labels.csv` and `frames.csv` renames, and before the `flush_state.json` update → reopen → no acknowledged edit is lost and all CSVs agree. Kill it during a CSV rewrite → the old file is intact (atomic rename).
- Replay is idempotent: replaying any suffix of history twice gives the same state as replaying it once.
- Undo across restart: edit, close (or kill), reopen, undo → the state before the last action in that group.
- Author: changing the author mid-session closes the session (`ended_at` set) and opens a new one with the new author; the next edit in each group starts a new history file whose header names the new author. With `require_author` on and no author set, label writes are refused.
- Undo isolation: edit group 1, then group 2, switch back to group 1, undo → group 1's last action is undone and group 2 is unchanged.
- Session revert: sessions A, B, C edit overlapping keys in one group → revert B → B-only keys return to their pre-B values, keys C changed later are reported as conflicts and kept (skip) or reverted (overwrite), and undoing the revert restores the exact prior state.
- History is append-only: no operation (undo, redo, revert, flush) modifies an existing history line.
- CSV round trip: load → write → byte-identical file. Coordinates survive exactly.
- Include/exclude: exclude a group → none of its frames appear in a new snapshot, even when the selection names it. Exclude one video in an included group → only that video's frames are left out. Include it again → its frames come back in the next snapshot. Existing snapshots are unchanged either way.
- Sync check: adding a video with a different frame count or frame rate to a synchronized group is refused. The same video with a matching offset is accepted. A frame count that differs only after indexing blocks labeling the group. With `allow_length_mismatch`, a different frame count is accepted and the timeline is the intersection.
- Remove video, ignore: the video's labels disappear from progress, snapshots and exports but stay in the CSVs. Re-add + restore → the same labels and statuses come back. Re-add + start fresh → no labels, old rows gone.
- Remove video, delete: rows gone from all CSVs and prediction sets deleted. Undo doesn't bring them back. Session revert doesn't write keys for that video.
- Remembered state: open a group at frame N, close the app, reopen → same group and frame. Remove that group → reopening lands in the project browser.

## Open questions

- Should `occluded` be exposed in the UI from M1, or added with YOLO in M5? This plan puts it in the schema now and in the UI behind a setting.
