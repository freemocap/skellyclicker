# 11 · Packaging, Testing & Migration

[← Plan overview](../README.md)

## Purpose

How the rewrite is laid out, built, tested, shipped, and how existing users and their data move over from the current app.

## Repository layout

```
skellyclicker/
  backend/
    pyproject.toml            # main app env (no DL frameworks): fastapi, pydantic, av, numpy, pandas, pyarrow,
                              #   opencv-python-headless (geometry), sleap-io, freemocap-sdk-server
    skellyclicker/            # python package (see per-component module layouts)
      app.py api/ core/ video/ geometry/ datasets/ jobs/ inference/ backends/ migrations/ cli.py
    workers/
      common/                 # skellyclicker_worker: protocol, heartbeat, frame access
      frames/                 # skellyclicker-frames: FrameReader + colors (shared with app, see 02)
      dlc/ lightning_pose/ sleap/ yolo/   # pyproject.toml + uv.lock + handlers per framework
    tests/
      fixtures/               # barcode videos (generated, cached), calibrations, legacy CSVs, DLC projects
  frontend/                   # see 10
  native/                     # Tauri shell (M6), ported from sfn26
  tools/                      # dev launcher, openapi export, release scripts
  docs/
    rewrite/                  # this plan
    user/                     # user docs (later: docs site, sfn26 had a Docusaurus skeleton)
  legacy/                     # current app, runnable until removed (see migration)
  pyproject.toml              # workspace root (uv workspace: backend, workers/common, workers/frames)
  poe_tasks.toml              # dev tasks
```

## Development workflow

