"""``python -m skellyclicker_worker_dlc <command>``: the DeepLabCut worker.

Commands:
- ``check``: the post-install check. Imports DeepLabCut, picks the device and runs a small
  computation on it, so a broken CUDA/MPS install shows up here instead of mid-training.
- ``prepare``: ``{"project", "split", "shuffle", "out_dir"}``: builds the training set of the
  project's current iteration as shuffle ``shuffle`` with *our* split (``split``: a JSON file of
  image lists), then loads it with DLC's own data loader and writes what DLC sees per image to
  ``out_dir/labels.json``, so the app can compare it with its labels.
- ``train``: ``prepare``, ``train_network`` (metrics stream live through DLC's CSV logger),
  then predictions of the final snapshot on every labeled image, written to
  ``out_dir/predictions.json`` for the app to evaluate with its own metrics.

The app stages the labels and sets ``config.yaml``'s iteration before starting the worker.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from importlib import metadata
from pathlib import Path
from typing import Any

from skellyclicker_worker import Cancelled, Context, run


def _version(dist: str) -> str | None:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return None


def device() -> dict[str, Any]:
    import torch

    if torch.cuda.is_available():
        index = torch.cuda.current_device()
        return {
            "kind": "cuda",
            "name": torch.cuda.get_device_name(index),
            "cuda": torch.version.cuda,
            "count": torch.cuda.device_count(),
        }
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return {"kind": "mps", "name": "Apple GPU (MPS)"}
    return {"kind": "cpu", "name": "CPU"}


def check(ctx: Context) -> dict[str, Any]:
    ctx.progress(None, "Importing DeepLabCut")
    start = time.monotonic()
    import deeplabcut  # noqa: F401 - the import itself is the check
    import tables  # noqa: F401 - .h5 label files

    import_s = time.monotonic() - start
    import torch

    dev = device()
    ctx.progress(None, f"Running a test computation on {dev['name']}")
    target = {"cuda": "cuda", "mps": "mps"}.get(dev["kind"], "cpu")
    # A convolution and a matrix product on the device, compared with the CPU.
    gen = torch.Generator().manual_seed(0)
    image = torch.rand(1, 3, 32, 32, generator=gen)
    kernel = torch.rand(8, 3, 3, 3, generator=gen)
    features = torch.nn.functional.conv2d(image, kernel).flatten(1)
    weights = torch.rand(features.shape[1], 4, generator=gen)
    expected = features @ weights
    found = (
        torch.nn.functional.conv2d(image.to(target), kernel.to(target)).flatten(1)
        @ weights.to(target)
    ).cpu()
    if not torch.allclose(found, expected, rtol=1e-3):
        raise RuntimeError(
            f"a test computation on {target} gave {found.flatten()[:2].tolist()}, "
            f"the CPU {expected.flatten()[:2].tolist()}"
        )
    ctx.progress(1.0, "Checked")
    return {
        "framework_version": _version("deeplabcut"),
        "torch": _version("torch"),
        "numpy": _version("numpy"),
        "tables": _version("tables"),
        "av": _version("av"),
        "device": dev,
        "import_s": round(import_s, 2),
    }


# -- prepare -----------------------------------------------------------------------------------


def _rel(project: Path, path: str | Path) -> str:
    """An image path as the export's split lists name it: labeled-data/<folder>/<img>."""
    p = Path(path)
    if p.is_absolute():
        p = p.relative_to(project)
    return p.as_posix()


