# SkellyClicker desktop app

A Tauri window around the frozen Python backend (docs/rewrite/components/11 §Packaging).
The app starts its backend on a free local port, waits until it is ready, and shows the
backend's own page; quitting the app stops the backend. Nothing else is installed system-wide.

## For testers

Download the installer for your computer from the **Desktop installers** workflow run (or the
release) and install it. The builds are **not signed** yet, so the system warns the first time:

- **macOS** (Apple silicon): open the `.dmg` and drag SkellyClicker to Applications. The first
  time, macOS says it can't check the app. Open **System Settings → Privacy & Security**,
  scroll down and click **Open Anyway** next to SkellyClicker. Or, in Terminal:
  `xattr -dr com.apple.quarantine /Applications/SkellyClicker.app`
- **Windows**: run the `-setup.exe`. If SmartScreen says "Windows protected your PC", click
  **More info → Run anyway**.
- **Linux**: install the `.deb` (`sudo apt install ./SkellyClicker_*.deb`), or make the
  `.AppImage` executable (`chmod +x`) and run it. If the window stays blank (seen with NVIDIA
  drivers), run it with `WEBKIT_DISABLE_COMPOSITING_MODE=1` as well.

The first start can take up to a minute (the system scans the new app); later starts take a
few seconds.

**Training needs a framework environment**, installed from inside the app the first time you
use one: on the **Models** tab, click **Install** next to the framework (or **Manage…** to update or repair it). It is downloaded from the internet and is large
(DeepLabCut with PyTorch: a few GB), and goes to `~/.skellyclicker/envs/`. Labeling, datasets
and exports work without it.

**If something goes wrong**, send the log: `~/.skellyclicker/logs/desktop.log`
(`%USERPROFILE%\.skellyclicker\logs\desktop.log` on Windows). Settings, environments and logs
all live in `~/.skellyclicker/` (or `SKELLYCLICKER_HOME`); your projects stay where you made
them.

Not in the desktop app yet: the frame-number check when importing labels from the original
SkellyClicker (it needs OpenCV; labels import without it, unchecked).

## Building

Needs the dev setup from the repository's CLAUDE.md (uv, Node, the SDK checked out as
`../freemocap_sdk` with its JS packages built) plus Rust (`rustup`). Builds target the machine
they run on.

```bash
cd desktop
npm install
npm run build     # frontend → frozen backend (smoke-tested) → app + installer
```

- `npm run backend` only refreezes the backend (`build_backend.py`): a clean environment from
  the `desktop` dependency group (no dev tools, no OpenCV), the built frontend, the worker
  projects and a `uv` binary as data, then a smoke test (serves the page and the API, finds
  its workers and uv, shuts down on request).
- `npm run build:app` only rebuilds the Tauri app around the existing backend.
- Output: `src-tauri/target/release/bundle/` (`macos/SkellyClicker.app`, `dmg/…`).

CI: `.github/workflows/desktop.yml` builds macOS (arm64), Windows (x64) and Linux (x64)
installers; run it from the Actions tab or push a `desktop-v*` tag. It pins the SDK commit
(`SDK_REF`): update it when the app needs newer SDK code.

### How the backend finds its resources when frozen

`skellyclicker/frozen.py`: the frontend (`frontend/`), the worker projects (`workers/`, from
which worker envs are built: same sources and lockfiles, so an env built by a checkout is
recognized by the app and vice versa) and `tools/uv` are in the bundle's `_internal/`. The
OpenCV frame check is skipped (the app's executable can't run Python subprocesses).

### Not yet

Signing and notarization (Apple Developer ID; a Windows code-signing certificate), Intel macOS
and Windows/Linux ARM builds, auto-update, a smaller bundle (pyarrow alone is 120 MB).

File choosers are the system's own dialogs (Tauri's dialog plugin; the page served from
`http://127.0.0.1` may open them and nothing else, see `src-tauri/capabilities/default.json`).
In a browser the app keeps its own folder browser. The plugin is pinned to 2.8: 2.9 needs Rust 1.94.
