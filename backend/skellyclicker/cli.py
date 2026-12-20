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


if __name__ == "__main__":
    app()
