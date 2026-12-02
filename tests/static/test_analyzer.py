"""Tests for StaticAnalysisEngine."""

from fasteranything.static import StaticAnalysisEngine, AnalysisConfig
from fasteranything.contracts import Capability


def test_engine_initialization():
    """Test StaticAnalysisEngine can be initialized."""
    engine = StaticAnalysisEngine()
    assert engine is not None
    assert engine.parser_registry is not None


def test_parser_registry():
    """Test parser registry contains expected languages."""
    engine = StaticAnalysisEngine()
    languages = engine.parser_registry.list_languages()

    assert "python" in languages
    assert "rust" in languages
    assert "go" in languages
    assert "cpp" in languages


def test_python_parser_capability():
    """Test Python parser is READY."""
    engine = StaticAnalysisEngine()
    parser = engine.parser_registry.get("python")

    assert parser is not None
    assert parser.language == "python"
    assert parser.capability == Capability.READY


def test_non_python_parser_capability():
    """Test non-Python parsers are NOT_CONFIGURED."""
    engine = StaticAnalysisEngine()

    for lang in ["rust", "go", "cpp"]:
        parser = engine.parser_registry.get(lang)
        assert parser is not None
        assert parser.capability == Capability.NOT_CONFIGURED


def test_get_capabilities():
    """Test get_capabilities returns valid structure."""
    engine = StaticAnalysisEngine()
    caps = engine.get_capabilities()

    assert caps["protocol_version"] == "0.1.0"
    assert "supported_languages" in caps
    assert "parser_capabilities" in caps
    assert caps["supported_languages"] == ["python", "rust", "go", "cpp"]


def test_python_parser_valid_code():
    """Test Python parser handles valid code."""
    engine = StaticAnalysisEngine()
    parser = engine.parser_registry.get("python")

    result = parser.parse("def foo(x): return x + 1", "test.py")

    assert not result["has_errors"]
    assert result["language"] == "python"
    assert result["node_count"] > 0


def test_python_parser_syntax_error():
    """Test Python parser handles syntax errors."""
    engine = StaticAnalysisEngine()
    parser = engine.parser_registry.get("python")

    result = parser.parse("def foo(x) return x + 1", "test.py")

    assert result["has_errors"]
    assert result["ast_type"] is None
    assert "error" in result
