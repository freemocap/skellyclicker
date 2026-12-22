"""Relinking moved videos and image sets (video/relink.py), through the API."""

import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from skellyclicker.api.state import AppState
from skellyclicker.app import create_app
from skellyclicker.video.relink import _moved_prefix
from skellyclicker_frames.testing.barcode import render_frame
from skellyclicker_frames.testing.images import write_image


@pytest.fixture
def state(tmp_path):
    return AppState(tmp_path / "home", flush_quiet_seconds=0.1)


@pytest.fixture
def client(state):
    with TestClient(create_app(state=state)) as c:
        yield c


def wait_jobs(state, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        jobs = state.jobs.list()
        if all(j.state in ("succeeded", "failed", "cancelled") for j in jobs):
            return jobs
        time.sleep(0.02)
    raise TimeoutError([(j.kind, j.state) for j in state.jobs.list()])


@pytest.fixture
def setup(client, state, tmp_path, barcode_videos):
    """A project with two videos and an image set, all verified, under ``recordings/``."""
    r = client.post(
        "/api/projects",
        json={"path": str(tmp_path / "proj"), "name": "m", "keypoint_names": ["nose"]},
    )
    assert r.status_code == 201, r.text
    rec = tmp_path / "recordings" / "day1"
    rec.mkdir(parents=True)
    a = shutil.copy(barcode_videos["h264_cfr"].path, rec / "cam_a.mp4")
    b = shutil.copy(barcode_videos["h264_bframes_long_gop"].path, rec / "cam_b.mp4")
    pics = rec / "pics"
    pics.mkdir()
    for n in (1, 5, 9):
        write_image(pics / f"img{n}.png", render_frame(n, 640, 480))
    gid = client.post("/api/groups", json={"name": "g", "kind": "unsynchronized"}).json()
    gid = gid["group"]["group_id"]
    r = client.post(f"/api/groups/{gid}/videos", json={"paths": [str(a), str(b), str(pics)]})
    assert r.status_code == 202, r.text
    jobs = wait_jobs(state)
    assert all(j.state == "succeeded" for j in jobs), [(j.kind, j.error) for j in jobs]
    videos = {Path(v["path"]).name: v for v in client.get(f"/api/groups/{gid}").json()["videos"]}
    return {"gid": gid, "rec": rec, "videos": videos, "tmp": tmp_path}


def relink(client, state, body):
    r = client.post("/api/videos/relink", json=body)
    assert r.status_code == 202, r.text
    job_id = r.json()["job"]["job_id"]
    wait_jobs(state)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["state"] == "succeeded", job.get("error")
    report = client.get(f"/api/videos/relink/{job_id}/report").json()
    return {i["video_id"]: i for i in report["items"]}, report


def test_moved_drive_found_and_relinked(client, state, setup):
    """The whole recordings folder moved: found by name, then by the moved parent folder; the
    renamed one by fingerprint. Applying keeps the frames and labels working."""
    v = setup["videos"]
    new = setup["tmp"] / "new_drive" / "lab" / "day1"
    new.parent.mkdir(parents=True)
    shutil.move(setup["rec"], new)
    (new / "cam_b.mp4").rename(new / "renamed.mp4")
    summary = client.get(f"/api/groups/{setup['gid']}").json()
    assert set(summary["missing_video_ids"]) == {x["video_id"] for x in v.values()}
    for video in v.values():
        r = client.get(f"/api/videos/{video['video_id']}/frames/0")
        assert r.status_code == 404 and r.json()["error"]["code"] == "file_not_found"

    items, report = relink(client, state, {"roots": [str(setup["tmp"] / "new_drive")]})
    a, b, pics = (items[v[n]["video_id"]] for n in ("cam_a.mp4", "cam_b.mp4", "pics"))
    assert (a["new_path"], a["how"]) == (str(new / "cam_a.mp4"), "fingerprint")
    assert (b["new_path"], b["how"]) == (str(new / "renamed.mp4"), "fingerprint")
    assert (pics["new_path"], pics["how"]) == (str(new / "pics"), "fingerprint")
    assert not report["applied"] and not any(i["applied"] for i in items.values())
    assert client.get(f"/api/groups/{setup['gid']}").json()["missing_video_ids"]  # dry run

    paths = {vid: i["new_path"] for vid, i in items.items()}
    items, report = relink(
        client,
        state,
        {"paths": paths, "roots": [str(setup["tmp"] / "new_drive")], "dry_run": False},
    )
    assert report["applied"] and all(i["applied"] for i in items.values())
    summary = client.get(f"/api/groups/{setup['gid']}").json()
    assert summary["missing_video_ids"] == []
    for video in summary["videos"]:
        r = client.get(f"/api/videos/{video['video_id']}/frames/2?format=png")
        assert r.status_code == 200 and r.headers["X-Frame-Index"] == "2"
    hints = client.get("/api/project").json()["video_root_hints"]
    assert str((setup["tmp"] / "new_drive").resolve()) in hints


def test_same_frames_with_another_fingerprint(client, state, setup):
    """A file whose bytes changed (here: padded) but that decodes to the same frames is
    accepted by picture; its fingerprint is updated."""
    video = setup["videos"]["cam_a.mp4"]
    padded = setup["tmp"] / "padded.mp4"
    shutil.copy(video["path"], padded)
    with padded.open("ab") as f:
        f.write(b"\0" * 4096)
    items, _ = relink(client, state, {"paths": {video["video_id"]: str(padded)}, "dry_run": False})
    item = items[video["video_id"]]
    assert item["applied"] and item["how"] == "pictures"
    after = client.get(f"/api/videos/{video['video_id']}").json()
    assert after["path"] == str(padded.resolve()) and after["fingerprint"] != video["fingerprint"]


def test_other_videos_refused(client, state, setup, barcode_videos, tmp_path):
    v = setup["videos"]
    vfr = shutil.copy(barcode_videos["h264_vfr"].path, tmp_path / "vfr.mp4")  # other timing
    odd = barcode_videos["odd_resolution"].path
    other_pics = tmp_path / "other_pics"
    other_pics.mkdir()
    for n in (1, 5, 9):  # same names, other pictures
        write_image(other_pics / f"img{n}.png", 255 - render_frame(n, 640, 480))
    few = tmp_path / "few"
    few.mkdir()
    shutil.copy(setup["rec"] / "pics" / "img1.png", few / "img1.png")
    body = {
        "paths": {
            v["cam_a.mp4"]["video_id"]: str(vfr),
            v["cam_b.mp4"]["video_id"]: str(odd),
            v["pics"]["video_id"]: str(other_pics),
        },
        "dry_run": False,
    }
    items, report = relink(client, state, body)
    assert not report["applied"]
    a, b, pics = (items[v[n]["video_id"]] for n in ("cam_a.mp4", "cam_b.mp4", "pics"))
    assert "frames don't line up" in a["problem"] or "different picture" in a["problem"]
    assert "641×479" in b["problem"]
    assert "different picture" in pics["problem"]
    items, _ = relink(client, state, {"paths": {v["pics"]["video_id"]: str(few)}, "dry_run": False})
    assert "2 of the set's 3 images are not in few" in items[v["pics"]["video_id"]]["problem"]
    for video in v.values():
        assert client.get(f"/api/videos/{video['video_id']}").json()["path"] == video["path"]


def test_not_found_reports_refused_candidates(client, state, setup, barcode_videos, tmp_path):
    v = setup["videos"]
    (setup["rec"] / "cam_a.mp4").unlink()
    decoy = tmp_path / "elsewhere"
    decoy.mkdir()
    shutil.copy(barcode_videos["h264_vfr"].path, decoy / "cam_a.mp4")
    items, _ = relink(client, state, {"roots": [str(decoy)]})
    item = items[v["cam_a.mp4"]["video_id"]]
    assert item["missing"] and item["new_path"] is None and item["problem"] == "not found"
    assert item["tried"] and str(decoy / "cam_a.mp4") in item["tried"][0]
    assert len(items) == 1  # only missing videos are searched for


def test_moved_prefix():
    assert _moved_prefix(Path("/a/x/y/v.mp4"), Path("/b/y/v.mp4")) == (Path("/a/x"), Path("/b"))
    assert _moved_prefix(Path("/a/v.mp4"), Path("/b/w.mp4")) is None
    assert _moved_prefix(Path("/a/v.mp4"), Path("/a/v.mp4")) is None
