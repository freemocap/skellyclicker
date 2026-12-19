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
| Transport | `@freemocap/client` (WS, CBOR, image decoding) + generated OpenAPI REST client ([03](03-backend-api.md#typed-client-generation)) | |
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
      main.tsx              # bootstrap: discover backend URL (Tauri IPC or ?backend=), token, store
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

## Design system usage

From `freemocap-ui/design-system/README.md`:
- Use **semantic tokens** (`color-bg-*`, `color-surface-*`, `color-text-*`, `color-border-*`, `color-info|success|warning|danger-*`) and domain tokens (`chart-*`, `metric-*`, `log-*`). Never use raw ramps.
- Default theme **Skull** (teal accent, coral danger). Respect the `data-tint` switch once FreeMoCap implements it.
- Copy style: Title Case for panel titles, sentence case for actions, ellipses for in-progress/dialog-opening actions, keyboard hints in parentheses ("Next frame (D / Shift+D for 10)"), no emoji.
- Icons via the design system's icon approach (moving to `mask-image` + `currentColor`).

**SkellyClicker-specific tokens** (in `skellyclicker.css`, layered on top): the keypoint color palette (start from `sfn26` `POINT_COLORS`, checked for contrast on dark video and for color-blind safety), glyph stroke widths, view-active outline. Point colors are per-keypoint in the skeleton and user-editable, with the palette as default.

## SDK dependency management

The SDK is pre-release (`0.1.0-dev.0`, not on npm). Per the SDK's `PACKAGES.md`:
- **Development:** a `file:` dependency on a local SDK checkout (path set through an env var or a `.sdkpath` file, not hard-coded as in `sfn26`'s `../../../project/repos/sdk`).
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

- **Browser mode:** `skellyclicker serve` starts the backend, serves the built frontend from the same origin, and opens `http://127.0.0.1:<port>/?token=…`. The token goes into session storage and is sent as a header.
- **Dev mode:** Vite dev server with `?backend=http://127.0.0.1:8006`, with CORS allowed only for the dev origin (`sfn26` did this in `app.py`).
- **Tauri mode (M6):** endpoint and token come through Tauri IPC from the SDK desktop crate, as in `sfn26`.

## Accessibility & ergonomics

- Everything reachable by keyboard. Focus rings visible. All actions in the command palette.
- Contrast is held by design-system tokens. Keypoint glyphs differ by **shape** as well as color, so they're readable for color-blind users ([04](04-labeling-workspace.md#observation-glyphs)).
- Minimum supported window: 1280×800. Layouts collapse rails into drawers below that.

## Testing

- Unit: `coords.ts`, geometry, shortcuts registry, reducers, label optimistic-update logic.
- E2E (Playwright, against a real backend + fixture project of barcode videos): open project → label → reload → labels restored; zoom click accuracy; keybinding remap persists; training dashboard with the fake backend ([07](07-training-and-monitoring.md#testing)); dataset review shows read-back items.
- Visual regression on key screens (Playwright screenshots, tolerant diff) to catch style regressions from SDK updates.

## Open questions

- RTK Query vs TanStack Query: this plan picks RTK Query to match FreeMoCap. Is there a strong preference either way?
- Does FreeMoCap intend `@freemocap/ui` to host a generic "frame viewer with overlays"? If so, the labeling view should be built there from the start.
