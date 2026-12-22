# 04 · Labeling Workspace

[← Plan overview](../README.md)

## Purpose

The screen where people spend most of their time. It has to be **fast, exact, and keyboard-driven**: place, move and clear points on one or many views, zoom and pan without losing precision, adjust brightness and contrast without changing the data, see predictions and projections, and always know what's labeled and what's left.

## Layout

Based on the `sfn26` mockups (`docs/mockups/skellyclicker-multicamera/Workspace.dc.html`) and FreeMoCap's workspace grammar. All panes use the SDK's `ResizablePanels`.

```
┌ Toolbar: group ▸ video/camera · frame N / total · layout (Grid|Focus|Single) · overlays · image adj ┐
├──────────────┬──────────────────────────────────────────────────────────┬────────────────────────┤
│ Left rail    │  View area                                               │ Right rail             │
│ · Groups     │   Grid: all views equal                                  │ · Keypoint list         │
│ · Labeled-   │   Focus: active view large + thumbnails                  │   (per-view glyphs)     │
│   frame list │   Single: tabs per view                                  │ · Inspector (active pt) │
│ · Queue      │                                                          │ · Predictions panel     │
├──────────────┴──────────────────────────────────────────────────────────┴────────────────────────┤
│ Timeline: scrubber · per-keypoint coverage lanes · labeled-frame ticks · prediction confidence strip │
├────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Bottom log panel (SDK BottomLogPanel, collapsible)                                                 │
└────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Synchronized group:** one shared frame index and scrubber, all views shown. The **active view** (outlined) gets keyboard zoom/pan and receives clicks.
- **Unsynchronized group / single video:** one video at a time (Single layout), with a video picker. Grid is allowed but views step independently.
- Layout, pane sizes, overlay toggles and image adjustments are remembered per group (local storage, plus a project setting for defaults).

## Rendering stack (per view)

```
<div class="view">                         ← CSS size; receives pointer/wheel events
  <canvas class="image">                   ← WebGL2: frame texture + adjustment shader
  <svg class="overlay" viewBox="…">        ← labels, predictions, projections, epipolar lines, edges
