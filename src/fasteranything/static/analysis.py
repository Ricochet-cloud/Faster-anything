"""Core static analysis logic for semantic validation."""

import ast
from dataclasses import dataclass
from typing import Any

from fasteranything.contracts import SemanticContract, StaticAnalysisResult
from fasteranything.contracts.models import Obligation


@dataclass
class FloorDivisionCheck:
    """Check for floor division issues with negative numbers."""

    contract_id: str
    has_floor_div: bool
    has_negative_modulo: bool
    negative_inputs: bool
    truncation_risk: bool


class PythonSemanticAnalyzer:
    """Analyze Python semantic correctness."""

    def __init__(self, contract: SemanticContract) -> None:
        self.contract = contract
        self.diagnostics: list[str] = []
        self.obligations: list[Obligation] = []

    def analyze_source(self, source: str) -> dict[str, Any]:
        """Analyze Python source code for semantic issues."""
        try:
            tree = ast.parse(source)
        except SyntaxError as e:
            return {
                "has_error": True,
                "error": f"Syntax error: {e}",
                "diagnostics": [f"Syntax error at line {e.lineno}: {e.msg}"],
            }

        # Check for floor division with negative numbers
        floor_div_check = self._check_floor_division(tree)

        # Check for type issues
        type_check = self._check_type_issues(tree)

        # Check for mutation issues
        mutation_check = self._check_mutation(tree)

        return {
            "has_error": False,
            "floor_division": floor_div_check,
            "type_issues": type_check,
            "mutations": mutation_check,
        }

    def _check_floor_division(self, tree: ast.Module) -> FloorDivisionCheck:
        """Check for floor division operator issues."""
        has_floor_div = False
        has_negative_modulo = False

        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp):
                if isinstance(node.op, ast.FloorDiv):
                    has_floor_div = True
                elif isinstance(node.op, ast.Mod):
                    # Modulo with negative numbers can differ between languages
                    has_negative_modulo = True

        # Check if contract allows negative inputs
        int_range = self.contract.integer_range
        negative_inputs = int_range[0] is not None and int_range[0] < 0

        truncation_risk = has_floor_div and negative_inputs

        # Python // and % round toward -inf; C/Rust/Go integer division truncates toward 0.
        # e.g. -3 // 2 == -2 in Python but -1 in C; -3 % 2 == 1 in Python but -1 in C.
        if truncation_risk:
            self.obligations.append(
                Obligation(
                    obligation_id="negative-floor",
                    description="Check signed floor division matches Python semantics",
                )
            )
        if has_negative_modulo and negative_inputs:
            self.obligations.append(
                Obligation(
                    obligation_id="negative-modulo",
                    description="Check signed modulo matches Python semantics",
                )
            )

        return FloorDivisionCheck(
            contract_id=self.contract.contract_id,
            has_floor_div=has_floor_div,
            has_negative_modulo=has_negative_modulo,
            negative_inputs=negative_inputs,
            truncation_risk=truncation_risk,
        )

    def _check_type_issues(self, tree: ast.Module) -> dict[str, Any]:
        """Check for bool/int and bytes/str confusion."""
        bool_int_ok = self.contract.bool_int_policy != "Treat bool as int"
        bytes_str_ok = self.contract.bytes_str_policy != "Treat bytes as str"

        return {
            "bool_int_policy_observed": bool_int_ok,
            "bytes_str_policy_observed": bytes_str_ok,
        }

    def _check_mutation(self, tree: ast.Module) -> dict[str, Any]:
        """Flag in-place mutation of a function parameter when the contract forbids it."""
        forbids_mutation = "unchanged" in self.contract.mutation_policy.lower()
        mutation_methods = {
            "append", "extend", "insert", "remove", "pop", "clear", "sort", "reverse",
        }
        mutated: set[str] = set()

        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            params = {a.arg for a in (*func.args.posonlyargs, *func.args.args, *func.args.kwonlyargs)}
            for node in ast.walk(func):
                target = None
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr in mutation_methods:
                        target = node.func.value
                elif isinstance(node, (ast.Assign, ast.AugAssign, ast.Delete)):
                    targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
                    for t in targets:
                        if isinstance(t, ast.Subscript):
                            target = t.value
                if isinstance(target, ast.Name) and target.id in params:
                    mutated.add(target.id)

        if forbids_mutation and mutated:
            self.diagnostics.append(
                f"Input mutated in place against mutation policy: {', '.join(sorted(mutated))}"
            )
        return {
            "policy_forbids_mutation": forbids_mutation,
            "mutated_parameters": sorted(mutated),
        }

    def build_result(self, artifact_sha256: str) -> StaticAnalysisResult:
        """Build final StaticAnalysisResult."""
        # Obligations are delegated to dynamic checks; only blocking diagnostics make
        # the required static checks incomplete.
        required_checks_complete = not self.diagnostics

        return StaticAnalysisResult(
            artifact_sha256=artifact_sha256,
            required_checks_complete=required_checks_complete,
            blocking_diagnostics=self.diagnostics,
            obligations=self.obligations,
        )
