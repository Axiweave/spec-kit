"""Tests for the ``specify init`` command adapter.

`command_init.py` interpolated the project name, `--integration`/`--script`
values and paths straight into Rich markup f-strings. A name containing a
tag-shaped bracket run was therefore consumed as markup:

* ``specify init "proj [v2]"`` succeeded and created the directory, but the
  Next Steps panel printed ``cd proj`` -- a command that fails when pasted.
* ``specify init "app[/red]x"`` created the directory and then died with
  ``MarkupError``, so the user saw a traceback for a project that had in fact
  been scaffolded.

Every sibling CLI module (extensions, presets, workflows, integrations) already
escapes user-controlled display values; init.py was the outlier.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from specify_cli import AGENT_CONFIG, _locate_bundled_workflow, app
from specify_cli.command_init import _shell_quote_arg
from specify_cli.workspace import resolve_project

from tests.conftest import requires_bash
from tests.specify_cli.integrations._helpers import _symlink_or_skip, _tree

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture(autouse=True)
def isolated_init_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    """Keep setup defaults, machine records, and Git identity outside real user files."""
    # Outside tmp_path, which several tests initialize with --here.
    home = tmp_path_factory.mktemp("home")
    for variable, directory in {
        "HOME": home,
        "USERPROFILE": home,
        "XDG_CACHE_HOME": home / ".cache",
        "XDG_CONFIG_HOME": home / ".config",
        "XDG_DATA_HOME": home / ".local" / "share",
        "APPDATA": home / "AppData" / "Roaming",
        "LOCALAPPDATA": home / "AppData" / "Local",
    }.items():
        monkeypatch.setenv(variable, str(directory))
    for variable in (
        "SPECKIT_INTEGRATION_DEFAULT",
        "OMP_PROFILE",
        "PI_PROFILE",
        "PI_CONFIG_DIR",
        "PI_CODING_AGENT_DIR",
    ):
        monkeypatch.delenv(variable, raising=False)
    for variable in tuple(os.environ):
        if variable.startswith("GIT_"):
            monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Workspace Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "workspace@example.invalid")
    monkeypatch.setenv("COLUMNS", "240")
    return home


def test_init_tests_use_a_temporary_home(isolated_init_home):
    assert Path.home() == isolated_init_home


def test_command_init_importable():
    mod = importlib.import_module("specify_cli.command_init")
    assert hasattr(mod, "register")
    assert callable(mod.register)


def test_transitional_commands_package_removed():
    import specify_cli

    package_root = Path(specify_cli.__file__).parent
    assert not (package_root / "commands" / "__init__.py").exists()
    assert not (package_root / "commands" / "init.py").exists()


def test_init_command_registered():
    callback_names = [
        cmd.callback.__name__ for cmd in app.registered_commands if cmd.callback
    ]
    assert callback_names == ["init", "check", "version", "mcp"]




def _strip(text: str) -> str:
    return _ANSI.sub("", text or "")


def _init(
    tmp_path: Path,
    name: str,
    *options: str,
    integration: str | None = "generic",
    interactive: bool = False,
):
    """Run offline init with optional defaults and interactive choice input."""
    integration_options = []
    if integration is not None:
        integration_options = ["--integration", integration]
        if integration == "generic":
            integration_options += [
                "--integration-options", "--commands-dir .agent/commands"
            ]
    previous = os.getcwd()
    os.chdir(tmp_path)
    try:
        return CliRunner().invoke(
            app,
            [
                "init",
                name,
                *integration_options,
                "--ignore-agent-tools",
                "--offline",
                *([] if interactive else ["--non-interactive"]),
                *options,
            ],
            catch_exceptions=True,
        )
    finally:
        os.chdir(previous)


@pytest.mark.parametrize("numbering", ["timestamp", "sequential", None])
def test_reinit_preserves_feature_numbering(tmp_path: Path, monkeypatch, numbering):
    result = _init(tmp_path, "proj")
    assert result.exit_code == 0, _strip(result.stdout)
    project = tmp_path / "proj"
    options_path = project / ".specify" / "init-options.json"
    options = json.loads(options_path.read_text(encoding="utf-8"))
    assert options["feature_numbering"] == "sequential"
    if numbering is None:
        options.pop("feature_numbering")
    else:
        options["feature_numbering"] = numbering
    options["custom_setting"] = "keep me"
    options_path.write_text(json.dumps(options), encoding="utf-8")

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, [
        "init", "--here", "--force", "--integration", "generic",
        "--integration-options", "--commands-dir .agent/commands",
        "--script", "sh", "--non-interactive", "--ignore-agent-tools", "--offline",
    ])
    assert result.exit_code == 0, _strip(result.stdout)
    updated = json.loads(options_path.read_text(encoding="utf-8"))
    assert updated["feature_numbering"] == (numbering or "sequential")
    assert updated["custom_setting"] == "keep me"
    assert updated["here"] is True


@pytest.mark.parametrize("selected", ["claude", "codex", "gemini"])
def test_reinit_keeps_other_installed_integrations(tmp_path, monkeypatch, selected):
    """The upgrade-guide fallback must keep the other installed integrations."""
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    args = ["--script", "sh", "--ignore-agent-tools", "--non-interactive"]
    result = runner.invoke(app, ["init", "project", "--integration", "claude", *args])
    assert result.exit_code == 0, result.output
    project = tmp_path / "project"
    monkeypatch.chdir(project)
    result = runner.invoke(app, ["integration", "install", "codex", "--script", "ps"])
    assert result.exit_code == 0, result.output
    state_path = project / ".specify/integration.json"
    before_state = json.loads(state_path.read_text(encoding="utf-8"))
    retained = "claude" if selected == "codex" else "codex"
    manifest_path = project / f".specify/integrations/{retained}.manifest.json"
    before = {manifest_path: manifest_path.read_bytes()}
    for relative in json.loads(before[manifest_path])["files"]:
        path = project / relative
        before[path] = path.read_bytes()

    result = runner.invoke(app, ["init", "--here", "--force", "--integration", selected, *args])

    assert result.exit_code == 0, result.output
    state = json.loads(state_path.read_text(encoding="utf-8"))
    expected = ["claude", "codex"] + (["gemini"] if selected == "gemini" else [])
    assert state["installed_integrations"] == expected
    assert state["default_integration"] == selected
    assert state["integration_settings"][retained] == before_state["integration_settings"][retained]
    assert all(path.read_bytes() == content for path, content in before.items())
    result = runner.invoke(app, ["integration", "status", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["installed_integrations"] == expected
    result = runner.invoke(app, ["integration", "upgrade", retained])
    assert result.exit_code == 0, result.output


def test_reinit_stores_only_the_options_passed_to_it(tmp_path, monkeypatch):
    """Re-init replaces the selected integration's options and keeps the others'."""
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    args = ["--script", "sh", "--ignore-agent-tools", "--non-interactive"]
    result = runner.invoke(app, ["init", "fresh", "--integration", "claude", *args])
    assert result.exit_code == 0, result.output
    fresh = json.loads((tmp_path / "fresh/.specify/integration.json").read_text(encoding="utf-8"))
    result = runner.invoke(app, [
        "init", "project", "--integration", "claude",
        "--integration-options=--no-model-invocation", *args,
    ])
    assert result.exit_code == 0, result.output
    project = tmp_path / "project"
    monkeypatch.chdir(project)
    result = runner.invoke(app, [
        "integration", "install", "codex", "--script", "ps", "--integration-options=--skills",
    ])
    assert result.exit_code == 0, result.output
    state_path = project / ".specify/integration.json"
    before = json.loads(state_path.read_text(encoding="utf-8"))
    assert before["integration_settings"]["claude"]["parsed_options"] == {"no_model_invocation": True}

    result = runner.invoke(app, ["init", "--here", "--force", "--integration", "claude", *args])

    assert result.exit_code == 0, result.output
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["integration_settings"]["claude"] == fresh["integration_settings"]["claude"]
    assert state["integration_settings"]["codex"] == before["integration_settings"]["codex"]


@pytest.mark.parametrize("name", ["proj [v2]", "my[bold]app"])
def test_next_steps_cd_shows_the_real_project_name(tmp_path: Path, name: str):
    """The `cd` line must name the directory that was actually created."""
    result = _init(tmp_path, name)
    assert result.exit_code == 0, _strip(result.stdout)
    assert (tmp_path / name).is_dir()

    out = _strip(result.stdout)
    cd_lines = [line for line in out.splitlines() if "cd " in line]
    assert cd_lines, out
    assert f"cd {_shell_quote_arg(name)}" in " ".join(cd_lines), cd_lines


def test_closing_tag_in_project_name_does_not_crash(tmp_path: Path):
    """A name forming a closing tag raised MarkupError *after* the project had
    been created, so init reported failure for work it had completed."""
    name = "app[/red]x"
    result = _init(tmp_path, name)

    assert result.exception is None or not isinstance(
        result.exception, Exception
    ) or "MarkupError" not in type(result.exception).__name__, (
        f"unexpected {type(result.exception).__name__}: {result.exception}"
    )
    assert result.exit_code == 0, _strip(result.stdout)
    assert (tmp_path / name).is_dir()
    assert f"cd {_shell_quote_arg(name)}" in _strip(result.stdout)


def test_invalid_integration_value_is_rendered_literally(tmp_path: Path):
    """An invalid `--integration` value is echoed back; it must not be parsed as
    markup (nor raise) when it contains a bracket run."""
    previous = os.getcwd()
    os.chdir(tmp_path)
    try:
        result = CliRunner().invoke(
            app,
            ["init", "proj", "--integration", "nope[/red]", "--ignore-agent-tools"],
            catch_exceptions=True,
        )
    finally:
        os.chdir(previous)

    assert result.exit_code != 0
    assert "nope[/red]" in _strip(result.stdout)


def _fail_shared_infra(monkeypatch, unowned: str | None = None, probe=None):
    """Make the shared-infrastructure step fail part-way, as a full disk would.

    ``install_shared_infra_or_exit`` turns the ``OSError`` into
    ``typer.Exit(1)``, which is how init sees a real shared-infra failure.
    ``unowned`` names a project-root file written outside any journalled
    scope, standing in for a concurrent write the rollback must preserve.
    ``probe`` is called with the project path init passed to the installer.
    """
    import specify_cli

    def partial_install(project_path, *args, **kwargs):
        if probe is not None:
            probe(Path(project_path))
        scripts = Path(project_path) / ".specify" / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        (scripts / "partial.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        if unowned:
            (Path(project_path) / unowned).write_text("unowned\n", encoding="utf-8")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(specify_cli, "install_shared_infra_for_project", partial_install)


def test_shared_infra_failure_removes_new_project_dir(tmp_path: Path, monkeypatch):
    """A failed init into a new directory removes it, so a retry can succeed.

    The shared-infrastructure failure arrives as ``typer.Exit(1)``. It used to
    be re-raised before the cleanup ran, leaving a half-initialized project
    that made the retry fail with "Directory already exists".
    """
    # Scope only the failing installer, so the retry keeps the home and
    # environment isolation fixtures.
    with monkeypatch.context() as failing:
        _fail_shared_infra(failing)
        result = _init(tmp_path, "proj")

    assert result.exit_code == 1, _strip(result.stdout)
    assert "Failed to install shared infrastructure" in _strip(result.stdout)
    assert not (tmp_path / "proj").exists()

    retry = _init(tmp_path, "proj")
    assert retry.exit_code == 0, _strip(retry.stdout)
    assert (tmp_path / "proj" / ".specify").is_dir()


def test_shared_infra_failure_leaves_noncanonical_target_to_lifecycle(
    tmp_path: Path, monkeypatch
):
    """Lifecycle rollback, not init's cleanup, owns a noncanonical new target.

    The lifecycle records ``anchor/../proj`` as spelled while init works with
    the resolved path. The lookup must still match, so init leaves the
    directory to journal rollback, which preserves files it does not own
    instead of deleting the whole target.
    """
    from specify_cli.integrations import installer
    from specify_cli.integrations._lifecycle import initial_directory_state

    (tmp_path / "anchor").mkdir()
    monkeypatch.setattr(installer, "read_records", lambda root: {"generic": {}})
    monkeypatch.setattr(installer, "load_installed_integrations", lambda root: None)
    lookups: dict[str, object] = {}

    def probe(project_path: Path) -> None:
        # The deletion guard also checks lifecycle_owns_rollback(), so assert
        # the lookup itself: it must match the resolved target init uses and
        # still reject an unrelated directory.
        lookups["target"] = project_path
        lookups["resolved"] = initial_directory_state(project_path)
        lookups["unrelated"] = initial_directory_state(tmp_path / "anchor")

    _fail_shared_infra(monkeypatch, unowned="concurrent.txt", probe=probe)

    result = _init(tmp_path, str(Path("anchor") / ".." / "proj"))

    assert result.exit_code == 1, _strip(result.stdout)
    project = tmp_path / "proj"
    assert lookups["target"] == project.resolve()
    assert lookups["resolved"] == (False, [])
    assert lookups["unrelated"] is None
    assert (project / "concurrent.txt").read_text(encoding="utf-8") == "unowned\n"


def test_shared_infra_failure_keeps_existing_project_dir(tmp_path: Path, monkeypatch):
    """A failed init never deletes a directory that existed before it ran."""
    existing = tmp_path / "proj"
    existing.mkdir()
    keep = existing / "notes.txt"
    keep.write_text("user data\n", encoding="utf-8")
    _fail_shared_infra(monkeypatch)

    previous = os.getcwd()
    os.chdir(tmp_path)
    try:
        result = CliRunner().invoke(
            app,
            [
                "init", "proj", "--force",
                "--integration", "generic",
                "--integration-options", "--commands-dir .agent/commands",
                "--ignore-agent-tools", "--offline",
            ],
            catch_exceptions=True,
        )
    finally:
        os.chdir(previous)

    assert result.exit_code == 1, _strip(result.stdout)
    assert keep.read_text(encoding="utf-8") == "user data\n"


def _cd_argument(stdout: str) -> str:
    """Return the argument of the printed `cd` command, verbatim.

    The line is rendered inside a Rich panel, so the trailing box-drawing
    border and its padding are stripped before the argument is compared.
    """
    marker = "Go to the project folder: cd "
    for line in _strip(stdout).splitlines():
        if marker in line:
            return line.split(marker, 1)[1].rstrip().rstrip("│").rstrip()
    raise AssertionError(f"no cd line in output:\n{stdout}")


@pytest.mark.parametrize("name", ["proj v2", "my project"])
def test_cd_line_quotes_a_name_containing_whitespace(tmp_path: Path, name: str):
    """Rich-escaping alone left `cd proj v2`, which every shell reads as two
    arguments, so the copy-pasted command did not enter the directory."""
    result = _init(tmp_path, name)
    assert result.exit_code == 0, _strip(result.stdout)
    assert (tmp_path / name).is_dir()

    printed = _cd_argument(result.stdout)
    assert printed != name, "a whitespace-bearing name must be quoted"
    assert name in printed, printed
    assert printed == _shell_quote_arg(name)


def test_ordinary_name_is_not_quoted(tmp_path: Path):
    """The common case must stay byte-identical: no gratuitous quoting."""
    result = _init(tmp_path, "my-project")
    assert result.exit_code == 0, _strip(result.stdout)
    assert _cd_argument(result.stdout) == "my-project"


@requires_bash
@pytest.mark.parametrize("name", ["proj v2", "proj [v2]", "my-project"])
def test_printed_cd_command_actually_changes_directory(tmp_path: Path, name: str):
    """Execute the printed command rather than only inspecting it.

    This is the assertion the string comparisons cannot make: the rendered
    `cd <arg>` is fed to a real shell and must land in the created directory.
    """
    result = _init(tmp_path, name)
    assert result.exit_code == 0, _strip(result.stdout)
    target = tmp_path / name
    assert target.is_dir()

    printed = _cd_argument(result.stdout)
    proc = subprocess.run(
        ["bash", "-c", f"cd {printed} && pwd"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"cd {printed!r} failed: {proc.stderr}"
    assert Path(proc.stdout.strip()).name == name, proc.stdout


def test_shell_quote_arg_is_host_appropriate():
    """The helper follows `_version._render_argv`: list2cmdline on Windows,
    shlex.quote elsewhere. Names needing no quoting round-trip unchanged."""
    assert _shell_quote_arg("my-project") == "my-project"
    quoted = _shell_quote_arg("my project")
    assert quoted != "my project"
    if os.name == "nt":
        assert quoted == '"my project"'
    else:
        assert quoted == "'my project'"


def test_external_init_separates_same_name_projects(
    tmp_path: Path, isolated_init_home: Path
):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()

    first = _init(left, "same-name", "--storage", "external")
    assert first.exit_code == 0, _strip(first.output)
    first_project = resolve_project(left / "same-name")
    constitution = first_project.workspace_root / ".specify/memory/constitution.md"
    constitution.write_text("First project's constitution\n", encoding="utf-8")

    second = _init(right, "same-name", "--storage", "external")
    assert second.exit_code == 0, _strip(second.output)
    second_project = resolve_project(right / "same-name")

    assert first_project.project_id != second_project.project_id
    assert first_project.workspace_root != second_project.workspace_root
    storage_root = (isolated_init_home / "speckit-specs").resolve()
    assert first_project.workspace_root.parent == storage_root
    assert second_project.workspace_root.parent == storage_root
    assert first_project.repository_root == (left / "same-name").resolve()
    assert second_project.repository_root == (right / "same-name").resolve()
    assert constitution.read_text(encoding="utf-8") == "First project's constitution\n"
    assert resolve_project(left / "same-name") == first_project


@pytest.mark.parametrize("storage_options", [(), ("--storage", "external")], ids=["implicit", "explicit"])
def test_external_init_uses_exact_workspace_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, storage_options: tuple[str, ...]
):
    def refuse_network(*args, **kwargs):
        raise OSError("The network is unavailable.")

    monkeypatch.setattr(socket.socket, "connect", refuse_network)
    monkeypatch.setattr(socket, "create_connection", refuse_network)
    workspace = tmp_path / "external work" / "chosen"
    result = _init(
        tmp_path, "project", *storage_options, "--workspace", str(workspace), "--script", "py"
    )
    assert result.exit_code == 0, _strip(result.output)
    repository = tmp_path / "project"
    project = resolve_project(repository)
    assert project.repository_root == repository.resolve()
    assert project.workspace_root == workspace.resolve()
    assert project.storage == "external"
    assert project.feature_dir is None
    assert str(workspace) in _strip(result.output)

    locator = json.loads((repository / ".specify/project.json").read_text(encoding="utf-8"))
    assert locator == {
        "schema_version": 1,
        "project_id": project.project_id,
        "storage": "external",
    }
    identity = json.loads((workspace / ".specify/workspace.json").read_text(encoding="utf-8"))
    assert identity["project_id"] == project.project_id
    assert not (workspace / ".specify/project.json").exists()
    assert {path.name for path in (repository / ".specify").iterdir()} == {"checkout.json", "project.json", "memory"}
    assert (repository / ".specify/memory").resolve() == (workspace / ".specify/memory").resolve()
    assert {path.name for path in repository.iterdir()} <= {".specify", ".agent", ".gitignore", "specs"}
    assert (repository / "specs").resolve() == (workspace / "specs").resolve()
    for command in ("specify", "plan", "tasks"):
        assert (repository / ".agent/commands" / f"speckit.{command}.md").is_file()
    for relative in (
        ".specify/memory/constitution.md",
        ".specify/templates/spec-template.md",
        ".specify/templates/plan-template.md",
        ".specify/templates/tasks-template.md",
        ".specify/scripts/python/create_new_feature.py",
        ".specify/scripts/python/setup_plan.py",
        ".specify/scripts/python/setup_tasks.py",
        ".specify/workflows/speckit/workflow.yml",
    ):
        assert (workspace / relative).is_file(), relative
    options = json.loads((workspace / ".specify/init-options.json").read_text(encoding="utf-8"))
    assert options["integration"] == "generic"
    assert options["script"] == "py"
    assert options["command_scope"] == "project"


def test_init_explicit_local_keeps_assets_in_repository(
    tmp_path: Path, isolated_init_home: Path
):
    result = _init(tmp_path, "local-project", "--storage", "local", "--script", "py")
    assert result.exit_code == 0, _strip(result.output)
    repository = tmp_path / "local-project"
    project = resolve_project(repository)
    assert project.storage == "local"
    assert project.workspace_root == project.repository_root == repository.resolve()
    assert (repository / ".specify/memory/constitution.md").is_file()
    assert (repository / ".specify/templates/spec-template.md").is_file()
    assert (repository / ".specify/scripts/python/create_new_feature.py").is_file()
    assert (repository / ".agent/commands/speckit.specify.md").is_file()
    assert not (repository / ".specify/project.json").exists()
    assert not (isolated_init_home / "speckit-specs").exists()
    assert not (repository / ".specify/checkout.json").exists()


_TEAM_FILES = (
    ".gitignore", ".claude/settings.json", ".vscode/settings.json", "CLAUDE.md", "AGENTS.md",
    ".github/copilot-instructions.md",
)


def _git(directory: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=directory, check=True, capture_output=True, text=True).stdout


def _team_repository(path: Path, *extra: str) -> dict[Path, bytes]:
    """A committed team repository that tracks agent settings files. Return the tracked bytes."""
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    for relative in (*_TEAM_FILES, *extra):
        (path / relative).parent.mkdir(parents=True, exist_ok=True)
        (path / relative).write_text("{}\n" if relative.endswith(".json") else "team\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "team")
    return {p: p.read_bytes() for p in path.rglob("*") if p.is_file() and ".git" not in p.parts}


def _private_init(tmp_path: Path, name: str, key: str, *extra: str):
    return _init(
        tmp_path, name, "--force", "--storage", "external", "--workspace", str(tmp_path / "ws"),
        "--private", "--script", "sh", *extra, integration=key,
    )


@pytest.mark.parametrize("key", sorted(AGENT_CONFIG))
def test_private_init_leaves_git_status_clean_and_tracked_bytes_unchanged(tmp_path: Path, key: str):
    repository = tmp_path / "team"
    tracked = _team_repository(repository)
    result = _private_init(tmp_path, "team", key)
    assert result.exit_code == 0, _strip(result.output)
    assert _git(repository, "status", "--porcelain", "--untracked-files=all") == ""
    assert {path: path.read_bytes() for path in tracked} == tracked
    project = resolve_project(repository)
    assert project.workspace_root == (tmp_path / "ws").resolve()
    assert json.loads((tmp_path / "ws/.specify/workspace.json").read_text())["private"] is True


def test_private_init_without_gitignore_creates_none(tmp_path: Path):
    repository = tmp_path / "team"
    repository.mkdir()
    _git(repository, "init", "-q")
    _git(repository, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "--allow-empty", "-m", "i")
    result = _private_init(tmp_path, "team", "claude")
    assert result.exit_code == 0, _strip(result.output)
    assert not (repository / ".gitignore").exists()
    assert _git(repository, "status", "--porcelain", "--untracked-files=all") == ""


def test_private_init_refuses_tracked_required_target_before_any_write(tmp_path: Path, isolated_init_home: Path):
    repository = tmp_path / "team"
    tracked = _team_repository(repository, ".claude/skills/speckit-plan/SKILL.md")
    home_before = sorted(isolated_init_home.rglob("*"))
    result = _private_init(tmp_path, "team", "claude")
    assert result.exit_code == 1
    assert "tracked file .claude/skills/speckit-plan/SKILL.md" in _strip(result.output).replace("\n", "")
    assert not (tmp_path / "ws").exists()
    assert sorted(isolated_init_home.rglob("*")) == home_before
    assert {p: p.read_bytes() for p in repository.rglob("*") if p.is_file() and ".git" not in p.parts} == tracked


def test_private_requires_external_storage(tmp_path: Path):
    _team_repository(tmp_path / "team")
    result = _init(tmp_path, "team", "--force", "--storage", "local", "--private", "--script", "sh")
    assert result.exit_code == 1
    assert "--private requires --storage external." in _strip(result.output)


def test_private_rejects_existing_shared_workspace(tmp_path: Path):
    _team_repository(tmp_path / "team")
    first = _init(tmp_path, "team", "--force", "--workspace", str(tmp_path / "ws"), "--script", "sh")
    assert first.exit_code == 0, _strip(first.output)
    result = _private_init(tmp_path, "team", "generic")
    assert result.exit_code == 1
    assert "Private mode is chosen when the workspace is created" in _strip(result.output)


def test_private_reinit_of_private_workspace_succeeds_and_stays_hidden(tmp_path: Path):
    repository = tmp_path / "team"
    tracked = _team_repository(repository)
    first = _private_init(tmp_path, "team", "claude")
    assert first.exit_code == 0, _strip(first.output)
    result = _private_init(tmp_path, "team", "claude")
    assert result.exit_code == 0, _strip(result.output)
    assert _git(repository, "status", "--porcelain", "--untracked-files=all") == ""
    assert {path: path.read_bytes() for path in tracked} == tracked
    assert json.loads((tmp_path / "ws/.specify/workspace.json").read_text())["private"] is True


@pytest.mark.parametrize("existing", [None, b"node_modules/\r\n"], ids=["absent", "present"])
def test_failed_external_init_restores_code_repository_gitignore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bytes | None,
):
    repository = tmp_path / "project"
    repository.mkdir()
    gitignore = repository / ".gitignore"
    if existing is not None:
        gitignore.write_bytes(existing)
    real_run = subprocess.run

    def fail_commit(args, **kwargs):
        if "commit" in args:
            return subprocess.CompletedProcess(args, 1, "", "commit-hook refused")
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fail_commit)
    result = _init(repository, ".", "--force", "--workspace", str(tmp_path / "workspace"))
    assert result.exit_code == 1
    assert (gitignore.read_bytes() if gitignore.exists() else None) == existing



def test_private_init_outside_git_writes_no_ignore_files(tmp_path: Path):
    (tmp_path / "plain").mkdir()
    result = _private_init(tmp_path, "plain", "claude")
    assert result.exit_code == 0, _strip(result.output)
    assert not (tmp_path / "plain/.gitignore").exists()
    assert resolve_project(tmp_path / "plain").workspace_root == (tmp_path / "ws").resolve()


@pytest.mark.parametrize("occupied", ["file", "unrelated-directory", "foreign-workspace"])
@pytest.mark.parametrize(
    "no_workspace_git", [(), ("--no-workspace-git",)], ids=["default", "opt-out"]
)
def test_external_init_preserves_occupied_workspace(
    tmp_path: Path, occupied: str, no_workspace_git: tuple,
):
    workspace = tmp_path / "claimed-workspace"
    if occupied == "file":
        workspace.write_bytes(b"Unrelated file\n")
        before = workspace.read_bytes()
    else:
        workspace.mkdir()
        (workspace / "notes.txt").write_bytes(b"Unrelated notes\n")
        if occupied == "foreign-workspace":
            (workspace / ".specify").mkdir()
            (workspace / ".specify/workspace.json").write_text(
                json.dumps({
                    "schema_version": 1,
                    "project_id": "550e8400-e29b-41d4-a716-446655440000",
                }),
                encoding="utf-8",
            )
        before = {
            path.relative_to(workspace): path.read_bytes() if path.is_file() else None
            for path in workspace.rglob("*")
        }
    repository = tmp_path / "project"
    repository.mkdir()
    (repository / "source.txt").write_bytes(b"Existing project source\n")

    result = _init(repository, ".", "--force", "--workspace", str(workspace), *no_workspace_git)

    assert result.exit_code != 0
    assert workspace.name in _strip(result.output)
    assert {path.name for path in repository.iterdir()} == {"source.txt"}
    assert (repository / "source.txt").read_bytes() == b"Existing project source\n"
    if occupied == "file":
        assert workspace.read_bytes() == before
    else:
        assert {
            path.relative_to(workspace): path.read_bytes() if path.is_file() else None
            for path in workspace.rglob("*")
        } == before


def test_external_init_rejects_unavailable_storage_without_local_fallback(tmp_path: Path):
    blocked_root = tmp_path / "blocked-root"
    blocked_root.write_bytes(b"This file cannot contain a workspace.\n")
    workspace = blocked_root / "unavailable-workspace"
    result = _init(tmp_path, "project", "--workspace", str(workspace))

    assert result.exit_code != 0
    assert workspace.name in _strip(result.output)
    assert blocked_root.read_bytes() == b"This file cannot contain a workspace.\n"
    assert not (tmp_path / "project").exists()


def test_init_rejects_local_storage_with_workspace_before_changes(tmp_path: Path):
    local = _init(tmp_path, "local-project", "--storage", "local")
    assert local.exit_code == 0, _strip(local.output)
    repository = tmp_path / "local-project"
    before = {
        path.relative_to(repository): path.read_bytes() if path.is_file() else None
        for path in repository.rglob("*")
    }
    workspace = tmp_path / "conflicting-workspace"
    result = _init(
        repository, ".", "--force", "--storage", "local", "--workspace", str(workspace)
    )

    assert result.exit_code != 0
    assert "--storage" in _strip(result.output)
    assert "--workspace" in _strip(result.output)
    assert not workspace.exists()
    assert {
        path.relative_to(repository): path.read_bytes() if path.is_file() else None
        for path in repository.rglob("*")
    } == before


@pytest.mark.parametrize(("option", "advice"), [
    ("--storage", "This project uses external storage. Use specify project move --to-local to change storage."),
    ("--workspace", "--workspace cannot replace an existing project workspace. Use specify project link PATH to relink it."),
])
def test_init_refusal_on_external_project_names_a_command_for_its_state(tmp_path: Path, option: str, advice: str):
    workspace = tmp_path / "workspace"
    created = _init(tmp_path, "project", "--workspace", str(workspace), "--no-workspace-git")
    assert created.exit_code == 0, _strip(created.output)
    repository = tmp_path / "project"
    before = _tree(repository), _tree(workspace)
    value = "local" if option == "--storage" else str(tmp_path / "other-workspace")

    result = _init(repository, ".", "--force", option, value)

    assert result.exit_code == 1
    assert advice in " ".join(_strip(result.output).split())
    assert (_tree(repository), _tree(workspace)) == before
    assert not (tmp_path / "other-workspace").exists()


def test_init_refusal_on_local_project_names_move_with_a_workspace(tmp_path: Path):
    assert _init(tmp_path, "project", "--storage", "local").exit_code == 0
    repository, workspace = tmp_path / "project", tmp_path / "workspace"
    before = _tree(repository)

    result = _init(repository, ".", "--force", "--workspace", str(workspace))

    assert result.exit_code == 1
    assert "Use specify project move WORKSPACE instead of init." in " ".join(_strip(result.output).split())
    assert _tree(repository) == before
    assert not workspace.exists()


def test_external_init_canonicalizes_explicit_workspace_ancestor(tmp_path: Path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    result = _init(tmp_path, "project", "--workspace", str(alias / "workspace"))
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    assert project.workspace_root == real / "workspace"
    assert (real / "workspace/.specify/workspace.json").is_file()
    assert {p.name for p in (tmp_path / "project/.specify").iterdir()} == {"checkout.json", "project.json", "memory"}


@pytest.fixture
def saved_init_defaults(isolated_init_home: Path):
    config_home = Path(os.environ["APPDATA"] if os.name == "nt" else os.environ["XDG_CONFIG_HOME"])
    config = config_home / "specify/config.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps({
            "storage_root": "~/saved-workspaces",
            "feature_numbering": "timestamp",
            "feature_selection": "automatic",
            "integration": "omp",
            "script": "py",
        }),
        encoding="utf-8",
    )
    return config


def _init_choices(workspace: Path):
    options = json.loads((workspace / ".specify/init-options.json").read_text(encoding="utf-8"))
    return {key: options[key] for key in ("feature_numbering", "feature_selection", "integration", "script")}


@pytest.mark.parametrize("interactive", [False, True], ids=["noninteractive", "interactive"])
def test_saved_defaults_create_isolated_same_name_projects(
    tmp_path: Path,
    isolated_init_home: Path,
    saved_init_defaults: Path,
    monkeypatch: pytest.MonkeyPatch,
    interactive: bool,
):
    def refuse_prompt(*args, **kwargs):
        pytest.fail("Saved nonempty choices must not prompt.")

    monkeypatch.setattr("specify_cli.command_init._prompts_allowed", lambda non_interactive: not non_interactive)
    monkeypatch.setattr("specify_cli.command_init.select_with_arrows", refuse_prompt)
    monkeypatch.setattr("specify_cli.command_init.typer.prompt", refuse_prompt)
    config_before = saved_init_defaults.read_bytes()
    projects = []
    for name in ("left", "right"):
        parent = tmp_path / name
        parent.mkdir()
        result = _init(parent, "same-name", integration=None, interactive=interactive)
        assert result.exit_code == 0, _strip(result.output)
        project = resolve_project(parent / "same-name")
        assert project.storage == "external"
        assert project.repository_root == (parent / "same-name").resolve()
        assert project.workspace_root.parent == (isolated_init_home / "saved-workspaces").resolve()
        assert _init_choices(project.workspace_root) == {
            "feature_numbering": "timestamp", "feature_selection": "automatic", "integration": "omp", "script": "py",
        }
        locator = json.loads((project.repository_root / ".specify/project.json").read_text(encoding="utf-8"))
        identity = json.loads((project.workspace_root / ".specify/workspace.json").read_text(encoding="utf-8"))
        assert locator["project_id"] == identity["project_id"] == project.project_id
        assert {path.name for path in (project.repository_root / ".specify").iterdir()} == {
            "checkout.json", "project.json", "memory",
        }
        assert not (project.workspace_root / ".specify/project.json").exists()
        (project.workspace_root / ".specify/memory/constitution.md").write_text(
            f"{name} project constitution\n", encoding="utf-8"
        )
        projects.append(project)

    first, second = projects
    assert first.project_id != second.project_id
    assert first.workspace_root != second.workspace_root
    assert (first.workspace_root / ".specify/memory/constitution.md").read_text(encoding="utf-8") == "left project constitution\n"
    assert (second.workspace_root / ".specify/memory/constitution.md").read_text(encoding="utf-8") == "right project constitution\n"
    assert saved_init_defaults.read_bytes() == config_before


@pytest.mark.parametrize(
    ("option", "value", "changed_choice"),
    [
        ("--storage", "local", None),
        ("--workspace", "exact-workspace", None),
        ("--feature-numbering", "sequential", "feature_numbering"),
        ("--feature-selection", "context", "feature_selection"),
        ("--integration", "copilot", "integration"),
        ("--script", "sh", "script"),
    ],
)
def test_explicit_init_choice_overrides_only_its_saved_default(
    tmp_path: Path,
    isolated_init_home: Path,
    saved_init_defaults: Path,
    option: str,
    value: str,
    changed_choice: str | None,
):
    config_before = saved_init_defaults.read_bytes()
    if option == "--workspace":
        value = str(tmp_path / value)
    result = _init(tmp_path, "project", option, value, integration=None)
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    expected = {"feature_numbering": "timestamp", "feature_selection": "automatic", "integration": "omp", "script": "py"}
    if changed_choice:
        expected[changed_choice] = value
    assert _init_choices(project.workspace_root) == expected
    if option == "--storage":
        assert project.storage == "local"
        assert project.workspace_root == project.repository_root == (tmp_path / "project").resolve()
        assert not (project.repository_root / ".specify/project.json").exists()
        assert not (isolated_init_home / "saved-workspaces").exists()
    else:
        assert project.storage == "external"
        assert project.workspace_root != project.repository_root
        if option == "--workspace":
            assert project.workspace_root == Path(value).resolve()
            assert not (isolated_init_home / "saved-workspaces").exists()
        else:
            assert project.workspace_root.parent == (isolated_init_home / "saved-workspaces").resolve()
        assert not (project.repository_root / ".specify/init-options.json").exists()
    assert saved_init_defaults.read_bytes() == config_before


@pytest.mark.parametrize("explicit", [False, True], ids=["environment", "explicit"])
def test_integration_environment_overrides_defaults_but_not_explicit_choice(
    tmp_path: Path,
    isolated_init_home: Path,
    saved_init_defaults: Path,
    monkeypatch: pytest.MonkeyPatch,
    explicit: bool,
):
    config_before = saved_init_defaults.read_bytes()
    monkeypatch.setenv("SPECKIT_INTEGRATION_DEFAULT", "copilot")
    options = ("--integration", "claude") if explicit else ()
    result = _init(tmp_path, "project", *options, integration=None)
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    assert project.workspace_root.parent == (isolated_init_home / "saved-workspaces").resolve()
    assert _init_choices(project.workspace_root) == {
        "feature_numbering": "timestamp",
        "feature_selection": "automatic",
        "integration": "claude" if explicit else "copilot",
        "script": "py",
    }
    assert saved_init_defaults.read_bytes() == config_before


@pytest.mark.parametrize("personal", [False, True], ids=["no-personal-default", "personal-default"])
def test_integration_environment_supplies_the_interactive_choice(
    tmp_path: Path, saved_init_defaults: Path, monkeypatch: pytest.MonkeyPatch, personal: bool,
):
    """Spec 001 FR-018: an applicable environment override supplies the integration, so setup never asks."""
    defaults = json.loads(saved_init_defaults.read_text(encoding="utf-8"))
    if not personal:
        del defaults["integration"]
    saved_init_defaults.write_text(json.dumps(defaults), encoding="utf-8")
    monkeypatch.setenv("SPECKIT_INTEGRATION_DEFAULT", "claude")

    def choose(choices, prompt, default, **kwargs):
        assert "omp" not in choices, "The integration prompt must not appear."
        return default

    monkeypatch.setattr("specify_cli.command_init._prompts_allowed", lambda non_interactive: not non_interactive)
    monkeypatch.setattr("specify_cli.command_init.select_with_arrows", choose)
    result = _init(tmp_path, "project", integration=None, interactive=True)
    assert result.exit_code == 0, _strip(result.output)
    assert _init_choices(resolve_project(tmp_path / "project").workspace_root)["integration"] == "claude"


def test_interactive_storage_choice_defaults_to_local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Spec 001: external storage is opt-in, so accepting every default keeps assets in the repository."""
    def accept_default(choices, prompt, default, **kwargs):
        return default

    def refuse_prompt(*args, **kwargs):
        pytest.fail("Local storage must not ask for a workspace path.")

    monkeypatch.setattr("specify_cli.command_init._prompts_allowed", lambda non_interactive: not non_interactive)
    monkeypatch.setattr("specify_cli.command_init.select_with_arrows", accept_default)
    monkeypatch.setattr("specify_cli.command_init.typer.prompt", refuse_prompt)
    result = _init(tmp_path, "project", interactive=True)
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    assert project.storage == "local"
    assert not (project.repository_root / ".specify/project.json").exists()


