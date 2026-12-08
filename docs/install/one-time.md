# One-time Usage (uvx)

If you want to try Spec Kit without installing it permanently, use `uvx` to run it in an isolated environment. uv caches this disposable environment for reuse; it does not install a persistent `specify` command on your PATH.

> [!NOTE]
> The commands below require **[uv](https://docs.astral.sh/uv/)**. If you see `command not found: uvx`, [install uv first](uv.md).

## Run Specify CLI

```bash
# Create a new project (latest from the fork's default branch)
uvx --from git+https://github.com/Axiweave/spec-kit.git specify init <PROJECT_NAME>

# Or pin a fork commit (replace <sha> with a commit SHA). The fork publishes
# no release tags. Tags such as v1.1.0 mirror upstream and hold upstream code.
uvx --from git+https://github.com/Axiweave/spec-kit.git@<sha> specify init <PROJECT_NAME>

# Initialize in the current directory
uvx --from git+https://github.com/Axiweave/spec-kit.git specify init . --integration copilot

# Or use the --here flag
uvx --from git+https://github.com/Axiweave/spec-kit.git specify init --here --integration copilot
```

## When to use persistent installation instead

If you plan to use Spec Kit regularly, a persistent installation is recommended:

- Tool stays installed and available in PATH
- A persistent tool environment that is separate from uv's disposable cache
- Better tool management with `uv tool list`, `uv tool upgrade`, `uv tool uninstall`

See the main [Installation Guide](../installation.md) for persistent installation instructions.
