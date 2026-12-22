"""Importing a DeepLabCut project (01 §Importers): labels onto matching videos or image sets,
and the trained model adopted. Through the API."""

import hashlib
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient
from skellyclicker.api.state import AppState
from skellyclicker.app import create_app
from skellyclicker.importers.dlc import (
    DlcImportError,
    read_collected_data,
    read_collected_h5,
    read_dlc_project,
)
from skellyclicker_frames.index import build_frame_index
from skellyclicker_frames.reader import FrameReader
from skellyclicker_frames.testing.barcode import read_barcode, render_frame
from skellyclicker_frames.testing.images import write_image

BODYPARTS = ["nose", "eye", "tail"]
TASK = "mouse.run"  # a dot, as DeepLabCut users write them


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


@pytest.fixture
def client(state):
    with TestClient(create_app(state=state)) as c:
        yield c
        for job in state.jobs.list():
            wait_job(c, job.job_id)


@pytest.fixture
def project(client, tmp_path):
    r = client.post(
        "/api/projects",
        json={"path": str(tmp_path / "proj"), "name": "mice", "keypoint_names": BODYPARTS},
    )
    assert r.status_code == 201, r.text
    return r.json()


def write_collected(
    path: Path, rows: dict[str, dict[str, tuple[float, float] | None]], *, one_index_column=False
):
    """DeepLabCut's CollectedData CSV: three header rows, then one row per image."""
    folder = path.parent.name
    n = 1 if one_index_column else 3
    lines = [
        ["scorer"] + [""] * (n - 1) + ["human"] * 2 * len(BODYPARTS),
        ["bodyparts"] + [""] * (n - 1) + [b for b in BODYPARTS for _ in "xy"],
        ["coords"] + [""] * (n - 1) + ["x", "y"] * len(BODYPARTS),
    ]
    for image, points in rows.items():
        index = (
            [f"labeled-data/{folder}/{image}"]
            if one_index_column
            else ["labeled-data", folder, image]
        )
        values = []
        for b in BODYPARTS:
            xy = points.get(b)
            values += ["", ""] if xy is None else [str(xy[0]), str(xy[1])]
        lines.append(index + values)
    path.write_text("\n".join(",".join(line) for line in lines) + "\n")


def write_collected_h5(
    path: Path,
    rows: dict[str, dict[str, tuple[float, float] | None]],
    *,
    one_index_column=False,
    fmt="fixed",
):
    """DeepLabCut's CollectedData .h5: the same table, as pandas writes it."""
    folder = path.parent.name
    columns = pd.MultiIndex.from_product(
        [["human"], BODYPARTS, ["x", "y"]], names=["scorer", "bodyparts", "coords"]
    )
    index = (
        pd.Index([f"labeled-data/{folder}/{i}" for i in rows])
        if one_index_column
        else pd.MultiIndex.from_tuples([("labeled-data", folder, i) for i in rows])
    )
    data = [
        [v for b in BODYPARTS for v in (points.get(b) or (np.nan, np.nan))]
        for points in rows.values()
    ]
    pd.DataFrame(data, index=index, columns=columns, dtype=float).to_hdf(
        path, key="df_with_missing", format=fmt, mode="w"
    )


def pt(i):
    """A point that depends on the frame, inside a 640×480 picture."""
    return (10.0 + i, 20.5 + i)