@pytest.mark.parametrize("source", ["personal", "environment"])
def test_global_commands_without_integration_selects_omp_over_defaults(
    tmp_path: Path, saved_init_defaults: Path, monkeypatch: pytest.MonkeyPatch, source: str,
):
    if source == "personal":
        defaults = json.loads(saved_init_defaults.read_text(encoding="utf-8"))
        defaults["integration"] = "claude"
        saved_init_defaults.write_text(json.dumps(defaults), encoding="utf-8")
    else:
        monkeypatch.setenv("SPECKIT_INTEGRATION_DEFAULT", "claude")
    result = _init(tmp_path, "project", "--global-commands", integration=None)
    assert result.exit_code == 0, _strip(result.output)
    options = json.loads(
        (resolve_project(tmp_path / "project").workspace_root / ".specify/init-options.json").read_text(encoding="utf-8")
    )
    assert (options["integration"], options["command_scope"]) == ("omp", "global")



@pytest.mark.parametrize("empty", [False, True], ids=["absent", "empty"])
@pytest.mark.parametrize("choice", ["storage_root", "feature_numbering", "integration", "script"])
def test_each_missing_init_choice_accepts_interactive_input_independently(
    tmp_path: Path,
    isolated_init_home: Path,
    saved_init_defaults: Path,
    monkeypatch: pytest.MonkeyPatch,
    choice: str,
    empty: bool,
):
    defaults = json.loads(saved_init_defaults.read_text(encoding="utf-8"))
    if empty:
        defaults[choice] = ""
    else:
        del defaults[choice]
    saved_init_defaults.write_text(json.dumps(defaults), encoding="utf-8")
    config_before = saved_init_defaults.read_bytes()
    selected = {
        "storage_root": "external",
        "feature_numbering": "sequential",
        "integration": "copilot",
        "script": "sh",
    }[choice]
    workspace = tmp_path / "interactive-workspace"

    def choose(choices, *args, **kwargs):
        if choice == "storage_root":
            assert set(choices) == {"local", "external"}
        elif choice == "feature_numbering":
            assert set(choices) == {"sequential", "timestamp"}
        elif choice == "script":
            assert set(choices) == {"sh", "ps", "py"}
        else:
            assert "copilot" in choices and "omp" in choices
        return selected

    def enter_workspace(*args, **kwargs):
        assert choice == "storage_root", "A saved storage root must not prompt."
        return str(workspace)

    monkeypatch.setattr("specify_cli.command_init._prompts_allowed", lambda non_interactive: not non_interactive)
    monkeypatch.setattr("specify_cli.command_init.select_with_arrows", choose)
    monkeypatch.setattr("specify_cli.command_init.typer.prompt", enter_workspace)
    result = _init(tmp_path, "project", integration=None, interactive=True)
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    assert project.storage == "external"
    expected = {"feature_numbering": "timestamp", "feature_selection": "automatic", "integration": "omp", "script": "py"}
    if choice == "storage_root":
        assert project.workspace_root == workspace.resolve()
    else:
        expected[choice] = selected
        assert project.workspace_root.parent == (isolated_init_home / "saved-workspaces").resolve()
    assert _init_choices(project.workspace_root) == expected
    assert saved_init_defaults.read_bytes() == config_before


