"""Dataset snapshots, splits, the DeepLabCut export and its read-back checks (09)."""

import json
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient
from PIL import Image
from skellyclicker.api.state import AppState
from skellyclicker.app import create_app
from skellyclicker.backends import get_backend
from skellyclicker.datasets.export import MANIFEST_FILE, export_checks
from skellyclicker.datasets.models import ExportManifest
from skellyclicker.datasets.snapshot import load_snapshot
from skellyclicker_frames.testing.barcode import bright_pixel_location, find_bright_pixel

SYNC = ["h264_cfr", "odd_resolution", "rotation_90"]
FRAMES = list(range(0, 60, 3))  # 20 moments


@pytest.fixture
def state(tmp_path):
    return AppState(tmp_path / "home", flush_quiet_seconds=0.1)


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
def kp(client, tmp_path):
    r = client.post(
        "/api/projects",
        json={
            "path": str(tmp_path / "proj"),
            "name": "mice",
            "keypoint_names": ["nose", "eye", "tail"],
        },
    )
    assert r.status_code == 201, r.text
    return {k["name"]: k["keypoint_id"] for k in r.json()["skeleton"]["keypoints"]}


def make_group(client, state, kind, paths, name):
    gid = client.post("/api/groups", json={"kind": kind, "name": name}).json()["group"]["group_id"]
    r = client.post(f"/api/groups/{gid}/videos", json={"paths": [str(p) for p in paths]})
    assert r.status_code == 202, r.text
    wait_all(client, state)  # indexing, then verification (content hashes for frame_identity)
    wait_all(client, state)
    return client.get(f"/api/groups/{gid}").json()


def label(client, kp, video, frames, *, complete=True):
    """nose on the frame's bright pixel, eye at a fixed place, tail absent (→ complete)."""
    obs = []
    for f in frames:
        x, y = bright_pixel_location(f, video["width"], video["height"])
        obs.append(
            {
                "video_id": video["video_id"],
                "frame_index": f,
                "keypoint_id": kp["nose"],
                "x": float(x),
                "y": float(y),
            }
        )
        if complete:
            obs.append(
                {
                    "video_id": video["video_id"],
                    "frame_index": f,
                    "keypoint_id": kp["eye"],
                    "x": 10.0,
                    "y": 20.5,
                }
            )
            obs.append(
                {
                    "video_id": video["video_id"],
                    "frame_index": f,
                    "keypoint_id": kp["tail"],
                    "visibility": "absent",
                }
            )
    r = client.put("/api/labels/observations", json={"observations": obs})
    assert r.status_code == 200, r.text


@pytest.fixture
def sync_group(client, state, kp, barcode_videos):
    g = make_group(client, state, "synchronized", [barcode_videos[n].path for n in SYNC], "rec one")
    for v in g["videos"]:
        label(client, kp, v, FRAMES)
        label(client, kp, v, [61, 62], complete=False)  # in progress: not in default snapshots
    return g


