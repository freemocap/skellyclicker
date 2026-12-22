import io
import logging
import shutil
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from skellyclicker.api.state import AppState
from skellyclicker.app import create_app
from skellyclicker_frames.testing.barcode import find_bright_pixel, read_barcode

SYNC = ["h264_cfr", "odd_resolution", "rotation_90"]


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
        jobs = state.jobs.list()
        if all(j.state in ("succeeded", "failed", "cancelled") for j in jobs):
            return jobs
        time.sleep(0.02)
    raise TimeoutError([(j.kind, j.state) for j in state.jobs.list()])


@pytest.fixture
def group(client, state, project, barcode_videos):
    r = client.post("/api/groups", json={"name": "rec1", "kind": "synchronized"})
    gid = r.json()["group"]["group_id"]
    r = client.post(
        f"/api/groups/{gid}/videos", json={"paths": [str(barcode_videos[n].path) for n in SYNC]}
    )
    assert r.status_code == 202, r.text
    wait_jobs(state)
    return client.get(f"/api/groups/{gid}").json()


def err(r):
    return r.json()["error"]["code"]


# -- basics ------------------------------------------------------------------------


def test_health_and_no_project(client):
    assert client.get("/api/health").json()["project"] is None
    r = client.get("/api/project")
    assert r.status_code == 409 and err(r) == "no_project"


