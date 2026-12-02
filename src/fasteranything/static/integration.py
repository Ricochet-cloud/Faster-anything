"""Integration analyzer - orchestrates full static analysis pipeline."""

from pathlib import Path
from typing import Any

from fasteranything.contracts import (
    RequestEnvelope, StaticAnalysisResult, Obligation, CheckStatus
)

from .artifact_validator import ArtifactValidator
from .wrapper_analyzer import WrapperAnalyzer
from .analysis import PythonSemanticAnalyzer


class StaticAnalysisPipeline:
    """Orchestrates the complete static analysis pipeline."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace.resolve()
        self.diagnostics: list[str] = []
        self.obligations: list[Obligation] = []

    def run(self, envelope: RequestEnvelope) -> StaticAnalysisResult:
        """
        Run full static analysis pipeline.

        Steps:
        1. Validate candidate artifacts (files exist, hashes match)
        2. Analyze Python source for semantic issues
        3. Analyze wrapper for correctness
        4. Combine results and determine obligations
        5. Build final StaticAnalysisResult
        """
        self.diagnostics.clear()
        self.obligations.clear()

        request = envelope.request
        payload = envelope.payload
        candidate = payload.artifact
        semantic_contract = payload.semantic_contract
        source_manifest = payload.source_manifest

        # Step 1: Validate artifacts
        validator = ArtifactValidator(self.workspace)

        # Get all snapshot file paths
        all_snapshot_files = [
            self.workspace / fd.path for fd in source_manifest.files
        ]

        if not validator.validate(candidate, all_snapshot_files):
            self.diagnostics.extend(validator.get_errors())
            return StaticAnalysisResult(
                artifact_sha256=candidate.artifact_sha256,
                required_checks_complete=False,
                blocking_diagnostics=self.diagnostics,
                obligations=[],
            )

        # Step 2: Analyze Python source
        python_analyzer = PythonSemanticAnalyzer(semantic_contract)

        # Read baseline Python source
        baseline_file = None
        for fd in source_manifest.files:
            if fd.path.endswith(".py"):
                baseline_file = self.workspace / fd.path
                break

        if not baseline_file:
            self.diagnostics.append("No Python source found in source manifest")
            return StaticAnalysisResult(
                artifact_sha256=candidate.artifact_sha256,
                required_checks_complete=False,
                blocking_diagnostics=self.diagnostics,
                obligations=[],
            )

        try:
            source_code = baseline_file.read_text(encoding="utf-8")
        except (IOError, UnicodeDecodeError) as e:
            self.diagnostics.append(f"Failed to read source: {e}")
            return StaticAnalysisResult(
                artifact_sha256=candidate.artifact_sha256,
                required_checks_complete=False,
                blocking_diagnostics=self.diagnostics,
                obligations=[],
            )

        source_analysis = python_analyzer.analyze_source(source_code)

        if source_analysis.get("has_error"):
            self.diagnostics.append(source_analysis.get("error", "Unknown error"))
            return StaticAnalysisResult(
                artifact_sha256=candidate.artifact_sha256,
                required_checks_complete=False,
                blocking_diagnostics=self.diagnostics,
                obligations=[],
            )

        # Step 3: Analyze wrapper
        wrapper_analyzer = WrapperAnalyzer(semantic_contract)

        wrapper_file = self.workspace / candidate.wrapper.path
        try:
            wrapper_code = wrapper_file.read_text(encoding="utf-8")
        except (IOError, UnicodeDecodeError) as e:
            self.diagnostics.append(f"Failed to read wrapper: {e}")
            return StaticAnalysisResult(
                artifact_sha256=candidate.artifact_sha256,
                required_checks_complete=False,
                blocking_diagnostics=self.diagnostics,
                obligations=[],
            )

        wrapper_analysis = wrapper_analyzer.analyze(wrapper_code)

        if not wrapper_analysis.get("valid"):
            self.diagnostics.extend(wrapper_analysis.get("errors", []))
            return StaticAnalysisResult(
                artifact_sha256=candidate.artifact_sha256,
                required_checks_complete=False,
                blocking_diagnostics=self.diagnostics,
                obligations=[],
            )

        # Step 4: Combine results and determine obligations
        all_fallback = wrapper_analysis.get("all_fallback", False)

        if all_fallback:
            # All-fallback wrapper: required checks complete, but dynamic confirmation needed
            self.obligations.extend(python_analyzer.obligations)
        else:
            # Normal wrapper: check semantic requirements
            # If floor division is used with negative inputs, need dynamic check
            floor_div_check = source_analysis.get("floor_division", {})

            if floor_div_check.get("truncation_risk"):
                self.obligations.append(
                    Obligation(
                        obligation_id="negative-floor",
                        description="Verify floor division matches Python semantics for negative inputs",
                    )
                )

            # Check type policies
            type_check = source_analysis.get("type_issues", {})
            if not type_check.get("bool_int_policy_observed"):
                self.obligations.append(
                    Obligation(
                        obligation_id="bool-int-distinction",
                        description="Verify bool/int distinction is preserved",
                    )
                )

            # Check mutation policies
            mutation_check = source_analysis.get("mutations", {})
            if not mutation_check.get("policy_compliant") and mutation_check.get("mutation_calls_found"):
                self.diagnostics.append(
                    "FAIL: Wrapper mutates input against mutation policy"
                )

        # Step 5: Determine status
        required_checks_complete = len(self.diagnostics) == 0 and len(self.obligations) == 0

        return StaticAnalysisResult(
            artifact_sha256=candidate.artifact_sha256,
            required_checks_complete=required_checks_complete,
            blocking_diagnostics=self.diagnostics,
            obligations=self.obligations,
        )

    def get_status(self) -> CheckStatus:
        """Determine overall check status."""
        if self.diagnostics:
            return CheckStatus.FAIL
        elif self.obligations:
            return CheckStatus.INDETERMINATE
        else:
            return CheckStatus.PASS
