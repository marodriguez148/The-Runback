"""Typer entry point. A thin layer over `runback.core`."""

from pathlib import Path
from typing import Annotated

import typer

from runback.core.config import write_template

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback()
def main() -> None:
    """Points leaderboard for a start.gg tournament series."""
    # Keeps Typer in multi-command mode while `init` is the only command.


@app.command()
def init(
    path: Annotated[Path, typer.Option(help="Where to write the config.")] = Path("runback.toml"),
    force: Annotated[bool, typer.Option(help="Overwrite an existing file.")] = False,
) -> None:
    """Write a commented config template."""
    if path.exists() and not force:
        typer.echo(f"{path} already exists; pass --force to overwrite it.", err=True)
        raise typer.Exit(code=1)
    write_template(path)
    typer.echo(f"Wrote {path}. Edit it, then set STARTGG_TOKEN in your environment.")
