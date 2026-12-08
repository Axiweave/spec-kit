"""specify feature created finds the one feature whose spec.md changed since a time."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from typer.testing import CliRunner

from specify_cli import app


def test_exactly_one_changed_feature_or_an_error(tmp_path, monkeypatch):
    for key in ("SPECIFY_INIT_DIR", "SPECIFY_FEATURE_DIRECTORY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "repo"
    (root / ".specify").mkdir(parents=True)
    (root / ".specify/init-options.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(root)
    old = root / "specs/001-old/spec.md"
    old.parent.mkdir(parents=True)
    old.write_text("# old\n", encoding="utf-8")
    os.utime(old, (1_000_000, 1_000_000))
    since = datetime.now(timezone.utc).isoformat()

    def created():
        return CliRunner().invoke(app, ["feature", "created", "--since", since])

    none = created()
    assert none.exit_code == 1
    assert none.stderr == f"Error: expected one feature with a spec.md changed since {since}, found 0.\n"

    (root / "specs/002-new").mkdir()
    (root / "specs/002-new/spec.md").write_text("# new\n", encoding="utf-8")
    one = created()
    assert one.exit_code == 0, one.output
    assert json.loads(one.stdout) == {"path": "specs/002-new"}

    old.write_text("# changed\n", encoding="utf-8")
    two = created()
    assert two.exit_code == 1
    assert "found 2: " in two.stderr