@pytest.mark.parametrize("defaults", [None, {}, {
    "storage_root": "", "feature_numbering": "", "feature_selection": "", "integration": "", "script": "",
}], ids=["missing-file", "absent-keys", "empty-values"])
def test_noninteractive_init_uses_fallbacks_without_personal_choices(
    tmp_path: Path,
    saved_init_defaults: Path,
    monkeypatch: pytest.MonkeyPatch,
    defaults: dict | None,
):
    if defaults is None:
        saved_init_defaults.unlink()
    else:
        saved_init_defaults.write_text(json.dumps(defaults), encoding="utf-8")

    def refuse_prompt(*args, **kwargs):
        pytest.fail("Non-interactive setup must not prompt.")

    monkeypatch.setattr("specify_cli.command_init.select_with_arrows", refuse_prompt)
    monkeypatch.setattr("specify_cli.command_init.typer.prompt", refuse_prompt)
    result = _init(tmp_path, "project", integration=None)
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    assert project.storage == "local"
    assert project.workspace_root == project.repository_root == (tmp_path / "project").resolve()
    assert _init_choices(project.workspace_root) == {
        "feature_numbering": "sequential",
        "feature_selection": "context",
        "integration": "copilot",
        "script": "ps" if os.name == "nt" else "sh",
    }
    assert not (project.repository_root / ".specify/project.json").exists()


