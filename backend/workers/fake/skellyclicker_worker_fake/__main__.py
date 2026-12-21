"""``python -m skellyclicker_worker_fake <command>``.

Commands:
- ``check``: the post-install check (no framework, so it only reports itself).
- ``script``: scripted metrics; ``{"steps": n, "step_s": seconds}``.
- ``train``: the DeepLabCut worker's ``train`` request on a DLC export, without a framework:
  reads the CSVs, reports them as "what the loader sees", streams DLC-named metrics per epoch,
  and "predicts" every label shifted by +1 px in x (so the test RMSE is exactly 1 px).
  Environment knobs: ``SKELLYCLICKER_FAKE_EPOCH_S`` (seconds per epoch),
  ``SKELLYCLICKER_FAKE_NAN_EPOCH`` (NaN loss from that epoch), ``SKELLYCLICKER_FAKE_MISREAD``
  (the "loader" shifts one label by 0.5 px), ``SKELLYCLICKER_FAKE_DEVICE`` (reported device).
- ``serve``: a resident "model" (08 §Session model): loads ``{"checkpoint"}`` (it must exist),
  then answers ``predict`` requests ``{"id", "video", "index", "frames"}`` by decoding the frames
  with ``skellyclicker_frames`` and putting keypoint 0 on the barcode video's bright pixel
  (keypoint k: +10k px in x, +5k px in y; confidence 0.95 − 0.3k, at least 0.05). On other
  videos keypoint 0 lands on the brightest pixel. ``SKELLYCLICKER_FAKE_PREDICT_S``: seconds per
  frame.
- ``sleep``: waits ``{"seconds": s}`` checking for cancel; ``{"ignore_cancel": true}`` doesn't.
- ``noisy``: writes to stdout from Python and from fd 1 directly (protocol isolation test).
- ``fail``: raises.
- ``children``: starts a child process (like a data loader), logs its pid, then ignores cancel.
"""

from __future__ import annotations

import csv
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

from skellyclicker_worker import Context, run

VERSION = "0.1.0"


def check(ctx: Context) -> dict:
    ctx.progress(1.0, "Checked")
    return {"framework_version": VERSION, "import_s": 0.0}


def script(ctx: Context) -> dict:
    steps = int(ctx.request.get("steps", 5))
    step_s = float(ctx.request.get("step_s", 0.01))
    for step in range(1, steps + 1):
        ctx.check_cancelled()
        time.sleep(step_s)
        ctx.metric("train/loss", 1.0 / step, step=step)
        ctx.progress(step / steps, f"Step {step}/{steps}")
    ctx.metric("eval/rmse_px", math.nan, step=steps)
    return {"steps": steps}


def sleep(ctx: Context) -> dict:
    end = time.monotonic() + float(ctx.request.get("seconds", 30))
    while time.monotonic() < end:
        if not ctx.request.get("ignore_cancel"):
            ctx.check_cancelled()
        time.sleep(0.02)
    return {"slept": True}


def noisy(ctx: Context) -> dict:
    print("a framework print")
    os.write(1, b"a C library writing to fd 1\n")
    print("to stderr", file=sys.stderr)
    return {"ok": True}


def fail(ctx: Context) -> dict:
    raise RuntimeError("scripted failure")


def children(ctx: Context) -> dict:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    ctx.log(f"child pid {child.pid}")
    time.sleep(float(ctx.request.get("seconds", 60)))
    return {}


def _read_labels(project: Path, split_path: Path) -> dict:
    split_of = {}
    split_file = json.loads(split_path.read_text(encoding="utf-8"))
    for split, paths in split_file.items():
        for p in paths:
            split_of[p] = split
    bodyparts: list = []
    images = {}
    for path in sorted(project.glob("labeled-data/*/CollectedData_*.csv")):
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        parts = rows[1][3::2]
        bodyparts = parts
        for row in rows[3:]:
            rel = "/".join(row[:3])
            if split_of.get(rel) not in ("train", "test"):
                continue
            keypoints = []
            for i in range(len(parts)):
                x, y = row[3 + 2 * i], row[4 + 2 * i]
                if x and y:
                    keypoints.append([float(x), float(y), 2.0])
                else:
                    keypoints.append([-1.0, -1.0, 0.0])
            images[rel] = {"split": split_of[rel], "keypoints": keypoints}
    return {"bodyparts": bodyparts, "images": images}