def test_loopback_guard(client):
    assert client.get("/api/health", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/api/health", headers={"Origin": "null"}).status_code == 403
    assert client.get("/api/health", headers={"Origin": "http://localhost:5173"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).status_code == 200


def test_openapi_has_typed_routes(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert (
        "/api/labels/observations" in paths
        and "/api/videos/{video_id}/frames/{frame_index}" in paths
    )


# -- projects ----------------------------------------------------------------------


def test_one_project_at_a_time(client, state, project, tmp_path):
    assert client.get("/api/project").json()["name"] == "mice"
    r = client.post("/api/projects", json={"path": str(tmp_path / "other"), "name": "other"})
    assert r.status_code == 201
    assert client.get("/api/project").json()["name"] == "other"
    # The first project's lock was released, so it can be opened again.
    r = client.post("/api/projects/open", json={"path": project["path"]})
    assert r.status_code == 200 and r.json()["name"] == "mice"
    recent = [p["path"] for p in client.get("/api/projects/recent").json()]
    assert recent[:2] == [project["path"], str(tmp_path / "other")]


def test_open_missing_project(client, tmp_path):
    r = client.post("/api/projects/open", json={"path": str(tmp_path / "nope")})
    assert r.status_code == 404 and err(r) == "file_not_found"


def test_author_change_starts_new_session(client, project):
    first = client.get("/api/session").json()["session_id"]
    settings = client.get("/api/settings/user").json()
    r = client.put("/api/settings/user", json={**settings, "author": "philip"})
    assert r.json()["author"] == "philip"
    session = client.get("/api/session").json()
    assert session["session_id"] != first and session["author"] == "philip"
    assert client.patch("/api/session", json={"label": "fixes"}).json()["label"] == "fixes"


def test_user_state_merge(client, project):
    pid = project["project_id"]
    client.patch("/api/state/user", json={"projects": {pid: {"last_frame_index": 12}}})
    r = client.patch("/api/state/user", json={"projects": {pid: {"last_group_id": "g"}}})
    assert r.json()["projects"][pid] == {
        **r.json()["projects"][pid],
        "last_frame_index": 12,
        "last_group_id": "g",
    }


# -- groups and videos -------------------------------------------------------------


def test_add_videos_indexes_and_verifies(client, state, group):
    assert [v["camera_id"] for v in group["videos"]] == ["cam_0", "cam_1", "cam_2"]
    assert all(v["index_status"] == "ready" and v["frame_count"] == 90 for v in group["videos"])
    assert group["problems"] == [] and group["shared_frame_range"] == [0, 90]
    kinds = sorted(j.kind for j in state.jobs.list())
    assert kinds == ["index", "verify", "verify", "verify"]
    assert all(j.state == "succeeded" for j in state.jobs.list())
    index = client.get(f"/api/videos/{group['videos'][0]['video_id']}/index").json()
    assert index["verified"] and index["frame_count"] == 90


def test_sync_failure_found_by_indexing_fails_the_job(client, state, group, barcode_videos):
    gid = group["group"]["group_id"]
    r = client.post(
        f"/api/groups/{gid}/videos", json={"paths": [str(barcode_videos["h264_edit_list"].path)]}
    )
    assert r.status_code == 202  # container metadata looked fine
    job = state.jobs.wait(r.json()["job"]["job_id"])
    assert job.state == "failed" and job.error.code == "sync_check_failed"
    assert "83 frames" in job.error.details["problems"][0]
    assert len(client.get(f"/api/groups/{gid}").json()["videos"]) == 3


def test_sync_failure_from_metadata_is_immediate(client, group, barcode_videos):
    gid = group["group"]["group_id"]
    r = client.post(
        f"/api/groups/{gid}/videos",
        json={"paths": [str(barcode_videos["h264_bframes_long_gop"].path)]},
    )
    assert r.status_code == 422 and err(r) == "sync_check_failed"


def test_remove_and_readd_needs_choice(client, state, group, barcode_videos):
    gid = group["group"]["group_id"]
    vid = group["videos"][1]["video_id"]
    assert client.delete(f"/api/groups/{gid}/videos/{vid}?data=ignore").status_code == 204
    body = {"paths": [str(barcode_videos["odd_resolution"].path)]}
    r = client.post(f"/api/groups/{gid}/videos", json=body)
    assert r.status_code == 409 and err(r) == "needs_choice"
    r = client.post(f"/api/groups/{gid}/videos", json={**body, "previous_data": "restore"})
    assert r.status_code == 202
    wait_jobs(state)
    assert vid in [v["video_id"] for v in client.get(f"/api/groups/{gid}").json()["videos"]]


def test_patch_group(client, group):
    gid = group["group"]["group_id"]
    r = client.patch(
        f"/api/groups/{gid}", json={"tags": ["animal:M12"], "include_in_datasets": False}
    )
    assert (
        r.json()["group"]["tags"] == ["animal:M12"] and not r.json()["group"]["include_in_datasets"]
    )
    assert [g["group"]["group_id"] for g in client.get("/api/groups?tag=animal:M12").json()] == [
        gid
    ]
    assert client.get("/api/groups?tag=other").json() == []


# -- frames ------------------------------------------------------------------------


def test_frames_are_exact(client, group, barcode_videos):
    vid = group["videos"][1]["video_id"]  # odd resolution 641x479
    for i in [0, 45, 44, 89, 3]:
        r = client.get(f"/api/videos/{vid}/frames/{i}?format=png")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert r.headers["x-frame-index"] == str(i)
        assert (r.headers["x-source-width"], r.headers["x-source-height"]) == ("641", "479")
        import numpy as np

        rgb = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"))
        assert read_barcode(rgb) == i
        assert find_bright_pixel(rgb) is not None


def test_frame_caching_headers(client, group):
    vid = group["videos"][0]["video_id"]
    r = client.get(f"/api/videos/{vid}/frames/5")
    assert r.headers["content-type"] == "image/jpeg"
    assert "no-cache" in r.headers["cache-control"]
    version = r.headers["x-index-version"]
    r2 = client.get(f"/api/videos/{vid}/frames/5?v={version}")
    assert "immutable" in r2.headers["cache-control"]
    r3 = client.get(f"/api/videos/{vid}/frames/5", headers={"If-None-Match": r.headers["etag"]})
    assert r3.status_code == 304
    small = client.get(f"/api/videos/{vid}/frames/5?format=jpeg&max_dim=160")
    assert Image.open(io.BytesIO(small.content)).size == (160, 120)
    assert small.headers["x-source-width"] == "640"
    assert client.get(f"/api/videos/{vid}/frames/90").status_code == 404


def test_image_folder_is_an_image_set(client, state, project, tmp_path):
    import numpy as np
    from skellyclicker_frames.testing.barcode import render_frame
    from skellyclicker_frames.testing.images import write_image

    folder = tmp_path / "pictures"
    folder.mkdir()
    for n in (12, 3, 7):
        write_image(folder / f"img{n:03d}.png", render_frame(n, 640, 480))
    synced = client.post("/api/groups", json={"name": "s", "kind": "synchronized"}).json()
    r = client.post(
        f"/api/groups/{synced['group']['group_id']}/videos", json={"paths": [str(folder)]}
    )
    assert r.status_code == 422, r.text

    gid = client.post("/api/groups", json={"name": "pics", "kind": "unsynchronized"}).json()
    gid = gid["group"]["group_id"]
    r = client.post(f"/api/groups/{gid}/videos", json={"paths": [str(folder)]})
    assert r.status_code == 202, r.text
    jobs = wait_jobs(state)
    assert all(j.state == "succeeded" for j in jobs), [(j.kind, j.error) for j in jobs]
    (video,) = client.get(f"/api/groups/{gid}").json()["videos"]
    assert video["media"] == "images"
    assert video["frame_count"] == 3 and video["index_status"] == "ready"
    assert (video["width"], video["height"]) == (640, 480)
    for i, n in enumerate((3, 7, 12)):
        r = client.get(f"/api/videos/{video['video_id']}/frames/{i}?format=png")
        assert r.status_code == 200
        rgb = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"))
        np.testing.assert_array_equal(rgb, render_frame(n, 640, 480))
    kp = project["skeleton"]["keypoints"][0]["keypoint_id"]
    assert put(client, video["video_id"], 2, kp, 10.0, 20.0).status_code == 200


# -- labels ------------------------------------------------------------------------


def put(client, vid, frame, kp, x, y, **kw):
    return client.put(
        "/api/labels/observations",
        json={
            "observations": [
                {"video_id": vid, "frame_index": frame, "keypoint_id": kp, "x": x, "y": y, **kw}
            ]
        },
    )


def test_label_round_trip_status_and_undo(client, state, group):
    gid = group["group"]["group_id"]
    vid = group["videos"][0]["video_id"]
    r = put(client, vid, 10, "kp_nose", 612.25, 388.5)
    assert r.json()["action"] == "place" and r.json()["lines"] == 2
    put(client, vid, 10, "kp_eye", 1.0, 100.0)
    client.put(
        "/api/labels/observations",
        json={
            "observations": [
                {
                    "video_id": vid,
                    "frame_index": 10,
                    "keypoint_id": "kp_tail",
                    "visibility": "absent",
                }
            ]
        },
    )
    labels = client.get(f"/api/labels?video_id={vid}&start=10&stop=11").json()
    assert {o["keypoint_id"] for o in labels["observations"]} == {"kp_nose", "kp_eye", "kp_tail"}
    assert labels["frames"][0]["status"] == "complete"
    assert client.post(f"/api/groups/{gid}/undo").json()["action"] == "undo"
    assert client.get(f"/api/labels?video_id={vid}").json()["frames"][0]["status"] == "in_progress"
    assert client.post(f"/api/groups/{gid}/redo").json()["action"] == "redo"
    progress = client.get(f"/api/labels/progress?group_id={gid}").json()
    assert progress[0]["complete_frames"] == 1
    # flushed to disk after the quiet period
    time.sleep(0.5)
    csv_text = (state.project.group_dir(gid) / "labels.csv").read_text()
    assert ",cam_0,10,kp_nose,nose,612.25,388.5,visible,human,," in csv_text


def test_label_errors(client, group):
    vid = group["videos"][0]["video_id"]
    r = put(client, vid, 10, "kp_nose", 9999.0, 1.0)
    assert r.status_code == 422 and err(r) == "invalid_label"
    r = put(client, vid, 10, "kp_nose", None, None)
    assert r.status_code == 422
    r = client.put(f"/api/labels/frames/{vid}/10", json={"status": "complete"})
    assert r.status_code == 422 and "missing" in r.json()["error"]["message"]


def test_undo_after_reopen_needs_confirmation(client, group, project):
    gid = group["group"]["group_id"]
    vid = group["videos"][0]["video_id"]
    put(client, vid, 1, "kp_nose", 1.0, 100.0)
    client.post("/api/projects/close")
    client.post("/api/projects/open", json={"path": project["path"]})
    r = client.post(f"/api/groups/{gid}/undo")
    assert r.status_code == 409 and err(r) == "confirm_required"
    assert client.post(f"/api/groups/{gid}/undo?confirm=true").json()["action"] == "undo"
    assert client.get(f"/api/labels?video_id={vid}").json()["observations"] == []


def test_moment_and_offsets(client, group):
    gid = group["group"]["group_id"]
    v0, v1 = group["videos"][0]["video_id"], group["videos"][1]["video_id"]
    client.patch(f"/api/groups/{gid}", json={"sync": {"method": "offsets", "offsets": {v1: 0}}})
    put(client, v0, 20, "kp_nose", 1.0, 100.0)
    put(client, v1, 20, "kp_nose", 2.0, 100.0)
    moment = client.get(f"/api/labels/moment?group_id={gid}&frame=20").json()
    assert [len(v["observations"]) for v in moment["views"]] == [1, 1, 0]


def test_sessions_and_revert(client, group):
    gid = group["group"]["group_id"]
    vid = group["videos"][0]["video_id"]
    put(client, vid, 1, "kp_nose", 1.0, 100.0)
    (session,) = client.get(f"/api/groups/{gid}/sessions").json()
    url = f"/api/groups/{gid}/sessions/{session['session_id']}/revert"
    dry = client.post(url, json={"dry_run": True}).json()
    assert len(dry["clean"]) == 2 and dry["applied"] is None
    applied = client.post(url, json={"dry_run": False}).json()
    assert applied["applied"]["action"] == "revert_session"
    assert client.get(f"/api/labels?video_id={vid}").json()["observations"] == []


def test_queue_and_frame_list(client, group):
    gid = group["group"]["group_id"]
    vid = group["videos"][0]["video_id"]
    client.post(
        f"/api/labels/queue?group_id={gid}",
        json={
            "add": [
                {"video_id": vid, "frame_index": 7, "source": "uniform", "priority": 1.0},
                {"video_id": vid, "frame_index": 3, "source": "uniform", "priority": 2.0},
            ]
        },
    )
    assert [e["frame_index"] for e in client.get(f"/api/labels/queue?group_id={gid}").json()] == [
        3,
        7,
    ]
    put(client, vid, 3, "kp_nose", 1.0, 100.0)
    frames = client.get(
        f"/api/labels/frames?group_id={gid}&status=in_progress&keypoint_missing=kp_eye"
    ).json()
    assert [f["frame_index"] for f in frames] == [3]


def test_frame_statuses_batch_auto_and_summary(client, group):
    gid = group["group"]["group_id"]
    v0, v1 = group["videos"][0]["video_id"], group["videos"][1]["video_id"]
    put(client, v0, 5, "kp_nose", 1.0, 100.0)
    # Flag both views of a moment (one has no observations yet) as one undo step.
    r = client.put(
        "/api/labels/frames",
        json={"frames": [{"video_id": v, "frame_index": 5, "status": "flagged"} for v in (v0, v1)]},
    )
    assert r.json()["action"] == "set_status"
    rows = client.get(f"/api/labels/frames?group_id={gid}").json()
    assert [(f["video_id"], f["status"]) for f in rows] == sorted(
        [(v0, "flagged"), (v1, "flagged")]
    )
    row0 = next(f for f in rows if f["video_id"] == v0)
    assert row0["labeled_keypoints"] == 1 and row0["origins"] == ["human"]
    assert row0["stale"] is False
    # One undo removes both flags.
    client.post(f"/api/groups/{gid}/undo")
    assert [f["video_id"] for f in client.get(f"/api/labels/frames?group_id={gid}").json()] == [v0]
    client.post(f"/api/groups/{gid}/redo")
    # auto: back to what the observations say; a frame with none loses its row.
    client.put(
        "/api/labels/frames",
        json={"frames": [{"video_id": v, "frame_index": 5, "status": "auto"} for v in (v0, v1)]},
    )
    rows = client.get(f"/api/labels/frames?group_id={gid}").json()
    assert [(f["video_id"], f["status"]) for f in rows] == [(v0, "in_progress")]
    # Skipping an unlabeled frame creates its row; a note keeps the row through auto.
    client.put(f"/api/labels/frames/{v1}/9", json={"status": "skipped", "note": "blurry"})
    client.put(f"/api/labels/frames/{v1}/9", json={"status": "auto"})
    row = next(
        f for f in client.get(f"/api/labels/frames?group_id={gid}").json() if f["frame_index"] == 9
    )
    assert (row["status"], row["note"], row["labeled_keypoints"]) == ("in_progress", "blurry", 0)
    # An empty request changes nothing.
    assert client.put("/api/labels/frames", json={"frames": []}).json()["action_id"] is None


def test_one_group_per_request(client, state, group, barcode_videos):
    r = client.post("/api/groups", json={"name": "other", "kind": "single"})
    gid2 = r.json()["group"]["group_id"]
    client.post(
        f"/api/groups/{gid2}/videos", json={"paths": [str(barcode_videos["h264_vfr"].path)]}
    )
    wait_jobs(state)
    v_other = client.get(f"/api/groups/{gid2}").json()["videos"][0]["video_id"]
    r = client.put(
        "/api/labels/observations",
        json={
            "observations": [
                {
                    "video_id": group["videos"][0]["video_id"],
                    "frame_index": 0,
                    "keypoint_id": "kp_nose",
                    "x": 1,
                    "y": 100,
                },
                {"video_id": v_other, "frame_index": 0, "keypoint_id": "kp_nose", "x": 1, "y": 100},
            ]
        },
    )
    assert r.status_code == 422


# -- websocket ---------------------------------------------------------------------


def _receive(ws) -> dict:
    """One SDK stream message (CBOR) from the test socket."""
    import cbor2

    return cbor2.loads(ws.receive_bytes())


def _receive_event(ws) -> dict:
    while True:  # skip interleaved log records
        msg = _receive(ws)
        if msg["kind"] == "skellyclicker_event":
            assert msg["version"] == 1
            return msg


def test_websocket_events(client, group):
    gid = group["group"]["group_id"]
    vid = group["videos"][0]["video_id"]
    with client.websocket_connect("/websocket/connect") as ws:
        ws.send_json({"op": "subscribe", "topics": [f"labels:{gid}"]})
        reply = _receive_event(ws)
        assert reply["type"] == "subscribed"
        assert reply["data"]["topics"] == [f"labels:{gid}"]
        put(client, vid, 4, "kp_nose", 1.0, 100.0)
        event = _receive_event(ws)
        assert event["type"] == "labels.changed"
        assert event["data"]["frames"] == [{"video_id": vid, "frame_index": 4}]
        assert {"kind", "version", "timestamp", "sequence"} <= event.keys()


def test_websocket_heartbeat(client):
    with client.websocket_connect("/websocket/connect") as ws:
        ws.send_text("ping")
        assert ws.receive_text() == "pong"


def test_websocket_forwards_logs(client):
    import logging

    with client.websocket_connect("/websocket/connect") as ws:
        logging.getLogger("skellyclicker.test").warning("hello from the backend")
        while True:
            msg = _receive(ws)
            if msg["kind"] == "log" and "hello from the backend" in msg["record"]["message"]:
                break


def test_websocket_rejects_foreign_origin(client):
    from starlette.websockets import WebSocketDisconnect

    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(
            "/websocket/connect", headers={"Origin": "https://evil.example"}
        ) as ws,
    ):
        ws.receive_bytes()


# -- serving the built frontend ----------------------------------------------------


def test_serves_built_frontend(state, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>app</title>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("outside")
    with TestClient(create_app(state=state, frontend=dist)) as c:
        assert c.get("/assets/app.js").text == "console.log(1)"
        # Client-side routes get the app; so do paths that try to leave dist.
        for path in ("/", "/label/abc?frame=3", "/..%2Fsecret.txt"):
            r = c.get(path)
            assert r.status_code == 200 and "<title>app</title>" in r.text, path
        # Unknown API paths stay JSON 404s, not the app.
        r = c.get("/api/nope")
        assert r.status_code == 404 and "<title>" not in r.text
        assert c.get("/api/health").json()["log_session"]


# -- errors --------------------------------------------------------------------------


def test_unwritable_project_folder_is_a_clear_logged_error(client, tmp_path, caplog):
    import logging
    import os

    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        if os.access(locked, os.W_OK):
            pytest.skip("running as a user that ignores permissions")
        with caplog.at_level(logging.WARNING, logger="skellyclicker.api"):
            r = client.post("/api/projects", json={"path": str(locked / "p" / "1"), "name": "x"})
    finally:
        locked.chmod(0o700)
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] == "filesystem_error"
    assert error["message"] == f"can't write to {locked / 'p'}: permission denied"
    assert any("POST /api/projects -> 422 filesystem_error" in m for m in caplog.messages)


def test_read_only_filesystem_message():
    import errno

    from skellyclicker.api.errors import classify

    exc = OSError(errno.EROFS, "Read-only file system", "/sc_test")
    assert classify(exc)[:3] == (
        422,
        "filesystem_error",
        "can't write to /sc_test: the location is read-only",
    )


# -- filesystem browsing and defaults ------------------------------------------------


def test_browse_lists_folders_videos_and_projects(client, project, tmp_path):
    root = tmp_path / "data"
    (root / "session_1").mkdir(parents=True)
    (root / "session_1" / "cam0.MP4").write_bytes(b"x")
    (root / "notes.txt").write_text("hi")
    (root / ".hidden").mkdir()
    (root / "clip.mov").write_bytes(b"xyz")

    listing = client.get("/api/fs/browse", params={"path": str(root)}).json()
    assert listing["path"] == str(root) and listing["exists"]
    assert [(e["name"], e["is_dir"]) for e in listing["entries"]] == [
        ("session_1", True),
        ("clip.mov", False),
    ]
    assert listing["entries"][1]["size"] == 3
    assert any(p["name"] == "Home" for p in listing["places"])

    folders = client.get("/api/fs/browse", params={"path": str(root), "show": "folders"}).json()
    assert [e["name"] for e in folders["entries"]] == ["session_1"]

    # A folder that doesn't exist yet lists its nearest existing ancestor.
    missing = client.get("/api/fs/browse", params={"path": str(root / "new" / "deeper")}).json()
    assert missing["path"] == str(root) and not missing["exists"]

    # Project folders are flagged.
    parent = client.get("/api/fs/browse", params={"path": project["path"] + "/.."}).json()
    names = {e["name"]: e["is_project"] for e in parent["entries"]}
    assert names[project["path"].rsplit("/", 1)[-1]] is True


def test_group_name_defaults(client, project):
    names = [
        client.post("/api/groups", json={"kind": "single", "name": name}).json()["group"]["name"]
        for name in (None, "  ", "Mine", None)
    ]
    assert names == ["Group 1", "Group 2", "Mine", "Group 3"]


def test_last_dirs_merge_per_key(client):
    client.patch("/api/state/user", json={"last_dirs": {"projects": "/a"}})
    state = client.patch("/api/state/user", json={"last_dirs": {"recordings": "/b"}}).json()
    assert state["last_dirs"] == {"projects": "/a", "recordings": "/b"}


def test_author_suggestion_and_asked_flag(client):
    assert "author" in client.get("/api/settings/author-suggestion").json()
    assert client.get("/api/state/user").json()["author_asked"] is False
    assert (
        client.patch("/api/state/user", json={"author_asked": True}).json()["author_asked"] is True
    )


def test_debug_report_without_project(client):
    r = client.get("/api/debug")
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["project"] is None
    assert report["app"]["version"]
    assert report["errors"] == []


def test_debug_report_with_project(client, state, group, tmp_path):
    client.put("/api/settings/user", json={"author": "Ada"})
    logging.getLogger("skellyclicker.test").warning("something odd")
    # A video whose file is gone shows as missing.
    gone = group["videos"][0]["path"]
    moved = tmp_path / "moved.mp4"
    shutil.copy(gone, moved)
    video = next(
        v for g in state.project.groups.values() for v in g.videos.values() if v.path == gone
    )
    video.path = str(moved)
    moved.unlink()

    report = client.get("/api/debug").json()
    assert report["errors"] == []
    assert "Ada" not in str(report)  # the author name stays out
    assert report["settings"]["author"] == "(set)"
    proj = report["project"]
    assert proj["name"] == "mice"
    assert [k["name"] for k in proj["keypoints"]] == ["nose", "eye", "tail"]
    (g,) = proj["groups"]
    assert len(g["videos"]) == len(SYNC)
    by_path = {v["path"]: v for v in g["videos"]}
    assert by_path[str(moved)]["exists"] is False
    assert sum(v["exists"] is True for v in g["videos"]) == len(SYNC) - 1
    assert {j["kind"] for j in report["jobs"]} >= {"index"}
    assert any("something odd" in line for line in report["logs"])


def test_debug_report_survives_a_failing_section(client, state, project, monkeypatch):
    def boom():
        raise RuntimeError("no envs today")

    monkeypatch.setattr(state.envs, "statuses", boom)
    r = client.get("/api/debug")
    assert r.status_code == 200
    body = r.json()
    assert body["environments"] == []
    assert body["errors"] == ["environments: RuntimeError: no envs today"]
    assert body["project"]["name"] == "mice"
