"""The ``specify integration use`` command."""
from __future__ import annotations


import typer

from ..terminal import console
from ..integration_state import installed_integration_keys as _installed_integration_keys
from ._commands import integration_app
from ._lifecycle import external_lifecycle, lifecycle_success
from .helpers import (
    read_integration_json,
    register_extensions_for_agent,
    register_presets_for_agent,
    _resync_manifest_after_registration,
    resolve_integration_options_or_exit,
    _set_default_integration_or_exit,
    snapshot_manifest_before_registration,
)


@integration_app.command("use")
@external_lifecycle("use")
def integration_use(
    key: str = typer.Argument(help="Installed integration key to make the default"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing shared infrastructure files, including customizations, while changing the default"),
):
    """Set the default integration without uninstalling other integrations."""
    from . import get_integration
    from .. import require_specify_project

    project_root = require_specify_project()
    current = read_integration_json(project_root)
    installed_keys = _installed_integration_keys(current)
    if key not in installed_keys:
        console.print(f"[red]Error:[/red] Integration '{key}' is not installed.")
        if installed_keys:
            console.print(f"[yellow]Installed integrations:[/yellow] {', '.join(installed_keys)}")
        else:
            console.print("Install one with: [cyan]specify integration install <key>[/cyan]")
        raise typer.Exit(1)

    integration = get_integration(key)
    if integration is None:
        console.print(f"[red]Error:[/red] Unknown integration '{key}'")
        raise typer.Exit(1)

    raw_options, parsed_options = resolve_integration_options_or_exit(integration, current, key, None)
    _set_default_integration_or_exit(
        project_root,
        current,
        key,
        integration,
        installed_keys,
        raw_options=raw_options,
        parsed_options=parsed_options,
        refresh_templates_force=force,
        refresh_hint=(
            "To overwrite customizations, re-run with "
            f"[cyan]specify integration use {key} --force[/cyan]."
        ),
    )
    manifest, unmodified_files = snapshot_manifest_before_registration(project_root, key)
    register_extensions_for_agent(
        project_root,
        key,
        continuing="The integration was selected, but installed extensions may need re-registration.",
    )
    register_presets_for_agent(
        project_root,
        key,
        continuing="The integration was selected, but installed presets may need re-registration.",
    )
    if manifest is not None:
        _resync_manifest_after_registration(
            manifest,
            key,
            unmodified_files=unmodified_files,
            continuing="The integration was selected, but its manifest hashes may be stale.",
        )
    lifecycle_success(f"[green]✓[/green] Default integration set to [bold]{key}[/bold].")