@pytest.mark.parametrize(("storage", "flag", "personal", "expected"), [
    ("external", None, None, "timestamp"),
    ("local", None, None, "sequential"),
    ("external", "sequential", None, "sequential"),
    ("local", "timestamp", None, "timestamp"),
    ("external", None, "sequential", "sequential"),
    ("local", None, "timestamp", "timestamp"),
    ("external", "timestamp", "sequential", "timestamp"),
], ids=["external", "local", "flag-external", "flag-local", "personal-external", "personal-local", "flag-over-personal"])
def test_new_project_numbering_default_follows_storage_unless_chosen(
    tmp_path: Path, saved_init_defaults: Path, storage: str, flag: str | None, personal: str | None, expected: str,
):
    saved_init_defaults.write_text(json.dumps({"feature_numbering": personal} if personal else {}), encoding="utf-8")
    options = ["--storage", storage, *(["--feature-numbering", flag] if flag else [])]
    result = _init(tmp_path, "project", *options)
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    assert project.storage == storage
    assert _init_choices(project.workspace_root)["feature_numbering"] == expected


def test_reinit_keeps_saved_sequential_numbering_of_external_project(tmp_path: Path):
    first = _init(tmp_path, "project", "--storage", "external", "--feature-numbering", "sequential")
    assert first.exit_code == 0, _strip(first.output)
    again = _init(tmp_path, "project", "--force")
    assert again.exit_code == 0, _strip(again.output)
    project = resolve_project(tmp_path / "project")
    assert _init_choices(project.workspace_root)["feature_numbering"] == "sequential"


@pytest.mark.parametrize("storage", ["local", "external"])
def test_changed_defaults_do_not_change_existing_project_choices(
    tmp_path: Path,
    saved_init_defaults: Path,
    monkeypatch: pytest.MonkeyPatch,
    storage: str,
):
    result = _init(tmp_path, "project", "--storage", storage, integration=None)
    assert result.exit_code == 0, _strip(result.output)
    repository = tmp_path / "project"
    project = resolve_project(repository)
    choices = _init_choices(project.workspace_root)
    new_storage = tmp_path / "new-default-workspaces"
    saved_init_defaults.write_text(json.dumps({
        "storage_root": str(new_storage),
        "feature_numbering": "sequential",
        "feature_selection": "context",
        "integration": "copilot",
        "script": "sh",
    }), encoding="utf-8")
    before = {
        path.relative_to(tmp_path): path.read_bytes() if path.is_file() else None
        for path in tmp_path.rglob("*")
    }
    monkeypatch.chdir(repository)
    info = CliRunner().invoke(app, ["project", "info", "--json"])
    assert info.exit_code == 0, _strip(info.output)
    reported = json.loads(info.stdout)
    assert reported["storage"] == storage
    assert reported["workspace_root"] == str(project.workspace_root)
    assert reported["repository_root"] == str(project.repository_root)
    assert reported["project_id"] == project.project_id
    assert {key: reported[key] for key in choices} == choices
    assert {
        path.relative_to(tmp_path): path.read_bytes() if path.is_file() else None
        for path in tmp_path.rglob("*")
    } == before

    refreshed = _init(repository, ".", "--force", integration=None)
    assert refreshed.exit_code == 0, _strip(refreshed.output)
    assert resolve_project(repository) == project
    assert _init_choices(project.workspace_root) == choices
    assert not new_storage.exists()


