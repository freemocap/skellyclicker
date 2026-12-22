"""Training runs (07) through the API, with the fake backend in a real worker environment:
snapshot → export (automatic) → run folder → worker → live metrics, health warnings, the
framework-labels check, cancel, and our own evaluation."""

import json
import os
import shutil
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from skellyclicker.api.state import AppState
from skellyclicker.app import create_app
from skellyclicker.backends.dlc.training import canonical_metric, compare_framework_labels
from skellyclicker.backends.envs import EnvManager
from skellyclicker.datasets.models import ReviewItem, ReviewPoint
from skellyclicker.runs import store
from skellyclicker.runs.evaluate import evaluate
from skellyclicker_frames.testing.barcode import bright_pixel_location

pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="uv not installed")

SYNC = ["h264_cfr", "odd_resolution", "rotation_90"]
FRAMES = list(range(0, 60, 3))


@pytest.fixture(scope="module")
def fake_home(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    EnvManager(home, include_testing=True).install("fake")
    return home


@pytest.fixture
def state(fake_home, monkeypatch):
    monkeypatch.setenv("SKELLYCLICKER_FAKE_BACKEND", "1")
    return AppState(fake_home, flush_quiet_seconds=0.1)


def wait_job(client, job_id, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise TimeoutError(job_id)


def wait_all(client, state):
    for job in state.jobs.list():
        wait_job(client, job.job_id)


@pytest.fixture
def client(state):
    with TestClient(create_app(state=state)) as c:
        yield c
        wait_all(c, state)


@pytest.fixture
def project(client, state, tmp_path, barcode_videos):
    r = client.post(
        "/api/projects",
        json={"path": str(tmp_path / "proj"), "name": "mice", "keypoint_names": ["nose", "eye"]},
    )
    assert r.status_code == 201, r.text
    kp = {k["name"]: k["keypoint_id"] for k in r.json()["skeleton"]["keypoints"]}
    gid = client.post("/api/groups", json={"kind": "synchronized", "name": "rec"}).json()["group"][
        "group_id"
    ]
    paths = [str(barcode_videos[n].path) for n in SYNC]
    assert client.post(f"/api/groups/{gid}/videos", json={"paths": paths}).status_code == 202
    wait_all(client, state)
    wait_all(client, state)
    obs = []
    for v in client.get(f"/api/groups/{gid}").json()["videos"]:
        for f in FRAMES:
            x, y = bright_pixel_location(f, v["width"], v["height"])
            common = {"video_id": v["video_id"], "frame_index": f}
            obs.append({**common, "keypoint_id": kp["nose"], "x": float(x), "y": float(y)})
            if f % 2:
                obs.append({**common, "keypoint_id": kp["eye"], "visibility": "absent"})
            else:
                obs.append({**common, "keypoint_id": kp["eye"], "x": 10.0, "y": 20.5})
    assert client.put("/api/labels/observations", json={"observations": obs}).status_code == 200
    r = client.post(
        "/api/datasets",
        json={
            "name": "v1",
            "split": {"strategy": "random_frame", "unit": "moment", "test_fraction": 0.25},
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def start(client, snapshot_id, **config):
    r = client.post(
        "/api/runs",
        json={
            "snapshot_id": snapshot_id,
            "backend": "fake",
            "config": {"epochs": 3, **config},
            "confirm_warnings": True,
        },
    )
    assert r.status_code == 202, r.text
    return r.json()


def test_a_run_trains_streams_metrics_and_is_evaluated_by_us(client, state, project):
    sid = project["snapshot_id"]
    schema = client.get("/api/backends/fake/training-config").json()
    assert schema["defaults"]["epochs"] == 200 and "net_type" in schema["json_schema"]["properties"]
    assert (
        client.post("/api/runs/preflight", json={"snapshot_id": sid, "backend": "fake"}).status_code
        == 200
    )
    bad = client.post(
        "/api/runs", json={"snapshot_id": sid, "backend": "fake", "config": {"epochs": 0}}
    )
    assert bad.status_code == 422

    assert sid == "mice_dataset_1"  # readable, numbered per project
    started = start(client, sid)
    run_id = started["run"]["run_id"]
    assert run_id == "mice_fake_1" and started["run"]["name"] == "mice_fake_1"
    assert started["run"]["state"] == "queued" and started["job"]["kind"] == "train"
    job = wait_job(client, started["job"]["job_id"])
    assert job["state"] == "succeeded", job

    run = client.get(f"/api/runs/{run_id}").json()
    assert run["state"] == "succeeded", run
    assert run["device"] == "cpu" and run["environment"]["framework"] == "fake"
    assert run["job_id"] == started["job"]["job_id"]
    assert len(run["checkpoints"]) == 1 and run["checkpoints"][0]["epochs"] == 3
    test = run["evaluation"]["splits"]["test"]
    train = run["evaluation"]["splits"]["train"]
    # The fake predicts every label +1 px in x: our RMSE is exactly 1 px, absent points ignored.
    assert test["rmse_px"] == pytest.approx(1.0) and train["rmse_px"] == pytest.approx(1.0)
    assert test["pck"]["2px"] == 1.0
    assert test["images"] + train["images"] == 60
    assert run["evaluation"]["missing_predictions"] == 0
    eye = next(k for k in train["keypoints"] if k["name"] == "eye")
    nose = next(k for k in train["keypoints"] if k["name"] == "nose")
    assert eye["count"] < nose["count"] == train["images"]  # eye absent on odd frames
    assert run["latest"]["train/loss"] == pytest.approx(1 / 3)

    metrics = client.get(f"/api/runs/{run_id}/metrics").json()
    loss = [
        (m["step"], m["value"]) for m in metrics if (m["name"], m["split"]) == ("loss", "train")
    ]
    assert loss == [(1, 1.0), (2, 0.5), (3, pytest.approx(1 / 3))]
    assert {(m["name"], m["split"]) for m in metrics} == {
        ("loss", "train"),
        ("loss", "test"),
        ("rmse_px", "test"),
    }
    assert [m["seq"] for m in metrics] == list(range(1, len(metrics) + 1))
    later = client.get(f"/api/runs/{run_id}/metrics", params={"after_seq": 6}).json()
    assert [m["seq"] for m in later] == list(range(7, len(metrics) + 1))
    assert client.get(f"/api/runs/{run_id}/log").status_code == 200
    assert [r["run_id"] for r in client.get("/api/runs").json()] == [run_id]
    root = Path(state.project.root)
    folder = root / "runs" / run_id
    export = root / "datasets" / sid / "exports" / "dlc"
    model = root / "models" / "mice_fake"
    assert "epochs = 3" in (folder / "training_config.toml").read_text()
    assert (folder / "labels.json").exists() and (folder / "split.json").exists()
    assert (run["model_id"], run["iteration"], run["shuffle"]) == ("mice_fake", 0, 1)
    assert run["model_path"] == str(model)

    # The same snapshot again: same iteration, next shuffle. A new snapshot: next iteration.
    second = start(client, sid, epochs=1)
    assert second["run"]["run_id"] == "mice_fake_2"
    wait_job(client, second["job"]["job_id"])
    preview = client.post("/api/datasets", json={"name": "v2", "dry_run": True}).json()
    assert preview["snapshot_id"] == ""  # a preview takes no number
    split = {"strategy": "random_frame", "unit": "moment", "test_fraction": 0.25, "seed": 9}
    sid2 = client.post("/api/datasets", json={"name": "v2", "split": split}).json()["snapshot_id"]
    assert sid2 == "mice_dataset_2"
    third = start(client, sid2, epochs=1)
    wait_job(client, third["job"]["job_id"])
    runs = {r["run_id"]: r for r in client.get("/api/runs").json()}
    assert [(runs[r]["iteration"], runs[r]["shuffle"]) for r in sorted(runs)] == [
        (0, 1),
        (0, 2),
        (1, 1),
    ]
    assert {r["model_id"] for r in runs.values()} == {"mice_fake"}
    registry = json.loads((model / "skellyclicker_model.json").read_text())
    assert [(i["iteration"], i["snapshot_id"]) for i in registry["iterations"]] == [
        (0, sid),
        (1, sid2),
    ]

    # The model project is a DLC project with the newest snapshot's labels; exports untouched.
    config = yaml.safe_load((model / "config.yaml").read_text())
    assert config["iteration"] == 1 and config["project_path"] == str(model.resolve())
    assert all(str(model.resolve()) in key for key in config["video_sets"])
    export2 = root / "datasets" / sid2 / "exports" / "dlc"
    for csv in export2.glob("labeled-data/*/CollectedData_human.csv"):
        assert (model / csv.relative_to(export2)).read_bytes() == csv.read_bytes()
    png = next((export / "labeled-data").rglob("*.png"))
    if os.name != "nt":
        assert (model / png.relative_to(export)).stat().st_ino == png.stat().st_ino
    assert not any((export / "dlc-models-pytorch").iterdir())
    assert sorted(p.name for p in export.iterdir()) == sorted(
        ["checks.json", "config.yaml", "dlc-models-pytorch", "export_manifest.json",
         "labeled-data", "skellyclicker_split.json", "training-datasets", "videos"]
    )  # fmt: skip


def test_models_named_default_and_incompatible(client, state, project):
    sid = project["snapshot_id"]
    assert client.get("/api/models").json() == []
    first = start(client, sid, epochs=1)  # no model named, none yet: <project>_<backend>
    wait_job(client, first["job"]["job_id"])

    r = client.post("/api/models", json={"name": "Fast ResNet!", "backend": "fake"})
    assert r.status_code == 201, r.text
    fast = r.json()
    assert fast["model_id"] == "fast_resnet" and fast["name"] == "Fast ResNet!"
    assert fast["keypoints"] == ["nose", "eye"] and fast["runs"] == []
    r = client.post(
        "/api/runs",
        json={"snapshot_id": sid, "backend": "fake", "model_id": "fast_resnet",
              "config": {"epochs": 1}, "confirm_warnings": True},
    )  # fmt: skip
    assert r.status_code == 202, r.text
    wait_job(client, r.json()["job"]["job_id"])
    # Without a model: the most recently used compatible one.
    third = start(client, sid, epochs=1)
    wait_job(client, third["job"]["job_id"])

    models = {m["model_id"]: m for m in client.get("/api/models").json()}
    assert set(models) == {"mice_fake", "fast_resnet"}
    assert client.get("/api/models").json()[0]["model_id"] == "fast_resnet"  # last used
    assert [(r["iteration"], r["shuffle"]) for r in models["fast_resnet"]["runs"]] == [
        (0, 2),
        (0, 1),
    ]
    assert len(models["mice_fake"]["runs"]) == 1
    assert models["mice_fake"]["runs"][0]["test_rmse_px"] == pytest.approx(1.0)
    root = Path(state.project.root) / "models"
    assert (root / "fast_resnet" / "config.yaml").exists()
    config = yaml.safe_load((root / "fast_resnet" / "config.yaml").read_text())
    assert config["Task"] == "fast_resnet" and config["bodyparts"] == ["nose", "eye"]

    renamed = client.patch("/api/models/fast_resnet", json={"name": "ResNet, fast"}).json()
    assert renamed["name"] == "ResNet, fast" and renamed["model_id"] == "fast_resnet"

    # A model with other keypoints can't train this snapshot.
    nose = client.get("/api/project").json()["skeleton"]["keypoints"][0]["keypoint_id"]
    client.post(
        "/api/models", json={"name": "nose only", "backend": "fake", "keypoint_ids": [nose]}
    )
    r = client.post(
        "/api/runs", json={"snapshot_id": sid, "backend": "fake", "model_id": "nose_only"}
    )
    assert r.status_code == 422
    assert "model_incompatible" in {w["code"] for w in r.json()["error"]["details"]["warnings"]}
    assert client.get("/api/models/nope").status_code == 404
    assert (
        client.post(
            "/api/runs", json={"snapshot_id": sid, "backend": "fake", "model_id": "nope"}
        ).status_code
        == 404
    )


def test_a_framework_that_reads_other_labels_stops_the_run(client, project, monkeypatch):
    monkeypatch.setenv("SKELLYCLICKER_FAKE_MISREAD", "1")
    monkeypatch.setenv("SKELLYCLICKER_FAKE_EPOCH_S", "0.3")
    started = start(client, project["snapshot_id"], epochs=50)
    job = wait_job(client, started["job"]["job_id"])
    assert job["state"] == "failed" and job["error"]["code"] == "framework_labels_mismatch"
    run = client.get(f"/api/runs/{started['run']['run_id']}").json()
    assert run["state"] == "failed" and run["error"]["code"] == "framework_labels_mismatch"
    assert "0.5" in run["error"]["message"] or "here" in run["error"]["message"]
    assert run["evaluation"] is None


def test_nan_loss_raises_a_warning(client, project, monkeypatch):
    monkeypatch.setenv("SKELLYCLICKER_FAKE_NAN_EPOCH", "2")
    started = start(client, project["snapshot_id"], epochs=3)
    wait_job(client, started["job"]["job_id"])
    run = client.get(f"/api/runs/{started['run']['run_id']}").json()
    nan = [w for w in run["warnings"] if w["code"] == "nan_loss"]
    assert len(nan) == 1 and nan[0]["severity"] == "error" and nan[0]["step"] == 2
    metrics = client.get(f"/api/runs/{started['run']['run_id']}/metrics").json()
    assert [m["value"] for m in metrics if m["raw_name"] == "losses/train.total_loss"][1] is None


def test_cancel_stops_the_run_between_epochs(client, project, monkeypatch):
    monkeypatch.setenv("SKELLYCLICKER_FAKE_EPOCH_S", "0.2")
    started = start(client, project["snapshot_id"], epochs=200)
    run_id = started["run"]["run_id"]
    deadline = time.monotonic() + 60
    while client.get(f"/api/runs/{run_id}").json()["state"] != "training":
        assert time.monotonic() < deadline
        time.sleep(0.05)
    t = time.monotonic()
    client.post(f"/api/runs/{run_id}/cancel")
    job = wait_job(client, started["job"]["job_id"])
    assert job["state"] == "cancelled" and time.monotonic() - t < 5
    assert client.get(f"/api/runs/{run_id}").json()["state"] == "cancelled"


def test_preflight_refuses_errors_and_asks_about_warnings(client, state, project, tmp_path):
    # One synchronized group split by video: every moment lands in one split → no test set.
    s = client.post("/api/datasets", json={"name": "by video"}).json()
    r = client.post("/api/runs", json={"snapshot_id": s["snapshot_id"], "backend": "fake"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "preflight_failed"
    codes = {w["code"] for w in r.json()["error"]["details"]["warnings"]}
    assert "dataset_empty_split" in codes

    # Without the environment.
    state.envs = EnvManager(tmp_path / "nohome", include_testing=True)
    r = client.post("/api/runs", json={"snapshot_id": project["snapshot_id"], "backend": "fake"})
    assert r.status_code == 422
    assert "env_not_ready" in {w["code"] for w in r.json()["error"]["details"]["warnings"]}
    assert client.post("/api/runs", json={"snapshot_id": project["snapshot_id"]}).status_code in (
        422,
        409,
    )
    r = client.post("/api/runs", json={"snapshot_id": project["snapshot_id"], "backend": "nope"})
    assert r.status_code == 404


def test_a_run_interrupted_by_a_restart_shows_as_failed(client, state, project):
    started = start(client, project["snapshot_id"], epochs=2)
    wait_job(client, started["job"]["job_id"])
    run_id = started["run"]["run_id"]
    record = store.load_record(state.project, run_id)
    record.state = "training"
    store.save_record(state.project, record)
    run = client.get(f"/api/runs/{run_id}").json()
    assert run["state"] == "failed" and run["error"]["code"] == "backend_restarted"


# -- units -------------------------------------------------------------------------------------


def test_dlc_metric_names():
    assert canonical_metric("losses/train.total_loss") == ("loss", "train")
    assert canonical_metric("losses/eval.total_loss") == ("loss", "test")
    assert canonical_metric("losses/train.bodypart_heatmap") == ("loss/bodypart_heatmap", "train")
    assert canonical_metric("metrics/test.rmse") == ("rmse_px", "test")
    assert canonical_metric("metrics/test.mAP") == ("map", "test")
    assert canonical_metric("metrics/test.rmse_pcutoff") == ("rmse_px_pcutoff", "test")


def _item(path, split, *points):
    return ReviewItem(
        image_path=path,
        split=split,
        points=[ReviewPoint(name=n, x=x, y=y, visible=x is not None) for n, x, y in points],
    )


def test_framework_label_comparison():
    ours = [_item("a.png", "train", ("nose", 1.0, 2.0), ("eye", None, None))]
    same = {
        "bodyparts": ["nose", "eye"],
        "images": {"a.png": {"split": "train", "keypoints": [[1.0, 2.0, 2], [-1, -1, 0]]}},
    }
    assert compare_framework_labels(ours, same) == []
    moved = {
        "bodyparts": ["nose", "eye"],
        "images": {"a.png": {"split": "train", "keypoints": [[1.5, 2.0, 2], [-1, -1, 0]]}},
    }
    assert "1.5" in compare_framework_labels(ours, moved)[0]
    extra = {
        "bodyparts": ["nose", "eye"],
        "images": {"a.png": {"split": "test", "keypoints": [[1.0, 2.0, 2], [3, 4, 2]]}},
    }
    problems = compare_framework_labels(ours, extra)
    assert any("in test" in p for p in problems) and any("extra" in p for p in problems)
    assert compare_framework_labels([*ours, _item("b.png", "train")], same)[0].startswith("b.png")
    # A frame with nothing placed: the worker reports DLC's image with every keypoint unlabeled
    # (DLC makes no annotation for it); that matches. Missing altogether is still a problem.
    empty = _item("e.png", "train", ("nose", None, None), ("eye", None, None))
    unlabeled = {"split": "train", "keypoints": [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]}
    with_empty = {"bodyparts": ["nose", "eye"], "images": {**same["images"], "e.png": unlabeled}}
    assert compare_framework_labels([*ours, empty], with_empty) == []
    assert (
        compare_framework_labels([*ours, empty], same)[0] == "e.png: not in DeepLabCut's train set"
    )


def test_evaluation_math():
    items = [
        _item("a.png", "test", ("nose", 0.0, 0.0), ("eye", 10.0, 10.0)),
        _item("b.png", "test", ("nose", 0.0, 0.0), ("eye", None, None)),
        _item("c.png", "train", ("nose", 0.0, 0.0), ("eye", 0.0, 0.0)),
    ]
    predictions = {
        "checkpoint": "s",
        "bodyparts": ["nose", "eye"],
        "images": {
            "a.png": [[3.0, 4.0, 1], [10.0, 10.0, 1]],  # errors 5, 0
            "b.png": [[0.0, 1.0, 1], [50.0, 50.0, 1]],  # 1; eye unlabeled → ignored
        },
    }
    e = evaluate(items, predictions)
    test = e.splits["test"]
    assert test.points == 3 and test.images == 2
    assert test.rmse_px == pytest.approx(((25 + 0 + 1) / 3) ** 0.5)
    assert test.median_px == 1.0
    assert test.pck["2px"] == pytest.approx(2 / 3) and test.pck["5px"] == 1.0
    assert e.missing_predictions == 1 and "train" not in e.splits


def test_a_failed_cached_export_is_made_again(client, state, project):
    """An export that failed its checks (e.g. made by an older exporter) doesn't block training:
    pre-flight ignores it and the run exports again, then checks the new export."""
    sid = project["snapshot_id"]
    r = client.post(f"/api/datasets/{sid}/exports", json={"backend": "dlc"})
    wait_job(client, r.json()["job"]["job_id"])
    checks_file = state.project.root / "datasets" / sid / "exports" / "dlc" / "checks.json"
    stale = [{"check": "missing_items", "level": "error", "message": "stale", "count": 1}]
    checks_file.write_text(json.dumps(stale))
    assert (
        client.post("/api/runs/preflight", json={"snapshot_id": sid, "backend": "fake"}).status_code
        == 200
    )
    started = start(client, sid)
    assert wait_job(client, started["job"]["job_id"])["state"] == "succeeded"
    assert "stale" not in checks_file.read_text()
