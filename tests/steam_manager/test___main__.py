"""Tests for running the package as ``python -m steam_manager``."""

import importlib
import runpy

import pytest


def test_the_package_runs_the_command_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``python -m steam_manager --help`` prints the commands and succeeds."""
    monkeypatch.setattr("sys.argv", ["steam-manager", "--help"])

    with pytest.raises(SystemExit) as caught:
        runpy.run_module("steam_manager", run_name="__main__")

    assert caught.value.code == 0
    assert "profile" in capsys.readouterr().out


def test_importing_the_module_runs_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    """Only running the package starts the command line: the docs import every module."""
    importlib.import_module("steam_manager.__main__")

    assert capsys.readouterr().out == ""
