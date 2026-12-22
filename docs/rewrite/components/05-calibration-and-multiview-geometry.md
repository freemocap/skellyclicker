# 05 · Calibration & Multi-view Geometry

[← Plan overview](../README.md)

## Status

**M3 step 1 (backend: calibration import and camera matching, built).**
- **numpy only, no OpenCV.** OpenCV must never be imported into the backend process (its FFmpeg clashes with PyAV's), so `geometry/camera.py` implements OpenCV's formulas itself: `projectPoints` (pinhole, 4/5/8 coefficients incl. the rational model; thin-prism/tilt refused) and `undistortPoints` (the same fixed-point iteration, run to convergence instead of 5 steps), plus `rodrigues`. Like OpenCV, skew isn't modelled: a K with skew is refused at import. The browser port must use the same formulas (step 2).
- **Reading** (`geometry/calibration_io.py`): one reader for anipose and both FreeMoCap layouts (all use per-camera `size` = [w, h], `matrix`, `distortions`, Rodrigues `rotation` + `translation`, world → camera). Newer FreeMoCap files' `world_orientation`/`world_position` must agree with them (Rᵀ, −Rᵀt) or the import fails. Format: `freemocap` (world fields or `board.square_length_mm`), `freemocap_anipose` (`charuco_square_size`), else `anipose`; units mm for FreeMoCap, `arbitrary` for anipose. `fisheye = true` is refused for now. Checked on every FreeMoCap calibration in `~/freemocap_data/calibrations` (test skipped when absent).
- **Stored** (`geometry/calibration.py`): `groups/<gid>/calibration.json` = `Calibration` (cameras copied, source path + sha256, format, units, reported reprojection error) + `assignment: video_id → {camera_id, rescale, matched_by: name|user|test}`; `VideoGroup.calibration_id` links it. Synchronized groups only. `camera_id` is the TOML section name, `name` the camera's `name` field.
- **Matching:** by name on import, against the video's file stem and `camera_id`: the camera's `name` equal to one beats its section id equal to one (section ids are often generic, `cam_0`), which beats "the video name ends with it" (`…_synced_Cam2` ↔ `Cam2`); only unique matches are taken. Re-import keeps earlier assignments whose camera id still exists; adding videos matches new ones by name; removing a video frees its camera. States `calibrated | needs_match | size_mismatch` per active video (`none` = no calibration). A uniform rescale (same aspect within half a pixel) is `size_mismatch` until the user sets `rescale`; then K scales with pixel *edges*: `f' = s f`, `c' = s (c + 0.5) − 0.5`.
- **Assignment test** (`geometry/matching.py`): every injective camera ↔ video assignment among size-compatible pairs (≤ 50 000), scored by the median over labeled points of their mean reprojection error. Points: independent (`human`/`imported`), **visible** observations at the same shared moment (sync offsets applied) in ≥ 2 views, at most 300. Returns the best 5 and `ambiguous` (runner-up within 2×); applying one is a normal `PUT …/assignment` with `matched_by: test`.
- **Triangulation** (`geometry/triangulate.py`): batched DLT in undistorted normalized coordinates (translations scaled by the rig size for conditioning), reprojection errors, invalid if behind any observing camera, leave-one-out errors.
- **API** (`api/calibration.py`): `GET/POST/DELETE /groups/{gid}/calibration`, `PUT /groups/{gid}/calibration/assignment`, `POST /groups/{gid}/calibration/match-test`; errors `calibration_invalid`, `not_synchronized`, `no_calibration`, `not_enough_labels`, `no_compatible_camera`, `too_many_assignments`; event `calibration.changed` on `group:<gid>`. `GET` gives each view's camera at the video's own size (K already rescaled), so the browser needs no rescale logic.
- **Tests:** `backend/tests/geometry/test_geometry.py` (round trips, exact and noisy triangulation, leave-one-out, readers and their refusals, name matching, shuffled-assignment recovery), `backend/tests/api/test_calibration.py`. Synthetic rigs and TOML writer: `skellyclicker.geometry.testing`.

**M3 step 2 (frontend: calibration dialog, browser geometry, epipolar guides, built).**
- **Browser geometry** (`frontend/src/features/geometry/camera-geometry.ts`): the `sfn26` port, extended to k3 and the rational model and changed to follow the backend formula for formula (undistortion to convergence, DLT with translations scaled by the rig size, Jacobi on AᵀA instead of SVD). The DLT returns null when a point falls behind any observing camera.
- **Shared vectors:** `uv run python -m skellyclicker.geometry.test_vectors` writes `frontend/tests/unit/geometry_test_vectors.json` (synthetic cameras only: strong distortion, rational model, a portrait FreeMoCap-like camera with fold-back, a rescaled camera). pytest checks the file is current; vitest (`tests/unit/camera-geometry.test.ts`) checks projection, undistortion, triangulation (missing views, noise), valid radius, depth range and epipolar polylines to 1e-6 px.
- **Epipolar curves** (`geometry/epipolar.py`, mirrored in TS): the source pixel's ray sampled at 256 geometric depths over 1%–20× the rig size, projected with distortion; samples behind the camera or past the **valid radius** split the curve. Valid radius = where the radial distortion first stops growing (scanned in 0.002 steps), and at most 1.2× the undistorted image corners. Drawn clipped to the image.
- **Calibration dialog** ("Calibration…" on synchronized groups, Project page; `features/calibration/CalibrationDialog.tsx`): import (path + picker), source/format/reported error, per-view camera select with state chip and "matched by", a rescale checkbox for uniform rescales, unused cameras, "Test assignments" with the ranked candidates ("Use" applies one), replace, remove. Cache: `calibration` tag; event `calibration.changed` invalidates it.
- **Label tab:** `useGroupGeometry` fetches the calibration once per group. `EpipolarLayer` draws, in each calibrated view, one dashed curve per other calibrated view where the active keypoint is placed (any origin, not absent), in that view's color with its name. `t` toggles (`toggle.epipolar`, also in the keypoint rail; remembered per group). A banner names views where geometry is off and why. Not drawn in Focus thumbnails.
- **Tests:** e2e `frontend/tests/e2e/m3-calibration.spec.ts` (import, name match, hand match, banner, curves, `t`, removal).
- **Not yet (after step 2):** see step 3.

**M3 step 3 (projections, reprojection errors, accept, built). README M3 acceptance passes** (`m3-calibration.spec.ts`, "two clicks project into the third view").
- **Independent observations:** origin `human` or `imported` with a position (visible **or occluded**). Accepted projections and predictions never triangulate. (The assignment test uses visible ones only.)
- **Moment geometry**, twice with the same rules: `geometry/moment.py` (server: `GET /groups/{gid}/geometry/moment?frame=`, and accepting) and `frontend/src/features/geometry/moment.ts` (browser: recomputed from the labels on screen at every edit, no round trip). Hidden views of a synchronized group count: the browser uses each view's labels at the moment whether or not its image is loaded.
  - ≥ 2 independent views → 3D point. Views with no observation of the keypoint get a **projection** if it is in front of the camera and inside the image. Independent views get their **reprojection error**.
  - **Which view is wrong:** with ≥ 3 independent views, each is left out in turn and both are kept: `loo` (its error against the others' point) and `others` (the others' mean error without it). With 3 views `loo` alone misleads (each good view's point is pulled by the bad one), so a view is marked **suspect** when some error is over the threshold and leaving it out makes the others agree best, within the threshold. Both are in the shared vectors.
- **Threshold:** `ProjectSettings.reprojection_threshold_px` (default 5; no UI yet).
- **Label tab:** projections are a dashed ring in the keypoint's color (`ProjectionLayer`, under the markers, shown with the markers). The keypoint rail shows the active view's error per keypoint (amber over the threshold, red ⚠ when suspect) and `◌` for a keypoint with a projection here. **`y` accepts the active view's projections, `Shift+Y` every view's** (doc said `p`, which is the predictions toggle). Accepting is `POST /groups/{gid}/geometry/accept-projections {frame, video_ids?, keypoint_ids?}`: the server recomputes from stored labels and writes one `accept_projections` action (one undo step), `origin=accepted_projection`, `source_ref=calibration:<id>`, only into views without a label. The result shows as a short note over the views.
- **Snapshots** already include `accepted_projection` by default (`DatasetSelection.origins`), which is the "allowed by default" option.
- **Tests:** `backend/tests/api/test_calibration.py` (moment, accept, undo, suspect), `frontend/tests/unit/moment-geometry.test.ts`, e2e acceptance above.
- **Not yet (after step 3):** see step 4.

**M3 step 4 (reprojection QA, built).** `geometry/qa.py` `reprojection_qa(group, calibration, label rows, threshold)` triangulates every moment of the group in one batch (same rules as the moment geometry, active keypoints only) and gives each independent label its error and `suspect` mark. It takes plain label rows, so the live labels and a snapshot's frozen observations use the same code.
- **Threshold:** set in the Calibration dialog ("Reprojection check" → Error threshold). It is project-wide (`ProjectSettings.reprojection_threshold_px`, `PATCH /project`) and used by the rail, the frame list, the dialog and the dataset checks.
- **Calibration health:** `GET /groups/{gid}/geometry/qa?limit=` returns the median error over all labels, counts, per-keypoint median/95%/max, and outliers worst first. Each keypoint also carries a histogram: 20 equal bins over [0, 2 × threshold) and one overflow bin. It is shown in the Calibration dialog as an error-distribution chart (one row per keypoint on a shared px axis, a dashed threshold rule, bins past it in the warning color, "⚠ N over" per row, a hover tooltip, and the stats table under "As a table"): the median is green under half the threshold, amber under it, and red over it, with a hint to check the assignment. Each outlier links to `/label/<gid>?frame=<shared>&video=<vid>`; synchronized groups now honour `?video=` once, after prefs load, then drop it.
- **Labeled-frame list:** each row's largest error, with ⚠ for the suspect view (`FrameSummary.reprojection_error_px` / `reprojection_suspect`). It is sortable, filterable with "Error > N px", and in the CSV (two columns, added only when some row has an error). The column and filter appear only for calibrated groups.
- **Dataset checks (09):** `reprojection_outliers` (warn) lists labels in the snapshot over the threshold, worst first and marked "likely wrong view". `calibration_mismatch` (warn) fires when a group's median is over the threshold.
- **Tests:** `test_calibration.py` (QA endpoint, frame list, threshold, both checks, a swapped assignment), `progress.test.ts`, and e2e `m3-calibration.spec.ts` "reprojection check and error threshold".
- **Not yet:** distinct accepted-projection glyph (deferred: shared glyph is fine for now); prediction-aware suggestions (M4+); drag a projection to accept it at the drop point; DLC 3D pickles; fisheye; a hand-run walkthrough on a real FreeMoCap recording.

## Purpose

For **synchronized** groups with optional calibration, use multi-view geometry to make labeling faster and more consistent:

1. Once a point is labeled in one view, draw its **epipolar line** in every other view. The point must lie on that line.
2. Once it is labeled in two or more views, **triangulate** it and show its **reprojection** in the remaining views as a suggested label.
3. Use **reprojection error** to flag inconsistent labels ([09](09-dataset-export-and-review.md) QA and the labeled-frame list filter).

Everything still works without calibration. Synchronized groups then just get a shared timeline.

## Calibration import

| Format | Source | Notes |
|--------|--------|-------|
| FreeMoCap `*_camera_calibration.toml` (anipose-style) | FreeMoCap `synchronized_videos/` layout | Per camera: `name`, `size`, `matrix`, `distortions` (k1,k2,p1,p2,k3), `rotation` (Rodrigues), `translation` |
| FreeMoCap `*_calibration.toml` (newer layout) | `videos/synchronized/` | Same fields, possibly different keys. Support both, per FreeMoCap's `calibration_toml.py` (see `sfn26` handoff references) |
| anipose `calibration.toml` | anipose projects | Same structure as above |
| DLC 3D `camera_matrix/*.pickle` + `stereo_params` | DLC 3D projects | Stereo pairs only; optional, later |
| JSON (our own canonical) | export/import | Written on import, so the project doesn't depend on the source file staying put |

The canonical model, stored in the group's `calibration.json`:

```python
class CameraModel(BaseModel):
    camera_id: str
    image_size: tuple[int, int]       # (width, height) the calibration was made at
    K: list[list[float]]              # 3x3
    dist: list[float]                 # OpenCV model (k1,k2,p1,p2,k3[,k4,k5,k6]); fisheye model flag below
    model: Literal["pinhole", "fisheye"] = "pinhole"
    R: list[list[float]]              # world→camera rotation
    t: list[float]                    # world→camera translation (units below)
    units: Literal["mm", "m", "arbitrary"]

class Calibration(BaseModel):
    calibration_id: str
    source_path: str
    source_hash: str
    cameras: list[CameraModel]
    assignment: dict[str, str]        # video_id → camera_id (see matching)
```

Calibration pixel convention: OpenCV, with centers at integers. This matches our canonical label convention ([02](02-video-and-frame-access.md#pixel-coordinate-convention)), so no offset is needed.

## Camera ↔ video matching

From the `sfn26` design (`V_Ambiguous` → `CameraMatch` mockups):

- Auto-match by name (`cam_0` ↔ `…cam_0.mp4`, or TOML `name` ↔ file stem).
- Validate image size: a video size ≠ calibration `image_size` → state `size_mismatch`. Allow an explicit "video is a uniform rescale of the calibration" option that scales K.
- If it is ambiguous, the user picks. **Test assignments**: once one point is clicked in every view, every permutation is triangulated and scored by reprojection error, and the best is preselected.
- The assignment is saved in SkellyClicker data. The source TOML is never modified.

Per-camera state: `calibrated | none | needs_match | size_mismatch`. Geometry features turn on only for `calibrated` views. A banner says why the rest are off.

## Geometry operations

### Shared implementation, two languages

- **Python reference** (`backend/skellyclicker/geometry/`): undistort points (`cv2.undistortPoints`), DLT triangulation (with optional robust refinement), projection with distortion (`cv2.projectPoints`), fundamental matrices, epipolar curves.
- **TypeScript runtime** (`frontend/src/features/geometry/camera-geometry.ts`): ported from `sfn26`'s `labeling/camera-geometry.ts`, which already implements distortion-aware `projectPoint`, `pixelRay`, `triangulate` and `epipolarPolylines`. This runs in the browser so guides update every frame with no round trip.
- **Agreement is tested.** A shared `geometry_test_vectors.json` (generated by Python from real FreeMoCap calibrations plus synthetic cameras with strong distortion and non-identity rotations) is checked by both `pytest` and `vitest` to 1e-6 px.

### Epipolar guides

- With lens distortion, the epipolar "line" in pixel space is a **curve**. Sample the ray from the source view at depths along its valid range, project each sample into the target view with distortion, and draw a polyline (the `sfn26` approach). Clip it to the image.
- Draw one curve per other view that has an observation of the active keypoint, in that view's color. Where two curves cross in a third view is a strong placement hint.
- Toggle with `t`. Shown only for the active keypoint, to keep views readable.

### Triangulation & reprojection suggestions

- Inputs: **independent** observations for the keypoint at this moment. Only `origin ∈ {human, imported}` counts. Accepted projections are excluded, so the suggestions don't reinforce themselves.
- ≥ 2 independent views → DLT triangulation in undistorted normalized coordinates → 3D point. Then:
  - Reproject into **unlabeled** views → dashed-ring suggestion glyph ([04](04-labeling-workspace.md#observation-glyphs)).
  - Reproject into **labeled** views → reprojection error per view, shown in the inspector. Views above a threshold (default 5 px, configurable) are highlighted.
- ≥ 3 views → also leave-one-out errors to find *which* view is likely wrong.
- **Accept projection** (`y` for the active view, `Shift+Y` for all views; `p` was planned but is the predictions toggle) → an Observation with `origin=accepted_projection` at the projected coordinates. It is stored, used for training if the snapshot allows it (a per-snapshot option, default **allowed**), and never used for triangulation.
- Projections outside the image, or behind the camera, are not shown. The inspector says "projects outside view".

### Prediction-aware suggestions (M4+)

When an on-the-fly model is loaded ([08](08-inference.md)):
- Use predictions in other views as *weak* evidence: triangulate human observations plus high-confidence predictions to propose a point in a view with no human label. These suggestions are drawn differently (diamond inside a dashed ring).
- Show "prediction disagrees with epipolar constraint" when a prediction is more than N px from the epipolar curve of a human observation. This feeds the frame suggestions ([08](08-inference.md#frame-suggestions)).

### Not in scope: suggestions across time

Suggestions come only from other camera views of the same moment. Suggesting positions on neighboring frames (optical flow, tracking) was considered and left out (README §10, decision 4).

## QA uses

- Labeled-frame list filter: "max reprojection error > X px".
- Dataset checks ([09](09-dataset-export-and-review.md#automated-checks)): per-keypoint distribution of reprojection error over all multi-view labeled moments. Outliers are listed with links.
- Group calibration health: the median reprojection error over all labeled moments is a sanity check of the calibration itself. If it is high everywhere, the calibration or camera assignment is probably wrong.

## API

See [03 §Calibration & geometry](03-backend-api.md#calibration--geometry-05). The frontend fetches camera models once per group and computes guides locally. The backend computes server-side QA (batch reprojection errors) for lists and dataset checks.

## Module layout

```
backend/skellyclicker/geometry/
  calibration_io.py     # TOML/JSON readers, format detection, canonicalization
  camera.py             # CameraModel helpers: project, undistort, rays
  triangulate.py        # DLT, robust refine, leave-one-out
  epipolar.py           # curves
  matching.py           # assignment test via permutations
  qa.py                 # batch reprojection errors over labels
  test_vectors.py       # generates shared JSON vectors
frontend/src/features/geometry/
  camera-geometry.ts    # ported from sfn26
  useMomentGeometry.ts  # memoized triangulation/projection for the current moment
```

## Testing

- Synthetic scene: random 3D points and cameras → project → triangulate → recover within 1e-6 (no noise) and stay bounded under noise.
- Real FreeMoCap calibration fixture (the `freemocap_test_data` 3-camera recording referenced in `sfn26`): the walkthrough acceptance test from README M3.
- Matching: shuffle the assignment → the permutation test recovers the truth.
- Python ↔ TS vector agreement.
- Against OpenCV itself (`backend/tests/geometry/test_opencv_reference.py`): the shared vectors' inputs are recomputed with `cv2.projectPoints`, `cv2.undistortPoints` (same convergence criteria), `cv2.Rodrigues` and `cv2.triangulatePoints`, and the epipolar curves are checked to lie on the lines of a fundamental matrix OpenCV estimates from correspondences. Both our Python and the committed vectors file are compared, so the browser port is held to OpenCV transitively. OpenCV runs in a subprocess (never in the backend process) and is a dev dependency only; the tests skip without it. Two known differences, by design: with noisy pixels our DLT conditions the translation column, so its points differ slightly from OpenCV's unconditioned DLT (reprojection errors within 5%; with the same conditioning they agree to rounding); and a pixel beyond where a lens's distortion folds back has no undistorted point, so neither answer there is compared.

## Open questions

- Should calibration be *created* inside SkellyClicker (charuco detection), or only imported? This plan says **import only**. FreeMoCap/anipose already do calibration well.
- Units: geometry is unit-agnostic for labeling purposes. 3D values in mm appear only in the inspector. OK?