def _prepare(
    ctx: Context, project: Path, split_file: Path, shuffle: int, out_dir: Path, net_type: str
) -> dict[str, Any]:
    import deeplabcut
    from deeplabcut.core.engine import Engine
    from deeplabcut.generate_training_dataset import trainingsetmanipulation as tsm
    from deeplabcut.pose_estimation_pytorch import DLCLoader
    from deeplabcut.utils import auxiliaryfunctions as aux

    config = str(project / "config.yaml")
    split = json.loads(split_file.read_text(encoding="utf-8"))
    ctx.progress(None, "Writing the .h5 label files")
    deeplabcut.convertcsv2h5(config, userfeedback=False)
    cfg = aux.read_config(config)
    folder = Path(cfg["project_path"]) / aux.get_training_set_folder(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    # The order DLC numbers the images in: our split, as indices into it.
    merged = tsm.merge_annotateddatasets(cfg, folder)
    position = {"/".join(ix): i for i, ix in enumerate(merged.index)}
    missing = [p for p in split["train"] + split["test"] if p not in position]
    if missing:
        raise RuntimeError(f"{len(missing)} split images are not in the labels, e.g. {missing[0]}")
    train = [position[p] for p in split["train"]]
    test = [position[p] for p in split["test"]]
    # DLC names the shuffle's folders by this fraction and finds them through its index in
    # config.yaml's TrainingFraction, which create_training_dataset doesn't update itself.
    fraction = round(len(train) / (len(train) + len(test)), 2)
    if fraction not in cfg["TrainingFraction"]:
        aux.edit_config(config, {"TrainingFraction": [*cfg["TrainingFraction"], fraction]})
    trainset_index = aux.read_config(config)["TrainingFraction"].index(fraction)
    ctx.progress(None, "Creating the training dataset with the snapshot's split")
    deeplabcut.create_training_dataset(
        config,
        Shuffles=[shuffle],
        trainIndices=[train],
        testIndices=[test],
        userfeedback=False,
        net_type=net_type,
        engine=Engine.PYTORCH,
    )
    ctx.check_cancelled()

    # What DLC's own loader sees: the real check that the framework reads our labels.
    ctx.progress(None, "Loading it with DeepLabCut's data loader")
    loader = DLCLoader(config, shuffle=shuffle, trainset_index=trainset_index)
    bodyparts = list(loader.model_cfg["metadata"]["bodyparts"])
    seen: dict[str, Any] = {}
    for mode in ("train", "test"):
        data = loader.load_data(mode=mode)
        by_image = {im["id"]: im for im in data["images"]}
        # Every image DLC loaded, also those with no annotation: an image where no keypoint is
        # placed gets none from DLC (it only annotates images with a visible keypoint), yet
        # bottom-up training still uses it, as an image with nothing to find.
        for im in data["images"]:
            seen[_rel(project, im["file_name"])] = {
                "split": mode,
                "width": int(im["width"]),
                "height": int(im["height"]),
                "keypoints": [[0.0, 0.0, 0.0] for _ in bodyparts],
            }
        for ann in data["annotations"]:
            im = by_image[ann["image_id"]]
            seen[_rel(project, im["file_name"])]["keypoints"] = [
                [float(v) for v in kp] for kp in ann["keypoints"].tolist()
            ]
    labels = {"bodyparts": bodyparts, "images": seen}
    path = out_dir / "labels.json"
    path.write_text(json.dumps(labels), encoding="utf-8")
    return {
        "iteration": int(cfg["iteration"]),
        "shuffle": shuffle,
        "trainset_index": trainset_index,
        "bodyparts": bodyparts,
        "train": len(train),
        "test": len(test),
        "model_folder": str(loader.model_folder),
        "labels": str(path),
    }


def _paths(ctx: Context) -> tuple[Path, Path, int, Path]:
    r = ctx.request
    return Path(r["project"]), Path(r["split"]), int(r.get("shuffle", 1)), Path(r["out_dir"])


def prepare(ctx: Context) -> dict[str, Any]:
    return _prepare(ctx, *_paths(ctx), ctx.request.get("net_type", "resnet_50"))


# -- train ------------------------------------------------------------------------------------


def _forward_metrics(ctx: Context, epochs: int) -> None:
    """Forward each epoch's losses and metrics to the app as DLC logs them, and make a cancel
    request take effect there (between epochs). DLC's config only accepts its own logger
    types, so this wraps the CSV logger every training runner writes ``learning_stats.csv``
    with."""
    from deeplabcut.pose_estimation_pytorch.runners.logger import CSVLogger

    if getattr(CSVLogger.log, "_skellyclicker", False):
        return
    original = CSVLogger.log

    def log(self: Any, metrics: dict[str, Any], step: int | None = None) -> None:
        original(self, metrics, step)
        for key, value in metrics.items():
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            ctx.metric(key, number, step=step)
        if step is not None and any(k.startswith("losses/train.") for k in metrics):
            ctx.progress(min(step / epochs, 1.0), f"Epoch {step}/{epochs}")
        if ctx.cancelled:
            raise Cancelled()

    log._skellyclicker = True  # type: ignore[attr-defined]
    CSVLogger.log = log  # type: ignore[method-assign]


def train(ctx: Context) -> dict[str, Any]:
    import deeplabcut
    from deeplabcut.pose_estimation_pytorch import DLCLoader
    from deeplabcut.pose_estimation_pytorch.apis.utils import get_model_snapshots
    from deeplabcut.pose_estimation_pytorch.utils import resolve_device

    project, split_file, shuffle, out_dir = _paths(ctx)
    cfg = ctx.request.get("config", {})
    epochs = int(cfg.get("epochs", 200))
    net_type = cfg.get("net_type", "resnet_50")
    prepared = _prepare(ctx, project, split_file, shuffle, out_dir, net_type)
    ctx.artifact("labels", prepared["labels"])
    index = prepared["trainset_index"]

    config = str(project / "config.yaml")
    loader = DLCLoader(config, shuffle=shuffle, trainset_index=index)
    wanted = cfg.get("device", "auto")
    loader.model_cfg["device"] = wanted
    resolved = resolve_device(loader.model_cfg)
    ctx.log(f"training {net_type} on {resolved}")
    ctx.artifact("device", resolved, requested=wanted)

    updates: dict[str, Any] = {
        "train_settings.seed": int(cfg.get("seed", 42)),
        "runner.eval_interval": int(cfg.get("eval_interval", 10)),
    }
    _forward_metrics(ctx, epochs)
    if cfg.get("learning_rate") is not None:
        updates["runner.optimizer.params.lr"] = float(cfg["learning_rate"])
    ctx.progress(0.0, f"Training {net_type} on {resolved}")
    deeplabcut.train_network(
        config,
        shuffle=shuffle,
        trainingsetindex=index,
        epochs=epochs,
        save_epochs=int(cfg.get("save_epochs", 50)),
        batch_size=int(cfg.get("batch_size", 8)),
        device=resolved,
        display_iters=int(cfg.get("display_iters", 50)),
        pytorch_cfg_updates=updates,
    )
    ctx.check_cancelled()

    loader = DLCLoader(config, shuffle=shuffle, trainset_index=index)
    snapshots = get_model_snapshots("all", loader.model_folder, loader.pose_task)
    for s in snapshots:
        ctx.artifact("checkpoint", str(s.path), epochs=s.epochs, best=s.best)
    final = get_model_snapshots(-1, loader.model_folder, loader.pose_task)[0]
    predictions = _predict(ctx, project, out_dir, loader, final.path, resolved)
    path = out_dir / "predictions.json"
    path.write_text(json.dumps(predictions), encoding="utf-8")
    ctx.artifact("predictions", str(path), checkpoint=str(final.path))
    return {
        "iteration": prepared["iteration"],
        "shuffle": shuffle,
        "device": resolved,
        "model_folder": str(loader.model_folder),
        "checkpoint": str(final.path),
        "checkpoints": [str(s.path) for s in snapshots],
        "predictions": str(path),
    }


def _predict(
    ctx: Context, project: Path, out_dir: Path, loader: Any, snapshot: Path, dev: str
) -> dict:
    from deeplabcut.pose_estimation_pytorch import get_pose_inference_runner

    labels = json.loads((out_dir / "labels.json").read_text(encoding="utf-8"))
    images = sorted(labels["images"])
    ctx.progress(None, f"Predicting {len(images)} labeled images with {snapshot.name}")
    runner = get_pose_inference_runner(loader.model_cfg, snapshot_path=snapshot, device=dev)
    outputs = runner.inference([str(project / p) for p in images])
    found: dict[str, Any] = {}
    for rel, out in zip(images, outputs):
        poses = out["bodyparts"]  # (individuals, keypoints, 3): x, y, score
        found[rel] = [[float(v) for v in kp] for kp in poses[0].tolist()]
    return {"bodyparts": labels["bodyparts"], "checkpoint": snapshot.name, "images": found}


def serve(ctx: Context) -> dict:
    """A resident model (08 §Session model): load ``{"checkpoint", "device"}`` once, then answer
    ``predict`` requests ``{"id", "video", "index", "frames"}``. Frames are decoded here with
    ``skellyclicker_frames`` (the app's own decoder: same frame_index, same pixels) from the
    app's index copy (``.npz``) and passed to DLC as RGB arrays."""
    from deeplabcut.pose_estimation_pytorch import get_pose_inference_runner
    from deeplabcut.pose_estimation_pytorch.config.pose import PoseConfig
    from deeplabcut.pose_estimation_pytorch.utils import resolve_device
    from skellyclicker_frames.index import load_npz
    from skellyclicker_frames.reader import FrameReader

    checkpoint = Path(ctx.request["checkpoint"])
    model_cfg = PoseConfig.from_any(checkpoint.parent / "pytorch_config.yaml")
    model_cfg.set_nested("device", ctx.request.get("device", "auto"))
    dev = resolve_device(model_cfg)
    if str(dev) == "cpu" and ctx.request.get("cpu_threads"):
        import torch

        # A resident model shouldn't take every core from the app and the rest of the machine.
        torch.set_num_threads(int(ctx.request["cpu_threads"]))
    ctx.progress(None, f"Loading {checkpoint.name} on {dev}")
    runner = get_pose_inference_runner(model_cfg, snapshot_path=checkpoint, device=dev)
    ctx.artifact("device", dev)
    ctx.progress(1.0, f"Loaded {checkpoint.name} on {dev}")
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
            images = [readers[key].get(int(i)) for i in command["frames"]]
            outputs = runner.inference(images)
            frames = [
                [[float(v) for v in kp] for kp in out["bodyparts"][0].tolist()] for out in outputs
            ]
            served += len(frames)
            ctx.reply(rid, {"frames": frames})
        except Exception as e:  # noqa: BLE001 - one bad request doesn't end the session
            ctx.reply_error(rid, str(e), type(e).__name__)
    for reader in readers.values():
        reader.close()
    return {"served": served}


def main() -> int:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(message)s")
    return run(
        {"check": check, "prepare": prepare, "train": train, "serve": serve},
        framework="deeplabcut",
        framework_version=lambda: _version("deeplabcut"),
        device=device,
    )


if __name__ == "__main__":
    sys.exit(main())