</div>
```

- **One affine `viewTransform`** (scale `s`, translate `tx, ty`) maps image space to view space. Both layers use it: the WebGL canvas through a uniform, the SVG through `<g transform>`. There is no separate math per layer, so they can't drift.
- The image texture uses **nearest-neighbour** sampling when `s ≥ 1` (individual pixels are visible when zoomed in, which matters for precise placement) and linear filtering when `s < 1`. This can be toggled.
- Overlay glyph sizes are given in **screen pixels**. They are divided by `s`, so markers don't grow when zooming (as `sfn26`'s `useImagePixelsPerScreenPixel` does).
- Frames are decoded from the backend response into `ImageBitmap` off the main thread. Textures are reused.

### Zoom, pan and coordinate mapping

Canonical image coordinates (centers at integers, see [02](02-video-and-frame-access.md#pixel-coordinate-convention)):

```
screen → view:   (px, py) = (clientX - rect.left, clientY - rect.top)
view → image:    u = (px - tx) / s,  v = (py - ty) / s        # corner convention, image texel (0,0) spans [0,1)
image → stored:  x = u * (srcW / texW) - 0.5,  y = v * (srcH / texH) - 0.5
```

`texW/texH` differ from `srcW/srcH` only when a downscaled frame is shown. The `-0.5` turns corner space into center space. This function lives in one module (`coords.ts`), and both rendering and hit-testing import it.

- **Wheel** zooms around the cursor (the image point under the cursor stays fixed). Range 0.1×–40× (the current range is 1–10× via `ZOOM_STEP 1.1`; here it is extended, with the same step factor by default).
- **Keyboard zoom** (`q`/`e`) zooms around the last cursor position if it is inside the view, else around the view center. **Keyboard pan** (`i/j/k/l`) moves 10% of the view per press.
- **Fit / 1:1 / reset** (`r` resets to fit).
- **Synchronized zoom option:** when on, zooming one view zooms the others **around the corresponding epipolar or projected location** when calibrated, or else around the same relative position.
- **Sub-pixel placement**: clicks store float coordinates. At high zoom the user can place between pixel centers. An optional "snap to pixel center" setting exists for workflows that want integers.

Tests (Vitest + Playwright, [02 §Verification](02-video-and-frame-access.md#verification-suite)): click mapping at many zoom/pan states, with and without downscaled textures, at devicePixelRatio 1, 1.5 and 2.

### Image adjustments

**Display-only.** Applied in the WebGL fragment shader on the displayed texture. They are never sent to the backend for export and never baked into images.

| Control | Shader |
|---------|--------|
| Brightness | `c + b` |
| Contrast | `(c - 0.5) * k + 0.5` |
| Gamma | `pow(c, 1/γ)` |
| Invert | `1 - c` |
| Channel isolate / grayscale | per-channel mask or luminance |
| Local contrast (CLAHE) | Not in the shader. Requested from the backend as a **display variant** (`/frames/{i}?display=clahe`). The response is marked display-only, and the frontend still maps coordinates through the same transform |

- The current keys are kept: `1`/`2` brightness −/+, `3`/`4` contrast −/+, `5` reset.
- There are also sliders in the toolbar popover and per-view or global scope (sync across views by default).
- Adjustments are remembered per group. The active adjustment shows in the view corner, so the user can tell when the image differs from the raw frame.
- An "As exported" toggle shows the raw image with all adjustments off.

## Interaction model

- **Active keypoint**: always one is selected, and it is **shared by all views** (as in the current app): placing nose in cam 0 and then clicking cam 1 places nose there too unless the selection moved. `w`/`s` move through the list (wrapping), or click it in the right rail. **Left click** on a view places the active keypoint there. If it already has an observation in that view and frame, the point **moves**.
- **Drag** an existing marker to move it, with a click slop threshold (`sfn26` `CLICK_SLOP_SCREEN_PX`) so drags and clicks aren't confused. Dragging a marker that isn't active makes it active.
- **Right click** clears the active keypoint in that view (or the one under the cursor, as a setting). `u` clears the active point in the active view.
- **Auto-advance** (`c` toggles, **on** by default): after placing, the active keypoint moves to the next keypoint in skeleton order, wrapping after the last, the same as the current app (`data_handler.move_active_point_by_index`). The active view doesn't change.
- **Mark absent**: `x` (new default) sets the active keypoint to `absent` in the active view (see [01 §Observations](01-project-and-data-model.md#observations)). `o` toggles `occluded`, if that is enabled.
- **Frame status**: `complete` is automatic (set when every keypoint has an observation in that view, [01 §LabeledFrame](01-project-and-data-model.md#labeledframe)), so there is no "mark complete" step. `b` flags the moment's views for a second look, or unflags them (back to complete or in progress). The active view's status shows at the top of the keypoint rail, next to its placed count (never in the frame bar, where a changing width would move the scrub bar). `Enter` goes to the next frame that still needs labels (queued, then in progress, then unlabeled), built with the progress panel (step 5). Skipping a frame (excluded from training) gets a key with the progress panel too.
- **Undo / redo**: `Ctrl/Cmd+Z`, `Ctrl/Cmd+Shift+Z`. Undo is per video group: it acts on the group on screen, and each group keeps its own history across restarts. Undoing past the start of the current session asks once.
- **Session history**: a panel lists the sessions that edited the current group (date, duration, label, author, edit count), filterable by author. "Revert session…" shows the dry-run report (changes that would be undone, and conflicts with later sessions) before applying ([01 §Storage](01-project-and-data-model.md#storage-plain-files)).
- **Autosave**: every change goes straight to the backend (`PUT /labels/observations`). The UI updates first and rolls back on error. There is no save button. The indicator shows "Saved" / "Saving…" / "Offline — changes queued".

### Observation glyphs

From the `sfn26` mockup. **Shape** carries meaning; **color** identifies the keypoint. Nothing is drawn within 4 screen px of a point (no fill, no center dot, square line caps), so the labeled pixels stay visible at any zoom; every stroke has a dark underlay so it reads on light and dark images.

| Glyph | Meaning |
|-------|---------|
| Open reticle (ring + four ticks, keypoint number outside, upper left) | Human observation |
| Open reticle + inner ring | Accepted projection / accepted prediction |
| Dashed hollow ring | Live projection from triangulation (not stored) |
| Hollow diamond + confidence-scaled opacity | Model prediction (not stored) |
| ✕ in corner badge for the keypoint | Marked absent in this view |
| Open reticle with a thick lower half | Occluded |

Skeleton edges are drawn between observed points (a toggle). Names (`n`), clicks (`,`) and predictions (`m`) toggle as they do now.

## Bounding-box tool

For detection backends (YOLO detect, YOLO pose, COCO export; [06](06-model-backends.md#yolo-ultralytics-and-other-detectors)). Boxes are **always drawn by hand**. They are never computed from keypoints. Built in M5; shown only when the project's skeleton has `bbox_classes`.

- **Box mode** (`Shift+B` toggles keypoint mode / box mode). In box mode, click-drag on a view draws a box for the active class. The active class is picked in the right rail (like the active keypoint) and cycled with `w`/`s`.
- **Edit:** drag the box body to move it, drag a corner or edge handle to resize, right click or `u` to delete. Handles stay a fixed size on screen at any zoom.
- **Edges are pixel edges.** Box coordinates are stored as the outer edges of the covered pixels in the canonical convention ([01 §BoundingBox](01-project-and-data-model.md#boundingbox)). With "snap to pixel" on (the default for boxes), edges snap to pixel boundaries, so a box always covers whole pixels. The same `coords.ts` mapping is used as for keypoints.
- **Crosshair guides** across the whole view while drawing, to line up edges with the object's extremes when zoomed in.
- **Copy from previous frame** (`Shift+V`): copies the boxes from the last labeled frame of this video as a starting point. They are stored as human boxes once the user confirms the frame (`Enter`).
- Boxes are drawn with the class color, a thin outline, and the class name in a tag on the top edge. Toggle with `,` like other labels.
- Undo/redo, autosave, and frame status work the same as for keypoints. One drag is one undo step.

## Keyboard shortcuts

### Defaults (carried over from the current `video_viewer.py`)

| Key | Action | | Key | Action |
|-----|--------|-|-----|--------|
| `Space` | Play / pause | | `h` | Toggle help overlay |
| `a` / `d` | Previous / next frame | | `u` | Clear active point (active view) |
| `f` / `g` | Previous / next labeled frame | | `c` | Toggle auto-advance |
| `w` / `s` | Previous / next keypoint | | `v` | Accept predictions for this frame/view |
| `q` / `e` | Zoom out / in | | `m` | Toggle predictions |
| `r` | Reset zoom | | `n` | Toggle names |
| `i j k l` | Pan up / left / down / right | | `,` | Toggle labels |
| `1` / `2` | Brightness − / + | | `3` / `4` | Contrast − / + |
| `5` | Reset brightness/contrast | | `Esc` | Close labeling (now: deselect / close popover) |

### New defaults (no conflicts with the above)

| Key | Action |
|-----|--------|
| `Shift+A` / `Shift+D` | −10 / +10 frames (amount configurable) |
| `Shift+F` / `Shift+G` | Previous / next **queued** or suggested frame |
| `Tab` / `Shift+Tab` | Next / previous view (synchronized group) |
| `` ` `` | Next layout (Grid → Focus → Single) |
| `x` | Mark active keypoint absent |
| `p` | Accept projection for active keypoint |
| `t` | Toggle epipolar guides |
| `Enter` | Next frame that needs labels |
| `Shift+X` | Skip / unskip frame (left out of training) |
| `b` | Flag / unflag frame |
| `Shift+B` | Toggle keypoint / bounding-box mode (detection projects) |
| `Shift+V` | Copy boxes from the previous labeled frame (box mode) |
| `Ctrl/Cmd+Z`, `Ctrl/Cmd+Shift+Z` | Undo / redo |
| `Ctrl/Cmd+K` | Command palette (every action, searchable, shows bindings) |