@pytest.mark.parametrize("invalid", [
    "{",
    "[]",
    '{"feature_numbering": "random"}',
    '{"feature_selection": "random"}',
    '{"integration": "not-an-integration"}',
    '{"script": "ruby"}',
    '{"storage_root": 42}',
    '{"storage_root": "\\u0000invalid"}',
])
def test_invalid_personal_defaults_fail_before_any_file_changes(
    tmp_path: Path, saved_init_defaults: Path, invalid: str
):
    saved_init_defaults.write_text(invalid, encoding="utf-8")
    repository = tmp_path / "project"
    repository.mkdir()
    (repository / "source.txt").write_bytes(b"Existing project source\n")
    before = {
        path.relative_to(tmp_path): path.read_bytes() if path.is_file() else None
        for path in tmp_path.rglob("*")
    }
    result = _init(repository, ".", "--force", integration=None)
    assert result.exit_code != 0
    assert {
        path.relative_to(tmp_path): path.read_bytes() if path.is_file() else None
        for path in tmp_path.rglob("*")
    } == before


@pytest.mark.parametrize("mode", ["context", "automatic"])
def test_feature_selection_flag_is_saved_and_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str):
    result = _init(tmp_path, "project", "--storage", "local", "--feature-selection", mode)
    assert result.exit_code == 0, _strip(result.output)
    repository = tmp_path / "project"
    assert json.loads((repository / ".specify/init-options.json").read_text(encoding="utf-8"))["feature_selection"] == mode
    monkeypatch.chdir(repository)
    info = CliRunner().invoke(app, ["project", "info", "--json"])
    assert info.exit_code == 0, _strip(info.output)
    assert json.loads(info.stdout)["feature_selection"] == mode


def test_reinit_keeps_feature_selection_until_the_flag_changes_it(tmp_path: Path):
    first = _init(tmp_path, "project", "--storage", "local", "--feature-selection", "automatic")
    assert first.exit_code == 0, _strip(first.output)
    repository = tmp_path / "project"
    for options, expected in (((), "automatic"), (("--feature-selection", "context"), "context"), ((), "context")):
        refreshed = _init(repository, ".", "--force", *options)
        assert refreshed.exit_code == 0, _strip(refreshed.output)
        saved = json.loads((repository / ".specify/init-options.json").read_text(encoding="utf-8"))
        assert saved["feature_selection"] == expected


def test_project_saved_before_feature_selection_existed_defaults_to_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    first = _init(tmp_path, "project", "--storage", "local", "--feature-selection", "automatic")
    assert first.exit_code == 0, _strip(first.output)
    repository = tmp_path / "project"
    path = repository / ".specify/init-options.json"
    options = json.loads(path.read_text(encoding="utf-8"))
    del options["feature_selection"]
    path.write_text(json.dumps(options), encoding="utf-8")
    monkeypatch.chdir(repository)
    info = CliRunner().invoke(app, ["project", "info", "--json"])
    assert info.exit_code == 0, _strip(info.output)
    assert json.loads(info.stdout)["feature_selection"] == "context"
    refreshed = _init(repository, ".", "--force")
    assert refreshed.exit_code == 0, _strip(refreshed.output)
    assert json.loads(path.read_text(encoding="utf-8"))["feature_selection"] == "context"


@pytest.mark.parametrize("saved", ["sometimes", "AUTOMATIC", None, "", False, 0, []],
                         ids=["unknown", "wrong-case", "null", "empty", "false", "zero", "list"])
@pytest.mark.parametrize("storage", ["local", "external"])
def test_invalid_saved_feature_selection_fails_before_any_file_changes(tmp_path: Path, storage: str, saved):
    first = _init(tmp_path, "project", "--storage", storage)
    assert first.exit_code == 0, _strip(first.output)
    repository = tmp_path / "project"
    path = resolve_project(repository).workspace_root / ".specify/init-options.json"
    options = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**options, "feature_selection": saved}), encoding="utf-8")
    before = _tree(tmp_path)
    result = _init(repository, ".", "--force")
    assert result.exit_code != 0
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("flag", ["sometimes", "", "Automatic"], ids=["unknown", "empty", "wrong-case"])
@pytest.mark.parametrize("existing", [False, True], ids=["new-project", "reinit"])
def test_invalid_feature_selection_flag_fails_before_any_file_changes(tmp_path: Path, flag: str, existing: bool):
    if existing:
        first = _init(tmp_path, "project", "--storage", "local")
        assert first.exit_code == 0, _strip(first.output)
    before = _tree(tmp_path)
    if existing:
        result = _init(tmp_path / "project", ".", "--force", "--feature-selection", flag)
    else:
        result = _init(tmp_path, "project", "--storage", "local", "--feature-selection", flag)
    assert result.exit_code != 0
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("saved", ["sometimes", None, ""], ids=["unknown", "null", "empty"])
def test_explicit_feature_selection_replaces_an_invalid_saved_value(tmp_path: Path, saved):
    first = _init(tmp_path, "project", "--storage", "local")
    assert first.exit_code == 0, _strip(first.output)
    repository = tmp_path / "project"
    path = repository / ".specify/init-options.json"
    options = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**options, "feature_selection": saved}), encoding="utf-8")
    refreshed = _init(repository, ".", "--force", "--feature-selection", "automatic")
    assert refreshed.exit_code == 0, _strip(refreshed.output)
    assert json.loads(path.read_text(encoding="utf-8"))["feature_selection"] == "automatic"


@pytest.mark.parametrize("condition", ["occupied", "contended", "interrupted"])
def test_storage_claim_preserves_unrelated_content(tmp_path: Path, condition: str):
    """A failed claim cannot change unrelated bytes or another project's ownership."""
    storage = importlib.import_module("specify_cli._command_init_storage")
    workspace = tmp_path / "workspace"
    project = storage.select_storage(tmp_path / "first", "external", workspace)
    if condition == "occupied":
        workspace.mkdir()
        notes = workspace / "notes.txt"
        notes.write_bytes(b"Unrelated content\n")
        with pytest.raises((OSError, ValueError)):
            with storage.claim_storage(project):
                pytest.fail("An occupied destination must not be claimed")
        assert notes.read_bytes() == b"Unrelated content\n"
    elif condition == "contended":
        other = storage.select_storage(tmp_path / "second", "external", workspace)
        with storage.claim_storage(other):
            before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
            with pytest.raises((OSError, ValueError)):
                with storage.claim_storage(project):
                    pytest.fail("A second claim must not replace the first owner")
            assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
        assert resolve_project(other.repository_root) == other
    else:
        notes = workspace / "notes.txt"
        with pytest.raises(RuntimeError, match="Interrupted setup"):
            with storage.claim_storage(project):
                notes.write_bytes(b"Unrelated content\n")
                raise RuntimeError("Interrupted setup")
        assert notes.read_bytes() == b"Unrelated content\n"
        assert not (workspace / ".specify/workspace.json").exists()
    assert not (project.repository_root / ".specify/project.json").exists()
    assert not (project.repository_root / ".specify/checkout.json").exists()


