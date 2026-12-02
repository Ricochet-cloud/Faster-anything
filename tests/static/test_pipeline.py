"""End-to-end and semantic tests for the static pipeline (01_floor_div_trap)."""

import json
import shutil
from pathlib import Path

import pytest

from fasteranything.contracts import CheckStatus, SemanticContract
from fasteranything.contracts.transitions import validate_static_to_dynamic
from fasteranything.static.analysis import PythonSemanticAnalyzer
from fasteranything.static.cli import main

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures" / "contracts"


def _contract(**overrides) -> SemanticContract:
    data = json.loads((FIXTURES / "static.request.json").read_text(encoding="utf-8"))
    contract = data["payload"]["semantic_contract"]
    contract.update(overrides)
    return SemanticContract.model_validate(contract)


def _ids(analyzer: PythonSemanticAnalyzer) -> list[str]:
    return [o.obligation_id for o in analyzer.obligations]


# --- Python semantics the checks rely on -------------------------------------------------

def test_python_floor_semantics_differ_from_truncation():
    assert -3 // 2 == -2 and int(-3 / 2) == -1          # floor vs truncate toward 0
    assert -3 % 2 == 1                                  # C/Rust/Go give -1
    xs = [-3, 2]
    assert sum(x // 2 for x in xs) == -1                # golden case expected value
    assert sum(int(x / 2) for x in xs) == 0             # what a truncating port returns


# --- semantic checks ---------------------------------------------------------------------

def test_floor_division_with_negative_range_delegates_obligation():
    analyzer = PythonSemanticAnalyzer(_contract())
    analyzer.analyze_source("def f(xs):\n    return sum(x // 2 for x in xs)\n")
    assert _ids(analyzer) == ["negative-floor"]
    assert analyzer.diagnostics == []


def test_floor_division_with_non_negative_range_needs_no_obligation():
    analyzer = PythonSemanticAnalyzer(_contract(integer_range=[0, 100]))
    analyzer.analyze_source("def f(xs):\n    return sum(x // 2 for x in xs)\n")
    assert _ids(analyzer) == []


def test_modulo_with_negative_range_delegates_obligation():
    analyzer = PythonSemanticAnalyzer(_contract())
    analyzer.analyze_source("def f(x):\n    return x % 3\n")
    assert _ids(analyzer) == ["negative-modulo"]


def test_golden_floor_div_trap_source():
    source = (ROOT / "examples" / "golden" / "01_floor_div_trap" / "main.py").read_text(
        encoding="utf-8"
    )
    analyzer = PythonSemanticAnalyzer(_contract())
    analyzer.analyze_source(source)
    assert "negative-floor" in _ids(analyzer)
    assert analyzer.diagnostics == []


@pytest.mark.parametrize("body", ["xs.append(1)", "xs.sort()", "xs[0] = 1", "del xs[0]"])
def test_input_mutation_is_blocking(body):
    analyzer = PythonSemanticAnalyzer(_contract())
    analyzer.analyze_source(f"def f(xs):\n    {body}\n    return 0\n")
    assert analyzer.diagnostics and "xs" in analyzer.diagnostics[0]


def test_local_list_mutation_is_allowed():
    analyzer = PythonSemanticAnalyzer(_contract())
    analyzer.analyze_source("def f(xs):\n    out = []\n    out.append(1)\n    return out\n")
    assert analyzer.diagnostics == []


def test_syntax_error_is_reported():
    result = PythonSemanticAnalyzer(_contract()).analyze_source("def f(:\n")
    assert result["has_error"]


# --- CLI end to end ----------------------------------------------------------------------

@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    shutil.copytree(FIXTURES / "workspace", tmp_path, dirs_exist_ok=True)
    return tmp_path


def _run(workspace: Path, request_file: Path) -> tuple[int, Path]:
    request = workspace / "request.json"
    shutil.copy(request_file, request)
    response = workspace / "response.json"
    code = main(["--request", str(request), "--response", str(response)])
    return code, response


def test_cli_matches_reference_static_response(workspace: Path):
    code, response_path = _run(workspace, FIXTURES / "static.request.json")
    assert code == 0
    response = json.loads(response_path.read_text(encoding="utf-8"))
    reference = json.loads((FIXTURES / "static.response.json").read_text(encoding="utf-8"))

    assert response["status"] == CheckStatus.PASS == reference["status"]
    assert response["fixture"] is False
    got, want = response["payload"], reference["payload"]
    assert got["artifact_sha256"] == want["artifact_sha256"]
    assert got["required_checks_complete"] is want["required_checks_complete"] is True
    assert got["blocking_diagnostics"] == want["blocking_diagnostics"] == []
    assert [o["obligation_id"] for o in got["obligations"]] == ["negative-floor"]


def test_cli_response_authorizes_dynamic_request(workspace: Path):
    code, response_path = _run(workspace, FIXTURES / "static.request.json")
    assert code == 0
    static_request = json.loads((FIXTURES / "static.request.json").read_text(encoding="utf-8"))
    dynamic_request = json.loads((FIXTURES / "dynamic.request.json").read_text(encoding="utf-8"))
    response = json.loads(response_path.read_text(encoding="utf-8"))
    bound = validate_static_to_dynamic(static_request, response, dynamic_request)
    assert bound.payload["obligation_ids"] == ["negative-floor"]


@pytest.mark.parametrize("name", ["hash", "path"])
def test_cli_integrity_violations_exit_3(workspace: Path, name: str):
    code, response_path = _run(workspace, FIXTURES / "negative" / f"{name}.request.json")
    assert code == 3
    assert not response_path.exists()


def test_cli_tampered_workspace_file_exits_3(workspace: Path):
    (workspace / "baseline" / "main.py").write_text("def f(xs):\n    return 0\n", encoding="utf-8")
    code, _ = _run(workspace, FIXTURES / "static.request.json")
    assert code == 3


def test_cli_bad_arguments_exit_2(tmp_path: Path):
    assert main(["--request", str(tmp_path / "x.json")]) == 2
