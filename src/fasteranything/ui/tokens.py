"""Design token and QSS theme loader for Faster-anything UI assets."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from fasteranything.contracts.canonical import load_strict_json


def ui_assets_dir() -> Path:
    """Return the repository ``assets/ui`` directory containing UI tokens and theme."""
    # src/fasteranything/ui/tokens.py -> parents[3] is repo root
    repo_candidate = Path(__file__).resolve().parents[3] / "assets" / "ui"
    if repo_candidate.is_dir():
        return repo_candidate
    return Path(__file__).resolve().with_name("assets")


def load_design_tokens() -> dict[str, Any]:
    """Load and validate ``assets/ui/tokens.json`` strictly."""
    path = ui_assets_dir() / "tokens.json"
    if path.is_file():
        data = load_strict_json(path.read_bytes())
        if isinstance(data, dict):
            return cast(dict[str, Any], data)
    return {
        "version": "1.2.0",
        "colors": {
            "bg_canvas": "#f8fafc",
            "bg_surface": "#ffffff",
            "text_primary": "#0f172a",
            "accent_primary": "#1d4ed8",
            "focus_ring": "#2563eb",
            "fixture_bg": "#b91c1c",
            "fixture_text": "#ffffff",
            "chart_e2e": "#2563eb",
            "chart_e2e_pass": "#16a34a",
            "chart_fn": "#0d9488",
            "chart_threshold": "#dc2626",
            "heat_low": "#e0f2fe",
            "heat_mid": "#fde68a",
            "heat_high": "#fca5a5",
        },
        "accessibility": {"dpi_scales_verified": [1.0, 1.5, 2.0]},
    }


def load_stylesheet() -> str:
    """Load the Qt Style Sheet from ``assets/ui/theme.qss``."""
    path = ui_assets_dir() / "theme.qss"
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return ""
