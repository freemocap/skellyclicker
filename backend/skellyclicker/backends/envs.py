"""Worker environments (06 §Environment management).

Each framework runs in its own Python environment, never the app's. Two kinds:

- **managed**: built by us with uv from the worker's committed ``uv.lock`` into
  ``~/.skellyclicker/envs/<name>-<hash>/``. The hash covers the lockfile and the worker's own
  source (protocol runtime, frame access, handlers), so a new app version that changes any of
  them shows the env as ``outdated``; installing builds the new one next to it and removes the
  old one only once the new one passes its check. Shared by all projects.
- **external**: an environment the user already has (a lab's working DeepLabCut conda env). We
  install only our worker packages into it (``--no-deps``, so its framework and numpy stay as
  they are; skellyclicker-frames brings PyAV if missing) and require the framework version to
  be one we support.

An env is ``ready`` once its post-install check passed: the worker's ``check`` command imports
the framework and runs a computation on the device it will use. The record of that check is
``env.json`` in the env folder (managed) or ``envs/external/<name>.json`` (external).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, Field

import skellyclicker
from skellyclicker.backends.worker import WorkerCancelled, WorkerError, WorkerProcess
from skellyclicker.core.atomic import atomic_write_text
from skellyclicker.core.models import utc_now
from skellyclicker.core.settings import user_home
from skellyclicker.frozen import bundled

log = logging.getLogger(__name__)

EnvState = Literal["missing", "installing", "ready", "outdated", "broken"]
EnvKind = Literal["managed", "external"]
Progress = Callable[[float | None, str], None]
LogLine = Callable[[str], None]

MIN_WORKER_PYTHON = (3, 10)


class EnvError(Exception):
    def __init__(self, message: str, *, code: str = "env_error") -> None:
        super().__init__(message)
        self.code = code


class EnvCancelled(Exception):
    """An install was cancelled (its uv process was stopped)."""


class EnvSpec(BaseModel):
    name: str  # "dlc"
    display_name: str
    framework: str  # what the worker's hello reports
    python: str  # interpreter version for managed envs
    project: str  # folder under workers/ with pyproject.toml + uv.lock
    module: str  # python -m <module> <command>
    supported_versions: str  # PEP 440 specifier the framework version must satisfy
    shared: list[str] = ["common", "frames"]  # other folders under workers/ it installs
    testing: bool = False  # the fake backend: listed only when enabled


SPECS: dict[str, EnvSpec] = {
    "dlc": EnvSpec(
        name="dlc",
        display_name="DeepLabCut",
        framework="deeplabcut",
        python="3.12",
        project="dlc",
        module="skellyclicker_worker_dlc",
        supported_versions=">=3.0.0rc7,<3.1",
    ),
    "fake": EnvSpec(
        name="fake",
        display_name="Fake backend (tests)",
        framework="fake",
        python="3.10",
        project="fake",
        module="skellyclicker_worker_fake",
        supported_versions=">=0.1,<1",
        shared=["common", "frames"],
        testing=True,
    ),
}


class CheckResult(BaseModel):
    ok: bool
    checked_at: datetime
    framework_version: str | None = None
    python_version: str | None = None
    platform: str | None = None
    device: dict[str, Any] = {}
    details: dict[str, Any] = {}
    error: str | None = None
    error_code: str | None = None
    traceback: str | None = None
    log_tail: list[str] = []


class EnvRecord(BaseModel):
    """What we know about one environment; ``env.json`` / ``external/<name>.json``."""

    name: str
    kind: EnvKind
    python: str  # interpreter path
    source_hash: str
    installed_at: datetime
    check: CheckResult | None = None


class EnvStatus(BaseModel):
    name: str
    display_name: str
    framework: str
    supported_versions: str
    testing: bool
    state: EnvState
    kind: EnvKind | None = None
    python: str | None = None
    env_dir: str | None = None
    framework_version: str | None = None
    device: dict[str, Any] = {}
    checked_at: datetime | None = None
    error: str | None = None
    install_job_id: str | None = None
    problems: list[str] = Field(default_factory=list)


# -- paths -----------------------------------------------------------------------------------


def workers_root() -> Path:
    """Where the worker projects are (``backend/workers`` in a checkout)."""
    override = os.environ.get("SKELLYCLICKER_WORKERS_DIR")
    if override:
        return Path(override)
    packaged = bundled("workers")
    if packaged is not None:
        return packaged
    return Path(skellyclicker.__file__).resolve().parents[1] / "workers"


def envs_root(home: Path | None = None) -> Path:
    return (home or user_home()) / "envs"


def env_python(env_dir: Path) -> Path:
    if sys.platform == "win32":
        return env_dir / "Scripts" / "python.exe"
    return env_dir / "bin" / "python"


def find_uv() -> str:
    packaged = bundled("tools", "uv.exe" if sys.platform == "win32" else "uv")
    found = os.environ.get("SKELLYCLICKER_UV") or (packaged and str(packaged)) or shutil.which("uv")
    if not found:
        raise EnvError(
            "uv was not found. Install it (https://docs.astral.sh/uv/) or set SKELLYCLICKER_UV.",
            code="uv_missing",
        )
    return found


def _source_files(spec: EnvSpec, *, with_lock: bool) -> Iterator[tuple[str, Path]]:
    root = workers_root()
    for folder in [spec.project, *spec.shared]:
        base = root / folder
        if not (base / "pyproject.toml").exists():
            raise EnvError(f"worker sources missing: {base}", code="worker_sources_missing")
        names = ["pyproject.toml"] + (["uv.lock"] if with_lock and folder == spec.project else [])
        for name in names:
            if (base / name).exists():
                yield f"{folder}/{name}", base / name
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(base)
            if rel.parts[0] in {"tests", ".venv"} or "__pycache__" in rel.parts:
                continue
            yield f"{folder}/{rel.as_posix()}", path


def source_hash(spec: EnvSpec, *, kind: EnvKind = "managed") -> str:
    """Identifies what an env built now would contain. External envs don't use the lockfile."""
    h = hashlib.sha256(f"{spec.name}|{spec.python if kind == 'managed' else ''}".encode())
    for rel, path in _source_files(spec, with_lock=kind == "managed"):
        h.update(rel.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()[:12]


# -- manager ---------------------------------------------------------------------------------


class EnvManager:
    def __init__(self, home: Path | None = None, *, include_testing: bool | None = None) -> None:
        self.home = home
        if include_testing is None:
            include_testing = os.environ.get("SKELLYCLICKER_FAKE_BACKEND") == "1"
        self.include_testing = include_testing
        self._lock = threading.Lock()
        self._installing: dict[str, str] = {}  # name -> job id ("" outside a job)

    @property
    def root(self) -> Path:
        return envs_root(self.home)

    def spec(self, name: str) -> EnvSpec:
        spec = SPECS.get(name)
        if spec is None or (spec.testing and not self.include_testing):
            known = ", ".join(
                s.name for s in SPECS.values() if self.include_testing or not s.testing
            )
            raise EnvError(f"unknown backend {name!r} (known: {known})", code="unknown_backend")
        return spec

    def specs(self) -> list[EnvSpec]:
        return [s for s in SPECS.values() if self.include_testing or not s.testing]

    # -- records -----------------------------------------------------------------------------

    def _external_path(self, name: str) -> Path:
        return self.root / "external" / f"{name}.json"

    def _managed_dirs(self, name: str) -> list[Path]:
        if not self.root.exists():
            return []
        return sorted(
            p for p in self.root.glob(f"{name}-*") if p.is_dir() and not p.name.endswith(".old")
        )

    @staticmethod
    def _read(path: Path) -> EnvRecord | None:
        try:
            return EnvRecord.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def record(self, name: str) -> tuple[EnvRecord | None, Path | None]:
        """The env workers of ``name`` run in: the external one if registered, else the
        managed one for the current sources, else the newest older managed one."""
        external = self._read(self._external_path(name))
        if external is not None:
            return external, None
        current = self.root / f"{name}-{source_hash(self.spec(name))}"
        dirs = self._managed_dirs(name)
        if current in dirs:
            return self._read(current / "env.json"), current
        complete = [d for d in dirs if (d / "env.json").exists()]
        if complete:
            newest = max(complete, key=lambda d: (d / "env.json").stat().st_mtime)
            return self._read(newest / "env.json"), newest
        return None, (dirs[-1] if dirs else None)

    def status(self, name: str, *, installer: bool = False) -> EnvStatus:
        """``installer``: asked by the install itself, which still holds the reservation."""
        spec = self.spec(name)
        st = EnvStatus(
            name=spec.name,
            display_name=spec.display_name,
            framework=spec.framework,
            supported_versions=spec.supported_versions,
            testing=spec.testing,
            state="missing",
        )
        with self._lock:
            job = None if installer else self._installing.get(name)
        if job is not None:
            st.state, st.install_job_id = "installing", job or None
        try:
            rec, env_dir = self.record(name)
        except EnvError as e:
            st.state, st.error = "broken", str(e)
            return st
        st.env_dir = str(env_dir) if env_dir else None
        if rec is None:
            if env_dir is not None and job is None:
                st.state, st.error = "broken", "The last install did not finish."
            return st
        st.kind, st.python = rec.kind, rec.python
        if rec.check is not None:
            st.framework_version = rec.check.framework_version
            st.device = rec.check.device
            st.checked_at = rec.check.checked_at
            st.error = rec.check.error
        if job is not None:
            return st
        if not Path(rec.python).exists():
            st.state, st.error = "broken", f"The interpreter {rec.python} no longer exists."
        elif rec.check is None or not rec.check.ok:
            st.state = "broken"
            st.error = st.error or "The environment check has not passed."
        elif rec.source_hash != source_hash(spec, kind=rec.kind):
            st.state = "outdated"
            st.problems.append(
                "This app version has newer worker code; repair to update the environment."
                if rec.kind == "external"
                else "This app version has newer worker code or different packages; install to update."
            )
        else:
            st.state = "ready"
        if (
            rec.check is not None
            and rec.check.ok
            and rec.check.framework_version
            and not version_supported(rec.check.framework_version, spec.supported_versions)
        ):
            st.state = "broken"
            st.error = (
                f"{spec.display_name} {rec.check.framework_version} is not supported "
                f"(needs {spec.supported_versions})."
            )
        return st

    def statuses(self) -> list[EnvStatus]:
        return [self.status(s.name) for s in self.specs()]

    def python_for(self, name: str) -> Path:
        """The interpreter to run ``name``'s workers with; refuses envs that aren't usable."""
        st = self.status(name)
        if st.state not in ("ready", "outdated") or st.python is None:
            raise EnvError(
                f"the {st.display_name} environment is {st.state}"
                + (f": {st.error}" if st.error else ""),
                code="env_not_ready",
            )
        return Path(st.python)

    # -- install / check ---------------------------------------------------------------------

    @contextlib.contextmanager
    def _installing_guard(self, name: str, job_id: str | None) -> Iterator[None]:
        with self._lock:
            if name in self._installing:
                raise EnvError(f"the {name} environment is already being installed", code="busy")
            self._installing[name] = job_id or ""
        try:
            yield
        finally:
            with self._lock:
                self._installing.pop(name, None)

    def reserve(self, name: str, job_id: str) -> None:
        """Mark ``name`` busy before its job starts (so a second request gets 409 at once)."""
        with self._lock:
            if name in self._installing:
                raise EnvError(f"the {name} environment is already being installed", code="busy")
            self._installing[name] = job_id

    def note_job(self, name: str, job_id: str) -> None:
        """Record which job holds the reservation (shown in the status), if it still does."""
        with self._lock:
            if name in self._installing:
                self._installing[name] = job_id

    def release(self, name: str) -> None:
        with self._lock:
            self._installing.pop(name, None)

    def install(
        self,
        name: str,
        *,
        repair: bool = False,
        progress: Progress = lambda f, m: None,
        log_line: LogLine = lambda line: None,
        cancel_check: Callable[[], bool] = lambda: False,
        reserved: bool = False,
    ) -> EnvStatus:
        """Build (or with ``repair``, rebuild) the managed env from the lockfile and check it.
        Registering a managed env replaces an external registration."""
        spec = self.spec(name)
        guard = contextlib.nullcontext() if reserved else self._installing_guard(name, None)
        with guard:
            uv = find_uv()
            digest = source_hash(spec)
            target = self.root / f"{name}-{digest}"
            self.root.mkdir(parents=True, exist_ok=True)
            if repair or not (target / "env.json").exists():
                if target.exists():
                    _remove_tree(target)
                progress(None, f"Creating a Python {spec.python} environment")
                project = workers_root() / spec.project
                env = _uv_env({"UV_PROJECT_ENVIRONMENT": str(target)})
                _run_uv(
                    [
                        uv,
                        "sync",
                        "--project",
                        str(project),
                        "--frozen",
                        "--no-dev",
                        "--no-editable",
                        "--python",
                        spec.python,
                        "--no-progress",
                    ],
                    env=env,
                    log_line=log_line,
                    progress=progress,
                    cancel_check=cancel_check,
                    what=f"Installing {spec.display_name}",
                )
            python = env_python(target)
            check = self._check(spec, python, progress=progress, log_line=log_line)
            record = EnvRecord(
                name=name,
                kind="managed",
                python=str(python),
                source_hash=digest,
                installed_at=utc_now(),
                check=check,
            )
            atomic_write_text(target / "env.json", record.model_dump_json(indent=2))
            if not check.ok:
                raise EnvError(
                    f"the {spec.display_name} environment was installed but its check failed: "
                    f"{check.error}",
                    code="env_check_failed",
                )
            with contextlib.suppress(FileNotFoundError):
                self._external_path(name).unlink()
            for old in self._managed_dirs(name):
                if old != target:
                    log.info("removing the old %s environment %s", name, old)
                    _remove_tree(old)
        return self.status(name, installer=True)

    def use_existing(
        self,
        name: str,
        python: str | Path,
        *,
        progress: Progress = lambda f, m: None,
        log_line: LogLine = lambda line: None,
        cancel_check: Callable[[], bool] = lambda: False,
        reserved: bool = False,
    ) -> EnvStatus:
        """Use an environment the user already has: install our worker packages into it
        without touching its other packages, then check it."""
        spec = self.spec(name)
        guard = contextlib.nullcontext() if reserved else self._installing_guard(name, None)
        with guard:
            interpreter = _resolve_python(Path(python).expanduser())
            version = _python_version(interpreter)
            if version < MIN_WORKER_PYTHON:
                raise EnvError(
                    f"{interpreter} is Python {'.'.join(map(str, version))}; workers need "
                    f"{'.'.join(map(str, MIN_WORKER_PYTHON))} or newer",
                    code="python_too_old",
                )
            uv = find_uv()
            root = workers_root()
            ours = [str(root / spec.project)] + [
                str(root / s) for s in spec.shared if s != "frames"
            ]
            progress(None, f"Adding SkellyClicker's worker to {interpreter}")
            # Our own packages without dependencies: the env's framework, torch and numpy
            # stay exactly as they are.
            _run_uv(
                [
                    uv,
                    "pip",
                    "install",
                    "--python",
                    str(interpreter),
                    "--no-deps",
                    "--reinstall",
                    "--no-progress",
                    *ours,
                ],
                env=_uv_env(),
                log_line=log_line,
                progress=progress,
                cancel_check=cancel_check,
                what="Installing the worker",
            )
            if "frames" in spec.shared:
                # Frame access needs PyAV; uv leaves already-satisfied requirements alone.
                _run_uv(
                    [
                        uv,
                        "pip",
                        "install",
                        "--python",
                        str(interpreter),
                        "--reinstall-package",
                        "skellyclicker-frames",
                        "--no-progress",
                        str(root / "frames"),
                    ],
                    env=_uv_env(),
                    log_line=log_line,
                    progress=progress,
                    cancel_check=cancel_check,
                    what="Installing frame access",
                )
            check = self._check(spec, interpreter, progress=progress, log_line=log_line)
            record = EnvRecord(
                name=name,
                kind="external",
                python=str(interpreter),
                source_hash=source_hash(spec, kind="external"),
                installed_at=utc_now(),
                check=check,
            )
            path = self._external_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, record.model_dump_json(indent=2))
            if not check.ok:
                raise EnvError(
                    f"{interpreter} can't run the {spec.display_name} worker: {check.error}",
                    code="env_check_failed",
                )
        return self.status(name, installer=True)

    def check(
        self,
        name: str,
        *,
        progress: Progress = lambda f, m: None,
        log_line: LogLine = lambda line: None,
    ) -> EnvStatus:
        """Run the post-install check again and record the result."""
        spec = self.spec(name)
        rec, env_dir = self.record(name)
        if rec is None:
            raise EnvError(f"the {spec.display_name} environment is not installed", code="missing")
        rec.check = self._check(spec, Path(rec.python), progress=progress, log_line=log_line)
        path = (
            env_dir / "env.json" if rec.kind == "managed" and env_dir else self._external_path(name)
        )
        atomic_write_text(path, rec.model_dump_json(indent=2))
        return self.status(name, installer=True)

    def remove(self, name: str) -> EnvStatus:
        """Delete managed envs and forget an external one (which itself is left alone)."""
        spec = self.spec(name)
        with self._installing_guard(name, None):
            with contextlib.suppress(FileNotFoundError):
                self._external_path(name).unlink()
            for d in self._managed_dirs(spec.name):
                _remove_tree(d)
        return self.status(name, installer=True)

    def _check(
        self, spec: EnvSpec, python: Path, *, progress: Progress, log_line: LogLine
    ) -> CheckResult:
        progress(None, f"Checking {spec.display_name}")
        messages: list[dict[str, Any]] = []
        worker = WorkerProcess(
            python,
            spec.module,
            "check",
            {},
            on_message=lambda m: (
                messages.append(m),
                progress(m.get("fraction"), m["message"])
                if m.get("type") == "progress" and m.get("message")
                else None,
            ),
            on_stderr=log_line,
            unresponsive_s=300,  # first imports of torch can be slow (cold disk cache)
        )
        try:
            outcome = worker.run()
        except (WorkerError, WorkerCancelled) as e:
            hello = worker.hello or {}
            return CheckResult(
                ok=False,
                checked_at=utc_now(),
                framework_version=hello.get("framework_version"),
                python_version=hello.get("python"),
                platform=hello.get("platform"),
                device=hello.get("device") or {},
                error=str(e) or type(e).__name__,
                error_code=getattr(e, "code", "cancelled"),
                traceback=getattr(e, "traceback", None),
                log_tail=worker.stderr_tail[-20:],
            )
        hello, result = outcome.hello, outcome.result
        found = result.get("framework_version") or hello.get("framework_version")
        error = None
        if hello.get("framework") != spec.framework:
            error = (
                f"the worker reports framework {hello.get('framework')!r}, not {spec.framework!r}"
            )
        elif not found or not version_supported(found, spec.supported_versions):
            error = (
                f"{spec.display_name} {found or '(unknown version)'} is not supported "
                f"(needs {spec.supported_versions})"
            )
        return CheckResult(
            ok=error is None,
            checked_at=utc_now(),
            framework_version=found,
            python_version=hello.get("python"),
            platform=hello.get("platform"),
            device=result.get("device") or hello.get("device") or {},
            details={k: v for k, v in result.items() if k not in ("framework_version", "device")},
            error=error,
            error_code=None if error is None else "unsupported_version",
            log_tail=outcome.stderr_tail[-20:],
        )


