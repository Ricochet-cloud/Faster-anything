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