- `uv sync` at the root → backend env. `npm ci` in `frontend/`.
- `poe dev` → starts the backend (reload on change) + Vite dev server (which proxies `/api` and `/websocket`), and opens the browser. Same idea as `sfn26`'s `poe dev`, but browser-first until M6. Until then: `uv run skellyclicker serve` and `npm run dev` in `frontend/`.
- `poe envs install dlc` (etc.) → builds a worker env from its lockfile ([06](06-model-backends.md#environment-management)).
- `poe openapi` → regenerates `openapi.json` + TS types. CI checks they're current.
- `poe fixtures` → generates barcode videos and caches them in `backend/tests/fixtures/.cache`. They're not committed, since they're deterministic from a seed.

## Packaging & distribution

| Stage | Target | How |
|-------|--------|-----|
| M0–M5 | `pip install skellyclicker` / `uv tool install skellyclicker` → `skellyclicker serve` | The Python wheel includes the built frontend as static files. Worker envs are installed on demand from the app |
| M6 | Desktop app (macOS, Windows, Linux) | Tauri shell + SDK `freemocap-desktop` crate (`BackendProcess`) + SDK PyInstaller bundler for the main backend (the `sfn26` setup: `native/`, `tools/desktop.mjs`, `tools/backend_bundle.py`). Worker envs are **not** bundled; they are installed on first use into the user data dir with a bundled `uv` |
| Later | Signed installers | `sfn26`/`origin/codex/*` branches have a workflow to start from (`build-installers.yml`) |

**Status (M6, first cut built):** `desktop/` (see its README, which has the testers' install steps).
- **Shell:** Tauri 2 + the SDK's `freemocap-desktop` `BackendProcess`. It opens a "Starting…" window, starts the frozen backend, then navigates the window to the backend's own loopback URL. Page, API and WebSocket share one origin, as with `skellyclicker serve`, so the frontend needs no URL/CORS/CSP changes and no Tauri IPC. A startup failure is shown in the window with the log's path. Quitting (or the shell dying) stops the backend.
- **Backend:** `desktop/build_backend.py` builds a clean env from the `desktop` dependency group (no dev tools, no OpenCV) and freezes `desktop/desktop_entry.py` with the SDK bundler. The bundle includes the built frontend (without source maps), the worker projects and the `uv` binary, located by `skellyclicker/frozen.py`. A smoke test runs at the end. The backend is ~300 MB (pyarrow 120 MB); the macOS DMG is 170 MB.
- **Logs:** `<home>/logs/desktop.log`.
- **Worker envs:** built on first use from the bundled sources with the bundled uv. The fingerprint is the same as a checkout's, so existing envs are reused.
- **Legacy import:** the OpenCV frame check is skipped when frozen.
- **Verified on macOS arm64:**
  - the app starts its backend (1–2 s; ~16 s on a first launch while macOS scans it);
  - the WebView connects;
  - killing the shell stops the backend;
  - from the mounted, read-only DMG, the fake worker env installs and the existing DLC env shows as ready.
- **CI:** `.github/workflows/desktop.yml` builds macOS arm64 (dmg), Windows x64 (nsis) and Linux x64 (deb, AppImage), unsigned, with the SDK pinned (`SDK_REF`). It is triggered by workflow_dispatch or a `desktop-v*` tag. **Not yet run.**
- **File dialogs:** native in the desktop app (`@tauri-apps/plugin-dialog`; the remote-origin capability allows `dialog:allow-open` only), the in-page browser elsewhere (`components/PathPicker.tsx`).
- **Not yet:** signing/notarization, Intel macOS, auto-update, first-run walkthrough by a tester on a clean machine, a smaller bundle.

GPU notes:
- Worker env lockfiles have CUDA and CPU variants per platform. macOS gets MPS/CPU where the framework supports it.
- `/backends` shows the detected device, and the health rules warn on CPU training ([07](07-training-and-monitoring.md#health-rules)).

## Test strategy

Layered so that the riskiest contracts (frames, pixels, exports) have the most automated coverage.

| Layer | Tooling | What | Runs |
|-------|---------|------|------|
| Contract: frames/pixels | pytest + barcode fixtures; Playwright | [02 §Verification](02-video-and-frame-access.md#verification-suite): index, exact seek, frame server, click mapping at zoom | Every PR |
| Contract: exports | pytest per worker env | [06 §Conformance](06-model-backends.md#conformance-tests-run-for-every-backend-in-its-env-in-ci-where-a-gpu-isnt-needed), [09 §Checks](09-dataset-export-and-review.md#automated-checks), including deliberately broken exports | Every PR (CPU), per env matrix |
| Contract: geometry | pytest + vitest on shared vectors | [05 §Testing](05-calibration-and-multiview-geometry.md#testing) | Every PR |
| Unit | pytest, vitest | Data model, migrations, splits, health rules, reducers, shortcuts | Every PR |
| API | httpx/TestClient | Routes, jobs, WS | Every PR |
| E2E | Playwright + real backend + fixture project + fake worker | Main user journeys (below) | Every PR (headless) |
| GPU smoke | Self-hosted runner or manual | Real short training + inference per backend | Nightly / pre-release |
| Acceptance | Written walkthroughs per milestone (README §7) on real lab data | Done by a person, recorded in `docs/rewrite/acceptance/` | Per milestone |

E2E journeys:
1. Create project → add a 3-camera synchronized recording → label 3 frames → reload → restored.
2. Import a legacy CSV project → labels match the legacy wide CSV exactly.
3. Snapshot → export (fake backend + DLC exporter) → review grid shows read-back items, checks pass.
4. Fake training run → live chart updates → NaN injected → warning shown → auto-stop.
5. Fake live inference → predictions overlay → `v` accepts → undo.
6. Remap a shortcut → works → persists across reload.

**Fake backend** (`workers/fake/`): a pure-Python worker that implements the protocol with scripted metrics and "predictions" (the barcode bright-pixel location). It runs everywhere and makes the UI/WS/jobs testable without a GPU or frameworks.

CI: GitHub Actions. The matrix is macOS + Windows + Linux for the backend/frontend contract tests (decoders behave differently across platforms, which is exactly what the barcode suite is for), plus Linux for the per-backend env tests.

## Migration from the current app

### Data

The importer ([01 §Importers](01-project-and-data-model.md#importers)) handles:
- Labeling-session CSVs (wide `video, frame, {p}_x, {p}_y`) + `tracked_points.json` / `pupil_tracked_points.json` / `toy_tracked_points.json` etc.
- Machine-label CSVs → PredictionSets.
- Existing DLC projects created by the current app (`labeled-data`, `config.yaml`, trained iterations). Trained DLC models can be **registered as Models** without retraining, so inference works on day one.

**Frame-number check during import.** The current app gets frames by `cv2.VideoCapture.set(POS_FRAMES)` + `read()`. For videos where that seek is inaccurate, existing labels could be attached to a different frame than their number says. The importer:
1. For each labeled `(video, frame)`, decodes the frame both ways (OpenCV seek the way the old app did it, and our exact reader).
2. If they match (phash), it imports as-is.
3. If they differ, it searches nearby frames in our decode for the OpenCV frame's phash and proposes the **corrected frame index**. The report lists every correction for the user to confirm.

This gives a one-time audit of existing datasets, which is useful even apart from the migration.

**Status (M1, built for the CSV importer):** `importers/opencv_frames.py` reads each labeled frame exactly as the current app did (`set(CAP_PROP_POS_FRAMES)` + `read()`) in a **subprocess**: OpenCV's wheels bundle their own FFmpeg, which clashes with PyAV's in one process (duplicate classes on macOS), and a crash there must not take the backend down. OpenCV is an optional extra, `skellyclicker[legacy-import]` (in the dev group, so `uv sync` has it); without it the report says the check was skipped. The comparison uses 32×32 luma thumbnails normalized for brightness/contrast (decoders differ slightly in color conversion). A frame matches if it is the same picture (≈0) or no neighbor within ±5 frames is clearly closer; if a neighbor is clearly closer (under half the distance) the report proposes it, and "Use the corrected frame numbers" applies them (on by default; two original frames corrected onto one keep the first). OpenCV also **applies rotation metadata**, so the current app's points on such videos are in the turned picture: the check finds the quarter turn that matches and turns the points back to stored orientation (02 §Rotation). On the barcode fixtures this finds the VFR video's late seeks (frames 87, 88 → 86, 87) and the 90° video. Tests: `backend/tests/api/test_imports.py`, e2e `m1-import.spec.ts`.

### Users

- Keyboard defaults are the same ([04](04-labeling-workspace.md#defaults-carried-over-from-the-current-video_viewerpy)), so muscle memory carries over.
- A short "what changed" page in user docs covers groups instead of sessions, autosave, the absent/complete statuses, and datasets as snapshots.
- `legacy/` stays runnable (`python -m legacy.skellyclicker`) until the M2 acceptance walkthrough passes on real lab data. Then it is removed in a tagged release (`v1-final`).

### Scripts

| Current script | New home |
|----------------|----------|
| `process_recording.py`, `process_folder.py` | `skellyclicker run-pipeline` ([08 §Batch inference](08-inference.md#batch-inference)) |
| `view_labelled_data.py` | Dataset review ([09](09-dataset-export-and-review.md)) + `skellyclicker review --montage` |
| `plot_from_machine_labels.py`, `add_timestamps_to_machine_labels.py` | Prediction export options + `skellyclicker predictions export` |
| `flip_video.py`, `flip_pupil_labelled_data.py` | Not ported. Use a display-only flip/rotate view transform ([02](02-video-and-frame-access.md#exact-frame-decoding) rotation rules). Labels stay in stored-frame orientation |
| `synchronize_eye_videos.py` | Group sync offsets ([01 §VideoGroup](01-project-and-data-model.md#videogroup)) |
| `calculate_mean.py`, `tidy_head_data.py` | Lab-analysis scripts. Move to a separate analysis repo or `examples/` that read prediction parquet |

## CLI

`skellyclicker` (Typer), a thin wrapper over the same core modules (and over the API when a server is running, since only the process holding the project lock writes label files):

```
skellyclicker serve [--project PATH] [--port N] [--no-browser]
skellyclicker project create|info|migrate PATH
skellyclicker import legacy-csv|dlc|slp ... [--dry-run]
skellyclicker videos index|verify|relink ...
skellyclicker dataset snapshot|export|check|review --montage ...
skellyclicker train --snapshot ID --backend dlc --config cfg.yaml
skellyclicker predict --model ID --videos ... | run-pipeline PIPELINE --recording PATH
skellyclicker envs list|install|repair NAME
```

## Open questions

- Repo strategy: rewrite in place on this repo (with `legacy/`), or a new repo? This plan says **in place**, to keep history, issues and the name.
- Minimum Python for the main env: 3.12 (this plan's choice) vs 3.10 for wider lab compatibility. Workers pick their own versions, so the main env is free to be modern.
- Should we publish to PyPI from M1, so lab machines can `uv tool install` it, or keep it source-only until M2?
