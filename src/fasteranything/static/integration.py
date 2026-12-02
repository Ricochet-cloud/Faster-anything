"""Integration analyzer - orchestrates full static analysis pipeline."""

import ast
from pathlib import Path

from fasteranything.contracts import CheckStatus, StaticAnalysisResult, compute_request_sha256
from fasteranything.contracts.envelopes import StaticInput
from fasteranything.contracts.models import Obligation

from .analysis import PythonSemanticAnalyzer
from .artifact_validator import ArtifactValidator
from .wrapper_analyzer import WrapperAnalyzer


def artifact_digest(static_input: StaticInput) -> str:
    """Digest that binds the result to the exact candidate artifact (protocol 0.1.0)."""
    return compute_request_sha256(static_input.artifact.model_dump(mode="json"))


class StaticAnalysisPipeline:
    """Orchestrates the complete static analysis pipeline.

    Result semantics (matches fixtures/contracts/static.response.json):
    - blocking_diagnostics: definite static failures -> status FAIL
    - obligations: conditions handed to dynamic checks; they do NOT make the
      required static checks incomplete -> status PASS
    """

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace.resolve()
        self.diagnostics: list[str] = []
        self.obligations: list[Obligation] = []
        self.notes: list[str] = []

    def run(self, static_input: StaticInput) -> StaticAnalysisResult:
        self.diagnostics.clear()
        self.obligations.clear()
        self.notes.clear()
        digest = artifact_digest(static_input)
        candidate = static_input.artifact
        contract = static_input.semantic_contract

        # Step 1: artifact integrity (paths, existence, SHA256)
        validator = ArtifactValidator(self.workspace)
        if not validator.validate(candidate, []):
            self.diagnostics.extend(validator.get_errors())
            return self._result(digest, complete=False)

        # Step 2: baseline Python semantics
        baseline = next(
            (fd for fd in static_input.source_manifest.files if fd.path.endswith(".py")), None
        )
        if baseline is None:
            self.diagnostics.append("No Python source found in source manifest")
            return self._result(digest, complete=False)
        try:
            source_code = (self.workspace / baseline.path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            self.diagnostics.append(f"Failed to read source: {exc}")
            return self._result(digest, complete=False)

        analyzer = PythonSemanticAnalyzer(contract)
        source_analysis = analyzer.analyze_source(source_code)
        if source_analysis.get("has_error"):
            self.diagnostics.append(str(source_analysis.get("error", "Unknown error")))
            return self._result(digest, complete=False)
        self.diagnostics.extend(analyzer.diagnostics)

        # Step 3: wrapper (only when it is Python source; the wire format does not require it)
        wrapper_code = (self.workspace / candidate.wrapper.path).read_text(
            encoding="utf-8", errors="replace"
        )
        try:
            ast.parse(wrapper_code)
        except SyntaxError:
            self.notes.append("wrapper is not Python source; wrapper checks skipped")
        else:
            wrapper = WrapperAnalyzer(contract).analyze(wrapper_code)
            if not wrapper.get("valid"):
                self.diagnostics.extend(wrapper.get("errors", []))

        # Step 4: delegated obligations, de-duplicated by ID
        seen: set[str] = set()
        for obligation in analyzer.obligations:
            if obligation.obligation_id not in seen:
                seen.add(obligation.obligation_id)
                self.obligations.append(obligation)

        return self._result(digest, complete=True)

    def _result(self, digest: str, *, complete: bool) -> StaticAnalysisResult:
        return StaticAnalysisResult(
            artifact_sha256=digest,
            required_checks_complete=complete and not self.diagnostics,
            blocking_diagnostics=list(self.diagnostics),
            obligations=list(self.obligations),
        )

    def get_status(self) -> CheckStatus:
        return CheckStatus.FAIL if self.diagnostics else CheckStatus.PASS