# -- helpers ---------------------------------------------------------------------------------


def version_supported(version: str, spec: str) -> bool:
    try:
        return SpecifierSet(spec).contains(Version(version), prereleases=True)
    except InvalidVersion:
        return False


def _uv_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT")
    }
    env["NO_COLOR"] = "1"
    env.update(extra or {})
    return env


def _run_uv(
    argv: list[str],
    *,
    env: dict[str, str],
    log_line: LogLine,
    progress: Progress,
    cancel_check: Callable[[], bool],
    what: str,
) -> None:
    log.info("running %s", " ".join(argv))
    log_line("$ " + " ".join(argv))
    kwargs: dict[str, Any] = {}
    if sys.platform != "win32":
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )
    tail: list[str] = []
    stop = threading.Event()

    def watch_cancel() -> None:
        while not stop.wait(0.2):
            if cancel_check():
                with contextlib.suppress(OSError):
                    proc.kill()
                return

    watcher = threading.Thread(target=watch_cancel, daemon=True)
    watcher.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            tail = [*tail[-19:], line]
            log_line(line)
            if line.lstrip().startswith(("Prepared", "Installed", "Resolved", "Downloading")):
                progress(None, f"{what}: {line.strip()}")
        code = proc.wait()
    finally:
        stop.set()
        watcher.join(timeout=1)
    if cancel_check():
        raise EnvCancelled()
    if code != 0:
        raise EnvError(
            f"{what} failed (uv exited with {code}): " + (tail[-1] if tail else "no output"),
            code="install_failed",
        )


def _resolve_python(path: Path) -> Path:
    """Accept an interpreter or an environment folder (conda env, venv)."""
    candidates = [path]
    if path.is_dir():
        candidates = [env_python(path), path / "python.exe", path / "bin" / "python3"]
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return c
    raise EnvError(f"no Python interpreter at {path}", code="python_not_found")


def _python_version(python: Path) -> tuple[int, int]:
    try:
        out = subprocess.run(
            [str(python), "-c", "import sys, json; print(json.dumps(sys.version_info[:2]))"],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
            env={k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")},
        ).stdout
        major, minor = json.loads(out.strip().splitlines()[-1])
        return int(major), int(minor)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as e:
        raise EnvError(f"{python} did not run: {e}", code="python_not_found") from e


def _remove_tree(path: Path) -> None:
    """Delete a managed env folder; renamed out of the way first so a half-deleted env is
    never mistaken for an installed one."""
    if not path.exists():
        return
    doomed = path.with_name(path.name + ".old")
    if doomed.exists():
        shutil.rmtree(doomed, ignore_errors=True)
    try:
        path.rename(doomed)
    except OSError:
        doomed = path
    shutil.rmtree(doomed, ignore_errors=True)
