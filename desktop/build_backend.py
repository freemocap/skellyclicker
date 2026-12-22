"""Freeze the backend for the desktop app (docs/rewrite/components/11 §Packaging).

    python desktop/build_backend.py          # from the repository root, any Python >= 3.10

1. Builds a clean environment for it (``desktop/.build/venv``, the ``desktop`` dependency
   group: the app and PyInstaller, no dev tools, no OpenCV), with ``uv``.
2. Stages what the bundle carries besides code: the built frontend (``frontend/dist``, build it
   first), the worker projects (sources + lockfiles, from which worker envs are built on the
   user's machine) and that environment's ``uv`` binary.
3. Freezes ``desktop/desktop_entry.py`` with the SDK's bundler (PyInstaller, one folder) into
   ``desktop/src-tauri/binaries/skellyclicker-backend/``, which Tauri ships as a resource.
4. Smoke-tests the result: starts it as the desktop shell does, checks that it serves the
   API and the frontend, finds its bundled workers and uv, and shuts down when asked.

Builds target the OS and architecture they run on.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
BUILD = DESKTOP / ".build"
VENV = BUILD / "venv"
STAGE = BUILD / "stage"
OUTPUT = DESKTOP / "src-tauri" / "binaries"
NAME = "skellyclicker-backend"
EXE = ".exe" if os.name == "nt" else ""
# Not shipped with the worker projects: caches, local envs, tests.
WORKER_IGNORE = shutil.ignore_patterns(
    ".venv", "__pycache__", "*.pyc", ".ruff_cache", ".pytest_cache", "tests", "*.egg-info"
)


def run(*args: str | Path, **kw) -> subprocess.CompletedProcess:
    print("+", " ".join(str(a) for a in args), flush=True)
    return subprocess.run([str(a) for a in args], cwd=ROOT, check=True, **kw)


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def build_env() -> None:
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(VENV)}
    run(
        "uv", "sync", "--frozen", "--no-dev", "--group", "desktop", "--no-editable",
        "--python", "3.12", env=env,
    )  # fmt: skip


def stage() -> None:
    dist = ROOT / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        sys.exit("frontend/dist is missing: run `npm run build` in frontend/ first.")
    if STAGE.exists():
        shutil.rmtree(STAGE)
    shutil.copytree(ROOT / "backend" / "workers", STAGE / "workers", ignore=WORKER_IGNORE)
    # Source maps are for development (16 MB): testers don't need them.
    shutil.copytree(dist, STAGE / "frontend", ignore=shutil.ignore_patterns("*.map"))
    uv = subprocess.run(
        [str(venv_python()), "-c", "import uv; print(uv.find_uv_bin())"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    (STAGE / "tools").mkdir(parents=True)
    shutil.copy2(uv, STAGE / "tools" / f"uv{EXE}")


def freeze() -> Path:
    sep = os.pathsep  # PyInstaller's SOURCE:DEST separator is ':' (';' on old Windows builds)
    data = {
        STAGE / "frontend": "frontend",
        STAGE / "workers": "workers",
        STAGE / "tools": "tools",
    }
    if (OUTPUT / NAME).exists():
        shutil.rmtree(OUTPUT / NAME)
    run(
        venv_python(), "-m", "freemocap_sdk.bundle",
        "--entrypoint", DESKTOP / "desktop_entry.py",
        "--name", NAME,
        "--output", OUTPUT,
        "--work", BUILD / "pyinstaller",
        *[a for src, dest in data.items() for a in ("--add-data", f"{src}{sep}{dest}")],
    )  # fmt: skip
    executable = OUTPUT / NAME / f"{NAME}{EXE}"
    # The bundled uv must stay executable (PyInstaller copies data files).
    uv = OUTPUT / NAME / "_internal" / "tools" / f"uv{EXE}"
    uv.chmod(uv.stat().st_mode | 0o111)
    return executable


def smoke_test(executable: Path) -> None:
    """Start the backend as the shell does and check what a user needs from it."""
    print(f"Smoke test: {executable}", flush=True)
    home = BUILD / "smoke-home"
    shutil.rmtree(home, ignore_errors=True)
    started = time.monotonic()
    proc = subprocess.Popen(
        [str(executable)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "SKELLYCLICKER_HOME": str(home)},
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        ready = json.loads(proc.stdout.readline())
        assert ready.get("event") == "freemocap_ready", ready
        url = ready["url"]
        print(f"  ready in {time.monotonic() - started:.1f}s at {url}", flush=True)

        def get(path: str) -> bytes:
            with urllib.request.urlopen(url + path, timeout=30) as r:
                return r.read()

        assert b'<div id="root"' in get("/") or b"<script" in get("/"), "frontend not served"
        # Listing the environments hashes the bundled worker sources.
        backends = {b["name"]: b for b in json.loads(get("/api/backends"))}
        assert "dlc" in backends, f"bundled workers not found: {list(backends)}"
        uv = executable.parent / "_internal" / "tools" / f"uv{EXE}"
        version = subprocess.run(
            [str(uv), "--version"], check=False, capture_output=True, text=True
        )
        assert version.returncode == 0, f"bundled uv doesn't run: {version.stderr}"
        print(f"  {version.stdout.strip()}; DLC environment: {backends['dlc']['state']}")
        assert (home / "logs" / "desktop.log").is_file(), "no log file"
        proc.stdin.write(json.dumps({"command": "shutdown"}) + "\n")
        proc.stdin.flush()
        proc.wait(timeout=15)
        print("  serves the frontend and the API, finds its workers and uv, shuts down", flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()


def main() -> None:
    build_env()
    stage()
    executable = freeze()
    if "--no-smoke" not in sys.argv[1:]:
        smoke_test(executable)
    size = sum(f.stat().st_size for f in (OUTPUT / NAME).rglob("*") if f.is_file())
    print(f"Backend: {OUTPUT / NAME} ({size / 1e6:.0f} MB)", flush=True)


if __name__ == "__main__":
    main()
