"""Static semantic analysis engine for detecting porting risks."""

import ast
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fasteranything.contracts import (
    CandidateArtifact, Capability, CheckStatus, Coverage, Obligation, ProjectManifest,
    SemanticContract, SourceSnapshot, StaticAnalysisResult,
)


@dataclass
class AnalysisConfig:
    """Configuration for static analysis."""
    max_file_size: int = 10 * 1024 * 1024  # 10MB
    max_analysis_time: float = 30.0  # seconds
    supported_languages: frozenset[str] = frozenset(["python", "rust", "go", "cpp"])


class ParserRegistry:
    """Registry for language-specific parsers."""

    def __init__(self) -> None:
        self._parsers: dict[str, "ParserAdapter"] = {}

    def register(self, language: str, adapter: "ParserAdapter") -> None:
        """Register a parser adapter for a language."""
        self._parsers[language] = adapter

    def get(self, language: str) -> "ParserAdapter | None":
        """Get parser adapter for a language."""
        return self._parsers.get(language)

    def list_languages(self) -> list[str]:
        """List supported languages."""
        return list(self._parsers.keys())


class ParserAdapter:
    """Base class for language-specific parsers."""

    def __init__(self, language: str, capability: Capability) -> None:
        self.language = language
        self.capability = capability

    def parse(self, source: str, path: str) -> dict[str, Any]:
        """Parse source code and return normalized AST."""
        raise NotImplementedError


class PythonParser(ParserAdapter):
    """Python AST parser."""

    def __init__(self) -> None:
        super().__init__("python", Capability.READY)

    def parse(self, source: str, path: str) -> dict[str, Any]:
        """Parse Python source using ast module."""
        try:
            tree = ast.parse(source, filename=path)
            return {
                "language": "python",
                "path": path,
                "ast_type": "ast.Module",
                "node_count": self._count_nodes(tree),
                "has_errors": False,
            }
        except SyntaxError as e:
            return {
                "language": "python",
                "path": path,
                "ast_type": None,
                "error": str(e),
                "has_errors": True,
            }

    @staticmethod
    def _count_nodes(node: ast.AST) -> int:
        """Count AST nodes recursively."""
        count = 1
        for child in ast.walk(node):
            if child != node:
                count += 1
        return count


class RustParser(ParserAdapter):
    """Rust parser adapter (capability NOT_CONFIGURED for now)."""

    def __init__(self) -> None:
        super().__init__("rust", Capability.NOT_CONFIGURED)

    def parse(self, source: str, path: str) -> dict[str, Any]:
        """Rust parsing not yet implemented."""
        return {
            "language": "rust",
            "path": path,
            "capability": str(self.capability),
            "has_errors": False,
        }


class GoParser(ParserAdapter):
    """Go parser adapter (capability NOT_CONFIGURED for now)."""

    def __init__(self) -> None:
        super().__init__("go", Capability.NOT_CONFIGURED)

    def parse(self, source: str, path: str) -> dict[str, Any]:
        """Go parsing not yet implemented."""
        return {
            "language": "go",
            "path": path,
            "capability": str(self.capability),
            "has_errors": False,
        }


class CppParser(ParserAdapter):
    """C++ parser adapter (capability NOT_CONFIGURED for now)."""

    def __init__(self) -> None:
        super().__init__("cpp", Capability.NOT_CONFIGURED)

    def parse(self, source: str, path: str) -> dict[str, Any]:
        """C++ parsing not yet implemented."""
        return {
            "language": "cpp",
            "path": path,
            "capability": str(self.capability),
            "has_errors": False,
        }


class StaticAnalysisEngine:
    """Main static analysis engine for semantic validation."""

    def __init__(self, config: AnalysisConfig | None = None) -> None:
        self.config = config or AnalysisConfig()
        self.parser_registry = ParserRegistry()
        self._init_parsers()

    def _init_parsers(self) -> None:
        """Initialize parser registry."""
        self.parser_registry.register("python", PythonParser())
        self.parser_registry.register("rust", RustParser())
        self.parser_registry.register("go", GoParser())
        self.parser_registry.register("cpp", CppParser())

    def get_capabilities(self) -> dict[str, Any]:
        """Return engine capabilities."""
        return {
            "protocol_version": "0.1.0",
            "engine_version": "1.2.0",
            "supported_languages": self.parser_registry.list_languages(),
            "parser_capabilities": {
                lang: str(parser.capability)
                for lang, parser in [
                    (lang, self.parser_registry.get(lang))
                    for lang in self.parser_registry.list_languages()
                ]
                if parser is not None
            },
            "optimization_modes": ["HYBRID_FUNCTION"],
            "max_file_size": self.config.max_file_size,
            "max_analysis_time": self.config.max_analysis_time,
        }

    def analyze(
        self,
        request: dict[str, Any],
        manifest: ProjectManifest,
        semantic_contract: SemanticContract,
        candidate: CandidateArtifact,
        workspace: Path,
    ) -> StaticAnalysisResult:
        """
        Analyze candidate artifact for semantic correctness.

        Returns StaticAnalysisResult with:
        - required_checks_complete: True if all 1차 필수 checks passed
        - blocking_diagnostics: List of FAIL diagnostics
        - obligations: List of INDETERMINATE checks delegated to dynamic analysis
        """
        # Placeholder implementation
        artifact_sha256 = candidate.artifact_sha256

        # For now, return minimal valid result
        return StaticAnalysisResult(
            artifact_sha256=artifact_sha256,
            required_checks_complete=False,
            blocking_diagnostics=[
                "Static analysis engine implementation in progress"
            ],
            obligations=[],
        )
