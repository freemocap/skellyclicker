"""Importing the original app's CSVs (01 §Importers, 11 §Migration), through the API."""

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from skellyclicker.api.state import AppState
from skellyclicker.app import create_app
from skellyclicker.core.legacy_export import export_path
from skellyclicker.importers.legacy import (
    LegacyImportError,
    check_frames,
    read_legacy_csv,
    read_tracked_points,
    to_stored,
)
from skellyclicker.importers.opencv_frames import LegacyFrames, opencv_available, thumbnail
from skellyclicker_frames.testing.barcode import bright_pixel_location

needs_opencv = pytest.mark.skipif(not opencv_available(), reason="OpenCV not installed")


@pytest.fixture
def state(tmp_path):
    return AppState(tmp_path / "home", flush_quiet_seconds=0.1)


@pytest.fixture
def client(state):
    with TestClient(create_app(state=state)) as c:
        yield c
        for job in state.jobs.list():  # let verification jobs finish before shutdown
            wait_job(c, job.job_id)


@pytest.fixture
def project(client, tmp_path):
    r = client.post(
        "/api/projects",
        json={"path": str(tmp_path / "proj"), "name": "mice", "keypoint_names": ["nose", "eye"]},
    )
    assert r.status_code == 201, r.text
    return r.json()


