import os
import subprocess
import sys

import pytest

from fasteranything.cli import main


@pytest.mark.parametrize("name", ["profile", "optimize", "inspect", "export", "gui"])
def test_reserved_commands(name, capsys):
    assert main([name]) == 2
    assert "NOT_CONFIGURED" in capsys.readouterr().err


def test_module_entrypoint():
    result = subprocess.run(
        [sys.executable, "-m", "fasteranything", "--help"], capture_output=True, check=True,
    )
    assert b"selftest" in result.stdout


@pytest.mark.parametrize(("command", "expected", "marker"), [
    ("selftest", 0, b"SELFTEST OK"),
    ("doctor", 0, b"Core tools"),
    ("optimize", 2, b"NOT_CONFIGURED"),
])
def test_redirected_windows_output(command, expected, marker):
    result = subprocess.run(
        [sys.executable, "-m", "fasteranything", command],
        env={**os.environ, "PYTHONIOENCODING": "cp1252:strict"},
        capture_output=True, timeout=60,
    )
    assert result.returncode == expected, result.stderr
    assert marker in result.stdout + result.stderr
