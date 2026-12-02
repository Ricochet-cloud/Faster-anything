import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

GOLDEN = Path(__file__).resolve().parents[2] / "examples" / "golden"


def cli(project, *args):
    output = subprocess.check_output([sys.executable, "main.py", *args], cwd=GOLDEN / project)
    return json.loads(output)


def test_floor_and_fallback():
    project = "01_floor_div_trap"
    assert cli(project) == {"value": -1}
    observed = cli(project, "--all-fallback")
    assert observed["value"] == -1 and observed["fallback_calls"] == 1
    assert not (observed["native_calls"] > 0)


def test_floor_contract():
    spec = importlib.util.spec_from_file_location("golden_floor", GOLDEN / "01_floor_div_trap/main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.sum_half_floor([]) == 0
    assert module.sum_half_floor([-100, 100]) == 0
    assert module.sum_half_floor([1] * 4096) == 0
    for invalid in ([True], [100.0], [-101], [101], [1] * 4097, (1, 2)):
        with pytest.raises(ValueError):
            module.sum_half_floor(invalid)


@pytest.mark.parametrize("project", ["02_compute_kernel", "03_io_or_builtin_control"])
def test_end_to_end_workload(project):
    references = json.loads((GOLDEN / project / "expected.json").read_text(encoding="utf-8"))
    for name, expected in references.items():
        assert cli(project, name) == expected
