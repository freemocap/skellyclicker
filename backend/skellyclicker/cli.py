"""``skellyclicker`` command line (docs/rewrite/components/11 §CLI)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(
    no_args_is_help=True, help="SkellyClicker: label keypoints in videos and train pose models."
)

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@app.command()
def serve(
    project: Annotated[Path | None, typer.Option(help="Open this project at startup.")] = None,
    host: Annotated[
        str, typer.Option(help="Interface to bind. Keep it on loopback.")
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port; 0 picks a free one.")] = 8765,
    reload: Annotated[bool, typer.Option(help="Reload on code changes (development).")] = False,
) -> None:
    """Run the backend API (headless; open the frontend separately)."""
    import logging

    import uvicorn

    # INFO records reach the frontend log panel through the SDK LogHub on the root logger.
    logging.getLogger("skellyclicker").setLevel(logging.INFO)

    if host not in LOOPBACK:
        typer.secho(
            f"Binding to {host}: the API has no authentication. Anyone who can reach this address "
            "can read and change your projects.",
            fg=typer.colors.YELLOW,
            err=True,
        )
    if reload:
        if project is not None:
            typer.secho("--project is ignored with --reload; open it from the API", err=True)
        uvicorn.run("skellyclicker.app:create_app", factory=True, host=host, port=port, reload=True)
        return
    from skellyclicker.app import create_app

    extra = () if host in LOOPBACK else (host,)
    uvicorn.run(create_app(project=project, extra_hosts=extra), host=host, port=port)


@app.command()
def openapi(
    out: Annotated[Path, typer.Option(help="Where to write openapi.json.")] = Path("openapi.json"),
) -> None:
    """Write the OpenAPI schema without starting a server (for frontend type generation)."""
    from skellyclicker.app import create_app

    schema = create_app().openapi()
    out.write_text(json.dumps(schema, indent=2) + "\n")
    typer.echo(f"wrote {out} ({len(schema['paths'])} paths)")


import_app = typer.Typer(no_args_is_help=True, help="Import labels from other tools.")
app.add_typer(import_app, name="import")


@import_app.command("legacy-csv")
def import_legacy_csv(
    project: Annotated[Path, typer.Argument(help="The SkellyClicker project folder.")],
    csv: Annotated[Path, typer.Argument(help="A labels CSV saved by the original app.")],
    group: Annotated[str, typer.Option(help="Group name or id to import into.")],
    tracked_points: Annotated[
        Path | None, typer.Option(help="The original app's tracked_points.json.")
    ] = None,
    replace: Annotated[
        bool, typer.Option(help="Replace points the project already has elsewhere.")
    ] = False,
    frame_check: Annotated[
        bool,
        typer.Option(help="Check frame numbers against OpenCV, as the original app read them."),
    ] = True,
    use_corrections: Annotated[
        bool, typer.Option(help="Move points to the corrected frame numbers the check finds.")
    ] = True,
    dry_run: Annotated[bool, typer.Option(help="Only report what would be imported.")] = False,
) -> None:
    """Import the original SkellyClicker's labels (videos matched by file name, points by
    name; new points are added to the skeleton). One undo step in the app takes it back.
    The project must not be open in a running app."""
    from skellyclicker_frames.reader import FrameReader

    from skellyclicker.core.labeling import Labeling
    from skellyclicker.core.legacy_export import write_legacy_export
    from skellyclicker.core.project import Project
    from skellyclicker.core.settings import load_settings
    from skellyclicker.importers.legacy import LegacyImportRequest, run_legacy_import
    from skellyclicker.video.indexer import read_index

    with Project.open(project, author=load_settings().author, session_label="import") as p:
        matches = [
            g.group.group_id for g in p.active_groups() if group in (g.group.group_id, g.group.name)
        ]
        if len(matches) != 1:
            names = ", ".join(g.group.name for g in p.active_groups()) or "none"
            raise typer.BadParameter(f"no single group {group!r} (groups: {names})")
        readers: dict[str, FrameReader] = {}

        def ours(video_id: str, i: int):
            if video_id not in readers:
                v = p.video(video_id)
                readers[video_id] = FrameReader(v.path, read_index(p.index_path(video_id)).index)
            return readers[video_id].get(i)

        req = LegacyImportRequest(
            csv_path=str(csv.resolve()),
            tracked_points_path=str(tracked_points.resolve()) if tracked_points else None,
            group_id=matches[0],
            on_conflict="replace" if replace else "keep",
            check_frames=frame_check,
            use_corrections=use_corrections,
            dry_run=dry_run,
        )
        try:
            report = run_legacy_import(
                p, Labeling(p), req, ours=ours, progress=lambda f, m: typer.echo(m, err=True)
            )
        finally:
            for r in readers.values():
                r.close()
        if report.applied:
            p.store.flush(matches[0])
            write_legacy_export(p, matches[0])
    typer.echo(_describe_import(report))


def _describe_import(report) -> str:
    lines = []
    for v in report.videos:
        target = v.video_id or "not imported (no video with that name)"
        lines.append(f"video {v.name}: {v.labeled_frames} frames → {target}")
    for pt in report.points:
        target = {None: "not imported", "+new": "new keypoint"}.get(pt.target, pt.target)
        if pt.matched_by == "new" and pt.target != "+new":
            target = f"{target} (new keypoint)"
        lines.append(f"point {pt.name}: {pt.points} → {target}")
    fc = report.frame_check
    lines.append(
        f"frame check: {fc.status}"
        + (
            f", {fc.matched_frames}/{fc.checked_frames} frames match"
            if fc.status == "checked"
            else ""
        )
        + (f" ({fc.message})" if fc.message else "")
    )
    lines += [
        f"  frame {c.frame_index} → {c.corrected_index} ({c.legacy_video})" for c in fc.corrections
    ]
    lines += [
        f"  frame {u.frame_index} unchecked ({u.legacy_video}): {u.reason}" for u in fc.unresolved
    ]
    lines += [f"  {r.legacy_video} was shown turned {r.quarter_turns * 90}°" for r in fc.rotated]
    verb = "imported" if report.applied else "would import"
    lines.append(
        f"{verb} {report.observations} points on {report.frames} frames "
        f"({report.complete_frames} complete); {report.unchanged} already there, "
        f"{report.conflicts} conflicts ({report.on_conflict}), {report.out_of_range} past the "
        f"video's end, {report.out_of_image} outside the image"
    )
    lines += [f"warning: {w}" for w in report.warnings]
    return "\n".join(lines)


dataset_app = typer.Typer(no_args_is_help=True, help="Dataset snapshots and exports.")
app.add_typer(dataset_app, name="dataset")


def _print_checks(checks) -> None:
    for c in checks:
        examples = f" (e.g. {', '.join(c.examples[:3])})" if c.examples else ""
        typer.echo(f"  [{c.level}] {c.check}: {c.message}{examples}")


@dataset_app.command("list")
def dataset_list(project: Annotated[Path, typer.Argument(help="The project folder.")]) -> None:
    """Snapshots in the project, newest first."""
    from skellyclicker.core.project import Project
    from skellyclicker.datasets.export import list_exports
    from skellyclicker.datasets.snapshot import list_snapshots

    with Project.open(project.resolve(), session_label="dataset list") as p:
        for s in list_snapshots(p):
            counts = ", ".join(f"{k} {v.items}" for k, v in s.stats.by_split.items() if v.items)
            exports = ", ".join(list_exports(p, s.snapshot_id)) or "not exported"
            typer.echo(
                f"{s.snapshot_id}  {s.name}  {s.created_at:%Y-%m-%d %H:%M}  {counts}  [{exports}]"
            )


@dataset_app.command("snapshot")
def dataset_snapshot(
    project: Annotated[Path, typer.Argument(help="The project folder.")],
    name: Annotated[str, typer.Option(help="Snapshot name.")] = "Snapshot",
    group: Annotated[
        list[str] | None, typer.Option(help="Group name or id (repeat); default all.")
    ] = None,
    strategy: Annotated[
        str, typer.Option(help="random_frame, by_video, by_group or by_tag.")
    ] = "by_video",
    test_fraction: Annotated[float, typer.Option(help="Share of items for testing.")] = 0.1,
    seed: Annotated[int, typer.Option(help="Split seed.")] = 0,
    in_progress: Annotated[bool, typer.Option(help="Also take frames still in progress.")] = False,
    parent: Annotated[
        str | None, typer.Option(help="Extend this snapshot (its splits are kept).")
    ] = None,
    dry_run: Annotated[bool, typer.Option(help="Only show counts and checks.")] = False,
) -> None:
    """Freeze the current labels into a dataset snapshot."""
    from skellyclicker.core.project import Project
    from skellyclicker.datasets.models import SnapshotSelection, SplitSpec
    from skellyclicker.datasets.snapshot import build_snapshot, load_snapshot, save_snapshot

    with Project.open(project.resolve(), session_label="dataset snapshot") as p:
        group_ids = None
        if group:
            by_name = {g.group.name: g.group.group_id for g in p.active_groups()}
            group_ids = [by_name.get(g, g) for g in group]
        selection = SnapshotSelection(
            group_ids=group_ids,
            frame_status=["complete", "in_progress"] if in_progress else ["complete"],
        )
        split = SplitSpec(strategy=strategy, test_fraction=test_fraction, seed=seed)
        s = build_snapshot(p, name, selection, split, load_snapshot(p, parent) if parent else None)
        if not dry_run:
            save_snapshot(p, s)
    counts = ", ".join(f"{k} {v.items}" for k, v in s.stats.by_split.items() if v.items) or "empty"
    typer.echo(
        f"would create a snapshot: {counts}" if dry_run else f"created {s.snapshot_id}: {counts}"
    )
    _print_checks(s.checks)


@dataset_app.command("export")
def dataset_export(
    project: Annotated[Path, typer.Argument(help="The project folder.")],
    snapshot_id: Annotated[str, typer.Argument(help="Snapshot id (see dataset list).")],
    backend: Annotated[str, typer.Option(help="Framework format.")] = "dlc",
) -> None:
    """Export a snapshot to a framework's format, then read it back and check it."""
    from skellyclicker_frames.reader import FrameReader

    from skellyclicker.core.project import Project
    from skellyclicker.datasets.export import export_snapshot
    from skellyclicker.datasets.models import ExportOptions
    from skellyclicker.datasets.snapshot import load_snapshot
    from skellyclicker.video.indexer import read_index

    with Project.open(project.resolve(), session_label="dataset export") as p:
        readers: dict[str, FrameReader] = {}

        def read(video_id: str, i: int):
            if video_id not in readers:
                v = p.video(video_id)
                readers[video_id] = FrameReader(v.path, read_index(p.index_path(video_id)).index)
            return readers[video_id].get(i)

        try:
            summary = export_snapshot(
                p, load_snapshot(p, snapshot_id), backend, ExportOptions(), read,
                lambda f, m: typer.echo(m, err=True),
            )  # fmt: skip
        finally:
            for r in readers.values():
                r.close()
    typer.echo(f"exported {len(summary.manifest.items)} images to {summary.path}")
    for note in summary.manifest.notes:
        typer.echo(f"  note: {note}")
    _print_checks(summary.checks)
    if any(c.level == "error" for c in summary.checks):
        raise typer.Exit(1)