def wait_job(client, job_id, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise TimeoutError(job_id)


def make_group(client, kind, paths):
    gid = client.post("/api/groups", json={"kind": kind}).json()["group"]["group_id"]
    r = client.post(f"/api/groups/{gid}/videos", json={"paths": [str(p) for p in paths]})
    assert r.status_code == 202, r.text
    assert wait_job(client, r.json()["job"]["job_id"])["state"] == "succeeded"
    return client.get(f"/api/groups/{gid}").json()


def write_legacy_csv(path: Path, names: list[str], rows: dict, frames: int | None = None):
    """The original app's format: every (video, frame) row, empty cells where nothing is placed."""
    columns = [f"{n}_{a}" for n in names for a in ("x", "y")]
    index = sorted(
        {(v, f) for v, f in rows}
        | ({(v, f) for v, _ in rows for f in range(frames)} if frames else set())
    )
    df = pd.DataFrame(
        np.nan, index=pd.MultiIndex.from_tuples(index, names=["video", "frame"]), columns=columns
    )
    for (v, f), points in rows.items():
        for n, (x, y) in points.items():
            df.loc[(v, f), [f"{n}_x", f"{n}_y"]] = [x, y]
    df.to_csv(path)
    return path


def run_import(client, body, *, ok=True):
    r = client.post("/api/imports/legacy-csv", json=body)
    assert r.status_code == 202, r.text
    job = wait_job(client, r.json()["job"]["job_id"])
    if not ok:
        return job
    assert job["state"] == "succeeded", job
    return client.get(f"/api/imports/{job['job_id']}/report").json()


def labels_of(client, video_id):
    return {
        (o["frame_index"], o["keypoint_id"]): o
        for o in client.get(f"/api/labels?video_id={video_id}").json()["observations"]
    }


# -- files ------------------------------------------------------------------------


def test_read_legacy_csv_dense_file(tmp_path):
    path = write_legacy_csv(
        tmp_path / "s.csv",
        ["nose", "eye"],
        {("cam1.mp4", 3): {"nose": (10, 20)}, ("cam1.mp4", 7): {"nose": (1, 2), "eye": (3, 4)}},
        frames=12,
    )
    csv = read_legacy_csv(path)
    assert csv.point_names == ["nose", "eye"]
    assert csv.video_names == ["cam1.mp4"]
    assert csv.points["cam1.mp4"] == {
        3: {"nose": (10.0, 20.0)},
        7: {"nose": (1.0, 2.0), "eye": (3.0, 4.0)},
    }


def test_read_legacy_csv_odd_rows(tmp_path):
    path = tmp_path / "odd.csv"
    path.write_text(
        "video,frame,nose_x,nose_y,eye_x,eye_y,comment\n"
        "a.mp4,1,5,6,,7,hi\n"  # eye has only y
        "a.mp4,1,8,9,1,1,\n"  # repeated row: nose keeps the first value, eye is new
        "a.mp4,x,1,1,,,\n"  # no frame number
    )
    csv = read_legacy_csv(path)
    assert csv.points["a.mp4"] == {1: {"nose": (5.0, 6.0), "eye": (1.0, 1.0)}}
    text = " ".join(csv.warnings)
    assert "comment" in text and "only an x or only a y" in text and "repeated" in text
    assert "no valid frame number" in text
    (tmp_path / "bad.csv").write_text("a,b\n1,2\n")
    with pytest.raises(LegacyImportError, match="not a SkellyClicker labels CSV"):
        read_legacy_csv(tmp_path / "bad.csv")


def test_read_tracked_points(tmp_path):
    (tmp_path / "t.json").write_text(json.dumps({"tracked_point_names": ["nose", "eye", "nose"]}))
    assert read_tracked_points(tmp_path / "t.json") == ["nose", "eye"]
    (tmp_path / "bad.json").write_text("{}")
    with pytest.raises(LegacyImportError):
        read_tracked_points(tmp_path / "bad.json")


@pytest.mark.parametrize("turns", [0, 1, 2, 3])
def test_to_stored_inverts_rot90(turns):
    h, w = 5, 7
    image = np.arange(h * w).reshape(h, w)
    shown = np.rot90(image, turns)
    for yd in range(shown.shape[0]):
        for xd in range(shown.shape[1]):
            xs, ys = to_stored(float(xd), float(yd), turns, w, h)
            assert image[int(ys), int(xs)] == shown[yd, xd]


def test_check_frames_proposes_corrections_with_a_fake_opencv():
    """A legacy reader that is one frame late past frame 50: those frames get corrections."""
    rng = np.random.default_rng(0)
    pictures = rng.integers(0, 255, size=(100, 24, 32, 3), dtype=np.uint8)

    class V:
        video_id, path, frame_count, width, height = "v", "x.mp4", 100, 32, 24

    def legacy(path, frames):
        shown = [pictures[min(f + (f > 50), 99)] for f in frames]
        return LegacyFrames(
            np.stack([thumbnail(p) for p in shown]), np.ones(len(frames), bool), (24, 32)
        )

    check = check_frames([("x.mp4", V, [10, 60, 70])], lambda vid, i: pictures[i], legacy)
    assert check.matched_frames == 1 and check.checked_frames == 3
    assert [(c.frame_index, c.corrected_index) for c in check.corrections] == [(60, 61), (70, 71)]


# -- through the API ------------------------------------------------------------------


@pytest.fixture
def cfr_group(client, project, barcode_videos):
    return make_group(client, "single", [barcode_videos["h264_cfr"].path])


def test_dry_run_then_apply_matches_points_videos_and_undo(
    client, project, cfr_group, barcode_videos, tmp_path
):
    video = cfr_group["videos"][0]
    vid, gid = video["video_id"], cfr_group["group"]["group_id"]
    kp = {k["name"]: k["keypoint_id"] for k in project["skeleton"]["keypoints"]}
    name = Path(video["path"]).name
    xy = {f: bright_pixel_location(f, 640, 480) for f in (3, 10, 20)}
    csv = write_legacy_csv(
        tmp_path / "session.csv",
        ["nose", "Eye", "tail"],
        {
            (name, 3): {"nose": xy[3], "Eye": xy[3], "tail": xy[3]},
            (name, 10): {"nose": xy[10]},
            (name, 20): {"nose": (700, 5)},  # outside the 640×480 image
            (name, 95): {"nose": (1, 1)},  # past the last frame (90)
            ("other_cam.mp4", 1): {"nose": (1, 1)},
        },
        frames=4,
    )
    tracked = tmp_path / "tracked_points.json"
    tracked.write_text(json.dumps({"tracked_point_names": ["nose", "Eye", "tail", "paw"]}))
    # A label already there: the same place for frame 10's nose would be "unchanged".
    r = client.put(
        "/api/labels/observations",
        json={
            "observations": [
                {
                    "video_id": vid,
                    "frame_index": 3,
                    "keypoint_id": kp["nose"],
                    "x": 1.0,
                    "y": 1.0,
                    "visibility": "visible",
                }
            ]
        },
    )
    assert r.status_code == 200, r.text

    body = {"csv_path": str(csv), "tracked_points_path": str(tracked), "group_id": gid}
    report = run_import(client, body)
    assert not report["applied"]
    assert {v["name"]: (v["video_id"], v["matched_by"]) for v in report["videos"]} == {
        name: (vid, "name"), "other_cam.mp4": (None, "none"),
    }  # fmt: skip
    points = {p["name"]: (p["target"], p["matched_by"]) for p in report["points"]}
    assert points == {
        "nose": (kp["nose"], "name"), "Eye": (kp["eye"], "name"),  # case-insensitive
        "tail": ("+new", "new"), "paw": ("+new", "new"),  # paw: only in tracked_points.json
    }  # fmt: skip
    assert report["keypoints_added"] == ["tail", "paw"]
    assert report["conflicts"] == 1 and report["on_conflict"] == "keep"
    assert report["observations"] == 3  # eye+tail at 3, nose at 10
    assert report["out_of_image"] == 1 and report["out_of_range"] == 1
    assert report["frame_check"]["status"] in ("checked", "unavailable")
    assert len(labels_of(client, vid)) == 1  # dry run wrote nothing

    report = run_import(
        client,
        {**body, "dry_run": False, "on_conflict": "replace", "frame_check": report["frame_check"]},
    )
    assert report["applied"] and report["observations"] == 4 and report["action_id"]
    skeleton = client.get("/api/project/skeleton").json()["keypoints"]
    assert [k["name"] for k in skeleton] == ["nose", "eye", "tail", "paw"]
    labels = labels_of(client, vid)
    assert (labels[(3, kp["nose"])]["x"], labels[(3, kp["nose"])]["y"]) == xy[3]
    assert labels[(10, kp["nose"])]["origin"] == "imported"
    assert labels[(10, kp["nose"])]["source_ref"] == "legacy:session.csv"
    frames = {
        f["frame_index"]: f["status"]
        for f in client.get(f"/api/labels/frames?group_id={gid}").json()
    }
    assert frames == {3: "in_progress", 10: "in_progress"}  # paw is never labeled

    # One undo step takes the whole import back (the old nose at frame 3 returns).
    assert client.post(f"/api/groups/{gid}/undo").json()["action"] == "undo"
    labels = labels_of(client, vid)
    assert len(labels) == 1 and labels[(3, kp["nose"])]["x"] == 1.0


def test_video_and_point_overrides(client, project, cfr_group, tmp_path):
    vid, gid = cfr_group["videos"][0]["video_id"], cfr_group["group"]["group_id"]
    kp = {k["name"]: k["keypoint_id"] for k in project["skeleton"]["keypoints"]}
    csv = write_legacy_csv(
        tmp_path / "s.csv",
        ["snout", "junk"],
        {("renamed.mp4", 5): {"snout": (4, 4), "junk": (5, 5)}},
    )
    body = {
        "csv_path": str(csv), "group_id": gid, "dry_run": False, "check_frames": False,
        "video_map": {"renamed.mp4": vid}, "keypoint_map": {"snout": kp["nose"], "junk": None},
    }  # fmt: skip
    report = run_import(client, body)
    assert report["observations"] == 1 and report["keypoints_added"] == []
    assert report["frame_check"]["status"] == "off"
    assert set(labels_of(client, vid)) == {(5, kp["nose"])}
    r = client.post(
        "/api/imports/legacy-csv", json={**body, "keypoint_map": {"snout": "kp_missing"}}
    )
    job = wait_job(client, r.json()["job"]["job_id"])
    assert job["state"] == "failed" and "not an active keypoint" in job["error"]["message"]


def test_bad_files_fail_fast(client, project, cfr_group, tmp_path):
    gid = cfr_group["group"]["group_id"]
    r = client.post(
        "/api/imports/legacy-csv", json={"csv_path": str(tmp_path / "nope.csv"), "group_id": gid}
    )
    assert r.status_code == 422 and "can't read" in r.json()["error"]["message"]


def test_without_opencv_the_check_is_reported_unavailable(
    client, project, cfr_group, tmp_path, monkeypatch
):
    monkeypatch.setattr("skellyclicker.importers.legacy.opencv_available", lambda: False)
    name = Path(cfr_group["videos"][0]["path"]).name
    csv = write_legacy_csv(tmp_path / "s.csv", ["nose"], {(name, 1): {"nose": (2, 2)}})
    report = run_import(client, {"csv_path": str(csv), "group_id": cfr_group["group"]["group_id"]})
    assert report["frame_check"]["status"] == "unavailable"
    assert "skellyclicker[legacy-import]" in report["frame_check"]["message"]


@needs_opencv
def test_frame_check_corrects_vfr_seeks(client, project, barcode_videos, tmp_path):
    """OpenCV's seek lands one frame early near the end of the VFR fixture (11 §Migration)."""
    group = make_group(client, "single", [barcode_videos["h264_vfr"].path])
    vid, gid = group["videos"][0]["video_id"], group["group"]["group_id"]
    name = Path(group["videos"][0]["path"]).name
    rows = {
        (name, f): {"nose": bright_pixel_location(max(f - (f >= 87), 0), 640, 480)}
        for f in (5, 87, 88)
    }
    csv = write_legacy_csv(tmp_path / "vfr.csv", ["nose"], rows)
    report = run_import(client, {"csv_path": str(csv), "group_id": gid})
    check = report["frame_check"]
    assert check["status"] == "checked" and check["checked_frames"] == 3
    assert [(c["frame_index"], c["corrected_index"]) for c in check["corrections"]] == [
        (87, 86),
        (88, 87),
    ]
    report = run_import(
        client, {"csv_path": str(csv), "group_id": gid, "dry_run": False, "frame_check": check}
    )
    labels = labels_of(client, vid)
    assert sorted(f for f, _ in labels) == [5, 86, 87]
    # Each point now sits on the bright pixel of the frame it was placed on.
    for frame, _ in labels:
        o = labels[(frame, next(k for f, k in labels if f == frame))]
        assert (o["x"], o["y"]) == bright_pixel_location(frame, 640, 480)
    # Without corrections the original numbers are kept.
    report = run_import(
        client,
        {"csv_path": str(csv), "group_id": gid, "frame_check": check, "use_corrections": False},
    )
    # 88 as numbered is new; 87 as numbered conflicts with the corrected 88; 5 is unchanged.
    assert (report["observations"], report["conflicts"], report["unchanged"]) == (1, 1, 1)


@needs_opencv
def test_frame_check_turns_rotated_video_points_back(client, project, barcode_videos, tmp_path):
    """OpenCV shows the rotation_90 fixture turned; the original app's points are in that picture."""
    group = make_group(client, "single", [barcode_videos["rotation_90"].path])
    video = group["videos"][0]
    vid, gid, w = video["video_id"], group["group"]["group_id"], video["width"]
    name = Path(video["path"]).name
    rows = {}
    for f in (2, 30):
        xs, ys = bright_pixel_location(f, 640, 480)
        rows[(name, f)] = {
            "nose": (ys, w - 1 - xs)
        }  # stored → shown, a quarter turn counterclockwise
    csv = write_legacy_csv(tmp_path / "rot.csv", ["nose"], rows)
    report = run_import(client, {"csv_path": str(csv), "group_id": gid, "dry_run": False})
    assert [r["quarter_turns"] for r in report["frame_check"]["rotated"]] == [1]
    assert report["frame_check"]["matched_frames"] == 2
    labels = labels_of(client, vid)
    assert {f: (o["x"], o["y"]) for (f, _), o in labels.items()} == {
        f: bright_pixel_location(f, 640, 480) for f in (2, 30)
    }


def test_legacy_export_round_trip(client, state, project, cfr_group, tmp_path):
    """Import → the labels_export CSV has the same values (01 §Testing)."""
    gid = cfr_group["group"]["group_id"]
    name = Path(cfr_group["videos"][0]["path"]).name
    rows = {(name, 2): {"nose": (1.5, 2.25), "eye": (3.0, 4.0)}, (name, 9): {"eye": (10.0, 11.0)}}
    csv = write_legacy_csv(tmp_path / "s.csv", ["nose", "eye"], rows, frames=12)
    run_import(
        client, {"csv_path": str(csv), "group_id": gid, "dry_run": False, "check_frames": False}
    )
    state.flush_due(force=True)
    out = export_path(state.project, gid)
    exported = pd.read_csv(out).set_index(["video", "frame"])
    original = pd.read_csv(csv).set_index(["video", "frame"]).dropna(how="all")
    pd.testing.assert_frame_equal(exported, original, check_dtype=False)
