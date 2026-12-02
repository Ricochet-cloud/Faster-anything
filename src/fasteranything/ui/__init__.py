"""PySide6 desktop UI consuming exclusively ApplicationService (zero auto-execution on import)."""

from .app import create_application, launch_gui
from .controller import CANONICAL_SERVICE_METHODS, AsyncServiceController, TaskOutcome
from .state import (
    CallEdgeVM,
    CodeHeatmapLineVM,
    ComparisonRowVM,
    FunctionHotspotVM,
    SampleRowVM,
    SummaryViewModel,
    UiState,
    build_default_profile_visuals,
    parse_comparison_reply,
)
from .tokens import load_design_tokens, load_stylesheet, ui_assets_dir
from .window import create_main_window

__all__ = [
    "CANONICAL_SERVICE_METHODS",
    "AsyncServiceController",
    "CallEdgeVM",
    "CodeHeatmapLineVM",
    "ComparisonRowVM",
    "FunctionHotspotVM",
    "SampleRowVM",
    "SummaryViewModel",
    "TaskOutcome",
    "UiState",
    "build_default_profile_visuals",
    "create_application",
    "create_main_window",
    "launch_gui",
    "load_design_tokens",
    "load_stylesheet",
    "parse_comparison_reply",
    "ui_assets_dir",
]
