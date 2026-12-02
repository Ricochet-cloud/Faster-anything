"""PySide6 application launcher (never invoked automatically on module import)."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Sequence
from typing import Any

from fasteranything.core.service import ApplicationService

from .window import create_main_window


def create_application(argv: Sequence[str] | None = None) -> Any:
    """Return existing QApplication or instantiate a new one explicitly."""
    qt_gui = importlib.import_module("PySide6.QtGui")
    qt_widgets = importlib.import_module("PySide6.QtWidgets")
    existing = qt_widgets.QApplication.instance()
    app = existing if existing is not None else qt_widgets.QApplication(
        list(argv) if argv is not None else sys.argv
    )
    # Register a Korean-capable TrueType font so offscreen/high-DPI rendering has crisp glyphs.
    from fasteranything.reports.fonts import resolve_korean_font

    resolved = resolve_korean_font()
    if resolved.regular_path is not None:
        font_id = qt_gui.QFontDatabase.addApplicationFont(str(resolved.regular_path))
        if font_id >= 0:
            families = qt_gui.QFontDatabase.applicationFontFamilies(font_id)
            if families:
                app.setFont(qt_gui.QFont(families[0], 9))
    return app


def launch_gui(
    service: ApplicationService | None = None,
    argv: Sequence[str] | None = None,
) -> int:
    """Explicitly launch the Faster-anything PySide6 GUI event loop."""
    app = create_application(argv)
    window = create_main_window(service)
    window.show()
    return int(app.exec())
