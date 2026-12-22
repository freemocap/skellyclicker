# 09 · Dataset Export & Review

[← Plan overview](../README.md)

## Purpose

Turn labels into **frozen, reproducible training datasets**, export them to each framework's format, and give the user a way to **see exactly what the model will be trained on**, read back from the exported files. That way errors in export, coordinates, frame identity, splits or keypoint order are caught before training, not after.

This is the generalized version of DeepLabCut's `labeled-data` folder check (`check_labels`), which the notes call out as valuable.

## Dataset snapshots

A snapshot is an immutable record of *which labels, from which frames, in which split*. It is independent of any framework. It only ever selects from groups and videos marked "Include in datasets" ([01](01-project-and-data-model.md#videogroup)); excluded ones are left out before the selection below is applied.

```python
class SnapshotSelection(BaseModel):
    group_ids: list[str] | None
    tags_include: list[str] = []
    tags_exclude: list[str] = []
    frame_status: set[Literal["complete", "in_progress"]] = {"complete"}
    origins: set[str] = {"human", "imported", "accepted_projection", "accepted_prediction"}  # accepted = copied in by a person, so it is a label
    keypoints: list[str] | None              # subset; None = all active
    max_frames_per_video: int | None         # balance huge videos
    include_absent_as: Literal["missing", "skip_frame"] = "missing"

class SplitSpec(BaseModel):
    strategy: Literal["random_frame", "by_video", "by_group", "by_tag", "manual"]
    unit: Literal["frame", "moment"]         # moment = all views of a synchronized frame index together
    test_fraction: float = 0.1
    val_fraction: float = 0.0                # some frameworks split val from train themselves
    seed: int
    stratify_by: Literal["none", "group", "tag"] = "group"

class DatasetSnapshot(BaseModel):
    snapshot_id: str
    name: str
    created_at: datetime
    selection: SnapshotSelection
    split: SplitSpec
    skeleton: Skeleton                        # frozen copy (ids, names, order, edges, symmetry)
    items: list[SnapshotItem]                 # (video_id, frame_index, split, frame_phash, observations[])
    stats: SnapshotStats
    parent_snapshot_id: str | None            # lineage for iterations
```

Stored as `datasets/<snapshot_id>/snapshot.json` (+ `items.parquet` for large ones). It never changes after creation. Labels edited later need a new snapshot.

### Splits

- **Leakage control is the main point.** Synchronized views of the same moment should be in the same split (`unit="moment"`), or the test set contains near-duplicates of training images. Neighboring frames of one video are also near-duplicates, so `by_video` / `by_group` give honest generalization estimates. `random_frame` is offered for small datasets, with a warning.
- **Stable splits across iterations**: when a new snapshot extends a parent, items that were already in the parent **keep their split**. New items are assigned with the same seed. This way, the test set doesn't drift between model iterations.
- The split preview shows counts per split × group/tag × keypoint, and warns about empty or tiny cells. A keypoint with no visible labels in the test split will give NaN metrics ([07](07-training-and-monitoring.md#health-rules)).

## Export

`POST /datasets/{sid}/exports` with `{backend, options}` → job → `datasets/<sid>/exports/<backend>/`:

```
exports/<backend>/
  export_manifest.json     # backend, adapter version, framework version target, options, conversions used,
                           # item list: (video_id, frame_index, split) ↔ exported file path + image sha256 + phash
  <framework-native files> # see 06 per backend
  checks.json              # automated check results (below)
```

Rules every exporter follows:
1. Images are **written by us** from `FrameReader.get(video_id, frame_index)` ([02](02-video-and-frame-access.md#exact-frame-decoding)), losslessly (PNG), with no adjustments, at source resolution. Optional crop/resize is applied explicitly and recorded, and labels are transformed by the same recorded affine.
2. Coordinates are converted from canonical to the framework convention by the adapter's **declared conversion** ([02 §Pixel convention](02-video-and-frame-access.md#pixel-coordinate-convention)). The conversion name is written into the manifest.
3. Keypoint order is the snapshot skeleton's `order`. The manifest stores `keypoint_id ↔ name ↔ column index`.
4. Our split is passed through. Framework-side random splitting is disabled or overridden.
5. The export is **deterministic**: the same snapshot + options give byte-identical label files. Image hashes are the same as long as the decoder version is unchanged, and the manifest records the PyAV/FFmpeg version.
6. Images are de-duplicated across exports of the same snapshot (hardlinks into `datasets/<sid>/images/` where the filesystem allows), so exporting to several frameworks doesn't multiply disk use.

## Review viewer (read-back)

**The defining property: it reads the exported files from disk, using a code path independent of the labeling UI.**

```
export dir ──► adapter.read_back()  ──► ReviewItem(image_path, keypoints[(name, x, y, vis)], boxes, split, source_ref)
                 │ uses the framework's own loader when we can import it in the main env
                 │   (sleap-io for .slp; pandas with DLC header semantics for DLC/LP CSV; YOLO txt parser)
                 │ or runs a tiny "dump what you see" script in the framework's worker env (06 conformance)
                 ▼
         frontend Review page: renders the exported PNG (not our frame server!) + read-back coordinates
```

UI:
- **Grid** of thumbnails (virtualized) with points drawn: filter by split, group, video, keypoint, check result. Click to open the **detail view**: full-res exported image, zoom/pan (shared viewer component), keypoint labels, and the source `(video, frame)` link.
- **Compare toggle** in the detail view: overlay the current labels (from the project's label files) on the read-back labels. Any difference > 0.01 px or in visibility is highlighted. Normally there are none. When there is one, it means the export or the read-back has a bug, or the labels changed after the snapshot (shown as "edited since snapshot").
- **Montage export**: write labeled-image PNGs/a PDF contact sheet per group (like DLC's `check_labels`) for offline review or sharing.
- **Augmentation preview** (optional, M5+): for backends that expose their augmentation pipeline, show a few augmented samples as the framework will produce them. This catches problems like flips without `flip_idx` / symmetry pairs.

## Automated checks

Run at snapshot creation (framework-agnostic) and at export (framework-specific). Results go to `checks.json`, show as a check list in the review page, and feed training pre-flight ([07](07-training-and-monitoring.md#lifecycle)).

| Check | Level | Description |
|-------|-------|-------------|
| `frame_identity` | error | Exported image phash == stored frame phash from the verification pass ([02](02-video-and-frame-access.md#frame-identity)) |
| `roundtrip_coords` | error | Read-back coordinates == snapshot coordinates (after inverse conversion) within 1e-6 px |
| `keypoint_order` | error | Read-back keypoint names/order == snapshot skeleton order |
| `out_of_bounds` | error | A visible point outside `[-0.5, W-0.5]` |
| `nan_coords` | error | A visible point with NaN/Inf |
| `duplicate_items` | error | The same (video, frame) appears twice |
| `split_leakage` | warn | The same moment, or adjacent frames (< N apart) of the same video, appear in both train and test when the strategy should prevent it |
| `empty_split` | error | Test (or val, if requested) split is empty |
| `keypoint_absent_in_split` | warn | A keypoint has 0 visible labels in a split (→ NaN metrics) |
| `low_count` | warn | Fewer frames than `capabilities.min_labeled_frames` |
| `imbalance` | info | One group/video contributes > X% of the items |
| `stale_labels` | info | Labels changed in the project since the snapshot was made |
| `reprojection_outliers` | warn | Multi-view items with reprojection error > threshold ([05](05-calibration-and-multiview-geometry.md#qa-uses)); suspects marked "likely wrong view" |
| `calibration_mismatch` | warn | A calibrated group whose *median* reprojection error is over the threshold: the calibration or camera assignment is probably wrong, not single labels |
| `suspicious_swap` | info | Left/right symmetric pairs appear swapped relative to neighbors (heuristic) |
| `symmetry_missing` | warn | Flip augmentation is on but no symmetry pairs are defined |
| `missing_bbox` | error | YOLO pose/detect exports only: a frame in the snapshot has no hand-drawn box |
| `bbox_bounds` | error | A box lies outside the image or has zero area |
| `image_mode` | error | Exported image size/channels differ from the source video |

## Module layout

```
backend/skellyclicker/datasets/
  selection.py      # SnapshotSelection → items
  splits.py         # strategies, stable extension, leakage checks
  snapshot.py       # create/load, stats
  export.py         # common export driver (images, dedupe, manifest), calls adapter.export
  review.py         # read_back orchestration, paging, compare with current labels
  checks.py         # check registry + built-ins
  montage.py
frontend/src/features/datasets/
  SnapshotBuilder.tsx   SplitPreview.tsx   ExportPanel.tsx   ReviewGrid.tsx   ReviewDetail.tsx   ChecksList.tsx
```

## Testing

- Golden export tests per backend, using the barcode/bright-pixel fixtures ([06 §Conformance tests](06-model-backends.md#conformance-tests-run-for-every-backend-in-its-env-in-ci-where-a-gpu-isnt-needed)).
- Deliberately broken exports (shifted by 0.5 px, wrong keypoint order, off-by-one frame) → the matching checks fail. This tests the tests.
- Split stability: extend a snapshot 5 times → the original test items never move.

## Status

- **UI (built):** the **Datasets** tab (`frontend/src/features/datasets/`): snapshots newest first; a new snapshot (groups, frame status, a per-video cap, split strategy, test fraction, seed) with a live dry-run preview of the counts and checks (`SnapshotForm`, also used by the Train dialog); a snapshot's page (selection, split, counts per split and keypoint, checks, labels changed since, the models and iterations that trained on it); its DeepLabCut export (make it, folder, checks) and the review grid: exported PNGs with the labels read back from the exported files drawn on (SVG, +0.5 px for the pixel-center convention), filter by split, paging, a large view with coordinates. e2e: `frontend/tests/e2e/m2-datasets.spec.ts`.

**M2 step 1 (backend, built):** `datasets/` (`models.py`, `selection.py`, `splits.py`, `snapshot.py`, `checks.py`, `export.py`), the DLC adapter's dataset half (`backends/dlc/adapter.py`), `api/datasets.py`, and `skellyclicker dataset list|snapshot|export`.
- Snapshot ids are readable and numbered per project, `<project>_dataset_<n>` (`core/readable_ids.py`: lower-case slug of the project name; the number is taken by creating the folder, so it's never reused while the folder exists; a dry run takes none).
- Snapshots: `datasets/<sid>/snapshot.json` (JSON only for now, no `items.parquet`), with the frozen skeleton, the videos' paths and sizes, each item's observations, and `frame_dhash` from the verified index. Default selection: complete frames, every label origin, active keypoints.
- Splits: blocks (a moment at least; the whole video, group or tag for those strategies; `by_video` keeps a synchronized group together when `unit=moment`) shuffled with the seed and filled into test then val; stratified per group by default; the last block goes to training if nothing has. Extensions keep the parent's splits, and a new view of an old moment joins it. `manual` takes `"<video_id>:<frame>" → split`.
- Snapshot checks built: `duplicate_items`, `nan_coords`, `out_of_bounds`, `empty_split`, `keypoint_absent_in_split`, `split_leakage` (moments across splits; frames < 5 apart in train and test: info for random splits, warn otherwise), `low_count` (20), `imbalance` (> 50 % from one video), `stale_labels` (as `stale_items` on the snapshot detail). Export checks: `keypoint_order` (config and every CSV row), `roundtrip_coords` (1e-6 px, absent stays empty), `frame_identity` (exported PNG pixels' exact hash == the verified index's `content_hash`; unverified videos fall back to this export's own decode, reported as info), `image_mode`, plus `missing_items`.
- Export driver: PNGs written once per snapshot in `datasets/<sid>/images/<video_id>/<frame>.png` and hardlinked into each export; the export is built in a temporary folder and moved into place; `export_manifest.json` (+ decoder versions), `checks.json`.
- DLC: `config.yaml` (engine pytorch, bodyparts in snapshot order, skeleton edges, `video_sets` keyed by `videos/<group>_<stem>.<ext>` symlinks so each `labeled-data` folder name is unique and matches DLC's lookup by stem), `labeled-data/<name>/img<N>.png` (DLC's own zero-padding) + `CollectedData_<scorer>.csv` (three header rows, three index columns), `skellyclicker_split.json` (train/test/val image lists for the worker to hand to `create_training_dataset`). The `.h5` needs PyTables, so the worker writes it. Absent points are empty; occluded keep their coordinates (DLC has no visibility). DLC has no val split: val images are listed but not trained on.
- Tests (`backend/tests/api/test_datasets.py`): every exported image's bright pixel is exactly at its read-back nose label (rotation and odd-resolution fixtures included); re-export is byte-identical; five extensions never move the first items; a half-pixel shift, swapped bodyparts and an off-by-one image each fail exactly their check.
- Not yet: the frontend (snapshot builder, split preview, review grid/detail, checks list), montage export, augmentation preview, `suspicious_swap`, `symmetry_missing`, `items.parquet`, loading the export with DLC's own loader in its worker env (06 conformance).

## Open questions

- Should a snapshot be able to **include frames from another project** (shared skeleton)? This is useful for pooling datasets across studies. This plan says not yet. Importing the other project's labels is the supported route.
- Should crop-to-ROI (e.g. a fixed crop around the eye) be a snapshot option? It is likely useful for the pupil models. The design supports it (rule 1).