envs_app = typer.Typer(
    no_args_is_help=True, help="Worker environments for model backends (DeepLabCut, ...)."
)
app.add_typer(envs_app, name="envs")


def _envs():
    from skellyclicker.backends.envs import EnvManager

    return EnvManager()


def _print_env(st) -> None:
    line = f"{st.name:6} {st.state:10}"
    if st.framework_version:
        line += f" {st.framework} {st.framework_version}"
    if st.device:
        line += f" on {st.device.get('name', st.device.get('kind', '?'))}"
    if st.kind:
        line += f" ({st.kind}: {st.python})"
    typer.echo(line)
    if st.error:
        typer.echo(f"       {st.error}")
    for p in st.problems:
        typer.echo(f"       {p}")


def _env_call(fn) -> None:
    from skellyclicker.backends.envs import EnvError

    def progress(fraction: float | None, message: str) -> None:
        typer.echo(f"  {message}")

    try:
        st = fn(progress)
    except EnvError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    _print_env(st)
    if st.state not in ("ready", "outdated"):
        raise typer.Exit(1)


@envs_app.command("list")
def envs_list() -> None:
    """Show each backend's environment: state, framework version, device."""
    for st in _envs().statuses():
        _print_env(st)


@envs_app.command("install")
def envs_install(
    name: Annotated[str, typer.Argument(help="Backend: dlc.")],
    repair: Annotated[bool, typer.Option(help="Rebuild even if it is installed.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show uv's output.")] = False,
) -> None:
    """Build the backend's environment from its lockfile (in ~/.skellyclicker/envs) and check it."""
    envs = _envs()
    log_line = (lambda line: typer.echo(f"    {line}")) if verbose else (lambda line: None)
    _env_call(lambda p: envs.install(name, repair=repair, progress=p, log_line=log_line))