def train(ctx: Context) -> dict:
    project = Path(ctx.request["project"])
    out_dir = Path(ctx.request["out_dir"])
    epochs = int(ctx.request.get("config", {}).get("epochs", 3))
    epoch_s = float(os.environ.get("SKELLYCLICKER_FAKE_EPOCH_S", "0.01"))
    nan_from = int(os.environ.get("SKELLYCLICKER_FAKE_NAN_EPOCH", "0") or 0)

    ctx.progress(None, "Reading the labels")
    labels = _read_labels(project, Path(ctx.request["split"]))
    seen = json.loads(json.dumps(labels))
    if os.environ.get("SKELLYCLICKER_FAKE_MISREAD") and seen["images"]:
        for name in sorted(seen["images"]):
            labeled = [kp for kp in seen["images"][name]["keypoints"] if kp[2] > 0]
            if labeled:
                labeled[0][0] += 0.5
                break
    labels_path = out_dir / "labels.json"
    labels_path.write_text(json.dumps(seen), encoding="utf-8")
    ctx.artifact("labels", str(labels_path))
    ctx.artifact("device", os.environ.get("SKELLYCLICKER_FAKE_DEVICE", "cpu"), requested="auto")

    shuffle = int(ctx.request.get("shuffle", 1))
    models = project / "dlc-models-pytorch" / f"shuffle{shuffle}"
    models.mkdir(parents=True, exist_ok=True)
    for epoch in range(1, epochs + 1):
        time.sleep(epoch_s)
        loss = math.nan if nan_from and epoch >= nan_from else 1.0 / epoch
        ctx.metric("losses/train.total_loss", loss, step=epoch)
        ctx.progress(epoch / epochs, f"Epoch {epoch}/{epochs}")
        ctx.metric("metrics/test.rmse", 10.0 / epoch, step=epoch)
        ctx.metric("losses/eval.total_loss", 1.2 / epoch, step=epoch)
        ctx.check_cancelled()
    checkpoint = models / f"snapshot-{epochs:03d}.pt"
    checkpoint.write_text("fake", encoding="utf-8")
    ctx.artifact("checkpoint", str(checkpoint), epochs=epochs, best=False)

    ctx.progress(None, "Predicting")
    found = {}
    for rel, image in labels["images"].items():
        found[rel] = [
            [x + 1.0, y, 0.9] if v > 0 else [5.0, 5.0, 0.1] for x, y, v in image["keypoints"]
        ]
    predictions = {"bodyparts": labels["bodyparts"], "checkpoint": checkpoint.name, "images": found}
    path = out_dir / "predictions.json"
    path.write_text(json.dumps(predictions), encoding="utf-8")
    return {"device": "cpu", "checkpoint": str(checkpoint), "predictions": str(path)}


def serve(ctx: Context) -> dict:
    from skellyclicker_frames.index import load_npz
    from skellyclicker_frames.reader import FrameReader
    from skellyclicker_frames.testing.barcode import find_bright_pixel

    checkpoint = Path(ctx.request["checkpoint"])
    if not checkpoint.exists():
        raise FileNotFoundError(f"no checkpoint {checkpoint}")
    count = len(ctx.request.get("bodyparts") or [None, None, None])
    delay = float(os.environ.get("SKELLYCLICKER_FAKE_PREDICT_S", "0"))
    ctx.progress(1.0, f"Loaded {checkpoint.name}")
    readers: dict[str, FrameReader] = {}
    served = 0
    while True:
        command = ctx.next_command()
        if command is None:
            break
        rid = command.get("id")
        if command.get("type") != "predict":
            ctx.reply_error(rid, f"unknown request {command.get('type')!r}")
            continue
        try:
            key = command["video"]
            if key not in readers:
                readers[key] = FrameReader(key, load_npz(command["index"]))
            frames = []
            for i in command["frames"]:
                x, y = find_bright_pixel(readers[key].get(int(i)))
                time.sleep(delay)
                frames.append(
                    [[x + 10.0 * k, y + 5.0 * k, max(0.05, 0.95 - 0.3 * k)] for k in range(count)]
                )
            served += len(frames)
            ctx.reply(rid, {"frames": frames})
        except Exception as e:  # noqa: BLE001 - one bad request doesn't end the session
            ctx.reply_error(rid, str(e), type(e).__name__)
    for reader in readers.values():
        reader.close()
    return {"served": served}


def main() -> int:
    return run(
        {
            "check": check,
            "script": script,
            "train": train,
            "serve": serve,
            "sleep": sleep,
            "noisy": noisy,
            "fail": fail,
            "children": children,
        },
        framework="fake",
        framework_version=lambda: VERSION,
        device=lambda: {"kind": "cpu", "name": "fake"},
    )


if __name__ == "__main__":
    sys.exit(main())
