"""Offline CLI checks for one-run model recommendations."""

import shlex

import pytest
from typer.testing import CliRunner

from paperfessor.cli import app as cli


@pytest.mark.parametrize("group", [None, "phd", "MS", "ug"])
def test_pick_suggests_run_arguments_without_saving(tmp_path, monkeypatch, group):
    monkeypatch.chdir(tmp_path)
    config = tmp_path / ".env"
    config.write_bytes(b"PAPERFESSOR_MODEL=original\nPAPERFESSOR_PHD_MODEL=original-phd\n")
    before = config.read_bytes()
    settings = cli.load_settings()
    initial = settings.model_dump()
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "list_models", lambda *_: ["demo model:7b"])
    args = ["models", "pick", "--provider", "ollama"]
    if group:
        args.extend(["--group", group])
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert "recommended" in result.output.lower()
    assert "not saved" in result.output.lower()
    assert "paperfessor run" in result.output
    flag = f"--{group.lower()}-model" if group else "--model"
    assert shlex.split(result.output.splitlines()[-1]) == [
        "--provider", "ollama", flag, "demo model:7b"
    ]
    assert settings.model_dump() == initial
    assert config.read_bytes() == before


def test_pick_uses_configured_provider_and_does_not_create_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PAPERFESSOR_PROVIDER", "ollama")
    monkeypatch.setattr(cli, "list_models", lambda *_: ["demo:7b"])
    result = CliRunner().invoke(cli.app, ["models", "pick", "--group", "phd"])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1] == "--phd-model demo:7b"
    assert not (tmp_path / ".env").exists()
