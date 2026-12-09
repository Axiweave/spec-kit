"""Shared test helpers for the Spec Kit test suite."""

import inspect
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from specify_cli.presets import PresetRegistry

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def _has_working_bash() -> bool:
    """Check whether a functional native bash is available.

    On Windows, ``subprocess.run(["bash", ...])`` uses CreateProcess,
    which searches System32 *before* PATH — so it may find the WSL
    launcher even when Git-for-Windows bash appears first in PATH via
    ``shutil.which``.  We therefore probe with bare ``"bash"`` (the
    same way test helpers invoke it) to get an accurate result.

    On Windows, only Git-for-Windows bash (MSYS2/MINGW) is accepted.
    The WSL launcher is rejected because it runs in a separate Linux
    filesystem and cannot handle native Windows paths used by the
    test fixtures.

    Set SPECKIT_TEST_BASH=1 to force-enable bash tests regardless.
    """
    if os.environ.get("SPECKIT_TEST_BASH") == "1":
        return True
    if shutil.which("bash") is None:
        return False
    # Probe with bare "bash" — same as the test helpers — so that
    # Windows CreateProcess resolution order is respected.
    try:
        r = subprocess.run(
            ["bash", "-c", "echo ok"],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode != 0 or "ok" not in r.stdout:
            return False
    except (OSError, subprocess.TimeoutExpired):
        return False
    # On Windows, verify we have MSYS/MINGW bash (Git for Windows),
    # not the WSL launcher which can't handle native paths.
    if sys.platform == "win32":
        try:
            u = subprocess.run(
                ["bash", "-c", "uname -s"],
                capture_output=True, text=True, timeout=5,
            )
            kernel = u.stdout.strip().upper()
            if not any(k in kernel for k in ("MSYS", "MINGW", "CYGWIN")):
                return False
        except (OSError, subprocess.TimeoutExpired):
            return False
    return True


HAS_BASH = _has_working_bash()

requires_bash = pytest.mark.skipif(
    not HAS_BASH, reason="working bash not available"
)


def install_preset(
    project_root: Path, pack_id: str, provides: dict, priority: int = 10
) -> Path:
    """Create a registered preset with a validated modern manifest."""
    pack_dir = project_root / ".specify" / "presets" / pack_id
    pack_dir.mkdir(parents=True)
    templates: list[dict[str, str]] = []

    def _default_file(kind: str, name: str) -> str:
        if kind == "command":
            return f"commands/{name}.md"
        if kind == "script":
            return f"scripts/{name}.sh"
        return f"templates/{name}.md"

    for entry in provides.get("templates", []):
        if not isinstance(entry, dict):
            continue
        entry_type = entry.get("type", "template")
        if not isinstance(entry_type, str) or entry_type not in (
            "command",
            "template",
            "script",
        ):
            continue
        name = entry.get("name")
        if not isinstance(name, str):
            continue
        normalized = dict(entry)
        normalized["type"] = entry_type
        normalized.setdefault("file", _default_file(entry_type, name))
        templates.append(normalized)

    for kind_key, entry_type in (("commands", "command"), ("scripts", "script")):
        for entry in provides.get(kind_key, []):
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if not isinstance(name, str):
                continue
            normalized = dict(entry)
            normalized["type"] = entry_type
            normalized.setdefault("file", _default_file(entry_type, name))
            templates.append(normalized)

    manifest = {
        "schema_version": "1.0",
        "preset": {
            "id": pack_id,
            "name": f"Test preset {pack_id}",
            "version": "1.0.0",
            "description": f"Test preset {pack_id}",
        },
        "requires": {"speckit_version": ">=1.0.0"},
        "provides": {"templates": templates},
    }
    (pack_dir / "preset.yml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    PresetRegistry(project_root / ".specify" / "presets").add(
        pack_id, {"priority": priority, "version": "1.0.0"}
    )
    return pack_dir


def strip_ansi(text: str) -> str:
    """Remove ANSI escape codes from Rich-formatted CLI output."""
    return _ANSI_ESCAPE_RE.sub("", text)


# ---------------------------------------------------------------------------
# Auth config isolation — prevents tests from reading ~/.specify/auth.json
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolate_auth_config(monkeypatch):
    """Ensure no test reads the real ~/.specify/auth.json."""
    from specify_cli.authentication import http as _auth_http
    monkeypatch.setattr(_auth_http, "_config_override", [])
    # Also clear the per-process cache so tests that unset _config_override
    # won't see a previously cached real-file result.
    monkeypatch.setattr(_auth_http, "_config_cache", None)


@pytest.fixture(autouse=True)
def _drop_leaked_integration_method_patches():
    """Remove what undoing ``monkeypatch.setattr(integration, "<method>", ...)`` leaves.

    The undo stores the bound method on the registry singleton, where it
    shadows every later class-level patch of that method.
    """
    from specify_cli.integrations import INTEGRATION_REGISTRY

    for integration in INTEGRATION_REGISTRY.values():
        for name, value in list(vars(integration).items()):
            if inspect.ismethod(value) and value.__self__ is integration:
                delattr(integration, name)


@pytest.fixture(autouse=True)
def _strip_pi_env(monkeypatch):
    """Drop any inherited PI_* vars for every test.

    An omp session exports PI_CODING_AGENT_DIR and PI_CONFIG_DIR. The OMP
    integration reads them before HOME, so tests run from omp would see and
    write the developer's real agent directory."""
    for key in [k for k in os.environ if k.startswith("PI_")]:
        monkeypatch.delenv(key, raising=False)



@pytest.fixture(autouse=True)
def _strip_specify_env(monkeypatch):
    """Drop any inherited SPECIFY_* vars for every test.

    The Python CLI's project resolver (`require_specify_project`) now honors
    SPECIFY_INIT_DIR, and the shell resolvers honor SPECIFY_FEATURE* — so a
    developer or CI runner with any SPECIFY_* var exported would silently
    retarget (or hard-error) the many command/script tests that resolve a
    project. Stripping them here keeps resolution tests deterministic; a test
    that wants an override sets it explicitly via monkeypatch afterwards."""
    for key in [k for k in os.environ if k.startswith("SPECIFY_")]:
        monkeypatch.delenv(key, raising=False)
    for key in list(os.environ):
        if key.startswith("SPECKIT_INTEGRATION_") and (
            key.endswith("_EXTRA_ARGS") or key.endswith("_EXECUTABLE")
        ):
            monkeypatch.delenv(key, raising=False)


def _isolate_user_env(monkeypatch: pytest.MonkeyPatch, base: Path) -> None:
    """Point home, user config/data dirs, and global git config under *base*."""
    home = base / "home"
    dirs = {
        "HOME": home,
        "USERPROFILE": home,
        "XDG_CACHE_HOME": base / "cache",
        "XDG_CONFIG_HOME": base / "config",
        "XDG_DATA_HOME": base / "data",
        "XDG_STATE_HOME": base / "state",
        "APPDATA": base / "roaming",
        "LOCALAPPDATA": base / "local",
    }
    for name, path in dirs.items():
        path.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(path))
    gitconfig = base / "gitconfig"
    gitconfig.write_text(
        "[user]\n\tname = Spec Kit Tests\n\temail = tests@example.com\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # Script tests run bash helpers that call python3. Use this interpreter, which has the test dependencies.
    monkeypatch.setenv("PATH", os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")]))


@pytest.fixture(scope="session", autouse=True)
def _isolate_user_env_session(tmp_path_factory):
    """Isolate the user environment for module-/package-scoped fixtures too."""
    monkeypatch = pytest.MonkeyPatch()
    _isolate_user_env(monkeypatch, tmp_path_factory.mktemp("session-user-env"))
    yield
    monkeypatch.undo()


@pytest.fixture(autouse=True)
def _isolate_user_env_per_test(monkeypatch, tmp_path_factory):
    """Give each test a fresh home so a real user config or git identity never leaks in."""
    _isolate_user_env(monkeypatch, tmp_path_factory.mktemp("user-env"))


@pytest.fixture
def clean_environ(monkeypatch):
    """Strip any real GH_TOKEN / GITHUB_TOKEN from the test environment."""
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


def _fake_self_upgrade_argv0(monkeypatch, tmp_path, env_name, path_parts):
    """Create a fake executable under tmp_path and point sys.argv[0] at it."""
    monkeypatch.setenv(env_name, str(tmp_path))
    fake_dir = tmp_path.joinpath(*path_parts)
    fake_dir.mkdir(parents=True)
    fake_specify = fake_dir / ("specify.exe" if os.name == "nt" else "specify")
    fake_specify.write_text("#!/usr/bin/env python\n")
    fake_specify.chmod(0o755)
    monkeypatch.setattr("sys.argv", [str(fake_specify)])
    return fake_specify


@pytest.fixture
def uv_tool_argv0(monkeypatch, tmp_path):
    """Point sys.argv[0] at a simulated `uv tool` install path under tmp HOME."""
    if os.name == "nt":
        return _fake_self_upgrade_argv0(
            monkeypatch, tmp_path, "LOCALAPPDATA", ("uv", "tools", "specify-cli", "bin")
        )
    return _fake_self_upgrade_argv0(
        monkeypatch,
        tmp_path,
        "HOME",
        (".local", "share", "uv", "tools", "specify-cli", "bin"),
    )


@pytest.fixture
def pipx_argv0(monkeypatch, tmp_path):
    """Point sys.argv[0] at a simulated pipx install path under tmp HOME."""
    if os.name == "nt":
        return _fake_self_upgrade_argv0(
            monkeypatch, tmp_path, "LOCALAPPDATA", ("pipx", "venvs", "specify-cli", "bin")
        )
    return _fake_self_upgrade_argv0(
        monkeypatch, tmp_path, "HOME", (".local", "pipx", "venvs", "specify-cli", "bin")
    )


@pytest.fixture
def uvx_ephemeral_argv0(monkeypatch, tmp_path):
    """Point sys.argv[0] at a simulated uvx ephemeral-cache path under tmp HOME."""
    if os.name == "nt":
        return _fake_self_upgrade_argv0(
            monkeypatch,
            tmp_path,
            "LOCALAPPDATA",
            ("uv", "cache", "archive-v0", "abc123", "bin"),
        )
    return _fake_self_upgrade_argv0(
        monkeypatch, tmp_path, "HOME", (".cache", "uv", "archive-v0", "abc123", "bin")
    )


@pytest.fixture
def unsupported_argv0(monkeypatch, tmp_path):
    """Point sys.argv[0] at a path that does not match any installer prefix."""
    return _fake_self_upgrade_argv0(
        monkeypatch, tmp_path, "HOME", ("random", "location", "bin")
    )