@pytest.fixture
def dlc_project(tmp_path, barcode_videos):
    """A DeepLabCut project like ``sc_test3_dlc``, with three labeled folders:

    - ``h264_cfr``: its video is in the SkellyClicker project. Frames 5 and 40 are labeled; the
      image named ``img020`` shows frame 21 (a seek that landed one frame late).
    - ``hevc``: its video was moved; ``video_sets`` points at the old place, a search finds it.
    - ``gone``: its video no longer exists. Its CSV has DeepLabCut's old one-column index.
    """
    root = tmp_path / "dlc" / "mouse.run-me-2026-12-21"
    moved = tmp_path / "moved_videos"
    moved.mkdir(parents=True)
    hevc = shutil.copy(barcode_videos["hevc"].path, moved / "hevc.mp4")
    labeled = root / "labeled-data"

    def extract(video_path, folder, frames, named=None):
        out = labeled / folder
        out.mkdir(parents=True)
        with FrameReader(video_path, build_frame_index(video_path)) as r:
            for f in frames:
                write_image(out / f"img{(named or {}).get(f, f):03d}.png", r.get(f))
        return out

    cfr = shutil.copy(barcode_videos["h264_cfr"].path, tmp_path / "h264_cfr.mp4")
    out = extract(cfr, "h264_cfr", [5, 21, 40, 60], named={21: 20})
    write_collected(out / "CollectedData_human.csv", {
        "img005.png": {"nose": pt(5), "eye": pt(105), "tail": None},  # tail not visible
        "img020.png": {"nose": pt(21), "eye": pt(121), "tail": pt(221)},
        "img040.png": {"nose": pt(40), "eye": pt(140), "tail": pt(240)},
        "img060.png": {},  # extracted, never labeled
    })  # fmt: skip
    out = extract(hevc, "hevc", [3, 7])
    write_collected(out / "CollectedData_human.csv", {
        "img003.png": {"nose": pt(3), "eye": pt(103), "tail": pt(203)},
        "img007.png": {"nose": pt(7)},
    })  # fmt: skip
    out = labeled / "gone"
    out.mkdir()
    for n in (2, 10, 30):
        write_image(out / f"img{n}.png", render_frame(n, 640, 480))
    write_collected(out / "CollectedData_human.csv", {
        "img10.png": {"nose": pt(10), "eye": pt(110), "tail": pt(210)},
        "img30.png": {"nose": pt(30), "eye": pt(130)},
    }, one_index_column=True)  # fmt: skip
    (labeled / "h264_cfr_labeled").mkdir()  # check_labels output: not a labels folder

    config = {
        "Task": TASK, "scorer": "human", "date": "Dec21", "multianimalproject": False,
        "project_path": "/somewhere/else", "engine": "pytorch",
        "video_sets": {
            f"/old/disk/{name}.mp4": {"crop": "0, 640, 0, 480"} for name in ("h264_cfr", "hevc", "gone")
        },
        "bodyparts": BODYPARTS, "skeleton": [["nose", "eye"]], "iteration": 1,
        "TrainingFraction": [0.75],
    }  # fmt: skip
    (root / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    shuffle = root / "dlc-models-pytorch" / "iteration-0" / "mouse.runDec21-trainset75shuffle1"
    (shuffle / "train").mkdir(parents=True)
    (shuffle / "train" / "pytorch_config.yaml").write_text("net_type: resnet_50\n")
    (shuffle / "train" / "snapshot-best-050.pt").write_bytes(b"w" * (2 << 20))  # hard-linked
    (shuffle / "train" / "snapshot-100.pt").write_bytes(b"w" * 10)
    (shuffle / "train" / "snapshot-detector-100.pt").write_bytes(b"d")
    (root / "training-datasets" / "iteration-1").mkdir(parents=True)  # set up, never trained
    (root / "videos").mkdir()
    return {"root": root, "moved": moved, "cfr": cfr}


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        h.update(str(p.relative_to(root)).encode())
        if p.is_file() and not p.is_symlink():
            h.update(p.read_bytes())
    return h.hexdigest()


def run(client, body, *, ok=True):
    r = client.post("/api/imports/dlc", json=body)
    assert r.status_code == 202, r.text
    job = wait_job(client, r.json()["job"]["job_id"])
    if not ok:
        return job
    assert job["state"] == "succeeded", job.get("error")
    return client.get(f"/api/imports/dlc/{job['job_id']}/report").json()


def labels_of(client, video_id):
    return {
        (o["frame_index"], o["keypoint_id"]): o
        for o in client.get(f"/api/labels?video_id={video_id}").json()["observations"]
    }


# -- reading ----------------------------------------------------------------------


def test_read_project(dlc_project):
    dlc = read_dlc_project(dlc_project["root"] / "config.yaml")
    assert dlc.task == TASK and dlc.bodyparts == BODYPARTS
    assert [f.name for f in dlc.folders] == ["gone", "h264_cfr", "hevc"]
    gone = dlc.folders[0]
    assert gone.images == ["img2.png", "img10.png", "img30.png"]  # natural order
    assert gone.labeled == ["img10.png", "img30.png"]
    assert gone.labels["img30.png"]["tail"] is None
    cfr = dlc.folders[1]
    assert cfr.labeled == ["img005.png", "img020.png", "img040.png"]  # img060: no points
    (trained,) = dlc.trained
    assert (trained.iteration, trained.shuffle) == (0, 1)
    assert [(c.epochs, c.best) for c in trained.checkpoints] == [(100, False), (50, True)]
    assert dlc.iterations == [0, 1]


def test_read_collected_data_refuses_multi_animal(tmp_path):
    path = tmp_path / "CollectedData_x.csv"
    path.write_text("scorer,,,a,a\nindividuals,,,m1,m1\nbodyparts,,,nose,nose\ncoords,,,x,y\n")
    with pytest.raises(DlcImportError, match="multi-animal"):
        read_collected_data(path)


@pytest.mark.parametrize(
    ("fmt", "one_index_column"), [("fixed", False), ("fixed", True), ("table", True)]
)
def test_read_collected_h5(tmp_path, fmt, one_index_column):
    path = tmp_path / "cam" / "CollectedData_human.h5"
    path.parent.mkdir()
    rows = {"img1.png": {"nose": pt(1), "tail": pt(2)}, "img2.png": {}, "img3.png": {"eye": pt(3)}}
    write_collected_h5(path, rows, one_index_column=one_index_column, fmt=fmt)
    names, labels = read_collected_h5(path)
    assert names == BODYPARTS
    assert labels == {
        "img1.png": {"nose": pt(1), "eye": None, "tail": pt(2)},
        "img3.png": {"nose": None, "eye": pt(3), "tail": None},
    }


def test_read_collected_h5_refuses_multi_animal(tmp_path):
    columns = pd.MultiIndex.from_product(
        [["a"], ["m1"], ["nose"], ["x", "y"]],
        names=["scorer", "individuals", "bodyparts", "coords"],
    )
    path = tmp_path / "CollectedData_a.h5"
    pd.DataFrame([[1.0, 2.0]], index=["labeled-data/x/img1.png"], columns=columns).to_hdf(
        path, key="df_with_missing", mode="w"
    )
    with pytest.raises(DlcImportError, match="multi-animal"):
        read_collected_h5(path)


def test_h5_is_read_first(dlc_project):
    """The .h5 is what DeepLabCut trains from: read it when there is one, say when the CSV
    differs, and fall back to the CSV when the .h5 can't be read."""
    labeled = dlc_project["root"] / "labeled-data"
    # gone: only an .h5 (an old project, or labels never saved as CSV).
    (labeled / "gone" / "CollectedData_human.csv").unlink()
    write_collected_h5(labeled / "gone" / "CollectedData_human.h5", {
        "img10.png": {"nose": pt(10), "eye": pt(110), "tail": pt(210)},
        "img30.png": {"nose": pt(30), "eye": pt(130)},
    }, one_index_column=True)  # fmt: skip
    # hevc: the .h5 moved a point after the CSV was written.
    write_collected_h5(labeled / "hevc" / "CollectedData_human.h5", {
        "img003.png": {"nose": pt(3), "eye": pt(103), "tail": pt(203)},
        "img007.png": {"nose": pt(8)},
    })  # fmt: skip
    # h264_cfr: an .h5 that isn't one.
    (labeled / "h264_cfr" / "CollectedData_human.h5").write_bytes(b"not hdf5")
    dlc = read_dlc_project(dlc_project["root"])
    gone, cfr, hevc = dlc.folders
    assert gone.labels_path.name == "CollectedData_human.h5"
    assert gone.labels["img30.png"] == {"nose": pt(30), "eye": pt(130), "tail": None}
    assert hevc.labels_path.suffix == ".h5" and hevc.labels["img007.png"]["nose"] == pt(8)
    assert cfr.labels_path.suffix == ".csv" and cfr.labeled == [
        "img005.png",
        "img020.png",
        "img040.png",
    ]
    assert any(
        "hevc: CollectedData_human.h5 and CollectedData_human.csv differ on 1" in w
        for w in dlc.warnings
    )
    assert any(w.startswith("h264_cfr: can't read CollectedData_human.h5") for w in dlc.warnings)


# -- import -----------------------------------------------------------------------


def test_dry_run_then_apply(client, state, project, dlc_project, tmp_path):
    root = dlc_project["root"]
    before = tree_digest(root)
    # The project already has the h264_cfr video, in a group of its own.
    gid = client.post("/api/groups", json={"name": "rec", "kind": "single"}).json()["group"][
        "group_id"
    ]
    r = client.post(f"/api/groups/{gid}/videos", json={"paths": [str(dlc_project["cfr"])]})
    wait_job(client, r.json()["job"]["job_id"])
    cfr_id = client.get(f"/api/groups/{gid}").json()["videos"][0]["video_id"]
    kp = {k["name"]: k["keypoint_id"] for k in project["skeleton"]["keypoints"]}

    body = {"dlc_path": str(root), "search_paths": [str(dlc_project["moved"])]}
    report = run(client, body)
    assert not report["applied"]
    folders = {f["name"]: f for f in report["folders"]}
    assert folders["h264_cfr"]["target"] == {"kind": "video", "ref": cfr_id}
    (cand,) = folders["h264_cfr"]["candidates"]
    assert (cand["checked"], cand["matched"], cand["corrected"]) == (3, 3, 1)
    assert folders["hevc"]["target"]["kind"] == "file"
    assert folders["hevc"]["candidates"][0]["found_by"] == "search"
    assert folders["gone"]["target"] == {"kind": "images", "ref": None}
    assert folders["gone"]["to_image_set"] == 3
    assert report["new_group"] and report["group_name"] == TASK
    assert report["keypoints_added"] == [] and report["edges_added"] == [["nose", "eye"]]
    # Three bodyparts on each of 7 labeled images; those left empty import as absent
    # (cfr img005 tail; hevc img007 eye and tail; gone img30 tail).
    assert report["observations"] == 21 and report["absent"] == 4
    assert report["model"]["adoptable"] and report["model"]["retrainable"]
    assert client.get("/api/models").json() == []

    report = run(client, {**body, "checks": report["checks"], "dry_run": False})
    assert report["applied"] and report["model"]["model_id"] == "mouse_run"

    # h264_cfr: on the project's video; img020 went to frame 21.
    labels = labels_of(client, cfr_id)
    assert labels[(5, kp["nose"])]["x"] == pt(5)[0]
    assert labels[(5, kp["tail"])]["visibility"] == "absent"
    assert labels[(21, kp["eye"])]["y"] == pt(121)[1]
    assert (20, kp["nose"]) not in labels
    assert labels[(40, kp["nose"])]["origin"] == "imported"
    assert labels[(40, kp["nose"])]["source_ref"] == f"dlc:{TASK}/h264_cfr/img040.png"

    # hevc and gone: in the new group, as a video and an image set.
    new = client.get(f"/api/groups/{report['group_id']}").json()
    assert new["group"]["kind"] == "unsynchronized"
    by_media = {v["media"]: v for v in new["videos"]}
    hevc, images = by_media["video"], by_media["images"]
    assert Path(hevc["path"]).parent == dlc_project["moved"]
    assert set(labels_of(client, hevc["video_id"])) >= {(3, kp["nose"]), (7, kp["nose"])}
    assert images["path"] == str((root / "labeled-data" / "gone").resolve())
    assert images["frame_count"] == 3
    image_labels = labels_of(client, images["video_id"])
    assert image_labels[(1, kp["nose"])]["x"] == pt(10)[0]  # img10.png is frame 1
    assert image_labels[(2, kp["tail"])]["visibility"] == "absent"
    png = client.get(f"/api/videos/{images['video_id']}/frames/2?format=png").content
    from io import BytesIO

    from PIL import Image

    assert read_barcode(np.asarray(Image.open(BytesIO(png)).convert("RGB"))) == 30
    sk = client.get("/api/project").json()["skeleton"]
    assert [list(e) for e in sk["edges"]] == [[kp["nose"], kp["eye"]]]

    # The trained model: a copy with its weights hard-linked, and a finished run per shuffle.
    (model,) = client.get("/api/models").json()
    assert model["model_id"] == "mouse_run"
    folder = state.project.root / "models" / "mouse_run"
    weights = folder / "dlc-models-pytorch/iteration-0/mouse.runDec21-trainset75shuffle1/train"
    original = root / "dlc-models-pytorch/iteration-0/mouse.runDec21-trainset75shuffle1/train"
    assert (weights / "snapshot-best-050.pt").stat().st_ino == (
        original / "snapshot-best-050.pt"
    ).stat().st_ino
    assert (weights / "snapshot-100.pt").stat().st_ino != (
        original / "snapshot-100.pt"
    ).stat().st_ino
    assert yaml.safe_load((folder / "config.yaml").read_text())["project_path"] == str(
        folder.resolve()
    )
    (run_id,) = [r["run_id"] for r in report["model"]["runs"]]
    record = client.get(f"/api/runs/{run_id}").json()
    assert record["state"] == "succeeded" and record["model_id"] == "mouse_run"
    assert (record["iteration"], record["shuffle"]) == (0, 1)
    assert {Path(c["path"]).name for c in record["checkpoints"]} == {
        "snapshot-best-050.pt",
        "snapshot-100.pt",
    }
    assert all(Path(c["path"]).is_relative_to(folder) for c in record["checkpoints"])

    # Training again would be the model's next iteration, after every one it has.
    from skellyclicker.backends.dlc.model_project import DlcModelProject

    m = DlcModelProject.open(state.project.root, "mouse_run")
    assert [e.iteration for e in m.registry.iterations] == [0, 1]
    assert m.registry.keypoints == BODYPARTS and m.registry.imported_from == str(root)

    # Undo takes the labels back, group by group; the DeepLabCut project was never touched.
    assert client.post(f"/api/groups/{gid}/undo").status_code == 200
    assert labels_of(client, cfr_id) == {}
    assert tree_digest(root) == before


def test_choices_and_unmatched_images(client, state, project, dlc_project):
    root = dlc_project["root"]
    gid = client.post("/api/groups", json={"name": "pics", "kind": "unsynchronized"}).json()[
        "group"
    ]["group_id"]
    # hevc's images (made different from every frame) put on the h264_cfr file: nothing
    # matches, so they become an image set; h264_cfr's skipped; no model.
    for image in (root / "labeled-data" / "hevc").glob("img*.png"):
        write_image(image, 255 - render_frame(int(image.stem[3:]), 640, 480))
    body = {
        "dlc_path": str(root), "group_id": gid, "adopt_model": False, "dry_run": False,
        "folder_targets": {
            "hevc": {"kind": "file", "ref": str(dlc_project["cfr"])},
            "h264_cfr": {"kind": "skip"},
        },
    }  # fmt: skip
    report = run(client, body)
    folders = {f["name"]: f for f in report["folders"]}
    assert folders["hevc"]["chosen_by"] == "user"
    assert folders["hevc"]["to_video"] == 0 and folders["hevc"]["to_image_set"] == 2
    assert folders["h264_cfr"]["left_out"] == 3
    assert any("none of its images match" in w for w in report["warnings"])
    assert report["model"]["model_id"] is None
    group = client.get(f"/api/groups/{gid}").json()
    assert sorted(v["media"] for v in group["videos"]) == ["images", "images", "video"]


def test_image_sets_refused_in_synchronized_group(client, project, dlc_project):
    gid = client.post("/api/groups", json={"name": "s", "kind": "synchronized"}).json()["group"][
        "group_id"
    ]
    job = run(client, {"dlc_path": str(dlc_project["root"]), "group_id": gid}, ok=False)
    assert job["state"] == "failed" and "synchronized" in job["error"]["message"]


def test_not_a_dlc_project(client, project, tmp_path):
    r = client.post("/api/imports/dlc", json={"dlc_path": str(tmp_path)})
    assert r.status_code == 422
