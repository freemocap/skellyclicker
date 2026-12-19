# skellyclicker

Label keypoints in videos and train pose-estimation models.

[![DOI](https://zenodo.org/badge/955944295.svg)](https://doi.org/10.5281/zenodo.19389888)

> **Rewrite in progress.** SkellyClicker is being rebuilt as a FastAPI backend + React frontend that supports
> several model frameworks (DeepLabCut, SLEAP, Lightning Pose, YOLO). The plan is in
> [`docs/rewrite/`](docs/rewrite/README.md).
>
> **The current, working app is in [`legacy/`](legacy/README.md).** Follow the instructions there to install and run it.

## Development (rewrite)

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+. Generating the test videos needs `ffmpeg` on `PATH`.

```bash
uv sync            # installs the backend and the shared frame-access package
uv run pytest      # runs the test suite
```

Layout:

```
backend/skellyclicker/          the app backend (data model, video, API, ...)
backend/workers/frames/         skellyclicker-frames: the one frame-decoding path, shared with model workers
backend/tests/                  tests
docs/rewrite/                   the rewrite plan
legacy/                         the original Tkinter + DeepLabCut app (own environment)
```