@envs_app.command("use")
def envs_use(
    name: Annotated[str, typer.Argument(help="Backend: dlc.")],
    python: Annotated[
        Path, typer.Argument(help="Its Python interpreter, or the environment's folder.")
    ],
) -> None:
    """Use an environment you already have (e.g. a working DeepLabCut conda env). Adds only
    SkellyClicker's worker packages to it; its framework, torch and numpy stay as they are."""
    envs = _envs()
    _env_call(lambda p: envs.use_existing(name, python, progress=p, log_line=lambda line: None))


@envs_app.command("check")
def envs_check(name: Annotated[str, typer.Argument(help="Backend: dlc.")]) -> None:
    """Run the environment's check again."""
    envs = _envs()
    _env_call(lambda p: envs.check(name, progress=p))


@envs_app.command("remove")
def envs_remove(name: Annotated[str, typer.Argument(help="Backend: dlc.")]) -> None:
    """Delete the managed environment, or forget an existing one (which is left as it is)."""
    from skellyclicker.backends.envs import EnvError

    try:
        _print_env(_envs().remove(name))
    except EnvError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None


@app.command()
def train(
    project: Annotated[Path, typer.Argument(help="The project folder.")],
    snapshot_id: Annotated[str, typer.Argument(help="Snapshot id (see dataset list).")],
    backend: Annotated[str, typer.Option(help="Backend: dlc.")] = "dlc",
    epochs: Annotated[int | None, typer.Option(help="Training epochs.")] = None,
    batch_size: Annotated[int | None, typer.Option(help="Images per step.")] = None,
    net_type: Annotated[str | None, typer.Option(help="Model, e.g. resnet_50.")] = None,
    device: Annotated[str | None, typer.Option(help="auto, cuda, mps or cpu.")] = None,
    save_epochs: Annotated[int | None, typer.Option(help="Checkpoint interval.")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Go ahead despite warnings.")] = False,
) -> None:
    """Train a model on a dataset snapshot (exported first if needed). Ctrl-C cancels."""
    import threading

    from skellyclicker_frames.reader import FrameReader

    from skellyclicker.backends.envs import EnvManager
    from skellyclicker.core.project import Project
    from skellyclicker.datasets.export import export_snapshot
    from skellyclicker.datasets.models import ExportOptions
    from skellyclicker.datasets.snapshot import load_snapshot
    from skellyclicker.runs import runner, store
    from skellyclicker.video.indexer import read_index

    options = {
        "epochs": epochs,
        "batch_size": batch_size,
        "net_type": net_type,
        "device": device,
        "save_epochs": save_epochs,
    }
    config = {k: v for k, v in options.items() if v is not None}
    envs = EnvManager()
    with Project.open(project.resolve(), session_label="train") as p:
        record, warnings = runner.plan_run(
            p, envs, snapshot_id=snapshot_id, backend=backend, config=config
        )
        for w in warnings:
            typer.echo(f"  [{w.severity}] {w.code}: {w.message}")
        try:
            runner.check_preflight(warnings, confirmed=yes)
        except runner.PreflightError as e:
            typer.echo(
                "error: " + str(e) if e.blocking else "warnings above: run again with --yes",
                err=True,
            )
            raise typer.Exit(1) from None
        record.warnings = list(warnings)
        runner.assign_run_id(p, record)
        store.save_record(p, record)
        typer.echo(f"run {record.run_id}: {store.run_dir(p, record.run_id)}")
        readers: dict[str, FrameReader] = {}

        def read(video_id: str, i: int):
            if video_id not in readers:
                v = p.video(video_id)
                readers[video_id] = FrameReader(v.path, read_index(p.index_path(video_id)).index)
            return readers[video_id].get(i)

        trainer = runner.trainer(backend, envs)
        cancel = threading.Event()
        evaluated: dict[str, float | None] = {}

        def fmt(v: float | None) -> str:
            return "NaN" if v is None else f"{v:.4g}"

        def publish(event: str, data: dict) -> None:
            if event == "run.metric":
                name, split, value = data["name"], data["split"], data["value"]
                if (name, split) == ("loss", "train"):
                    typer.echo(f"  epoch {data['step']}: train loss {fmt(value)}")
                elif split == "test" and name in ("rmse_px", "map", "loss"):
                    evaluated[name] = value
                    if len(evaluated) == 3:  # DLC logs the evaluation after the epoch's loss
                        typer.echo(
                            f"  epoch {data['step']} test: loss {fmt(evaluated['loss'])}, "
                            f"RMSE {fmt(evaluated['rmse_px'])} px, mAP {fmt(evaluated['map'])}"
                        )
                        evaluated.clear()
            elif event == "run.warning":
                typer.echo(f"  [{data['severity']}] {data['code']}: {data['message']}")
            elif event == "run.state":
                typer.echo(f"{data['state']}: {data['message']}")

        execution = runner.RunExecution(
            p,
            envs,
            record,
            publish=publish,
            export=lambda: export_snapshot(
                p, load_snapshot(p, snapshot_id), trainer.dataset_format, ExportOptions(), read
            ),
            job_progress=lambda f, m: None,
            job_log=lambda line: None,
            cancelled=cancel.is_set,
        )
        result: list = []
        thread = threading.Thread(target=lambda: result.append(execution.run()), daemon=True)
        thread.start()
        try:
            while thread.is_alive():
                thread.join(0.2)
        except KeyboardInterrupt:
            typer.echo("cancelling (stops at the end of the epoch)...", err=True)
            cancel.set()
            thread.join()
        for r in readers.values():
            r.close()
    done = execution.record
    if done.evaluation is not None:
        for split, ev in done.evaluation.splits.items():
            rmse = "-" if ev.rmse_px is None else f"{ev.rmse_px:.2f}"
            pck = ev.pck.get("5px")
            typer.echo(
                f"  {split}: {ev.images} images, RMSE {rmse} px"
                + ("" if pck is None else f", within 5 px: {pck:.0%}")
            )
    if done.error is not None:
        typer.echo(f"error: {done.error.code}: {done.error.message}", err=True)
        for line in done.error.log_tail[-10:]:
            typer.echo(f"    {line}", err=True)
    if done.state != "succeeded":
        raise typer.Exit(1)


runs_app = typer.Typer(no_args_is_help=True, help="Training runs.")
app.add_typer(runs_app, name="runs")


@runs_app.command("list")
def runs_list(project: Annotated[Path, typer.Argument(help="The project folder.")]) -> None:
    from skellyclicker.core.project import Project
    from skellyclicker.runs import store

    with Project.open(project.resolve(), session_label="runs list") as p:
        for r in store.list_runs(p, active=set()):
            test = r.evaluation.splits.get("test") if r.evaluation else None
            score = f" test RMSE {test.rmse_px:.2f} px" if test and test.rmse_px else ""
            typer.echo(f"{r.run_id}  {r.state:10} {r.backend:5} {r.name}{score}")


if __name__ == "__main__":
    app()
