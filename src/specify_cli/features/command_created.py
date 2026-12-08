"""The specify feature created command."""
from __future__ import annotations

import json
from datetime import datetime

import typer

from ..workspace import resolve_project
from .todo import report


def register(app: typer.Typer) -> None:
    @app.command("created")
    def created_feature(
        since: str = typer.Option(..., "--since", help="ISO 8601 time, for example a workflow run's created_at."),
    ) -> None:
        """Print the one feature whose spec.md changed at or after --since, as JSON. Change nothing."""
        try:
            start = datetime.fromisoformat(since).timestamp()
            workspace = resolve_project().workspace_root
            found = [
                feature["path"]
                for feature in report(workspace)["features"]
                if (spec := workspace / feature["path"] / "spec.md").is_file() and spec.stat().st_mtime >= start
            ]
        except (ValueError, OSError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from exc
        if len(found) != 1:
            names = f": {', '.join(found)}" if found else ""
            typer.echo(
                f"Error: expected one feature with a spec.md changed since {since}, found {len(found)}{names}.",
                err=True,
            )
            raise typer.Exit(1)
        typer.echo(json.dumps({"path": found[0]}))
