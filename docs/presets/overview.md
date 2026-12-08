# Presets

Presets are stackable, priority-ordered customizations of Spec Kit templates,
commands, and scripts. Use them to enforce organizational standards, adapt a
Spec Kit process to your methodology, or change terminology without forking
core files. Extensions add capabilities; presets change how existing
capabilities work.

> [!IMPORTANT]
> Vet a third-party preset's source before installing it. Community catalogs
> are discovery channels, not security endorsements. Maintainers check catalog
> entries for completeness and format; they do not review, audit, endorse, or
> support community preset code.

## Quick start

Run preset commands inside a project initialized with `specify init`:

```bash
# Discover presets without installing them
specify preset search
specify preset info lean

# Install a bundled preset
specify preset add lean

# Inspect installed presets and template resolution
specify preset list
specify preset resolve spec-template

# Remove it and restore the surviving layers
specify preset remove lean
```

For a preset you have authored or vetted, install a local copy with
`specify preset add --dev ./my-preset`, or a pinned release archive with
`specify preset add --from <archive-url>`. Local installs copy the source;
they are not live links to the development directory. A community search
result does not itself permit installation by ID.

## How presets take effect

Templates define what gets produced, such as a specification or plan.
Commands contain the instructions your coding agent follows to produce it.
Scripts provide executable behavior and require the same scrutiny as other
code you install.

Each logical file name is resolved independently through these layers:

| Precedence | Layer |
| --- | --- |
| Highest | Project-local overrides in `.specify/templates/overrides/` |
| Next | Enabled presets, ordered by priority, then preset ID |
| Next | Enabled extension contributions, ordered by priority, then extension ID |
| Lowest | Spec Kit core defaults |

Lower priority numbers take precedence. Preset and extension priorities order
entries within their own layer; an extension cannot outrank the preset layer
by choosing a smaller number.

Templates and scripts use the current stack when Spec Kit needs them.
For project-local commands, Spec Kit writes composed content into the active integration's directory (#2948).
Preset installation and removal recompute affected commands from the active stack.
Installation and rescaffolding target only the active integration.
Removal can also restore surviving command or skill content in previously targeted inactive directories.
The generic integration does not register preset command or skill overrides.

Other installed integrations receive command files when they become the default.
`specify integration use <key>` or `switch <key>` selects the integration and rescaffolds enabled presets.
For these project-local commands, agents do not resolve the stack at each invocation.

**Global OMP exception:** shared launchers run `specify project command <name> --json` from the invoking repository.
Each invocation resolves that project's current preset and extension stack, workspace, and selected feature.
Preset updates, priority changes, disabling, and removal affect later invocations without rewriting existing shared launchers.

With no preset installed, the remaining project overrides, extension
contributions, and core defaults continue to apply.

## Stacking and composition

Install multiple vetted presets with different priorities:

```bash
specify preset add --dev ./team-base --priority 10
specify preset add --dev ./compliance --priority 5
specify preset set-priority compliance 3
```

If both presets provide `spec-template` with the default `replace` strategy,
`compliance` wins entirely. Files provided only by `team-base` still use that
preset. Equal priorities are resolved alphabetically by preset ID.

Presets can augment lower layers instead of replacing them:

| Strategy | Effect |
| --- | --- |
| `replace` | Use this layer entirely; ignore lower layers |
| `prepend` | Put this layer before the lower-priority content |
| `append` | Put this layer after the lower-priority content |
| `wrap` | Insert lower-priority content at a placeholder in this layer |

Templates and commands support all four strategies. Scripts support only
`replace` and `wrap`. Composition needs a lower `replace` base; a wrapper
must contain the appropriate placeholder. The API reference defines the
exact rules.

## Constitution lifecycle

Initialization seeds `.specify/memory/constitution.md` once from the resolved
`constitution-template`, preserving an existing constitution. Later
`/speckit.constitution` runs resolve the current composed template and use the
live constitution for project-specific values and amendments.

By default, installing, removing, enabling, disabling, or reprioritizing
presets does not rewrite the live constitution. The bundled
`constitution-sync` preset opts into guarded install-time materialization and
command-time propagation. While it is enabled, stack changes may refresh an
unchanged generated constitution, but authored or hand-edited constitutions
are protected. Installing the preset can also seed a missing constitution.

## FAQ

### How do I see which file is being used?

Use `specify preset resolve spec-template` for a template or
`specify preset resolve speckit.specify` for a command. Composed output can
have several contributing files rather than one final source path.
Use `specify artifact info <name> --json` for the full artifact stack,
including hidden layers.

### Is disabling the same as removing?

No. **Disabling** (`specify preset disable`) keeps the preset installed but excludes it from future template and script resolution.
For project-local commands, previously written files stay available until removal.
Re-enable the preset with `specify preset enable`.

**With global OMP commands**, disabling also excludes the preset from the next command resolution.
The command uses lower-priority content or reports that it is unavailable.
The shared launcher stays installed.

**Removing** (`specify preset remove`) deletes the preset's files and removes its registry entry.
For project-local commands, Spec Kit removes generated commands or restores surviving lower-priority content.

**With global OMP commands**, removal changes the project's runtime stack but preserves shared launchers.
Removing the project also leaves those launchers installed.
Use `specify integration uninstall omp --global` to remove the shared install.
Spec Kit preserves user-modified and unrelated command files.

### Who supports a preset?

Contact the preset's author through its repository. Community catalog
inclusion does not transfer maintenance or support responsibility to the
Spec Kit maintainers.

## See also

- [CLI reference](cli.md)
- [Developing presets](developing.md)
- [API reference](api.md)
- [Catalogs](catalogs.md)
- [Publishing presets](publishing.md)
- [Community presets](../community/presets.md)
- [Choosing customization building blocks](../how-to/customization.md)