def snapshot(client, **body):
    r = client.post("/api/datasets", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def checks_of(summary, level=None):
    return {c["check"] for c in summary["checks"] if level is None or c["level"] == level}


# -- snapshots and splits ----------------------------------------------------------------


def test_snapshot_selects_complete_frames_and_keeps_moments_together(client, state, sync_group):
    s = snapshot(
        client,
        name="v1",
        split={"strategy": "random_frame", "unit": "moment", "test_fraction": 0.25, "seed": 3},
    )
    assert s["stats"]["items"] == 60  # 20 moments × 3 views; frames 61, 62 are in progress
    snap = load_snapshot(state.project, s["snapshot_id"])
    splits_of_moment = {}
    for item in snap.items:
        splits_of_moment.setdefault(item.moment, set()).add(item.split)
        assert item.frame_dhash is not None  # from the verified index
    assert all(len(v) == 1 for v in splits_of_moment.values())
    assert s["stats"]["by_split"]["test"]["moments"] == 5
    assert "split_leakage" in checks_of(s, "info")  # random frames 3 apart: near-duplicates
    assert "keypoint_absent_in_split" in checks_of(s, "warn")  # tail is always absent
    assert not checks_of(s, "error")

    both = snapshot(client, dry_run=True, selection={"frame_status": ["complete", "in_progress"]})
    assert both["stats"]["items"] == 66
    assert (
        client.get(f"/api/datasets/{both['snapshot_id']}").status_code == 404
    )  # dry run: not saved


def test_by_video_splits_whole_videos_and_extensions_are_stable(client, state, kp, barcode_videos):
    g = make_group(
        client,
        state,
        "unsynchronized",
        [barcode_videos[n].path for n in ("h264_cfr", "hevc", "mjpeg_avi", "h264_10bit")],
        "four",
    )
    videos = g["videos"]
    for v in videos:
        label(client, kp, v, FRAMES[:5])
    spec = {"strategy": "by_video", "unit": "frame", "test_fraction": 0.25, "seed": 1}
    first = snapshot(client, name="it0", split=spec)
    snap = load_snapshot(state.project, first["snapshot_id"])
    per_video = {}
    for item in snap.items:
        per_video.setdefault(item.video_id, set()).add(item.split)
    assert all(len(s) == 1 for s in per_video.values())
    assert sum(s == {"test"} for s in per_video.values()) == 1
    assert "split_leakage" not in checks_of(first)

    # Five extensions, each with more labels: the first snapshot's items never move.
    original = {i.key: i.split for i in snap.items}
    parent = first["snapshot_id"]
    for n in range(5):
        for v in videos:
            label(client, kp, v, [FRAMES[5 + n]])
        child = snapshot(
            client, name=f"it{n + 1}", split={**spec, "seed": 99}, parent_snapshot_id=parent
        )
        items = {i.key: i.split for i in load_snapshot(state.project, child["snapshot_id"]).items}
        assert {k: items[k] for k in original} == original
        assert child["parent_snapshot_id"] == parent
        parent = child["snapshot_id"]


def test_excluded_groups_and_videos_are_left_out(client, state, sync_group):
    gid = sync_group["group"]["group_id"]
    client.patch(f"/api/groups/{gid}", json={"include_in_datasets": False})
    s = snapshot(client, dry_run=True)
    assert s["stats"]["items"] == 0 and "empty_split" in checks_of(s, "error")


# -- DeepLabCut export ----------------------------------------------------------------------


def export(client, sid):
    r = client.post(f"/api/datasets/{sid}/exports", json={"backend": "dlc"})
    assert r.status_code == 202, r.text
    job = wait_job(client, r.json()["job"]["job_id"])
    assert job["state"] == "succeeded", job
    return client.get(f"/api/datasets/{sid}/exports/dlc").json()


def test_dlc_export_reads_back_exactly(client, state, kp, sync_group):
    s = snapshot(
        client, name="mice v1", split={"strategy": "random_frame", "test_fraction": 0.2, "seed": 0}
    )
    summary = export(client, s["snapshot_id"])
    assert not [c for c in summary["checks"] if c["level"] == "error"], summary["checks"]
    out = Path(summary["path"])
    config = yaml.safe_load((out / "config.yaml").read_text())
    assert config["bodyparts"] == ["nose", "eye", "tail"]
    assert config["project_path"] == str(out)
    assert config["engine"] == "pytorch" and config["multianimalproject"] is False
    stems = sorted(Path(v).stem for v in config["video_sets"])
    assert stems == sorted(p.name for p in (out / "labeled-data").iterdir())
    split = json.loads((out / "skellyclicker_split.json").read_text())
    assert len(split["train"]) + len(split["test"]) == 60 and split["test"]

    # What DeepLabCut will read: each image's bright pixel is exactly where its nose label is.
    for csv in (out / "labeled-data").glob("*/CollectedData_human.csv"):
        df = pd.read_csv(csv, header=[0, 1, 2], index_col=[0, 1, 2])
        assert list(dict.fromkeys(df.columns.get_level_values(1))) == ["nose", "eye", "tail"]
        for idx, row in df.iterrows():
            rgb = np.asarray(Image.open(out.joinpath(*idx)))
            assert find_bright_pixel(rgb) == (
                row[("human", "nose", "x")],
                row[("human", "nose", "y")],
            )
            assert (row[("human", "eye", "x")], row[("human", "eye", "y")]) == (10.0, 20.5)
            assert np.isnan(row[("human", "tail", "x")])  # absent → empty

    # Review read back from disk, and the exported image served as the framework sees it.
    page = client.get(
        f"/api/datasets/{s['snapshot_id']}/exports/dlc/review?limit=5&split=test"
    ).json()
    assert page["total"] == len(split["test"]) and len(page["items"]) == 5
    item = page["items"][0]
    assert item["source"] and [p["name"] for p in item["points"]] == ["nose", "eye", "tail"]
    r = client.get(f"/api/datasets/{s['snapshot_id']}/exports/dlc/files/{item['image_path']}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    r = client.get(f"/api/datasets/{s['snapshot_id']}/exports/dlc/files/../../snapshot.json")
    assert r.status_code == 404

    # Deterministic: exporting again gives byte-identical label files.
    before = {p: p.read_bytes() for p in out.rglob("*.csv")} | {
        out / "config.yaml": (out / "config.yaml").read_bytes()
    }
    export(client, s["snapshot_id"])
    assert {p: p.read_bytes() for p in before} == before

    # Labels edited after the snapshot show as stale.
    label(client, kp, sync_group["videos"][0], [FRAMES[0]], complete=False)  # only nose: unchanged
    client.put(
        "/api/labels/observations",
        json={
            "observations": [
                {
                    "video_id": sync_group["videos"][0]["video_id"],
                    "frame_index": 0,
                    "keypoint_id": kp["eye"],
                    "x": 11.0,
                    "y": 20.5,
                }
            ]
        },
    )
    assert client.get(f"/api/datasets/{s['snapshot_id']}").json()["stale_items"] == 1


def test_broken_exports_fail_their_checks(client, state, sync_group, tmp_path):
    """The checks catch a half-pixel shift, a keypoint order mix-up and an off-by-one frame."""
    s = snapshot(client, name="v1", split={"strategy": "random_frame", "test_fraction": 0.2})
    good = Path(export(client, s["snapshot_id"])["path"])
    project = state.project
    snap = load_snapshot(project, s["snapshot_id"])
    backend = get_backend("dlc")

    def errors_after(breakage) -> set[str]:
        broken = tmp_path / f"broken-{breakage.__name__}"
        shutil.copytree(good, broken, symlinks=True)
        breakage(broken)
        manifest = ExportManifest.model_validate_json((broken / MANIFEST_FILE).read_text())
        return {
            c.check
            for c in export_checks(project, snap, backend, broken, manifest)
            if c.level == "error"
        }

    def shift_half_pixel(d):
        csv = next(d.glob("labeled-data/*/CollectedData_human.csv"))
        df = pd.read_csv(csv, header=[0, 1, 2], index_col=[0, 1, 2])
        df[("human", "nose", "x")] += 0.5
        df.to_csv(csv)

    def swap_keypoints(d):
        config = yaml.safe_load((d / "config.yaml").read_text())
        config["bodyparts"] = ["eye", "nose", "tail"]
        (d / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False))

    def off_by_one_frame(d):
        manifest = json.loads((d / MANIFEST_FILE).read_text())
        a, b = sorted(
            (i for i in manifest["items"] if i["video_id"] == snap.items[0].video_id),
            key=lambda i: i["frame_index"],
        )[:2]
        path = d / a["path"]
        path.unlink()
        shutil.copyfile(d / b["path"], path)

    assert errors_after(shift_half_pixel) == {"roundtrip_coords"}
    assert errors_after(swap_keypoints) == {"keypoint_order"}
    assert errors_after(off_by_one_frame) == {"frame_identity"}


def _all_absent(client, kp, video_id, frames):
    obs = [
        {"video_id": video_id, "frame_index": f, "keypoint_id": k, "visibility": "absent"}
        for f in frames
        for k in kp.values()
    ]
    r = client.put("/api/labels/observations", json={"observations": obs})
    assert r.status_code == 200, r.text


def test_dlc_export_keeps_a_first_frame_with_nothing_placed(client, state, kp, sync_group):
    """A frame with every keypoint absent ("nothing visible") is a valid training item. As a
    video's first CSV row DLC's reader (pandas, three header rows) would take it for index
    names and drop it, so it must not come first."""
    vid = sync_group["videos"][0]["video_id"]
    _all_absent(client, kp, vid, [0])  # frame 0 sorts first in its folder
    s = snapshot(client, name="empty first", split={"strategy": "random_frame", "seed": 0})
    summary = export(client, s["snapshot_id"])
    assert not [c for c in summary["checks"] if c["level"] == "error"], summary["checks"]
    out = Path(summary["path"])
    rows = [
        "/".join(idx)
        for csv in (out / "labeled-data").glob("*/CollectedData_human.csv")
        for idx in pd.read_csv(csv, header=[0, 1, 2], index_col=[0, 1, 2]).index
    ]
    assert len(rows) == 60
    item = next(
        i for i in summary["manifest"]["items"] if i["video_id"] == vid and i["frame_index"] == 0
    )
    assert item["path"] in rows


def test_dlc_export_explains_a_video_with_nothing_placed(client, state, kp, sync_group):
    vid = sync_group["videos"][0]["video_id"]
    _all_absent(client, kp, vid, FRAMES)
    s = snapshot(client, name="empty video", split={"strategy": "random_frame", "seed": 0})
    summary = export(client, s["snapshot_id"])
    missing = next(c for c in summary["checks"] if c["check"] == "missing_items")
    assert missing["count"] == 1 and "no placed point" in missing["message"]
