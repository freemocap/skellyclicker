"""Calibration import and camera ↔ video matching through the API (docs/rewrite/components/05)."""

import json
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from skellyclicker.api.state import AppState
from skellyclicker.app import create_app
from skellyclicker.geometry.camera import Camera
from skellyclicker.geometry.testing import camera, camera_toml, scene_points

SYNC = ["h264_cfr", "odd_resolution", "rotation_90"]  # 640x480, 641x479, 640x480 (stored)
MILD = [-0.05, 0.01, 0.0, 0.0, 0.0]


@pytest.fixture
def state(tmp_path):
    return AppState(tmp_path / "home", flush_quiet_seconds=0.1)


@pytest.fixture
def client(state):
    with TestClient(create_app(state=state)) as c:
        yield c


@pytest.fixture
def project(client, tmp_path):
    r = client.post(
        "/api/projects",
        json={
            "path": str(tmp_path / "proj"),
            "name": "mice",
            "keypoint_names": ["nose", "eye", "tail"],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def wait_jobs(state, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(j.state in ("succeeded", "failed", "cancelled") for j in state.jobs.list()):
            return
        time.sleep(0.02)
    raise TimeoutError


@pytest.fixture
def group(client, state, project, barcode_videos):
    gid = client.post("/api/groups", json={"name": "rec1", "kind": "synchronized"}).json()["group"][
        "group_id"
    ]
    r = client.post(
        f"/api/groups/{gid}/videos", json={"paths": [str(barcode_videos[n].path) for n in SYNC]}
    )
    assert r.status_code == 202, r.text
    wait_jobs(state)
    return client.get(f"/api/groups/{gid}").json()


@pytest.fixture
def models(barcode_videos):
    """Cameras A, B named after the first two videos; C (1280x960, a 2x of 640x480) unnamed."""
    stem = {n: Path(barcode_videos[n].path).stem for n in SYNC}
    return [
        camera("A", (2000, 0, 800), size=(640, 480), f=500, dist=MILD, name=stem["h264_cfr"]),
        camera("B", (0, 2200, 900), size=(641, 479), f=520, dist=MILD, name=stem["odd_resolution"]),
        camera("C", (-1800, -1500, 1000), size=(1280, 960), f=1000, dist=MILD, name="side"),
    ]


def test_import_match_and_test_assignments(client, state, group, models, tmp_path):
    gid = group["group"]["group_id"]
    vids = {Path(v["path"]).name.split("-")[0]: v["video_id"] for v in group["videos"]}
    toml = tmp_path / "rec_camera_calibration.toml"
    toml.write_text(
        camera_toml(models, world=True, metadata="[metadata]\nreprojection_error_px = 0.3\n")
    )

    assert client.get(f"/api/groups/{gid}/calibration").json() is None
    r = client.post(f"/api/groups/{gid}/calibration", json={"path": str(toml)})
    assert r.status_code == 201, r.text
    info = r.json()
    assert info["source_format"] == "freemocap" and info["units"] == "mm" and info["active"]
    states = {v["video_id"]: (v["camera_id"], v["state"], v["matched_by"]) for v in info["views"]}
    assert states == {
        vids["h264_cfr"]: ("A", "calibrated", "name"),
        vids["odd_resolution"]: ("B", "calibrated", "name"),
        vids["rotation_90"]: (None, "needs_match", None),
    }
    assert info["unassigned_cameras"] == ["C"]
    proj = Path(state.project.root)
    stored = json.loads((proj / "groups" / gid / "calibration.json").read_text())
    assert (
        stored["calibration_id"]
        == client.get(f"/api/groups/{gid}").json()["group"]["calibration_id"]
    )

    # C is a 2x rescale of the third video: mismatched until confirmed, then scaled intrinsics.
    put = lambda body: client.put(
        f"/api/groups/{gid}/calibration/assignment", json={"assignment": body}
    )
    view = lambda info, n: next(v for v in info["views"] if v["video_id"] == vids[n])
    r = put({vids["rotation_90"]: {"camera_id": "C"}})
    assert view(r.json(), "rotation_90")["state"] == "size_mismatch"
    r = put({vids["rotation_90"]: {"camera_id": "C", "rescale": True}})
    v = view(r.json(), "rotation_90")
    assert v["state"] == "calibrated" and v["camera"]["image_size"] == [640, 480]
    assert v["camera"]["K"][0][0] == pytest.approx(500) and v["camera"]["K"][0][2] == pytest.approx(
        (models[2].K[0][2] + 0.5) / 2 - 0.5
    )

    # Labels at the true projections; then scramble the assignment and let the test find it.
    true = {"h264_cfr": "A", "odd_resolution": "B", "rotation_90": "C"}
    cams = {
        n: Camera.from_model(
            next(m for m in models if m.camera_id == c), (640, 480) if c != "B" else (641, 479)
        )
        for n, c in true.items()
    }
    pts = scene_points(9, seed=2)
    observations = []
    for n, cam in cams.items():
        px = cam.project(pts)
        assert np.all((px > 0) & (px < [640, 479]))
        for i, (x, y) in enumerate(px):
            observations.append(
                {
                    "video_id": vids[n],
                    "frame_index": 10 + 10 * (i // 3),
                    "keypoint_id": ["kp_nose", "kp_eye", "kp_tail"][i % 3],
                    "x": float(x),
                    "y": float(y),
                }
            )
    r = client.put("/api/labels/observations", json={"observations": observations})
    assert r.status_code == 200, r.text
    put({vids["h264_cfr"]: {"camera_id": "C", "rescale": True}})  # takes C from rotation_90
    info = client.get(f"/api/groups/{gid}/calibration").json()
    assert view(info, "rotation_90")["state"] == "needs_match"

    r = client.post(f"/api/groups/{gid}/calibration/match-test")
    assert r.status_code == 200, r.text
    best = r.json()["candidates"][0]
    assert best["assignment"] == {vids[n]: c for n, c in true.items()}
    assert best["rescaled"] == [vids["rotation_90"]]
    assert best["median_error_px"] < 0.01 and best["points"] == 9
    assert not r.json()["ambiguous"]
    r = put(
        {
            vid: {
                "camera_id": best["assignment"][vid],
                "rescale": vid in best["rescaled"],
                "matched_by": "test",
            }
            for vid in best["assignment"]
        }
    )
    assert all(v["state"] == "calibrated" for v in r.json()["views"])

    # Re-import keeps choices whose camera still exists.
    r = client.post(f"/api/groups/{gid}/calibration", json={"path": str(toml)})
    assert view(r.json(), "rotation_90")["camera_id"] == "C"
    assert view(r.json(), "rotation_90")["matched_by"] == "test"

    # Removing a video frees its camera.
    client.delete(f"/api/groups/{gid}/videos/{vids['rotation_90']}")
    info = client.get(f"/api/groups/{gid}/calibration").json()
    assert info["unassigned_cameras"] == ["C"] and len(info["views"]) == 2

    assert client.delete(f"/api/groups/{gid}/calibration").status_code == 204
    assert client.get(f"/api/groups/{gid}/calibration").json() is None
    assert client.get(f"/api/groups/{gid}").json()["group"]["calibration_id"] is None


def test_calibration_survives_reopen(client, state, group, models, tmp_path):
    gid = group["group"]["group_id"]
    toml = tmp_path / "calibration.toml"
    toml.write_text(camera_toml(models))
    client.post(f"/api/groups/{gid}/calibration", json={"path": str(toml)})
    root = str(state.project.root)
    toml.unlink()  # the project keeps its own copy
    client.post("/api/projects/close")
    r = client.post("/api/projects/open", json={"path": root})
    assert r.status_code == 200, r.text
    info = client.get(f"/api/groups/{gid}/calibration").json()
    assert info["source_format"] == "anipose" and len(info["cameras"]) == 3
    assert sum(v["state"] == "calibrated" for v in info["views"]) == 2


def test_import_errors(client, state, group, project, models, tmp_path):
    gid = group["group"]["group_id"]
    bad = tmp_path / "bad.toml"
    bad.write_text('[cam_0]\nmatrix = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]\nname = "x"\n')
    r = client.post(f"/api/groups/{gid}/calibration", json={"path": str(bad)})
    assert r.status_code == 422 and r.json()["error"]["code"] == "calibration_invalid"
    assert "missing" in r.json()["error"]["message"]

    single = client.post("/api/groups", json={"name": "s", "kind": "unsynchronized"}).json()[
        "group"
    ]["group_id"]
    good = tmp_path / "good.toml"
    good.write_text(camera_toml(models))
    r = client.post(f"/api/groups/{single}/calibration", json={"path": str(good)})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_synchronized"

    client.post(f"/api/groups/{gid}/calibration", json={"path": str(good)})
    r = client.post(f"/api/groups/{gid}/calibration/match-test")
    assert r.status_code == 422 and r.json()["error"]["code"] == "not_enough_labels"
    r = client.put(
        f"/api/groups/{gid}/calibration/assignment",
        json={"assignment": {group["videos"][0]["video_id"]: {"camera_id": "nope"}}},
    )
    assert r.status_code == 404


def test_moment_geometry_and_accepting_projections(client, state, group, models, tmp_path):
    gid = group["group"]["group_id"]
    vids = {Path(v["path"]).name.split("-")[0]: v["video_id"] for v in group["videos"]}
    toml = tmp_path / "calibration.toml"
    toml.write_text(camera_toml(models))
    client.post(f"/api/groups/{gid}/calibration", json={"path": str(toml)})
    r = client.put(
        f"/api/groups/{gid}/calibration/assignment",
        json={"assignment": {vids["rotation_90"]: {"camera_id": "C", "rescale": True}}},
    )
    assert all(v["state"] == "calibrated" for v in r.json()["views"])
    size = {"h264_cfr": (640, 480), "odd_resolution": (641, 479), "rotation_90": (640, 480)}
    cam_of = {"h264_cfr": "A", "odd_resolution": "B", "rotation_90": "C"}
    cams = {
        n: Camera.from_model(next(m for m in models if m.camera_id == c), size[n])
        for n, c in cam_of.items()
    }
    point = np.array([[25.0, -30.0, 210.0]])
    truth = {n: cams[n].project(point)[0] for n in cams}

    def put(n, xy, kp="kp_nose", **kw):
        body = {
            "video_id": vids[n],
            "frame_index": 12,
            "keypoint_id": kp,
            "x": float(xy[0]),
            "y": float(xy[1]),
            **kw,
        }
        r = client.put("/api/labels/observations", json={"observations": [body]})
        assert r.status_code == 200, r.text

    def moment():
        r = client.get(f"/api/groups/{gid}/geometry/moment", params={"frame": 12})
        assert r.status_code == 200, r.text
        m = r.json()
        nose = next(k for k in m["keypoints"] if k["keypoint_id"] == "kp_nose")
        return m, nose, {v["video_id"]: v for v in nose["views"]}

    # One view: nothing to triangulate.
    put("h264_cfr", truth["h264_cfr"])
    m, nose, views = moment()
    assert m["threshold_px"] == 5.0 and len(m["calibrated"]) == 3
    assert nose["point"] is None and nose["independent_views"] == 1

    # Two views: a projection in the third at the true pixel.
    put("odd_resolution", truth["odd_resolution"])
    m, nose, views = moment()
    assert np.allclose(nose["point"], point[0], atol=1e-3)
    third = views[vids["rotation_90"]]
    assert third["projection"] is not None and not third["has_observation"]
    assert np.allclose(third["projection"], truth["rotation_90"], atol=1e-4)
    assert views[vids["h264_cfr"]]["error_px"] < 1e-4
    assert views[vids["h264_cfr"]]["loo_error_px"] is None  # needs 3 independent views

    # Accept: stored as accepted_projection; it doesn't triangulate, and one undo removes it.
    r = client.post(f"/api/groups/{gid}/geometry/accept-projections", json={"frame": 12})
    assert r.status_code == 200, r.text
    assert r.json()["accepted"] == 1 and r.json()["action"] == "accept_projections"
    labels = client.get(
        "/api/labels", params={"video_id": vids["rotation_90"], "start": 12, "stop": 13}
    ).json()
    stored = next(o for o in labels["observations"] if o["keypoint_id"] == "kp_nose")
    assert stored["origin"] == "accepted_projection" and stored["source_ref"].startswith(
        "calibration:"
    )
    assert np.allclose([stored["x"], stored["y"]], truth["rotation_90"], atol=1e-4)
    m, nose, views = moment()
    third = views[vids["rotation_90"]]
    assert third["has_observation"] and not third["independent"] and third["projection"] is None
    assert nose["independent_views"] == 2
    again = client.post(f"/api/groups/{gid}/geometry/accept-projections", json={"frame": 12}).json()
    assert again["accepted"] == 0 and again["action"] is None
    assert client.post(f"/api/groups/{gid}/undo").status_code == 200
    m, nose, views = moment()
    assert views[vids["rotation_90"]]["projection"] is not None

    # Three independent views, one placed 20 px off: without it the other two agree, so it is
    # the suspect.
    put("rotation_90", truth["rotation_90"] + [14.0, -14.0])
    m, nose, views = moment()
    assert max(v["error_px"] for v in views.values()) > m["threshold_px"]
    assert [n for n in vids if views[vids[n]]["suspect"]] == ["rotation_90"]
    assert views[vids["rotation_90"]]["others_error_px"] < 1e-3
    assert views[vids["rotation_90"]]["loo_error_px"] > 15


def test_geometry_needs_calibration(client, group):
    gid = group["group"]["group_id"]
    r = client.get(f"/api/groups/{gid}/geometry/moment", params={"frame": 0})
    assert r.status_code == 404 and r.json()["error"]["code"] == "no_calibration"


def _calibrated_group_with_labels(client, group, models, tmp_path, frames, off=None):
    """All three views calibrated; every keypoint labeled at its true projection on ``frames``
    (``off``: {(view name, frame): (dx, dy)} moves some labels)."""
    gid = group["group"]["group_id"]
    vids = {Path(v["path"]).name.split("-")[0]: v["video_id"] for v in group["videos"]}
    toml = tmp_path / "calibration.toml"
    toml.write_text(camera_toml(models))
    client.post(f"/api/groups/{gid}/calibration", json={"path": str(toml)})
    client.put(
        f"/api/groups/{gid}/calibration/assignment",
        json={"assignment": {vids["rotation_90"]: {"camera_id": "C", "rescale": True}}},
    )
    size = {"h264_cfr": (640, 480), "odd_resolution": (641, 479), "rotation_90": (640, 480)}
    cam_of = {"h264_cfr": "A", "odd_resolution": "B", "rotation_90": "C"}
    cams = {
        n: Camera.from_model(next(m for m in models if m.camera_id == c), size[n])
        for n, c in cam_of.items()
    }
    pts = scene_points(3 * len(frames), seed=5) * 0.6
    obs = []
    for n, cam in cams.items():
        px = cam.project(pts)
        for i, frame in enumerate(frames):
            for k, kp in enumerate(["kp_nose", "kp_eye", "kp_tail"]):
                x, y = px[3 * i + k]
                dx, dy = (off or {}).get((n, frame, kp), (0.0, 0.0))
                obs.append(
                    {
                        "video_id": vids[n],
                        "frame_index": frame,
                        "keypoint_id": kp,
                        "x": float(x + dx),
                        "y": float(y + dy),
                    }
                )
    r = client.put("/api/labels/observations", json={"observations": obs})
    assert r.status_code == 200, r.text
    return gid, vids


def test_reprojection_qa_frames_and_dataset_check(client, state, group, models, tmp_path):
    off = {("odd_resolution", 20, "kp_eye"): (18.0, -9.0)}
    gid, vids = _calibrated_group_with_labels(client, group, models, tmp_path, [10, 20, 30], off)

    qa = client.get(f"/api/groups/{gid}/geometry/qa").json()
    assert qa["points"] == 9 and qa["moments"] == 3 and qa["labels"] == 27
    assert qa["median_error_px"] < 0.01  # the calibration is fine
    assert qa["over_threshold"] >= 1
    worst = qa["outliers"][0]
    assert (worst["video_id"], worst["frame_index"], worst["keypoint_id"]) == (
        vids["odd_resolution"],
        20,
        "kp_eye",
    )
    assert worst["suspect"] and worst["error_px"] > 5
    assert [k["keypoint_id"] for k in qa["by_keypoint"]] == [
        "kp_nose",
        "kp_eye",
        "kp_tail",
    ]  # skeleton order
    assert qa["histogram_max_px"] == 10
    for k in qa["by_keypoint"]:
        assert len(k["bins"]) == 20 and sum(k["bins"]) + k["overflow"] == k["count"] == 9
    eye = next(k for k in qa["by_keypoint"] if k["keypoint_id"] == "kp_eye")
    assert eye["over_threshold"] >= 1 and eye["bins"][0] >= 6  # the two clean moments

    rows = client.get("/api/labels/frames", params={"group_id": gid}).json()
    by = {(r["video_id"], r["frame_index"]): r for r in rows}
    bad = by[(vids["odd_resolution"], 20)]
    assert bad["reprojection_error_px"] > 5 and bad["reprojection_suspect"]
    assert by[(vids["h264_cfr"], 10)]["reprojection_error_px"] < 0.01
    assert not by[(vids["h264_cfr"], 10)]["reprojection_suspect"]

    # The threshold is a project setting: raising it clears the outliers.
    project = client.get("/api/project").json()
    r = client.patch(
        "/api/project", json={"settings": {**project["settings"], "reprojection_threshold_px": 50}}
    )
    assert r.status_code == 200, r.text
    assert client.get(f"/api/groups/{gid}/geometry/qa").json()["over_threshold"] == 0
    client.patch(
        "/api/project", json={"settings": {**project["settings"], "reprojection_threshold_px": 5}}
    )

    # Dataset check: the outlier is listed, as the likely wrong view.
    r = client.post("/api/datasets", json={"name": "s", "dry_run": True})
    assert r.status_code in (200, 201), r.text
    checks = {c["check"]: c for c in r.json()["checks"]}
    assert "reprojection_outliers" in checks and "calibration_mismatch" not in checks
    assert "likely wrong view" in checks["reprojection_outliers"]["examples"][0]
    assert f"{vids['odd_resolution']}:20" in checks["reprojection_outliers"]["examples"][0]


def test_wrong_assignment_shows_as_calibration_mismatch(client, state, group, models, tmp_path):
    gid, vids = _calibrated_group_with_labels(client, group, models, tmp_path, [10, 20])
    # Swap A and C (C rescaled onto the first video): every label now disagrees.
    client.put(
        f"/api/groups/{gid}/calibration/assignment",
        json={
            "assignment": {
                vids["h264_cfr"]: {"camera_id": "C", "rescale": True},
                vids["rotation_90"]: {"camera_id": "A"},
            }
        },
    )
    qa = client.get(f"/api/groups/{gid}/geometry/qa").json()
    assert qa["median_error_px"] > qa["threshold_px"]
    r = client.post("/api/datasets", json={"name": "s", "dry_run": True})
    assert "calibration_mismatch" in {c["check"] for c in r.json()["checks"]}
