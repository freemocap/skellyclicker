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


if __name__ == "__main__":
    app()