### User-settable bindings

- **Action registry**: every action is `{id, label, category, defaultKeys[], handler, when?}` (e.g. `when: "labeling.viewFocused"`). Menus, the help overlay, the command palette and the settings page are all generated from it.
- **Settings page**: a list of actions, press-to-record a new chord, conflict detection within the same `when` scope, "reset to defaults", and import/export JSON.
- **Storage**: user-level (`keybindings` in `~/.skellyclicker/settings.json`, via `/settings/user`: action id → list of chords, overrides only), not per project, so a person's muscle memory follows them. Per-project overrides are possible but off by default.
- **Key handling** uses `KeyboardEvent.code` for letters (layout-independent physical keys, so `w/a/s/d` stay together on AZERTY) with an option to use `key`. Shortcuts are suppressed while a text input has focus.
- **Browser-reserved keys** (`Ctrl+W`, `Ctrl+T` and so on) are refused in the binding UI with an explanation. The Tauri build ([11](11-packaging-testing-and-migration.md)) can allow more.
- **Hold-to-repeat** for frame stepping, with an acceleration curve, throttled to frame-delivery speed so requests don't pile up.

## Labeling progress

Answers "what has been labeled, where, and what's left". Data comes from `/labels/progress` and `/labels/frames` ([03](03-backend-api.md#labels)).

- **Timeline lanes** under the scrubber: one lane per keypoint (collapsible into one summary lane). Ticks mark frames with a human observation (solid) or an accepted one (outlined). Frame status is shown by tick color (complete / in progress / flagged). Queued frames get a marker above the scrubber. For synchronized groups, each tick shows how many views are labeled, e.g. ⅔.
- **Right rail keypoint list**: for the current frame, each keypoint × view gets a glyph (●/◌/✕/—), the same scheme as the mockup.
- **Labeled-frame list** (left rail): a sortable, filterable table: video/camera, frame, status, # keypoints labeled / total, origins, last edited, note. Filters: status, "missing keypoint K", "has predictions disagreeing > N px", tag. Clicking a row jumps there. Can be exported as CSV.
- **Project/group progress view** (separate page): a matrix of groups × keypoints with counts, complete frames per group, a label-origin breakdown, a frames-labeled-over-time sparkline, and a "dataset readiness" summary against the selected backend's minimums (e.g. "LP needs ≥ N labeled frames"; see [09](09-dataset-export-and-review.md)).

## Prediction and projection overlays

- Predictions for the visible frame (from a batch PredictionSet or the live inference session, [08](08-inference.md)) are drawn as diamonds. A confidence threshold slider hides weak ones. `v` accepts all predictions for this frame/view into observations. Dragging a prediction diamond accepts it at the new location.
- Projections and epipolar lines come from [05](05-calibration-and-multiview-geometry.md). They are toggled with `t`, and the inspector shows reprojection error per view.

## Component breakdown (frontend)

```
src/features/labeling/
  LabelingWorkspace.tsx      # layout, panes, toolbar
  views/
    FrameView.tsx            # one view: WebGL image + SVG overlay + input
    useFrameImage.ts         # fetch/prefetch/cache ImageBitmaps by (video, index)
    useViewTransform.ts      # zoom/pan state, wheel/keyboard handlers
    coords.ts                # the only screen↔image mapping (unit tested)
    imageShader.ts           # adjustments
  overlay/
    ObservationGlyph.tsx  PredictionGlyph.tsx  ProjectionGlyph.tsx  EpipolarLines.tsx  SkeletonEdges.tsx
  timeline/
    Scrubber.tsx  CoverageLanes.tsx
  panels/
    KeypointList.tsx  Inspector.tsx  LabeledFrameList.tsx  QueuePanel.tsx
  state/
    labelingSlice.ts         # active group/video/frame/keypoint/view, layout, toggles
    labelsApi.ts             # server state + optimistic updates
src/features/shortcuts/
  registry.ts  useShortcuts.ts  KeybindingSettings.tsx  HelpOverlay.tsx  CommandPalette.tsx
```

**Status (M1 step 1, built):** `views/coords.ts` (the mapping, unit-tested; also the SDK overlay's half-pixel adapter), `views/imageRenderer.ts` (WebGL2 quad + adjustment shader, nearest-neighbour from 1:1 up), `views/frameCache.ts` (fetch, `X-Frame-Index` check, `ImageBitmap`, LRU, prefetch), `views/useGroupFrames.ts` (wait for all views, 150 ms), `views/FrameView.tsx` (canvas + SVG overlay on one transform; wheel zoom around the cursor; middle-drag or Space+drag to pan; `q`/`e`, `i`/`j`/`k`/`l`, `r`; cursor readout in stored coordinates), and `state.ts` (active view; adjustments `1`–`5`, synced across views, same steps as the current app). The e2e test zooms past 10× onto a barcode frame's bright pixel and checks the readout and the on-screen pixels against its true position. Not yet (from step 1): gamma/invert controls in a toolbar, per-group remembered adjustments, synchronized zoom, the DPR 1.5/2 test runs.

**Status (M1 step 2, built):** placing (left click), moving (drag a marker; 4 px click slop, 10 px grab radius; the dragged keypoint becomes active), clearing (right click, `u`), absent (`x`) and occluded (`o`), the shared active keypoint (`w`/`s`, rail click) with auto-advance (`c`), names (`n`) and markers (`,`) toggles, undo/redo (`Ctrl/Cmd+Z`, `Ctrl/Cmd+Shift+Z`, `Ctrl+Y`) with the earlier-session confirmation, and autosave with "Saving…/Saved/Not saved: …". `labels.ts` keeps unconfirmed edits in a pending list drawn over the server's data (so a refetch that raced an edit can't make a point blink away), folds them into the cache on success and drops them on error. Points are drawn and editable only when a view's image and its labels are both for exactly the requested frame. Glyphs built: human (filled, numbered), accepted (inner ring), occluded (half-filled), absent (✕ badge in the view corner); predictions and projections come with their milestones. `x` also auto-advances (it is a decision about that keypoint, like placing). The "Who's labeling?" prompt (01 §Author) is shown once (`author_asked` in user state), pre-filled from `GET /settings/author-suggestion`; the header button reopens it. e2e: `m1-labeling.spec.ts` checks every edit through the API, that a click at >8× zoom stores the clicked pixel's center within 0.1 px, and that labels survive a reload. Not yet: frame status (`Enter`, `b`), offline queueing of edits (an edit made while the backend is unreachable fails and is rolled back with its error), a setting for right click clearing the point under the cursor, remapping. `Space` currently pans while held; it becomes play/pause with playback, and pan moves to middle-drag only or another key.

**Status (M1 step 3, built):** `features/keys/`: `actions.ts` (the registry: id, category, default chords, whether held keys repeat), `chords.ts` (chords from `KeyboardEvent.code` with modifiers in a fixed order and `Mod` = Cmd on macOS / Ctrl elsewhere; display per platform and, where the browser offers `navigator.keyboard.getLayoutMap`, per layout; reserved browser chords; conflict detection), `useShortcuts.ts` (one handler per workspace; keys go to text fields and open dialogs instead), `ShortcutHelp.tsx` (`h` or `?`, not modal), `KeybindingsEditor.tsx` (Settings → Keyboard shortcuts: record, remove, reset per action or all, conflicts shown on both actions, import/export JSON). Holding a frame key steps only as fast as frames arrive (the acceleration curve is not built). New actions: `Home`/`End` first/last frame, `f`/`g` previous/next labeled moment, `Tab`/`Shift+Tab` views, `b` flag. Not yet: the command palette (`Ctrl/Cmd+K`), the `key` (vs `code`) option, per-project overrides, configurable step size for `Shift+A/D`; `Space` still pans while held (no playback yet). e2e: `m1-shortcuts.spec.ts`.

**Status (M1 step 4, built):** layouts. `layout.ts` `layoutViews()` places every view absolutely (unit-tested): Grid (`fitGrid`), Focus (active view large; the others in a thumbnail strip below or beside it, whichever leaves the large view bigger) and Single (active view only, with a view picker of tabs). Views stay mounted across layout changes, so zoom/pan is kept; hidden views fetch nothing (in a synchronized group their current frame is prefetched, so switching is quick). Thumbnails can't be edited; clicking one makes it the large view. The layout switch is in the frame bar, and `` ` `` (Backquote) cycles Grid → Focus → Single (`layout.cycle`). Defaults: Grid for synchronized groups, Single for unsynchronized ones; a group with one video has no switch. **Unsynchronized groups step each video on its own:** the slider, frame box and URL (`?frame=N&video=<video_id>`) are the active video's; each other video keeps its own frame (shown in the view picker); views activate on click, not hover (hovering would move the slider); `f`/`g` and `b` use the active video only. `labels.ts` now fetches one moment per distinct frame on screen. Remembered per group in local storage (`prefs.ts`): layout, names/markers toggles, image adjustments, active view, and each video's frame in unsynchronized groups. Pane sizes (views | keypoint rail) use the SDK's `ResizablePanelGroup` with a per-group `autoSaveId`. Fixed along the way: keyboard zoom/pan used the view's size from the workspace's last render (stale after a window resize), and quick repeated frame steps could be lost before the URL caught up. e2e: `m1-layouts.spec.ts`. Not yet: the project-level default layout setting, synchronized zoom across views, the left rail (step 5), and collapsing rails into drawers below 1280 px (10).

**Status (M1 step 5, built):** progress. Left rail (`ProgressRail.tsx`, a collapsible pane, "Frames" in the frame bar): per-view counts from `/labels/progress` (labeled, complete with `*` for skeleton-changed, flagged, skipped, queued) and the labeled-frame list: one row per view and frame (view, frame, status, points n/total, origins, last edited, note), sortable by any column, filtered by status (client side) and "missing keypoint K" (`/labels/frames?keypoint_missing=`), the row on screen marked, a click jumps there (making that view active; rows outside a synchronized group's shared range are disabled), and "Export CSV" downloads what the table shows. `/labels/frames` rows now carry `labeled_keypoints`, `origins` and `stale`. Status lane (`StatusLane.tsx`): a canvas under the slider with one tick per labeled position in its worst status (flagged, in progress, complete, skipped; worst wins per pixel column), queued frames marked above, the current position, click to seek. `Enter` (`progress.ts` `nextNeedingLabels`, unit-tested) goes to the next position after the current one, wrapping, that is queued, else in progress, else never labeled; a view needs labels if it has no status or is in progress, so queued frames already complete/skipped/flagged are passed over. `Shift+X` skips the moment's views, or takes the skip off; `b` and `Shift+X` now set all views in one request (`PUT /labels/frames`, one undo step) and unflag/unskip with status `auto` (what the points say; a frame with no points and no note loses its row), so the frontend no longer works out "complete" itself. In unsynchronized groups the lane, `Enter`, `f`/`g`, `b` and `Shift+X` use the active video. e2e: `m1-progress.spec.ts`. Not yet: per-keypoint lanes and the ⅔ per-tick view counts (need a per-frame keypoint bitmask from the backend), per-keypoint × view glyphs in the right rail, origin/prediction/tag filters (M2), editing notes, a queue panel and sampling into the queue (`/labels/sample`), the separate project progress page, and virtualizing the list for very long ones. Enter visits queued frames in slider order, not queue priority.

**Port from `sfn26`:** `LabelImageOverlay.tsx` (glyph rendering, pointer handling, click slop, frame-identity check on place), `useLabelDrag.ts`, the point-file parsing in `labels.ts`. Replace its `PlaybackWorkspace`/`getPresentedFrame` dependency with the backend frame source described in [02](02-video-and-frame-access.md).

## Performance targets

- Input to marker update: < 16 ms (optimistic).
- Frame step with cache hit: < 16 ms. Synchronized 4-view step: < 60 ms (see [02](02-video-and-frame-access.md#performance)).
- Timeline lanes stay smooth at 100k frames × 30 keypoints. They are rendered to canvas from a compact per-frame bitmask fetched once and patched by `labels.changed` events.

## Open questions

- ~~Wait for all views when stepping frames in synchronized groups?~~ Decided: wait for all views, with a 150 ms timeout after which loaded views are shown and the others get a "loading" badge; labeling stays disabled until every view's frame index is confirmed.
- ~~Point-major vs view-major auto-advance?~~ Decided: keep the current behavior: one active keypoint shared by all views, advancing to the next keypoint in skeleton order (see Interaction model).
