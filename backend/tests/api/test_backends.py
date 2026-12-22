"""Worker environments and the worker protocol (06 §Environment management, §Worker protocol),
with the fake backend: a real uv-built Python 3.10 env running a framework-free worker."""

import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from skellyclicker.api.state import AppState
from skellyclicker.app import create_app
from skellyclicker.backends import envs as envs_mod
from skellyclicker.backends.envs import EnvError, EnvManager, env_python, workers_root
from skellyclicker.backends.worker import WorkerCancelled, WorkerError, WorkerProcess

pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="uv not installed")

FAKE = "skellyclicker_worker_fake"


@pytest.fixture(scope="module")
def fake_home(tmp_path_factory):
    """A user home with the fake env installed once for the module."""
    home = tmp_path_factory.mktemp("home")
    EnvManager(home, include_testing=True).install("fake")
    return home


@pytest.fixture
def fake_python(fake_home):
    return EnvManager(fake_home, include_testing=True).python_for("fake")


def wait_job(client, job_id, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise TimeoutError(job_id)


def make_client(home, monkeypatch, *, fake=True):
    if fake:
        monkeypatch.setenv("SKELLYCLICKER_FAKE_BACKEND", "1")
    state = AppState(home, flush_quiet_seconds=0.1)
    return state, TestClient(create_app(state=state))


# -- environments ----------------------------------------------------------------------------


def test_fake_backend_is_hidden_unless_enabled(tmp_path, monkeypatch):
    monkeypatch.delenv("SKELLYCLICKER_FAKE_BACKEND", raising=False)
    _, client = make_client(tmp_path, monkeypatch, fake=False)
    with client:
        names = [b["name"] for b in client.get("/api/backends").json()]
        assert names == ["dlc"]
        assert client.get("/api/backends/fake").status_code == 404
        assert client.get("/api/backends/dlc").json()["state"] == "missing"


def test_install_through_the_api_survives_closing_the_project(tmp_path, monkeypatch):
    _, client = make_client(tmp_path / "home", monkeypatch)
    with client:
        r = client.post(
            "/api/projects",
            json={"path": str(tmp_path / "p"), "name": "p", "keypoint_names": ["a"]},
        )
        assert r.status_code == 201, r.text
        assert client.get("/api/backends/fake").json()["state"] == "missing"

        r = client.post("/api/backends/fake/install", json={})
        assert r.status_code == 202, r.text
        job_id = r.json()["job"]["job_id"]
        assert r.json()["status"]["state"] == "installing"
        assert r.json()["status"]["install_job_id"] == job_id
        # A second request while it runs is refused.
        again = client.post("/api/backends/fake/install", json={})
        assert again.status_code == 409 and again.json()["error"]["code"] == "busy"
        # Closing the project doesn't cancel it (user-scoped job), and it stays listed.
        assert client.post("/api/projects/close").status_code in (200, 204)
        job = wait_job(client, job_id)
        assert job["state"] == "succeeded", job
        assert job["result"] == {"state": "ready", "framework_version": "0.1.0"}

        st = client.get("/api/backends/fake").json()
        assert st["state"] == "ready" and st["kind"] == "managed"
        assert st["device"] == {"kind": "cpu", "name": "fake"}
        assert st["install_job_id"] is None
        python = Path(st["python"])
        version = subprocess.run(
            [python, "-c", "import sys; print(sys.version_info[:2])"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert version == "(3, 10)"  # the worker packages run on the oldest supported Python

        r = client.post("/api/backends/fake/check")
        assert wait_job(client, r.json()["job"]["job_id"])["state"] == "succeeded"
        assert client.get("/api/backends/fake").json()["checked_at"] > st["checked_at"]

        removed = client.delete("/api/backends/fake/env").json()
        assert removed["state"] == "missing"
        assert not python.exists()


def test_changed_worker_code_makes_the_env_outdated_and_install_replaces_it(tmp_path, monkeypatch):
    workers = tmp_path / "workers"
    for folder in ("common", "frames", "fake"):
        shutil.copytree(workers_root() / folder, workers / folder)
    monkeypatch.setenv("SKELLYCLICKER_WORKERS_DIR", str(workers))
    envs = EnvManager(tmp_path / "home", include_testing=True)
    first = envs.install("fake")
    assert first.state == "ready"

    runtime = workers / "common" / "skellyclicker_worker" / "runtime.py"
    runtime.write_text(runtime.read_text() + "\n# changed\n")
    st = envs.status("fake")
    assert st.state == "outdated" and st.problems
    assert envs.python_for("fake") == Path(first.python)  # still usable meanwhile

    second = envs.install("fake")
    assert second.state == "ready" and second.env_dir != first.env_dir
    assert not Path(first.env_dir).exists()
    installed = subprocess.run(
        [second.python, "-c", "import skellyclicker_worker.runtime as r; print(r.__file__)"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert Path(installed).read_text().endswith("# changed\n")  # not a stale cached build


def test_a_broken_or_unsupported_env_is_reported_and_refused(fake_home, tmp_path, monkeypatch):
    home = tmp_path / "home"
    shutil.copytree(fake_home / "envs", home / "envs", symlinks=True)
    envs = EnvManager(home, include_testing=True)
    assert envs.status("fake").state == "ready"

    # The framework version is outside what the adapter supports.
    spec = envs_mod.SPECS["fake"].model_copy(update={"supported_versions": ">=2"})
    monkeypatch.setitem(envs_mod.SPECS, "fake", spec)
    st = envs.check("fake")
    assert st.state == "broken" and "not supported" in st.error
    with pytest.raises(EnvError) as e:
        envs.python_for("fake")
    assert e.value.code == "env_not_ready"
    monkeypatch.undo()

    # An install that never finished (no env.json).
    env_dir = Path(envs.status("fake").env_dir)
    (env_dir / "env.json").unlink()
    st = envs.status("fake")
    assert st.state == "broken" and "did not finish" in st.error


def test_use_an_existing_env_installs_only_our_packages(fake_home, tmp_path, monkeypatch):
    venv = tmp_path / "labs-env"
    subprocess.run(["uv", "venv", "--python", "3.10", str(venv)], check=True, capture_output=True)
    py = env_python(venv)
    _, client = make_client(tmp_path / "home", monkeypatch)
    with client:
        r = client.post("/api/backends/fake/use-existing", json={"python": str(venv)})
        assert r.status_code == 202, r.text
        job = wait_job(client, r.json()["job"]["job_id"])
        assert job["state"] == "succeeded", job
        st = client.get("/api/backends/fake").json()
        assert st["state"] == "ready" and st["kind"] == "external"
        assert st["python"] == str(py)
        installed = subprocess.run(
            ["uv", "pip", "list", "--python", str(py)], capture_output=True, text=True, check=True
        ).stdout
        names = {line.split()[0] for line in installed.splitlines()[2:]}
        # Our packages; frame access brings PyAV (numpy only because this env had none).
        assert names == {
            "skellyclicker-worker",
            "skellyclicker-worker-fake",
            "skellyclicker-frames",
            "av",
            "numpy",
        }

        # Forgetting it leaves the env itself alone.
        assert client.delete("/api/backends/fake/env").json()["state"] == "missing"
        assert py.exists()

        bad = client.post("/api/backends/fake/use-existing", json={"python": str(tmp_path)})
        job = wait_job(client, bad.json()["job"]["job_id"])
        assert job["state"] == "failed" and job["error"]["code"] == "python_not_found"


# -- the worker protocol ---------------------------------------------------------------------


def test_results_metrics_and_logs(fake_python):
    messages: list[dict] = []
    out = WorkerProcess(fake_python, FAKE, "script", {"steps": 3}, on_message=messages.append).run()
    assert out.result == {"steps": 3}
    assert out.hello["framework"] == "fake" and out.hello["protocol"] == 1
    metrics = [(m["name"], m["value"], m["step"]) for m in messages if m["type"] == "metric"]
    assert metrics[:3] == [("train/loss", 1.0, 1), ("train/loss", 0.5, 2), ("train/loss", 1 / 3, 3)]
    nan = [m for m in messages if m["type"] == "metric"][-1]
    assert nan["value"] is None and nan["nan"] is True  # NaN survives JSON as a flag
    assert [m["fraction"] for m in messages if m["type"] == "progress"] == [1 / 3, 2 / 3, 1.0]


def test_stray_stdout_becomes_log_lines_not_protocol_errors(fake_python, tmp_path):
    lines: list[str] = []
    log = tmp_path / "worker.log"
    out = WorkerProcess(fake_python, FAKE, "noisy", on_stderr=lines.append, log_path=log).run()
    assert out.result == {"ok": True}
    assert lines == ["a framework print", "a C library writing to fd 1", "to stderr"]
    assert log.read_text().splitlines() == lines


def test_errors_carry_the_traceback(fake_python):
    with pytest.raises(WorkerError) as e:
        WorkerProcess(fake_python, FAKE, "fail").run()
    assert str(e.value) == "scripted failure" and e.value.error_type == "RuntimeError"
    assert "raise RuntimeError" in e.value.traceback
    with pytest.raises(WorkerError, match="unknown command 'nope'"):
        WorkerProcess(fake_python, FAKE, "nope").run()


def test_a_worker_that_cannot_start_is_reported(fake_python):
    with pytest.raises(WorkerError) as e:
        WorkerProcess(fake_python, "no_such_worker_module", "check").run()
    assert e.value.code == "worker_start_failed"
    assert any("No module named" in line for line in e.value.stderr_tail)


def test_cancel_is_cooperative_first(fake_python):
    w = WorkerProcess(fake_python, FAKE, "sleep", {"seconds": 60}).start()
    threading.Timer(0.3, w.cancel).start()
    t = time.monotonic()
    with pytest.raises(WorkerCancelled):
        w.wait()
    assert time.monotonic() - t < 3
    assert w.proc.returncode == 2  # the worker's own "cancelled" exit, not a signal


def test_cancel_escalates_and_takes_the_process_tree(fake_python):
    started = threading.Event()
    child: list[int] = []

    def on_message(m: dict) -> None:
        if m["type"] == "log" and m["text"].startswith("child pid"):
            child.append(int(m["text"].split()[-1]))
            started.set()

    w = WorkerProcess(
        fake_python, FAKE, "children", {"seconds": 60}, cancel_grace_s=0.5, on_message=on_message
    ).start()
    outcome: list[BaseException] = []

    def wait() -> None:
        try:
            w.wait()
        except BaseException as e:  # noqa: BLE001
            outcome.append(e)

    waiter = threading.Thread(target=wait)
    waiter.start()
    assert started.wait(20)
    t = time.monotonic()
    w.cancel()  # the worker ignores it: SIGTERM after the grace period
    waiter.join(10)
    assert isinstance(outcome[0], WorkerCancelled)
    assert time.monotonic() - t < 5
    if os.name != "nt":
        assert w.proc.returncode == -signal.SIGTERM
        time.sleep(0.2)
        with pytest.raises(ProcessLookupError):
            os.kill(child[0], 0)  # the child (a "data loader") went with it


def test_an_unresponsive_worker_is_stopped(fake_python):
    w = WorkerProcess(
        fake_python, FAKE, "sleep", {"seconds": 60}, heartbeat_s=100, unresponsive_s=1
    )
    with pytest.raises(WorkerError) as e:
        w.run()
    assert e.value.code == "worker_unresponsive"
    assert w.proc.poll() is not None
