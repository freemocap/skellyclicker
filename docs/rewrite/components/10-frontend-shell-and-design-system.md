# 10 · Frontend Shell & Design System

[← Plan overview](../README.md)

## Purpose

The React application that hosts every feature: app shell, navigation, state management, API client, styling, and how it uses the FreeMoCap SDK and design system. The aim is to feel like part of the FreeMoCap family and to reuse shared components instead of rebuilding them.

## Stack

| Concern | Choice | Why |
|---------|--------|-----|
| Language / build | TypeScript (strict), React 19, Vite | Same as `sfn26` and freemocap-ui |
| Styling | `@freemocap/ui/styles.css` + FreeMoCap design-system tokens + plain CSS / utility classes | The FreeMoCap style system is plain CSS with custom properties and utility classes (`freemocap-ui/design-system/README.md`). Don't add a second styling system (no Tailwind/MUI) |
| Shared components | `@freemocap/ui` | `ResizablePanels`, `BottomLogPanel`/`LogTerminal`/`LogStore`, `MetricSeriesChart`, `ButtonSm`, `SettingRow`, `ValueSelector`, `ControlSection`, `NumberField`, `Legend`, `RecordingBrowser`, `ServerConnectionStatus`, `PipelinePanel`, `WorkspaceToolbar` |
| Transport | `@freemocap/client` `TransportService` on the SDK WebSocket (CBOR; SkellyClicker's `skellyclicker_event` kind registered through `kinds`, backend logs as the SDK `log` kind) + generated OpenAPI REST client ([03](03-backend-api.md#typed-client-generation)) | |
| Server state | RTK Query (codegen from OpenAPI) | freemocap-ui already uses Redux Toolkit. This gives caching, invalidation and optimistic updates for labels |
| UI state | Redux Toolkit slices | One store, devtools, matches FreeMoCap |
| Charts | SDK `MetricSeriesChart` (d3) | Already used for training in `sfn26` |
| Image rendering | WebGL2 (small custom wrapper), no three.js | Only need a textured quad + adjustment shader ([04](04-labeling-workspace.md#rendering-stack-per-view)) |
| i18n | FreeMoCap i18n setup, English only at first, with strings extracted from day one | The design system says never hard-code strings. Translation can wait |
| Tests | Vitest (unit), Playwright (e2e, against a real backend with fixture projects) | |

## App structure

```
frontend/
  src/
    app/
      main.tsx              # bootstrap: discover backend URL (same origin, Tauri IPC or ?backend=), store
      AppShell.tsx          # header (project, current author: click to change), nav, workspaces, bottom log panel, connection status
      routes.tsx            # workspaces (below)
      store.ts
    api/
      schema.d.ts           # generated
      api.ts                # RTK Query endpoints (generated + hand-written WS glue)
      ws.ts                 # @freemocap/client TransportService wrapper → dispatches events
    features/
      projects/             # open/create/recents, project settings, skeleton editor
      groups/               # group browser, discover/add recording, tags, relink
      labeling/             # (04)
      geometry/             # (05)
      datasets/             # (09)
      training/             # (07)
      inference/            # (08)
      shortcuts/            # (04)
      settings/             # user settings: author, keybindings, display, environments (06), default paths; first-launch "Who's labeling?" prompt
      jobs/                 # global job tray / activity
    components/             # app-specific shared bits not in the SDK
    styles/
      skellyclicker.css     # app tokens layered on SDK/design-system tokens
  tests/
    unit/  e2e/  fixtures/
```

### Workspaces (top-level navigation)

1. **Project**: groups browser (with tags and stats), add recording, skeleton editor, progress overview.
2. **Label**: the labeling workspace ([04](04-labeling-workspace.md)).
3. **Datasets**: snapshot builder, split preview, export, review ([09](09-dataset-export-and-review.md)).
4. **Train**: setup, run dashboard, run list/compare ([07](07-training-and-monitoring.md)).
5. **Models & Inference**: registered models, batch jobs, pipelines ([08](08-inference.md)).
6. **Settings**: keybindings, display, backends/environments.

A global **job tray** (from the toolbar) shows running jobs from any workspace. The **bottom log panel** (SDK) is always available and filterable by job/run.

When a project opens, the app restores the user's place from remembered state ([01](01-project-and-data-model.md#user-settings-and-remembered-state)): the last group, video and frame in Label, and the last run in Train. File dialogs start in the user's default or last-used folders.

Workspace state (active group, frame, keypoint, layout) is kept in the URL where it makes sense (`/label/:groupId?frame=1284&view=cam_1`). That gives deep links from the review grid, the worst-frames lists and the suggestions queue.

### M0 status

Built: shell (header with project, author and job tray; SDK `WorkspaceTabs`, `ServerConnectionStatus`, `BottomLogPanel` fed by `LogStore` from the SDK `log` kind), project open/create/recents (SDK `RecordingBrowser` for recents), group list and add-recording, a folder/video picker (`PathPicker`, backed by `GET /api/fs/browse`; it remembers the last folder per purpose in user state; Tauri can swap in native dialogs behind the same props), submit buttons that stay disabled with the reason as a tooltip (`SubmitButton`), default group names (the recording folder's name, else "Group N"), a multi-view frame scrubber in Label (plain `<img>` per view, frame in the URL, A/D keys), and the author setting. RTK Query endpoints are generated from `openapi.json` (`npm run api`); the frame endpoint is excluded, since images load through `<img>` and the browser cache. The README M0 acceptance runs as a Playwright test (`frontend/tests/e2e/m0-acceptance.spec.ts`): it decodes the barcode from the image the browser shows, in every view.

Not yet: the labeling canvas (M1, [04](04-labeling-workspace.md)), native file dialogs (M6) and folder discovery, the skeleton editor, restoring the remembered position, the command palette. The production bundle is ~830 kB because the SDK's single entry pulls in its 3D playback code; ask upstream for per-component entry points or `sideEffects: false` before it matters.

## Design system usage

From `freemocap-ui/design-system/README.md`:
- Use **semantic tokens** (`color-bg-*`, `color-surface-*`, `color-text-*`, `color-border-*`, `color-info|success|warning|danger-*`) and domain tokens (`chart-*`, `metric-*`, `log-*`). Never use raw ramps.
- Default theme **Skull** (teal accent, coral danger). Respect the `data-tint` switch once FreeMoCap implements it.
- Copy style: Title Case for panel titles, sentence case for actions, ellipses for in-progress/dialog-opening actions, keyboard hints in parentheses ("Next frame (D / Shift+D for 10)"), no emoji.
- Icons via the design system's icon approach (moving to `mask-image` + `currentColor`).

**SkellyClicker-specific tokens** (in `skellyclicker.css`, layered on top): the keypoint color palette (start from `sfn26` `POINT_COLORS`, checked for contrast on dark video and for color-blind safety), glyph stroke widths, view-active outline. Point colors are per-keypoint in the skeleton and user-editable, with the palette as default.

## SDK dependency management

The SDK is pre-release (`0.1.0-dev.0`, not on npm). Per the SDK's `PACKAGES.md`:
- **Development:** a `file:` dependency on a local SDK checkout. The default is a sibling checkout (`../freemocap_sdk`, the same place the backend's uv workspace expects it, [03](03-backend-api.md#use-of-the-freemocap-sdk-server)); not a deep hard-coded path as in `sfn26`'s `../../../project/repos/sdk`. The SDK packages must be built (`npm run build`) before the frontend installs them.
- **CI and packaging:** install from a **pinned tarball** built from a recorded SDK commit, with the SHA256 recorded in the repo (`frontend/sdk-lock.json`).
- Only public exports are imported (`@freemocap/ui`, `@freemocap/client`, `@freemocap/client/http|images|recording`). Never SDK `src/` paths.
- **Upstreaming:** components that SkellyClicker builds and that are generic (frame viewer with zoom/pan + coordinate mapping, keybinding registry, job tray) are candidates to move into `@freemocap/ui` once stable. `sfn26` carried SDK patches (`docs/sdk-patches/0001-sdk-labeling-overlays.patch` etc.). Review them for what was upstreamed and what is still needed.
- **Fallback:** if a needed SDK component isn't ready, write a local version with the same API and swap it later. SDK readiness must never block a milestone.

## What to port from `sfn26`

| File | Port? | Notes |
|------|-------|-------|
| `src/AppShell.tsx`, `src/main.tsx` | Adapt | Backend discovery (Tauri IPC vs URL), SDK shell composition, connection status |
| `src/ProjectPanel.tsx`, `RecordingPicker.tsx` | Adapt | Recents + native dialogs. Change from "open one `*_project.json`" to discover-recording ([03](03-backend-api.md#groups--videos)) |
| `src/labeling/*` | Port | See [04](04-labeling-workspace.md#component-breakdown-frontend) and [05](05-calibration-and-multiview-geometry.md#module-layout) |
| `src/TrainingDashboard.tsx`, `KeypointTraining.tsx`, `training-state.ts`, `training-workflow.ts`, `CheckpointImages.tsx` | Adapt | Remove STL/pose-validation specifics. Keep the run state machine, recovery, SDK chart/panel use |
| `src/LabelQualityTimeline.tsx` | Adapt | Basis for coverage lanes ([04](04-labeling-workspace.md#labeling-progress)) |
| `src/DatasetQualityPanel.tsx`, `TrainingSetPanel.tsx` | Reference | Ideas for checks/review UI ([09](09-dataset-export-and-review.md)) |
| `src/shell.css`, `labeling/labeling.css` | Adapt | Move to tokens |
| `tests/*.mjs` harness patterns | Reference | Playwright + native WebView inspection patterns for [11](11-packaging-testing-and-migration.md) |
| `PreparationPanel`, `RefinementPanel`, `CandidateReviewPanel`, `CoverageViewer`, `useStlSelection`, `useTargetCrop`, `coverage-projection.ts` | No | ZED/STL/pose specific (out of scope) |

## Backend discovery & auth

There is no auth token ([03](03-backend-api.md#principles)): the backend refuses non-loopback `Host`/`Origin` instead.

- **Browser mode:** `skellyclicker serve` starts the backend and serves the built frontend from the same origin (`http://127.0.0.1:<port>/`).
- **Dev mode:** the Vite dev server proxies `/api` and `/websocket` to the backend (default `http://127.0.0.1:8765`, override with `SKELLYCLICKER_BACKEND`), so the page is same-origin and the backend needs no CORS.
- **Tauri mode (M6):** the endpoint comes through Tauri IPC from the SDK desktop crate (`freemocap-desktop` `BackendProcess`), as in `sfn26`.

## Accessibility & ergonomics

- Everything reachable by keyboard. Focus rings visible. All actions in the command palette.
- Contrast is held by design-system tokens. Keypoint glyphs differ by **shape** as well as color, so they're readable for color-blind users ([04](04-labeling-workspace.md#observation-glyphs)).
- Minimum supported window: 1280×800. Layouts collapse rails into drawers below that.

## Testing

- Unit: `coords.ts`, geometry, shortcuts registry, reducers, label optimistic-update logic.
- E2E (Playwright, against a real backend + fixture project of barcode videos): open project → label → reload → labels restored; zoom click accuracy; keybinding remap persists; training dashboard with the fake backend ([07](07-training-and-monitoring.md#testing)); dataset review shows read-back items.
- Visual regression on key screens (Playwright screenshots, tolerant diff) to catch style regressions from SDK updates.

## Frame viewer: SDK or SkellyClicker?

Checked against SDK `fe06a81`. `@freemocap/ui` already has a **display-only** image overlay: `ImageVectorOverlay`/`AnnotationImage` draw points and edges as SVG in source-image pixels over an image, and `clientToImagePixel`/`imagePixelToClient` map pointer positions through the SVG's transform. It's used for thumbnails, previews and the dataset `ImageCatalog`. It has no pointer interaction (place, drag, select), no zoom/pan, no image adjustments, and draws only round dots. `PlaybackWorkspace` plays Core recordings through browser video elements, so it can't give frame-exact images from our frame server; it isn't a base for labeling.

Decision: build the **interactive labeling view in SkellyClicker** (WebGL image + overlay, [04](04-labeling-workspace.md#rendering-stack-per-view)). Use the SDK overlay for **read-only** displays (review grid, dataset previews, prediction thumbnails). Upstream the generic parts (zoom/pan viewport with coordinate mapping, glyph shapes) once they settle.

**Pixel convention:** the SDK overlay's SVG `viewBox` is `0 0 W H`, so the center of the top-left pixel is at `(0.5, 0.5)`. Our convention (README §4) puts it at `(0, 0)`. Every hand-off adds or subtracts 0.5 in one adapter (`src/labeling/coords.ts`), with a unit test. Proposing an explicit convention option upstream is worth doing.

## Open questions

- ~~RTK Query vs TanStack Query?~~ Decided: RTK Query, to match FreeMoCap.
- ~~Should `@freemocap/ui` host the frame viewer?~~ Decided above: not for the interactive labeling view yet.