@pytest.mark.parametrize("existing_workspace", [False, True])
def test_concurrent_storage_claims_preserve_one_owner(tmp_path: Path, existing_workspace: bool):
    """Two racing claims leave one owner and preserve unrelated repository and workspace bytes."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    storage = importlib.import_module("specify_cli._command_init_storage")
    workspace = tmp_path / "workspace"
    if existing_workspace:
        workspace.mkdir()
    projects = [
        storage.select_storage(tmp_path / name, "external", workspace)
        for name in ("first", "second")
    ]
    for project in projects:
        project.repository_root.mkdir()
        (project.repository_root / "source.txt").write_bytes(b"Existing source\n")
    start = Barrier(2)

    def claim(project):
        start.wait(timeout=10)
        try:
            with storage.claim_storage(project):
                (workspace / "notes.txt").write_bytes(b"Unrelated content\n")
            return project
        except (OSError, ValueError):
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(claim, project) for project in projects]
        winners = [result for future in futures if (result := future.result(timeout=20)) is not None]
    assert len(winners) == 1
    winner = winners[0]
    assert resolve_project(winner.repository_root) == winner
    loser = next(project for project in projects if project != winner)
    assert not (loser.repository_root / ".specify/project.json").exists()
    assert not (loser.repository_root / ".specify/checkout.json").exists()
    assert (workspace / "notes.txt").read_bytes() == b"Unrelated content\n"
    for project in projects:
        assert (project.repository_root / "source.txt").read_bytes() == b"Existing source\n"


@pytest.mark.parametrize("failed_write", [1, 2, 3])
def test_init_reports_storage_claim_write_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_write: int
):
    """Every initial metadata failure preserves source bytes and reports a handled error."""
    storage = importlib.import_module("specify_cli._command_init_storage")
    atomic_json = storage.atomic_json
    writes = 0

    def fail_write(path, data, **options):
        nonlocal writes
        writes += 1
        if writes == failed_write:
            raise PermissionError("Storage write denied")
        return atomic_json(path, data, **options)

    monkeypatch.setattr(storage, "atomic_json", fail_write)
    repository = tmp_path / "repository"
    repository.mkdir()
    source = repository / "source.txt"
    source.write_bytes(b"Existing source\n")
    workspace = tmp_path / "workspace"

    result = _init(repository, ".", "--force", "--workspace", str(workspace))

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "Storage write denied" in _strip(result.output)
    assert "Traceback" not in result.output
    assert source.read_bytes() == b"Existing source\n"
    assert not (repository / ".specify/project.json").exists()
    assert not (repository / ".specify/checkout.json").exists()


@pytest.mark.parametrize("storage", ["local", "external"])
@pytest.mark.parametrize("kind,identifier,command_name", [
    ("preset", "self-test", "speckit.specify"),
    ("extension", "git", "speckit.git.feature"),
])
def test_init_addons_keep_native_commands_in_repository(
    tmp_path: Path, storage: str, kind: str, identifier: str, command_name: str,
):
    """Add-on assets follow storage, but project-scoped native commands stay in the repository."""
    result = _init(
        tmp_path, "project", "--storage", storage, "--script", "py",
        f"--{kind}", identifier, integration="omp",
    )
    assert result.exit_code == 0, _strip(result.output)
    repository = tmp_path / "project"
    project = resolve_project(repository)
    native = repository / ".omp/commands" / f"{command_name}.md"
    assert native.is_file(), str(native)
    if kind == "preset":
        has_override = "<!-- preset:self-test -->" in native.read_text(encoding="utf-8")
        assert has_override
    assert (project.workspace_root / ".specify" / f"{kind}s" / identifier).is_dir()
    if storage == "external":
        assert not (project.workspace_root / ".omp").exists()
        assert {path.name for path in (repository / ".specify").iterdir()} == {"checkout.json", "project.json", "memory"}


def test_reinit_explicit_target_does_not_use_other_project_override(tmp_path, monkeypatch):
    """Reinitialization changes only the explicit target, even with another valid discovery override."""
    projects = []
    for name in ("target", "other"):
        result = _init(tmp_path, name, "--storage", "external", "--script", "py", integration="omp")
        assert result.exit_code == 0, _strip(result.output)
        projects.append(resolve_project(tmp_path / name))
    target, other = projects
    before = {
        path: path.read_bytes()
        for root in (other.repository_root, other.workspace_root)
        for path in root.rglob("*") if path.is_file()
    }
    monkeypatch.setenv("SPECIFY_INIT_DIR", str(other.repository_root))

    result = _init(
        tmp_path, str(target.repository_root), "--force",
        "--feature-numbering", "timestamp", integration="omp",
    )

    assert result.exit_code == 0, _strip(result.output)
    options = json.loads((target.workspace_root / ".specify/init-options.json").read_text(encoding="utf-8"))
    assert options["feature_numbering"] == "timestamp"
    assert {
        path: path.read_bytes()
        for root in (other.repository_root, other.workspace_root)
        for path in root.rglob("*") if path.is_file()
    } == before
    monkeypatch.delenv("SPECIFY_INIT_DIR")
    assert resolve_project(target.repository_root) == target
    assert resolve_project(other.repository_root) == other


@pytest.mark.parametrize("global_commands", [False, True])
def test_git_python_command_uses_workspace_in_native_and_global_rendering(tmp_path, monkeypatch, global_commands):
    """Both delivery routes point the shipped Git interpreter command at the same workspace asset."""
    import shlex

    result = _init(
        tmp_path, "project", "--storage", "external", "--script", "py", "--extension", "git",
        *(["--global-commands"] if global_commands else []), integration="omp",
    )
    assert result.exit_code == 0, _strip(result.output)
    repository = tmp_path / "project"
    project = resolve_project(repository)
    if global_commands:
        monkeypatch.chdir(repository)
        rendered = CliRunner().invoke(app, ["project", "command", "speckit.git.feature", "--json"])
        assert rendered.exit_code == 0, rendered.output
        content = json.loads(rendered.stdout)["content"]
    else:
        content = (repository / ".omp/commands/speckit.git.feature.md").read_text(encoding="utf-8")
    invocation = re.search(r"`(python3 [^`]+)`", content).group(1)
    arguments = shlex.split(invocation)
    script = project.workspace_root / ".specify/extensions/git/scripts/python/create_new_feature_branch.py"
    assert arguments[:2] == ["python3", str(script)]
    assert arguments[2:] == ["--json", "--short-name", "<short-name>", "<feature description>"]
    assert script.is_file()


# --- External Workspace Git History (specs/002-workspace-git-history) ---


@pytest.mark.parametrize("existing", [False, True], ids=["absent", "empty"])
def test_default_external_init_creates_one_commit_with_durable_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool,
):
    """A default external init gets its own history with exactly the durable content."""
    def refuse_network(*args, **kwargs):
        raise OSError("The network is unavailable.")

    monkeypatch.setattr(socket.socket, "connect", refuse_network)
    monkeypatch.setattr(socket, "create_connection", refuse_network)

    workspace = tmp_path / "workspace"
    if existing:
        workspace.mkdir()

    result = _init(
        tmp_path, "project", "--workspace", str(workspace), "--script", "py",
        "--extension", "git", integration="omp",
    )
    assert result.exit_code == 0, _strip(result.output)

    project = resolve_project(tmp_path / "project")
    commit_id = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert commit_id and commit_id in _strip(result.output)
    assert subprocess.run(
        ["git", "-C", str(workspace), "rev-list", "--count", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip() == "1"
    assert subprocess.run(
        ["git", "-C", str(workspace), "status", "--porcelain"],
        capture_output=True, text=True, check=True,
    ).stdout == ""

    tracked = set(subprocess.run(
        ["git", "-C", str(workspace), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines())
    for required in (
        ".gitignore",
        ".specify/init-options.json",
        ".specify/workspace.json",
        ".specify/integration.json",
        ".specify/memory/constitution.md",
        ".specify/extensions/.registry",
    ):
        assert required in tracked, tracked
    assert project.workspace_root == workspace.resolve()


def test_default_external_init_does_not_touch_code_repository_history(tmp_path: Path):
    """Workspace history is independent: the code repository's own Git state is untouched."""
    repository = tmp_path / "code"
    repository.mkdir()
    subprocess.run(["git", "init", str(repository)], check=True, capture_output=True)
    (repository / "source.py").write_text("print('hi')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repository), "add", "source.py"], check=True, capture_output=True)
    staged_before = subprocess.run(
        ["git", "-C", str(repository), "diff", "--cached"],
        capture_output=True, text=True, check=True,
    ).stdout

    result = _init(repository, ".", "--force", "--storage", "external", "--script", "py")
    assert result.exit_code == 0, _strip(result.output)

    assert (repository / ".git").is_dir()
    assert subprocess.run(
        ["git", "-C", str(repository), "rev-list", "--count", "--all"],
        capture_output=True, text=True, check=True,
    ).stdout.strip() == "0"
    assert subprocess.run(
        ["git", "-C", str(repository), "diff", "--cached"],
        capture_output=True, text=True, check=True,
    ).stdout == staged_before


def test_same_name_external_projects_get_independent_workspace_history(tmp_path: Path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    first = _init(left, "same-name", "--storage", "external")
    assert first.exit_code == 0, _strip(first.output)
    second = _init(right, "same-name", "--storage", "external")
    assert second.exit_code == 0, _strip(second.output)

    first_project = resolve_project(left / "same-name")
    second_project = resolve_project(right / "same-name")
    first_commit = subprocess.run(
        ["git", "-C", str(first_project.workspace_root), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    second_commit = subprocess.run(
        ["git", "-C", str(second_project.workspace_root), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert first_commit != second_commit
    assert first_project.workspace_root != second_project.workspace_root


def test_bundled_workflow_install_records_provenance_and_stays_out_of_initial_commit(tmp_path: Path):
    """The freshly-installed speckit workflow is a reproducible bundled asset, not durable history."""
    result = _init(tmp_path, "project", "--storage", "external", "--script", "py")
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    workflow_yaml = project.workspace_root / ".specify/workflows/speckit/workflow.yml"
    assert workflow_yaml.is_file()

    registry = json.loads(
        (project.workspace_root / ".specify/workflows/workflow-registry.json").read_text(encoding="utf-8")
    )
    relative = workflow_yaml.relative_to(project.workspace_root).as_posix()
    assert relative in registry["workflows"]["speckit"]["generated_files"]
    assert workflow_yaml.read_bytes() == (_locate_bundled_workflow("speckit") / "workflow.yml").read_bytes()

    tracked = set(subprocess.run(
        ["git", "-C", str(project.workspace_root), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines())
    assert relative not in tracked
    assert ".specify/workflows/workflow-registry.json" in tracked
    ignored = subprocess.run(
        ["git", "-C", str(project.workspace_root), "check-ignore", relative],
        capture_output=True, text=True,
    )
    assert ignored.returncode == 0, ignored.stdout
    assert subprocess.run(
        ["git", "-C", str(project.workspace_root), "status", "--porcelain"],
        capture_output=True, text=True, check=True,
    ).stdout == ""


def test_failed_optional_extension_does_not_block_workspace_history(tmp_path: Path):
    """An add-on failure stays a warning: workspace history is still created."""
    result = _init(tmp_path, "project", "--storage", "external", "--extension", "does-not-exist")
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    assert (project.workspace_root / ".git").is_dir()
    assert subprocess.run(
        ["git", "-C", str(project.workspace_root), "rev-list", "--count", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip() == "1"


@pytest.mark.parametrize("initial_state", ["git-enabled", "unmanaged"])
def test_reinit_preserves_existing_workspace_git_state(tmp_path: Path, initial_state: str):
    """Reinitializing an existing external project adds no history either way.

    The Git-enabled precondition is established directly through
    ``initialize_workspace_git`` (already covered on its own in
    test_workspace_git.py) only when the preceding ``_init`` call did not
    already create it, so this check holds both before and after
    command_init.py grows its own Git integration -- it isolates the reinit
    boundary from that unrelated, separately-tested concern.
    """
    result = _init(tmp_path, "project", "--storage", "external", "--script", "py")
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    git_dir = project.workspace_root / ".git"
    initial_commit = None
    if initial_state == "git-enabled":
        if not git_dir.is_dir():
            from specify_cli.workspace_git import initialize_workspace_git

            initialize_workspace_git(project.workspace_root)
        assert git_dir.is_dir()
        initial_commit = subprocess.run(
            ["git", "-C", str(project.workspace_root), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    elif git_dir.is_dir():
        shutil.rmtree(git_dir)

    refreshed = _init(project.repository_root, ".", "--force", "--feature-numbering", "timestamp")
    assert refreshed.exit_code == 0, _strip(refreshed.output)

    if initial_state == "git-enabled":
        assert git_dir.is_dir()
        assert subprocess.run(
            ["git", "-C", str(project.workspace_root), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip() == initial_commit
        assert subprocess.run(
            ["git", "-C", str(project.workspace_root), "rev-list", "--count", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip() == "1"
    else:
        assert not git_dir.exists()


def test_reinit_local_storage_never_creates_git(tmp_path: Path):
    result = _init(tmp_path, "project", "--storage", "local")
    assert result.exit_code == 0, _strip(result.output)
    repository = tmp_path / "project"
    refreshed = _init(repository, ".", "--force")
    assert refreshed.exit_code == 0, _strip(refreshed.output)
    assert not (repository / ".git").exists()


@pytest.mark.parametrize("existing_workspace", [False, True])
def test_concurrent_external_init_creates_exactly_one_workspace_history(
    tmp_path: Path, isolated_init_home: Path, existing_workspace: bool,
):
    """A full public CLI setup race leaves exactly one committed, fully-finalized owner."""
    import sys
    from textwrap import dedent

    workspace = tmp_path / "workspace"
    if existing_workspace:
        workspace.mkdir()
    barrier_dir = tmp_path / "barrier"
    barrier_dir.mkdir()
    repos = {name: tmp_path / name for name in ("first", "second")}
    for repo in repos.values():
        repo.mkdir()
        (repo / "source.txt").write_bytes(b"Existing source\n")

    # Real, separate OS processes -- not CliRunner threads -- so the shared
    # exclusive claim in claim_storage() is raced for real. The wrapper
    # patches claim_storage with a file-based rendezvous before delegating to
    # the original, giving a deterministic race window instead of hoping two
    # process launches happen to overlap.
    runner = tmp_path / "race_runner.py"
    runner.write_text(
        dedent("""\
            import sys, time
            from contextlib import contextmanager
            from pathlib import Path
            import socket

            def _refuse_outbound(*args, **kwargs):
                raise OSError("Outbound access is blocked in the setup race.")

            socket.socket.connect = _refuse_outbound
            socket.create_connection = _refuse_outbound

            barrier_dir, my_id = Path(sys.argv[1]), sys.argv[2]
            other_id = "second" if my_id == "first" else "first"
            sys.argv[1:] = sys.argv[3:]

            import specify_cli._command_init_storage as _storage

            _original_claim = _storage.claim_storage

            @contextmanager
            def _barrier_claim(project, **options):
                (barrier_dir / f"{my_id}.ready").touch()
                deadline = time.monotonic() + 10
                while not (barrier_dir / f"{other_id}.ready").exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                with _original_claim(project, **options) as value:
                    yield value

            _storage.claim_storage = _barrier_claim

            from specify_cli import main

            main()
            """),
        encoding="utf-8",
    )

    args_tail = [
        "init", ".", "--force",
        "--workspace", str(workspace),
        "--integration", "generic",
        "--integration-options", "--commands-dir .agent/commands",
        "--ignore-agent-tools", "--non-interactive", "--script", "py",
    ]
    env = dict(os.environ)
    processes = {
        name: subprocess.Popen(
            [sys.executable, str(runner), str(barrier_dir), name, *args_tail],
            cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        for name, repo in repos.items()
    }
    results = {}
    for name, process in processes.items():
        stdout, _ = process.communicate(timeout=60)
        results[name] = (process.returncode, stdout)

    codes = {name: code for name, (code, _) in results.items()}
    assert sorted(codes.values()) == [0, 1], results
    winner_name = next(name for name, code in codes.items() if code == 0)
    loser_name = "second" if winner_name == "first" else "first"
    winner_repo, loser_repo = repos[winner_name], repos[loser_name]
    assert "Traceback" not in results[loser_name][1], results

    assert (winner_repo / ".specify/project.json").is_file()
    assert not (loser_repo / ".specify/project.json").exists()
    assert (winner_repo / ".specify/checkout.json").is_file()
    assert not (loser_repo / ".specify/checkout.json").exists()
    assert (loser_repo / "source.txt").read_bytes() == b"Existing source\n"

    assert subprocess.run(
        ["git", "-C", str(workspace), "rev-list", "--count", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip() == "1"
    assert subprocess.run(
        ["git", "-C", str(workspace), "status", "--porcelain"],
        capture_output=True, text=True, check=True,
    ).stdout == ""

    project = resolve_project(winner_repo)
    assert project.workspace_root == workspace.resolve()
    tracked = set(subprocess.run(
        ["git", "-C", str(workspace), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines())
    for required in (
        ".specify/init-options.json", ".specify/workspace.json", ".specify/memory/constitution.md",
    ):
        assert required in tracked, (required, tracked, results)
    for repo in repos.values():
        assert (repo / "source.txt").read_bytes() == b"Existing source\n"


@pytest.mark.parametrize("break_git", ["missing-binary", "missing-identity"])
def test_no_workspace_git_skips_all_checks_even_without_git_or_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, break_git: str,
):
    if break_git == "missing-binary":
        monkeypatch.setenv("PATH", str(tmp_path / "missing-bin"))
    else:
        monkeypatch.setenv("GIT_AUTHOR_NAME", "")
    result = _init(tmp_path, "project", "--storage", "external", "--no-workspace-git")
    assert result.exit_code == 0, _strip(result.output)
    project = resolve_project(tmp_path / "project")
    assert not (project.workspace_root / ".git").exists()


def test_no_workspace_git_has_no_effect_on_local_storage(tmp_path: Path):
    result = _init(tmp_path, "project", "--storage", "local", "--no-workspace-git")
    assert result.exit_code == 0, _strip(result.output)
    repository = tmp_path / "project"
    project = resolve_project(repository)
    assert project.storage == "local"
    assert not (repository / ".git").exists()


@pytest.mark.parametrize("first_choice,second_choice", [
    ((), ("--no-workspace-git",)),
    (("--no-workspace-git",), ()),
], ids=["default-then-opt-out", "opt-out-then-default"])
def test_reinit_changed_workspace_git_choice_does_not_retroactively_change_history(
    tmp_path: Path, first_choice: tuple, second_choice: tuple,
):
    first = _init(tmp_path, "project", "--storage", "external", *first_choice)
    assert first.exit_code == 0, _strip(first.output)
    project = resolve_project(tmp_path / "project")
    git_dir = project.workspace_root / ".git"
    had_history = git_dir.is_dir()

    second = _init(
        project.repository_root, ".", "--force", *second_choice, "--feature-numbering", "timestamp"
    )
    assert second.exit_code == 0, _strip(second.output)
    assert git_dir.is_dir() == had_history
    if had_history:
        assert subprocess.run(
            ["git", "-C", str(project.workspace_root), "rev-list", "--count", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip() == "1"


def test_default_setup_refuses_parent_repository_workspace_but_opt_out_succeeds(tmp_path: Path):
    parent = tmp_path / "parent-repo"
    parent.mkdir()
    subprocess.run(["git", "init", str(parent)], check=True, capture_output=True)
    before = set(parent.rglob("*"))
    workspace = parent / "nested" / "workspace"

    refused = _init(tmp_path, "refused-project", "--workspace", str(workspace))
    assert refused.exit_code != 0
    assert not (tmp_path / "refused-project").exists()
    assert not workspace.exists()
    assert set(parent.rglob("*")) == before

    allowed = _init(tmp_path, "allowed-project", "--workspace", str(workspace), "--no-workspace-git")
    assert allowed.exit_code == 0, _strip(allowed.output)
    assert workspace.is_dir()
    assert not (workspace / ".git").exists()


@pytest.mark.parametrize("git_marker", ["directory", "worktree-file"])
@pytest.mark.parametrize("no_workspace_git", [(), ("--no-workspace-git",)], ids=["default", "opt-out"])
def test_existing_git_destination_refuses_regardless_of_opt_out(
    tmp_path: Path, git_marker: str, no_workspace_git: tuple,
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    if git_marker == "directory":
        subprocess.run(["git", "init", str(workspace)], check=True, capture_output=True)
    else:
        (workspace / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")
    before = {
        path.relative_to(workspace): path.read_bytes() if path.is_file() else None
        for path in workspace.rglob("*")
    }

    result = _init(tmp_path, "project", "--workspace", str(workspace), *no_workspace_git)

    assert result.exit_code != 0
    assert not (tmp_path / "project").exists()
    assert {
        path.relative_to(workspace): path.read_bytes() if path.is_file() else None
        for path in workspace.rglob("*")
    } == before


def test_init_reports_workspace_git_commit_failure_without_traceback_and_preserves_partial_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """A pre-commit Git failure must not leave a false success or a traceback."""
    workspace = tmp_path / "workspace"
    real_run = subprocess.run

    def fail_commit(args, **kwargs):
        if "commit" in args:
            return subprocess.CompletedProcess(args, 1, "", "commit-hook refused")
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fail_commit)
    result = _init(tmp_path, "project", "--workspace", str(workspace))

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    assert "commit-hookrefused" in re.sub(r"[\s\u2500-\u257f]", "", _strip(result.output))
    repository = tmp_path / "project"
    assert not repository.exists()
    assert not (workspace / ".git").exists()
    assert (workspace / ".specify/memory/constitution.md").is_file()
    assert not (workspace / ".specify/workspace.json").exists()


def test_init_preserves_workspace_identity_when_commit_succeeds_but_reporting_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """A commit that lands but whose ID cannot be read back must not un-claim the workspace."""
    workspace = tmp_path / "workspace"
    real_run = subprocess.run

    def fail_after_commit(args, **kwargs):
        if "rev-parse" in args and "HEAD" in args:
            return subprocess.CompletedProcess(args, 128, "", "broken Git configuration")
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fail_after_commit)
    result = _init(tmp_path, "project", "--workspace", str(workspace))

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    repository = tmp_path / "project"
    # The initial commit is durable: identity/locators must survive the reporting failure.
    assert (repository / ".specify/project.json").exists()
    assert (workspace / ".specify/workspace.json").exists()
    assert (workspace / ".git").is_dir()
    assert subprocess.run(
        ["git", "-C", str(workspace), "rev-list", "--count", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip() == "1"
    project = resolve_project(repository)
    assert project.workspace_root == workspace.resolve()


@pytest.mark.parametrize("here", [False, True])
def test_output_free_init_recommends_switching_integrations(tmp_path, monkeypatch, here):
    from specify_cli.integrations.generic import GenericIntegration

    monkeypatch.setattr(GenericIntegration, "list_command_templates", lambda self: [])
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(
        app,
        [
            "init", *(["--here"] if here else ["proj"]),
            "--integration", "generic",
            "--integration-options", "--commands-dir .agent/commands",
            "--ignore-agent-tools",
        ],
    )
    assert result.exit_code == 0, result.output
    output = _strip(result.output)
    assert "Next Steps" in output
    if here:
        assert "You're already in the project directory!" in output
    else:
        assert "cd proj" in output
    assert "specify integration switch <key>" in output
    assert "Switch this project to it:" in output
    assert "Add it to this project:" not in output
    assert "specify integration list" in output
    assert "Start using" not in output
    assert "speckit." not in output
    assert "Enhancement Commands" not in output
    assert "Enhancement Skills" not in output
    project = tmp_path if here else tmp_path / "proj"
    assert not (project / ".agent" / "commands").exists()


def test_rendering_init_preserves_command_guidance(tmp_path):
    result = _init(tmp_path, "proj")
    assert result.exit_code == 0, result.output
    output = _strip(result.output)
    assert "Start using slash commands" in output
    for command in ("constitution", "specify", "plan", "tasks", "implement", "converge",
                    "clarify", "analyze", "checklist"):
        assert f"/speckit.{command}" in output
        assert (tmp_path / "proj" / ".agent" / "commands" / f"speckit.{command}.md").is_file()
    assert "Enhancement Commands" in output
    assert "specify integration switch <key>" not in output


def test_rendering_init_preserves_skill_guidance(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(
        app, ["init", "proj", "--integration", "copilot", "--ignore-agent-tools"],
    )
    assert result.exit_code == 0, result.output
    output = _strip(result.output)
    assert "Start using skills" in output
    assert "Enhancement Skills" in output
    assert "specify integration switch <key>" not in output
    for command in ("constitution", "specify", "plan", "tasks", "implement", "converge",
                    "clarify", "analyze", "checklist"):
        assert f"/speckit-{command}" in output
        assert (tmp_path / "proj" / ".github" / "skills" / f"speckit-{command}" / "SKILL.md").is_file()


def test_init_force_syncs_manifest_hash_for_preset_override(tmp_path, monkeypatch):
    """Re-init must record preset bytes and retain setup's other files (#5078)."""
    from specify_cli.integrations.manifest import IntegrationManifest

    monkeypatch.chdir(tmp_path)
    args = ["--integration", "codex", "--script", "sh", "--ignore-agent-tools", "--non-interactive"]
    result = CliRunner().invoke(app, ["init", "proj", *args])
    assert result.exit_code == 0, result.output
    project = tmp_path / "proj"
    preset = tmp_path / "tasks-preset"
    (preset / "commands").mkdir(parents=True)
    (preset / "commands/speckit.tasks.md").write_bytes(
        b"---\ndescription: Tasks override\n---\nPreset tasks body\n"
    )
    (preset / "preset.yml").write_bytes(b"""schema_version: '1.0'
preset: {id: tasks-preset, name: Tasks Preset, version: 1.0.0, description: x}
requires: {speckit_version: '>=0.1.0'}
provides:
  templates:
  - {type: command, name: speckit.tasks, file: commands/speckit.tasks.md}
""")
    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["preset", "add", "--dev", str(preset)])
    assert result.exit_code == 0, result.output
    plan_rel = ".agents/skills/speckit-plan/SKILL.md"
    original_plan = (project / plan_rel).read_bytes()
    (project / plan_rel).write_bytes(b"User-edited skill\n")

    result = CliRunner().invoke(app, ["init", "--here", "--force", *args])
    assert result.exit_code == 0, result.output

    manifest = IntegrationManifest.load("codex", project)
    rel = ".agents/skills/speckit-tasks/SKILL.md"
    content = (project / rel).read_bytes()
    assert b"Preset tasks body" in content
    assert manifest.files[rel] == hashlib.sha256(content).hexdigest(), (
        "manifest hash must match the preset-overridden skill (#5078)"
    )
    assert (project / plan_rel).read_bytes() == original_plan, "force re-init still replaces user edits"
    assert manifest.files[plan_rel] == hashlib.sha256(original_plan).hexdigest()
    result = CliRunner().invoke(app, ["integration", "status", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["modified_managed_files"] == 0
    result = CliRunner().invoke(app, ["integration", "upgrade", "codex", "--script", "sh"])
    assert result.exit_code == 0, result.output


def test_init_force_keeps_recovered_markers(tmp_path, monkeypatch):
    """Re-init resync must not re-record files registration left unchanged (#5078)."""
    from specify_cli.integrations import get_integration
    from specify_cli.integrations.manifest import IntegrationManifest

    monkeypatch.chdir(tmp_path)
    args = ["--integration", "codex", "--script", "sh", "--ignore-agent-tools", "--non-interactive"]
    result = CliRunner().invoke(app, ["init", "proj", *args])
    assert result.exit_code == 0, result.output
    project = tmp_path / "proj"
    integration_class = type(get_integration("codex"))
    original_setup = integration_class.setup
    rel = ".agents/skills/speckit-plan/SKILL.md"

    def setup_with_recovered_file(self, project_root, manifest, *args, **kwargs):
        created = original_setup(self, project_root, manifest, *args, **kwargs)
        manifest.record_existing(rel, recovered=True)
        return created

    monkeypatch.setattr(integration_class, "setup", setup_with_recovered_file)
    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["init", "--here", "--force", *args])

    assert result.exit_code == 0, result.output
    assert IntegrationManifest.load("codex", project).is_recovered(rel)


def _init_args(key: str) -> list[str]:
    args = ["--integration", key, "--script", "sh", "--ignore-agent-tools", "--non-interactive"]
    if key == "generic":
        args += ["--integration-options", "--commands-dir .myagent/commands/"]
    return args


def _fail_init_at(monkeypatch, failure: str, key: str) -> None:
    """Make ``init`` raise after setup(), at its manifest save, or at its state write."""
    from specify_cli.integrations import get_integration, helpers
    from specify_cli.integrations.manifest import IntegrationManifest

    def fail(*args, **kwargs):
        raise OSError("disk full")

    if failure == "setup":
        integration_class = type(get_integration(key))
        real_setup = integration_class.setup

        def setup(self, *args, **kwargs):
            real_setup(self, *args, **kwargs)
            fail()

        monkeypatch.setattr(integration_class, "setup", setup)
    elif failure == "manifest":
        real_save = IntegrationManifest.save

        def save(self, *args, **kwargs):
            if self.key == key:
                fail()
            return real_save(self, *args, **kwargs)

        monkeypatch.setattr(IntegrationManifest, "save", save)
    elif failure == "manifest-write":
        from specify_cli.integrations import manifest as manifest_module

        real_mkstemp = manifest_module.tempfile.mkstemp

        def mkstemp(*args, **kwargs):
            prefix = kwargs.get("prefix", args[1] if len(args) > 1 else "")
            if f".{key}.manifest.json." in str(prefix):
                fail()
            return real_mkstemp(*args, **kwargs)

        monkeypatch.setattr(manifest_module.tempfile, "mkstemp", mkstemp)
    else:
        monkeypatch.setattr(helpers, "save_integration_json", fail)


def _existing_target(tmp_path: Path, monkeypatch, existing: str, key: str) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    (project / "README.md").write_text("user file\n", encoding="utf-8")
    # A user settings file some integrations merge into (Copilot).
    (project / ".vscode").mkdir()
    (project / ".vscode" / "settings.json").write_text('{"editor.tabSize": 2}\n', encoding="utf-8")
    if existing == "project":
        monkeypatch.chdir(project)
        result = CliRunner().invoke(app, ["init", "--here", "--force", *_init_args(key)])
        assert result.exit_code == 0, result.output
    return project


@pytest.mark.parametrize("existing", ["project", "plain"])
@pytest.mark.parametrize("failure", ["setup", "manifest", "manifest-write", "state"])
def test_init_here_rolls_back_when_it_fails_before_committing(tmp_path, monkeypatch, existing, failure):
    """``init --here`` that fails before its manifest and state commit restores the directory."""
    project = _existing_target(tmp_path, monkeypatch, existing, "claude")
    if existing == "project":
        skills = project / ".claude" / "skills"
        (skills / "speckit-plan" / "SKILL.md").write_text("# user customization\n", encoding="utf-8")
        (skills / "speckit-tasks" / "SKILL.md").unlink()
        (skills / "speckit-tasks").rmdir()
    before = _tree(project)
    _fail_init_at(monkeypatch, failure, "claude")

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["init", "--here", "--force", *_init_args("claude")])

    assert result.exit_code != 0
    assert "disk full" in result.output
    assert _tree(project) == before


def _builtin_keys() -> list[str]:
    from specify_cli.integrations._lifecycle import BUILTIN_INTEGRATION_KEYS

    return sorted(BUILTIN_INTEGRATION_KEYS)


@pytest.mark.parametrize("existing", ["project", "plain"])
@pytest.mark.parametrize("key", _builtin_keys())
def test_init_here_rolls_back_a_failed_setup_for_every_builtin(
    tmp_path, monkeypatch, key, existing, isolated_init_home,
):
    """No built-in integration writes outside what the init journal can restore."""
    import json as _json

    project = _existing_target(tmp_path, monkeypatch, existing, key)
    manifest = project / ".specify" / "integrations" / f"{key}.manifest.json"
    if manifest.exists():
        # A user edit to a generated file shows whether setup() rewrote it.
        for relative in sorted(_json.loads(manifest.read_text(encoding="utf-8"))["files"]):
            (project / relative).write_text("user edit\n", encoding="utf-8")
            break
    home_skills = isolated_init_home / ".hermes" / "skills"
    if key == "hermes" and existing == "project":
        # Hermes writes its skills under the home directory, not the project.
        customized = sorted(home_skills.rglob("SKILL.md"))[0]
        customized.write_text("# user customization\n", encoding="utf-8")
    before = _tree(project)
    before_home = _tree(isolated_init_home)
    _fail_init_at(monkeypatch, "setup", key)

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["init", "--here", "--force", *_init_args(key)])

    assert result.exit_code != 0
    assert "disk full" in result.output
    assert _tree(project) == before
    assert _tree(isolated_init_home) == before_home
    if key == "hermes" and existing == "project":
        assert customized.read_text(encoding="utf-8") == "# user customization\n"


# Bob's and Copilot's default layouts never call list_command_templates().
@pytest.mark.parametrize("key", [key for key in _builtin_keys() if key not in {"bob", "copilot"}])
def test_init_here_rollback_removes_a_commands_dir_created_before_the_first_write(
    tmp_path, monkeypatch, key, isolated_init_home,
):
    """A setup() that fails after creating its commands directory leaves none of it behind."""
    from specify_cli.integrations import get_integration

    project = _existing_target(tmp_path, monkeypatch, "plain", key)
    before = _tree(project)
    before_home = _tree(isolated_init_home)
    # Reading the first template fails after setup() has created the directory.
    missing = tmp_path / "templates" / "plan.md"
    monkeypatch.setattr(type(get_integration(key)), "list_command_templates", lambda self: [missing])

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["init", "--here", "--force", *_init_args(key)])

    assert result.exit_code != 0
    assert _tree(project) == before
    # Hermes creates its skills directory, and its parents, under the home directory.
    assert _tree(isolated_init_home) == before_home


@pytest.mark.parametrize("key", ["generic", "gemini", "forge", "rovodev"])
def test_init_here_rollback_keeps_an_empty_directory_it_did_not_create(tmp_path, monkeypatch, key):
    """Rollback removes only the directories its own operation created, not every new empty one."""
    from specify_cli.integrations import get_integration

    project = _existing_target(tmp_path, monkeypatch, "plain", key)
    before_files, before_directories = _tree(project)
    folder = ".myagent/commands" if key == "generic" else get_integration(key).config["folder"]
    unrelated = project / folder / "user-notes"
    missing = tmp_path / "templates" / "plan.md"

    def templates(self):
        # Another process creates an empty directory under a journal scope
        # after the census, then setup() fails before its first write.
        unrelated.mkdir(parents=True, exist_ok=True)
        return [missing]

    monkeypatch.setattr(type(get_integration(key)), "list_command_templates", templates)

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["init", "--here", "--force", *_init_args(key)])

    assert result.exit_code != 0
    assert unrelated.is_dir()
    kept = {
        path.relative_to(project).as_posix()
        for path in (unrelated, *unrelated.parents) if project in path.parents
    }
    assert _tree(project) == (before_files, before_directories | kept)


def test_init_here_refuses_an_existing_generic_output_symlink_without_following_it(tmp_path, monkeypatch):
    """The fork refuses to record a symlinked output; the link and its target stay intact."""
    project = _existing_target(tmp_path, monkeypatch, "plain", "generic")
    commands = project / ".myagent" / "commands"
    commands.mkdir(parents=True)
    target = project / "shared-plan.md"
    target.write_text("user plan\n", encoding="utf-8")
    _symlink_or_skip(commands / "speckit.plan.md", target)

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["init", "--here", "--force", *_init_args("generic")])

    assert result.exit_code == 1, result.output
    assert "Refusingtousesymlinkedmanifestpath" in re.sub(r"[\s\u2500-\u257f]", "", _strip(result.output))
    assert (commands / "speckit.plan.md").is_symlink()
    assert target.read_text(encoding="utf-8") == "user plan\n"


def test_init_here_runs_unjournalled_when_a_scope_is_a_symlink(tmp_path, monkeypatch):
    """A layout the journal cannot cover keeps initializing as it did before."""
    project = _existing_target(tmp_path, monkeypatch, "project", "claude")
    shared = tmp_path / "shared-extensions"
    shared.mkdir()
    extensions = project / ".specify" / "extensions"
    if extensions.exists():
        shutil.rmtree(extensions)
    _symlink_or_skip(extensions, shared, directory=True)
    from specify_cli.integrations import _lifecycle

    entered = []
    real_journalled = _lifecycle._journalled

    def journalled(*args, **kwargs):
        entered.append(args[0])
        return real_journalled(*args, **kwargs)

    monkeypatch.setattr(_lifecycle, "_journalled", journalled)

    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["init", "--here", "--force", *_init_args("claude")])

    assert result.exit_code == 0, result.output
    assert extensions.is_symlink()
    assert entered == []


@pytest.mark.parametrize("failure", ["setup", "state"])
def test_init_into_a_new_directory_removes_it_when_it_fails(tmp_path, monkeypatch, failure):
    """A fresh ``init <name>`` keeps cleaning up the directory it created."""
    _fail_init_at(monkeypatch, failure, "claude")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["init", "proj", *_init_args("claude")])

    assert result.exit_code != 0
    assert "disk full" in result.output
    assert not (tmp_path / "proj").exists()


def test_init_force_registers_extensions_in_the_new_generic_commands_dir(tmp_path, monkeypatch):
    """Re-registration after ``init --force`` follows the new ``--commands-dir``."""
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.chdir(project)
    base = ["--integration", "generic", "--script", "sh", "--ignore-agent-tools", "--non-interactive"]
    result = CliRunner().invoke(
        app, ["init", "--here", "--force", *base, "--integration-options", "--commands-dir .old/commands/"]
    )
    assert result.exit_code == 0, result.output
    result = CliRunner().invoke(app, ["extension", "add", "git"])
    assert result.exit_code == 0, result.output
    old_artifacts = sorted((project / ".old" / "commands").glob("speckit.git.*"))
    assert old_artifacts, "precondition: the extension registered into the first commands dir"
    for artifact in old_artifacts:
        artifact.unlink()

    result = CliRunner().invoke(
        app, ["init", "--here", "--force", *base, "--integration-options", "--commands-dir .new/commands/"]
    )

    assert result.exit_code == 0, result.output
    assert sorted(path.name for path in (project / ".new" / "commands").glob("speckit.git.*")) == [
        path.name for path in old_artifacts
    ]
    assert not list((project / ".old" / "commands").glob("speckit.git.*"))
