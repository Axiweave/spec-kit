"""The ``specify integration install`` command."""
from __future__ import annotations

import os

import typer
from rich.markup import escape

from ..terminal import console
from ..integration_runtime import (
    invoke_prefix_for_integration as _invoke_prefix_for_integration,
    invoke_separator_for_integration as _invoke_separator_for_integration,
    with_integration_setting as _with_integration_setting,
)
from ..integration_state import (
    dedupe_integration_keys as _dedupe_integration_keys,
    default_integration_key as _default_integration_key,
    installed_integration_keys as _installed_integration_keys,
    integration_settings as _integration_settings,
)
from ._commands import integration_app
from ._lifecycle import external_lifecycle, lifecycle_owns_rollback, lifecycle_success
from .helpers import _cli_error_detail, _cli_phase_label, _get_speckit_version, preflight_setup_or_exit, read_integration_json, _refresh_init_options_speckit_version, refuse_tracked_install_or_exit, _remove_integration_json, resolve_integration_options_or_exit, _resolve_script_type, update_init_options_for_integration, save_integration_json


@integration_app.command("install")
@external_lifecycle("install")
def integration_install(
    key: str = typer.Argument(help="Integration key to install (e.g. claude, copilot)"),
    script: str | None = typer.Option(None, "--script", help="Script type: sh, ps, or py (default: from init-options.json or platform default)"),
    force: bool = typer.Option(False, "--force", help="Allow multi-install when integrations are not declared safe"),
    integration_options: str | None = typer.Option(None, "--integration-options", help='Options for the integration (e.g. --integration-options="--commands-dir .myagent/cmds")'),
    global_install: bool = typer.Option(False, "--global", help="Install shared OMP commands without a project"),
    trust_integration: bool = typer.Option(False, "--trust-integration", help="Authorize executing a reviewed external integration package without prompting"),
):
    """Install an integration into an existing project."""
    from . import INTEGRATION_REGISTRY, get_integration
    from .manifest import IntegrationManifest
    from ..workspace import read_json
    from .. import require_specify_project, install_shared_infra_or_exit

    if global_install:
        from .omp.global_commands import run_global_command
        run_global_command(key, "install")
        return

    project_root = require_specify_project()
    integration = get_integration(key)
    if integration is None:
        console.print(f"[red]Error:[/red] Unknown integration '{key}'")
        available = ", ".join(sorted(INTEGRATION_REGISTRY.keys()))
        console.print(f"Available integrations: {available}")
        raise typer.Exit(1)

    current = read_integration_json(project_root)
    default_key = _default_integration_key(current)
    installed_keys = _installed_integration_keys(current)

    probe = IntegrationManifest(key, project_root)
    checkout_manifest = probe.checkout_manifest_path
    # Private mode: a checkout manifest without a files map (kept only for its exclusions)
    # means the project lists the integration, but this checkout lacks its files.
    # Global OMP commands and Hermes save an empty map, which still counts as installed.
    if key in installed_keys and probe.private and not (
        checkout_manifest.is_file() and "files" in read_json(checkout_manifest)
    ):
        from ..private_checkout import attach_integrations, plan_checkout_files, refuse_tracked
        version = _get_speckit_version()
        try:
            refuse_tracked(project_root, plan_checkout_files(
                lambda staged: attach_integrations(staged, [key], version=version), workspace=probe.metadata_root,
            ))
            attach_integrations(project_root, [key], version=version)
        except (ValueError, OSError) as exc:
            console.print(f"[red]Error:[/red] {_cli_error_detail(exc)}")
            raise typer.Exit(1)
        console.print(f"[green]✓[/green] Integration '{key}' installed in this checkout")
        return

    if key in installed_keys:
        console.print(f"[yellow]Integration '{key}' is already installed.[/yellow]")
        if default_key == key:
            console.print("It is already the default integration.")
        else:
            console.print(
                f"To make it the default integration, run "
                f"[cyan]specify integration use {key}[/cyan]."
            )
        console.print(
            f"To refresh its managed files or options, run "
            f"[cyan]specify integration upgrade {key}[/cyan]."
        )
        console.print("No files were changed.")
        raise typer.Exit(0)

    if installed_keys and not force:
        unsafe_keys = []
        for installed_key in installed_keys:
            installed_integration = get_integration(installed_key)
            if not installed_integration or not getattr(installed_integration, "multi_install_safe", False):
                unsafe_keys.append(installed_key)
        if unsafe_keys or not getattr(integration, "multi_install_safe", False):
            console.print(
                f"[red]Error:[/red] Installed integrations: {', '.join(installed_keys)}."
            )
            if default_key:
                console.print(f"Default integration: [cyan]{default_key}[/cyan].")
            console.print(
                "Installing multiple integrations is only automatic when all involved "
                "integrations are declared multi-install safe."
            )
            console.print(
                f"To replace the default integration, run "
                f"[cyan]specify integration switch {key}[/cyan]."
            )
            console.print(
                f"To install '{key}' alongside the existing integrations anyway, "
                "retry the same install command with [cyan]--force[/cyan]."
            )
            raise typer.Exit(1)

    selected_script = _resolve_script_type(project_root, script)

    # Build parsed options from --integration-options so the integration
    # can determine its effective invoke separator before shared infra
    # is installed.
    raw_options, parsed_options = resolve_integration_options_or_exit(
        integration, current, key, integration_options
    )
    refuse_tracked_install_or_exit(
        project_root, integration, script_type=selected_script,
        raw_options=raw_options, parsed_options=parsed_options,
    )
    preflight_setup_or_exit(
        integration, project_root, parsed_options, selected_script, "install"
    )

    # Ensure shared infrastructure is present (safe to run unconditionally;
    # install_shared_infra_for_project merges missing files without overwriting).
    infra_integration = integration
    infra_key = key
    infra_parsed = parsed_options
    if default_key:
        default_integration = get_integration(default_key)
        if default_integration is not None:
            infra_integration = default_integration
            infra_key = default_key
            _, infra_parsed = resolve_integration_options_or_exit(
                default_integration, current, default_key, None
            )
    install_shared_infra_or_exit(
        project_root,
        selected_script,
        invoke_separator=_invoke_separator_for_integration(
            infra_integration, current, infra_key, infra_parsed,
            project_root=project_root,
        ),
        invoke_prefix=_invoke_prefix_for_integration(
            infra_integration, infra_key, infra_parsed, project_root
        ),
    )
    if os.name != "nt":
        from .. import ensure_executable_scripts
        ensure_executable_scripts(project_root)

    manifest = IntegrationManifest(
        integration.key, project_root, version=_get_speckit_version()
    )

    from ..events import resolve_events
    events_map = resolve_events(
        integration.key,
        integration.config,
        project_root,
        parsed_options,
    )

    try:
        integration.setup(
            project_root, manifest,
            parsed_options=parsed_options,
            script_type=selected_script,
            raw_options=raw_options,
            events=events_map,
        )
        manifest.save()
        new_installed = _dedupe_integration_keys([*installed_keys, integration.key])
        new_default = default_key or integration.key
        settings = _with_integration_setting(
            current,
            integration.key,
            integration,
            script_type=selected_script,
            raw_options=raw_options,
            parsed_options=parsed_options,
            project_root=project_root,
        )
        save_integration_json(project_root, new_default, new_installed, settings)
        if new_default == integration.key:
            update_init_options_for_integration(
                project_root,
                integration,
                script_type=selected_script,
                parsed_options=parsed_options,
            )
        else:
            _refresh_init_options_speckit_version(project_root)

    except Exception as exc:
        if not lifecycle_owns_rollback():
            try:
                integration.teardown(project_root, manifest, force=True)
            except Exception as rollback_err:
                # Suppress so the original setup error remains the primary failure
                from .. import print_cli_warning
                print_cli_warning(
                    "rollback",
                    "integration",
                    key,
                    rollback_err,
                    continuing="The original install failure is still the primary error.",
                )
            if installed_keys:
                save_integration_json(
                    project_root, default_key, installed_keys, _integration_settings(current)
                )
            else:
                _remove_integration_json(project_root)
        console.print(
            f"[red]Error:[/red] Failed to {_cli_phase_label('install', 'integration', key)}: "
            f"{_cli_error_detail(exc)}"
        )
        raise typer.Exit(1)

    name = (integration.config or {}).get("name", key)
    lifecycle_success(f"\n[green]✓[/green] Integration '{escape(str(name))}' installed successfully")
    if default_key:
        console.print(f"[dim]Default integration remains:[/dim] [cyan]{default_key}[/cyan]")
