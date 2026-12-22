# ruff: noqa: F811 - fixtures shared with test_runs (imported by name, then requested)
"""Live inference (08) with the fake backend in a real worker env: a session loads a run's
checkpoint and predicts frames it decodes itself (our decoder, our frame index as .npz). The
fake puts keypoint 0 on the barcode video's bright pixel, so a prediction landing exactly on
it proves the worker saw the frame we asked for. Then the cache, stale-drop and accepting."""

import itertools
import time
from pathlib import Path

import pytest
from skellyclicker.inference.sessions import Superseded, VideoInput
from skellyclicker_frames.testing.barcode import bright_pixel_location

from .test_runs import client, fake_home, project, start, state, wait_job  # noqa: F401

pytestmark = pytest.mark.usefixtures("fake_home")


def trained_run(client, project):
    started = start(client, project["snapshot_id"], epochs=1)
    assert wait_job(client, started["job"]["job_id"])["state"] == "succeeded"
    return started["run"]["run_id"]


def wait_session(client, run_id, want="ready", timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        sessions = {s["run_id"]: s for s in client.get("/api/inference/sessions").json()}
        s = sessions.get(run_id)
        if s and s["state"] in (want, "failed"):
            return s
        time.sleep(0.05)
    raise TimeoutError(run_id)


def group_videos(client):
    group = client.get("/api/groups").json()[0]
    gid = group["group"]["group_id"]
    return gid, client.get(f"/api/groups/{gid}").json()["videos"]


def test_predictions_land_on_the_frame_we_asked_for(client, state, project):
    run_id = trained_run(client, project)
    gid, videos = group_videos(client)
    kp = {
        k["name"]: k["keypoint_id"]
        for k in client.get("/api/project").json()["skeleton"]["keypoints"]
    }

    # Before a session: nothing cached, nothing predicted.
    items = [{"video_id": v["video_id"], "frame_index": f} for v in videos for f in (0, 7, 41)]
    r = client.post("/api/predictions/query", json={"run_id": run_id, "items": items}).json()
    assert r["items"] == [] and len(r["missing"]) == len(items)

    assert client.post("/api/inference/sessions", json={"run_id": run_id}).status_code == 202
    session = wait_session(client, run_id)
    assert session["state"] == "ready", session

    r = client.post("/api/predictions/query", json={"run_id": run_id, "items": items}).json()
    assert r["missing"] == [] and r["error"] is None
    assert len(r["items"]) == len(items)
    for item in r["items"]:
        v = next(v for v in videos if v["video_id"] == item["video_id"])
        x, y = bright_pixel_location(item["frame_index"], v["width"], v["height"])
        points = {p["keypoint_id"]: p for p in item["points"]}
        assert (points[kp["nose"]]["x"], points[kp["nose"]]["y"]) == (x, y), item
        assert points[kp["eye"]]["confidence"] == pytest.approx(0.65)

    # Cached: answered without the session, and after a restart of the backend's state.
    client.delete(f"/api/inference/sessions/{run_id}")
    r = client.post("/api/predictions/query", json={"run_id": run_id, "items": items}).json()
    assert len(r["items"]) == len(items)
    v0 = videos[0]["video_id"]
    assert client.get(
        "/api/predictions/frames", params={"run_id": run_id, "video_id": v0}
    ).json() == [0, 7, 41]
    live = Path(state.project.root) / "predictions" / "live" / run_id / f"{v0}.parquet"
    assert live.exists()

    # Accept frame 7 of the first video: people win, the threshold holds, one undo step.
    client.put(
        "/api/labels/observations",
        json={"observations": [{"video_id": v0, "frame_index": 7, "keypoint_id": kp["eye"], "x": 1.0, "y": 2.0}]},
    )  # fmt: skip
    accept = {"run_id": run_id, "group_id": gid, "items": [{"video_id": v0, "frame_index": 7}]}
    r = client.post("/api/predictions/accept", json=accept).json()
    assert (r["accepted"], r["skipped_existing"]) == (1, 1), r
    labels = client.get("/api/labels", params={"video_id": v0}).json()["observations"]
    at7 = {o["keypoint_id"]: o for o in labels if o["video_id"] == v0 and o["frame_index"] == 7}
    x, y = bright_pixel_location(7, videos[0]["width"], videos[0]["height"])
    assert (at7[kp["nose"]]["x"], at7[kp["nose"]]["y"]) == (x, y)
    assert at7[kp["nose"]]["origin"] == "accepted_prediction"
    assert at7[kp["nose"]]["source_ref"] == f"run:{run_id}"
    assert at7[kp["eye"]]["origin"] == "human" and at7[kp["eye"]]["x"] == 1.0
    # A lower threshold doesn't override a person either; overwrite does.
    r = client.post("/api/predictions/accept", json={**accept, "min_confidence": 0.5}).json()
    assert r["accepted"] == 0 and r["action_id"] is None
    r = client.post(
        "/api/predictions/accept", json={**accept, "min_confidence": 0.7, "overwrite": True}
    ).json()
    assert (r["accepted"], r["below_threshold"]) == (1, 1)
    # A dragged prediction is accepted where it was dropped.
    drag = {"video_id": v0, "frame_index": 41, "keypoint_ids": [kp["eye"]], "x": 5.0, "y": 6.0}
    r = client.post("/api/predictions/accept", json={**accept, "items": [drag]}).json()
    assert r["accepted"] == 1
    undo = client.post(f"/api/groups/{gid}/undo").json()
    assert undo["action"] is not None
    assert (
        client.post(
            "/api/predictions/accept",
            json={**accept, "items": [{"video_id": v0, "frame_index": 3}]},
        ).status_code
        == 409
    )


def test_a_newer_request_drops_a_waiting_one(client, state, project, monkeypatch):
    monkeypatch.setenv("SKELLYCLICKER_FAKE_PREDICT_S", "0.3")
    run_id = trained_run(client, project)
    client.post("/api/inference/sessions", json={"run_id": run_id})
    assert wait_session(client, run_id)["state"] == "ready"
    session = state.inference.get(run_id)
    _, videos = group_videos(client)
    from skellyclicker.api.inference import _video_input

    vin, _ = _video_input(state, videos[0]["video_id"])
    assert isinstance(vin, VideoInput)
    import threading

    results: dict[str, object] = {}

    def ask(name, frames, priority="visible"):
        try:
            results[name] = session.predict(vin, frames, client="c", priority=priority)
        except Superseded:
            results[name] = "superseded"

    first = threading.Thread(target=ask, args=("first", [1, 2]))  # runs (0.6 s)
    first.start()
    time.sleep(0.1)
    ahead = threading.Thread(target=ask, args=("ahead", [3], "lookahead"))
    ahead.start()
    time.sleep(0.05)
    stale = threading.Thread(target=ask, args=("stale", [4]))  # waits, then dropped
    stale.start()
    time.sleep(0.05)
    newest = threading.Thread(target=ask, args=("newest", [5]))
    newest.start()
    for t in (first, ahead, stale, newest):
        t.join(10)
    assert sorted(results["first"]) == [1, 2]
    assert results["stale"] == "superseded" and results["ahead"] == "superseded"
    assert list(results["newest"]) == [5]


def test_a_run_without_checkpoints_or_env(client, state, project):
    r = client.post("/api/inference/sessions", json={"run_id": "nope"})
    assert r.status_code == 404


# -- whole videos in the background ----------------------------------------------------


def start_background(client, run_id, video_ids, **options):
    r = client.post(
        "/api/inference/background", json={"run_id": run_id, "video_ids": video_ids, **options}
    )
    assert r.status_code == 202, r.text
    return r.json()


def test_background_predicts_whole_videos_and_carries_on(client, state, project):
    run_id = trained_run(client, project)
    _, videos = group_videos(client)
    v0, v1 = videos[0], videos[1]
    # Already predicted frames are skipped.
    client.post("/api/inference/sessions", json={"run_id": run_id})
    assert wait_session(client, run_id)["state"] == "ready"
    client.post(
        "/api/predictions/query",
        json={"run_id": run_id, "items": [{"video_id": v0["video_id"], "frame_index": 3}]},
    )

    job = start_background(client, run_id, [v0["video_id"], v1["video_id"]], stride=3, pace="full")
    job = wait_job(client, job["job_id"])
    assert job["state"] == "succeeded", job
    n0, n1 = v0["frame_count"], v1["frame_count"]
    want0 = set(range(0, n0, 3))
    assert job["result"]["frames"] == len(want0) - 1 + len(range(0, n1, 3))

    frames = client.get(
        "/api/predictions/frames", params={"run_id": run_id, "video_id": v0["video_id"]}
    ).json()
    assert set(frames) == want0
    # On disk, and on the bright pixel of the frame it was made for.
    assert (Path(state.project.root) / "predictions" / "live" / run_id).is_dir()
    kp0 = client.get("/api/project").json()["skeleton"]["keypoints"][0]["keypoint_id"]
    r = client.post(
        "/api/predictions/query",
        json={
            "run_id": run_id,
            "items": [{"video_id": v0["video_id"], "frame_index": 30}],
            "predict": False,
        },
    ).json()
    point = next(p for p in r["items"][0]["points"] if p["keypoint_id"] == kp0)
    assert (point["x"], point["y"]) == bright_pixel_location(30, v0["width"], v0["height"])

    # The timeline strip: the fake's keypoint i is max(5%, 95% - 30% i) confident.
    s = client.get(
        "/api/predictions/summary",
        params={"run_id": run_id, "video_id": v0["video_id"], "min_confidence": 0.6},
    ).json()
    assert s["frame_count"] == n0 and s["frames"] == sorted(want0)
    k = len(r["items"][0]["points"])
    share = sum(max(0.05, 0.95 - 0.3 * i) >= 0.6 for i in range(k)) / k
    assert set(s["confident"]) == {round(share, 3)}

    # Again with every frame: only the missing ones are predicted.
    job = wait_job(
        client, start_background(client, run_id, [v0["video_id"]], pace="full")["job_id"]
    )
    assert job["result"]["frames"] == n0 - len(want0)


def test_background_yields_to_the_screen_and_stops(client, state, project, monkeypatch):
    monkeypatch.setenv("SKELLYCLICKER_FAKE_PREDICT_S", "0.05")
    run_id = trained_run(client, project)
    _, videos = group_videos(client)
    vid = videos[0]["video_id"]
    job = start_background(client, run_id, [vid], pace="medium")
    assert wait_session(client, run_id)["state"] == "ready"
    deadline = time.monotonic() + 30
    while client.get(f"/api/jobs/{job['job_id']}").json()["state"] != "running":
        assert time.monotonic() < deadline
        time.sleep(0.05)
    # A frame on screen is answered within about one background request (~1 s), not after
    # the whole video.
    t0 = time.monotonic()
    r = client.post(
        "/api/predictions/query",
        json={
            "run_id": run_id,
            "items": [{"video_id": vid, "frame_index": videos[0]["frame_count"] - 1}],
        },
    ).json()
    assert r["missing"] == [] and time.monotonic() - t0 < 2.0

    # Cancelling stops it; what it predicted so far is saved.
    client.post(f"/api/jobs/{job['job_id']}/cancel")
    stopped = wait_job(client, job["job_id"], timeout=10)
    assert stopped["state"] == "cancelled"
    saved = client.get("/api/predictions/frames", params={"run_id": run_id, "video_id": vid}).json()
    assert 1 < len(saved) < videos[0]["frame_count"]
    state.predictions._sets.clear()  # read back from disk
    again = client.get("/api/predictions/frames", params={"run_id": run_id, "video_id": vid})
    assert again.json() == saved

    # Turning predictions off (unloading the model) stops it too.
    job = start_background(client, run_id, [vid], pace="full")
    time.sleep(0.5)
    client.delete(f"/api/inference/sessions/{run_id}")
    assert wait_job(client, job["job_id"], timeout=10)["state"] == "cancelled"

    # So does loading another model in its place.
    job = start_background(client, run_id, [videos[1]["video_id"]], pace="low")
    time.sleep(0.5)
    state.inference.close_all()
    stopped = wait_job(client, job["job_id"], timeout=10)
    assert stopped["state"] == "failed" and stopped["error"]["code"] == "session_closed"


def test_background_waits_while_a_model_trains(client, state, project, monkeypatch):
    import skellyclicker.api.inference as inference_api
    from skellyclicker.inference import background

    run_id = trained_run(client, project)
    _, videos = group_videos(client)
    training = {"on": True}
    monkeypatch.setattr(inference_api, "_training_running", lambda state: training["on"])
    monkeypatch.setattr(background, "TRAINING_POLL_S", 0.05)
    job = start_background(client, run_id, [videos[0]["video_id"]], pace="full")
    deadline = time.monotonic() + 30
    while "trains" not in (client.get(f"/api/jobs/{job['job_id']}").json()["message"] or ""):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    time.sleep(0.3)
    assert client.get(f"/api/jobs/{job['job_id']}").json()["state"] == "running"
    training["on"] = False
    assert wait_job(client, job["job_id"])["state"] == "succeeded"


# -- export ----------------------------------------------------------------------------


def test_export_predictions_in_every_format(client, state, project):
    import json
    import math

    import pandas as pd

    run_id = trained_run(client, project)
    _, videos = group_videos(client)
    v0, v1 = videos[0], videos[1]
    ids = [v0["video_id"], v1["video_id"]]
    skeleton = client.get("/api/project").json()["skeleton"]["keypoints"]
    names = [k["name"] for k in skeleton if not k.get("archived")]

    # Nothing predicted yet: nothing to export.
    r = client.post("/api/predictions/export", json={"run_id": run_id, "video_ids": ids})
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_predictions"

    job = start_background(client, run_id, ids, stride=2, pace="full")
    assert wait_job(client, job["job_id"])["state"] == "succeeded"
    coverage = {c["video_id"]: c for c in client.get(
        "/api/predictions/coverage", params={"run_id": run_id}
    ).json()}  # fmt: skip
    n0 = v0["frame_count"]
    assert coverage[v0["video_id"]]["predicted"] == len(range(0, n0, 2))
    assert coverage[v0["video_id"]]["frame_count"] == n0
    cam0 = coverage[v0["video_id"]]["camera"]

    def export(fmt):
        r = client.post(
            "/api/predictions/export", json={"run_id": run_id, "video_ids": ids, "format": fmt}
        )
        assert r.status_code == 202, r.text
        done = wait_job(client, r.json()["job"]["job_id"])
        assert done["state"] == "succeeded", done
        folder = Path(r.json()["path"])
        assert done["result"]["path"] == str(folder) and folder.is_dir()
        assert folder.parent == Path(state.project.root) / "predictions" / "exports" / run_id
        return folder, json.loads((folder / "manifest.json").read_text())

    bright = bright_pixel_location(30, v0["width"], v0["height"])

    folder, manifest = export("csv_long")
    assert manifest["run"]["run_id"] == run_id and manifest["format"] == "csv_long"
    assert [k["name"] for k in manifest["keypoints"]] == names
    assert [v["camera"] for v in manifest["videos"]] == [coverage[i]["camera"] for i in ids]
    assert manifest["videos"][0]["frames_predicted"] == len(range(0, n0, 2))
    long = pd.read_csv(folder / "predictions.csv")
    assert list(long.columns) == [
        "video_id", "camera", "frame_index", "keypoint", "x", "y", "confidence"
    ]  # fmt: skip
    row = long[(long.camera == cam0) & (long.frame_index == 30) & (long.keypoint == names[0])]
    assert (row.x.item(), row.y.item()) == bright

    folder, _ = export("parquet")
    table = pd.read_parquet(folder / "predictions.parquet")
    pd.testing.assert_frame_equal(table, long, check_dtype=False)

    folder, manifest = export("csv_wide")
    wide = pd.read_csv(folder / f"{cam0}.csv", index_col="frame_index")
    assert list(wide.index) == list(range(0, n0, 2))
    assert list(wide.columns[:3]) == [f"{names[0]}_x", f"{names[0]}_y", f"{names[0]}_confidence"]
    assert (wide.loc[30, f"{names[0]}_x"], wide.loc[30, f"{names[0]}_y"]) == bright

    folder, _ = export("dlc_csv")
    dlc = pd.read_csv(folder / f"{cam0}.csv", header=[0, 1, 2], index_col=0)
    assert len(dlc) == n0  # every frame, like DLC's analyze_videos output
    scorer = dlc.columns.get_level_values(0)[0]
    assert scorer == f"SkellyClicker_{run_id}"
    assert list(dlc.columns.get_level_values(2)[:3]) == ["x", "y", "likelihood"]
    assert (dlc.loc[30, (scorer, names[0], "x")], dlc.loc[30, (scorer, names[0], "y")]) == bright
    assert math.isnan(dlc.loc[31, (scorer, names[0], "x")])  # not predicted (stride 2)

    folder, manifest = export("dlc_h5")
    assert manifest["videos"][0]["file"] == f"{cam0}.h5"
    h5 = pd.read_hdf(folder / f"{cam0}.h5")  # DLC's single key, found without naming it
    assert list(h5.columns.names) == ["scorer", "bodyparts", "coords"]
    pd.testing.assert_frame_equal(h5, dlc, check_names=False, check_index_type=False)


# -- frame suggestions -----------------------------------------------------------------


def test_suggest_frames_from_predictions_and_queue_them(client, state, project):
    run_id = trained_run(client, project)
    gid, videos = group_videos(client)
    v0 = videos[0]
    keypoints = client.get("/api/project").json()["skeleton"]["keypoints"]

    def suggest(**options):
        r = client.post(
            "/api/inference/suggestions", json={"run_id": run_id, "group_id": gid, **options}
        )
        assert r.status_code == 200, r.text
        return r.json()

    # Nothing predicted yet: nothing to suggest.
    empty = suggest()
    assert empty["suggestions"] == [] and set(empty["predicted"].values()) == {0}

    job = start_background(client, run_id, [v0["video_id"]], pace="full")
    assert wait_job(client, job["job_id"])["state"] == "succeeded"
    # The fake's keypoint i is max(5%, 95% - 30% i) confident: at a 0.9 threshold the second
    # is unsure on every frame, so every predicted frame is a low-confidence candidate.
    r = suggest(signals=["low_confidence"], min_confidence=0.9, max_count=8, spacing=10)
    assert r["predicted"][v0["video_id"]] == v0["frame_count"]
    assert r["candidates"]["low_confidence"] > 0
    got = r["suggestions"]
    assert len(got) == 8 and {s["video_id"] for s in got} == {v0["video_id"]}
    frames = sorted(s["frame_index"] for s in got)
    assert all(b - a >= 10 for a, b in itertools.pairwise(frames))
    labeled = set()
    for row in client.get("/api/labels/frames", params={"group_id": gid}).json():
        if row["video_id"] == v0["video_id"]:
            labeled.add(row["frame_index"])
    assert not labeled & set(frames)
    reason = got[0]["reasons"][0]
    assert reason["signal"] == "low_confidence" and reason["keypoint_id"] in {
        k["keypoint_id"] for k in keypoints
    }
    assert reason["count"] >= 1 and reason["total"] == len(keypoints)
    assert [s["priority"] for s in got] == sorted((s["priority"] for s in got), reverse=True)

    # Queue them (the existing queue endpoint, one undo step); suggesting again skips them.
    add = [
        {"video_id": s["video_id"], "frame_index": s["frame_index"], "source":
         s["reasons"][0]["signal"], "priority": s["priority"]}
        for s in got
    ]  # fmt: skip
    r = client.post("/api/labels/queue", params={"group_id": gid}, json={"add": add})
    assert r.status_code == 200, r.text
    queue = client.get("/api/labels/queue", params={"group_id": gid}).json()
    assert {q["frame_index"] for q in queue} >= set(frames)
    assert {q["source"] for q in queue if q["frame_index"] in frames} == {"low_confidence"}
    again = suggest(signals=["low_confidence"], min_confidence=0.9, max_count=8, spacing=10)
    again = again["suggestions"]
    assert not {s["frame_index"] for s in again} & set(frames)

    # Disagreement needs another run.
    r = client.post(
        "/api/inference/suggestions",
        json={"run_id": run_id, "group_id": gid, "signals": ["disagreement"]},
    )
    assert r.status_code == 422
