"""Custom DPI-aware QPainter widgets for Speedup+CI chart, code heatmap, and call graph."""

from __future__ import annotations

import importlib
import math
from collections.abc import Sequence
from typing import Any

from .state import CallEdgeVM, CodeHeatmapLineVM, ComparisonRowVM
from .tokens import load_design_tokens


def _qt_modules() -> tuple[Any, Any, Any]:
    qt_core = importlib.import_module("PySide6.QtCore")
    qt_gui = importlib.import_module("PySide6.QtGui")
    qt_widgets = importlib.import_module("PySide6.QtWidgets")
    return qt_core, qt_gui, qt_widgets


def create_speedup_chart_widget(parent: Any = None) -> Any:
    """Create a QPainter horizontal bar + 95% CI whisker + T=1.10 threshold chart widget."""
    qt_core, qt_gui, qt_widgets = _qt_modules()
    tokens = load_design_tokens()["colors"]
    base_widget: Any = qt_widgets.QWidget

    class SpeedupChartWidget(base_widget):
        def __init__(self, parent_widget: Any = None) -> None:
            super().__init__(parent_widget)
            self._rows: list[ComparisonRowVM] = []
            self._threshold: float = 1.10
            self.setMinimumSize(360, 210)
            self.setSizePolicy(
                qt_widgets.QSizePolicy.Policy.Expanding,
                qt_widgets.QSizePolicy.Policy.Expanding,
            )
            self.setAccessibleName("성능 Speedup 및 95% 신뢰구간 차트")
            self.setAccessibleDescription(
                "후보별 전체 업무 Speedup(B/C), 95% 신뢰구간 오차막대, 최소 기준선 T=1.10을 표시합니다."
            )

        def set_data(self, rows: Sequence[ComparisonRowVM], threshold: float = 1.10) -> None:
            self._rows = list(rows)
            self._threshold = threshold
            self.update()

        def paintEvent(self, event: Any) -> None:  # noqa: N802
            painter = qt_gui.QPainter(self)
            painter.setRenderHint(qt_gui.QPainter.RenderHint.Antialiasing)
            rect = self.rect()
            painter.fillRect(rect, qt_gui.QColor(tokens["bg_surface"]))
            painter.setPen(qt_gui.QPen(qt_gui.QColor(tokens["border_default"]), 1))
            painter.drawRoundedRect(rect.adjusted(1, 1, -2, -2), 6, 6)

            font = painter.font()
            font.setPointSizeF(8.5)
            painter.setFont(font)

            if not self._rows:
                painter.setPen(qt_gui.QColor(tokens["text_muted"]))
                painter.drawText(
                    rect,
                    qt_core.Qt.AlignmentFlag.AlignCenter,
                    "비교 성능 데이터가 아직 없습니다 (get_comparison 대기 중)",
                )
                painter.end()
                return

            # Legend at top (two-column safe spacing for 100%-200% DPI)
            ly = 12
            painter.fillRect(14, ly, 12, 9, qt_gui.QColor(tokens["chart_e2e_pass"]))
            painter.setPen(qt_gui.QColor(tokens["text_primary"]))
            painter.drawText(30, ly + 9, "개선 (CI>=T)")
            painter.fillRect(130, ly, 12, 9, qt_gui.QColor(tokens["chart_e2e"]))
            painter.drawText(146, ly + 9, "전체 Speedup")
            dash_pen = qt_gui.QPen(
                qt_gui.QColor(tokens["chart_threshold"]),
                1.6,
                qt_core.Qt.PenStyle.DashLine,
            )
            painter.setPen(dash_pen)
            painter.drawLine(250, ly + 5, 270, ly + 5)
            painter.setPen(qt_gui.QColor(tokens["text_primary"]))
            painter.drawText(275, ly + 9, f"T={self._threshold:.2f}x / 95% CI")

            left_pad = 110
            right_pad = 54
            top_pad = 38
            bottom_pad = 28
            plot_w = max(80, rect.width() - left_pad - right_pad)
            plot_h = max(60, rect.height() - top_pad - bottom_pad)

            max_val = max(
                [self._threshold * 1.25, 1.5]
                + [r.ci95_upper for r in self._rows]
                + [r.speedup for r in self._rows]
            )
            x_max = max(2.0, max_val * 1.12)

            def x_of(val: float) -> int:
                clamped = max(0.0, min(val, x_max))
                return left_pad + int(round((clamped / x_max) * plot_w))

            # Grid & axis
            grid_pen = qt_gui.QPen(qt_gui.QColor("#e2e8f0"), 1)
            for tick in range(5):
                v = (x_max / 4.0) * tick
                gx = x_of(v)
                painter.setPen(grid_pen)
                painter.drawLine(gx, top_pad, gx, top_pad + plot_h)
                painter.setPen(qt_gui.QColor(tokens["text_muted"]))
                painter.drawText(gx - 18, top_pad + plot_h + 16, 40, 14, qt_core.Qt.AlignmentFlag.AlignCenter, f"{v:.2f}x")

            # Threshold T dashed line
            tx = x_of(self._threshold)
            painter.setPen(dash_pen)
            painter.drawLine(tx, top_pad, tx, top_pad + plot_h)

            row_step = max(28, plot_h // max(1, len(self._rows)))
            for idx, row in enumerate(self._rows):
                cy = top_pad + idx * row_step + row_step // 2
                painter.setPen(qt_gui.QColor(tokens["text_primary"]))
                painter.drawText(
                    8,
                    cy - 8,
                    left_pad - 14,
                    18,
                    qt_core.Qt.AlignmentFlag.AlignRight | qt_core.Qt.AlignmentFlag.AlignVCenter,
                    row.candidate_id[:16],
                )
                bar_color = qt_gui.QColor(
                    tokens["chart_e2e_pass"] if row.meets_threshold else tokens["chart_e2e"]
                )
                bx = x_of(row.speedup)
                painter.fillRect(left_pad, cy - 8, max(3, bx - left_pad), 16, bar_color)

                lo_x = x_of(row.ci95_lower)
                hi_x = x_of(row.ci95_upper)
                ci_pen = qt_gui.QPen(qt_gui.QColor(tokens["text_primary"]), 1.8)
                painter.setPen(ci_pen)
                painter.drawLine(lo_x, cy, hi_x, cy)
                painter.drawLine(lo_x, cy - 5, lo_x, cy + 5)
                painter.drawLine(hi_x, cy - 5, hi_x, cy + 5)
                painter.drawText(max(bx, hi_x) + 6, cy + 4, f"{row.speedup:.2f}x")

            painter.end()

    return SpeedupChartWidget(parent)


def create_code_heatmap_widget(parent: Any = None) -> Any:
    """Create a QPainter line-by-line code heatmap widget with accessible numeric labels."""
    qt_core, qt_gui, qt_widgets = _qt_modules()
    tokens = load_design_tokens()["colors"]
    base_widget: Any = qt_widgets.QWidget

    class CodeHeatmapWidget(base_widget):
        def __init__(self, parent_widget: Any = None) -> None:
            super().__init__(parent_widget)
            self._lines: list[CodeHeatmapLineVM] = []
            self.setMinimumSize(320, 180)
            self.setAccessibleName("코드 열지도")
            self.setAccessibleDescription(
                "함수 소스 코드 각 줄의 실행 시간 비중(%)을 색상 막대와 숫자로 함께 표시합니다."
            )

        def set_lines(self, lines: Sequence[CodeHeatmapLineVM]) -> None:
            self._lines = list(lines)
            min_h = max(180, 26 + len(self._lines) * 24)
            self.setMinimumHeight(min_h)
            self.update()

        def paintEvent(self, event: Any) -> None:  # noqa: N802
            painter = qt_gui.QPainter(self)
            rect = self.rect()
            painter.fillRect(rect, qt_gui.QColor(tokens["bg_surface"]))
            painter.setPen(qt_gui.QPen(qt_gui.QColor(tokens["border_default"]), 1))
            painter.drawRoundedRect(rect.adjusted(1, 1, -2, -2), 6, 6)

            mono = qt_gui.QFont(self.font())
            mono.setPointSizeF(8.5)
            painter.setFont(mono)
            if not self._lines:
                painter.setPen(qt_gui.QColor(tokens["text_muted"]))
                painter.drawText(rect, qt_core.Qt.AlignmentFlag.AlignCenter, "코드 열지도 데이터 없음")
                painter.end()
                return

            row_h = 22
            y = 10
            for item in self._lines:
                pct = max(0.0, min(100.0, item.hotness_pct))
                if pct >= 50.0:
                    heat_color = qt_gui.QColor(tokens["heat_high"])
                elif pct >= 15.0:
                    heat_color = qt_gui.QColor(tokens["heat_mid"])
                elif pct > 0.0:
                    heat_color = qt_gui.QColor(tokens["heat_low"])
                else:
                    heat_color = qt_gui.QColor(tokens["bg_surface"])

                painter.fillRect(6, y, max(10, rect.width() - 12), row_h - 2, heat_color)
                # Explicit numeric gutter so color is never the sole accessibility cue
                painter.setPen(qt_gui.QColor(tokens["text_muted"]))
                painter.drawText(10, y + 14, f"{item.line_no:3d} | {pct:5.1f}%")
                painter.setPen(qt_gui.QColor(tokens["text_primary"]))
                painter.drawText(118, y + 14, item.code)
                y += row_h
            painter.end()

    return CodeHeatmapWidget(parent)


def create_call_graph_widget(parent: Any = None) -> Any:
    """Create a QPainter directed call graph widget showing caller -> callee edges."""
    qt_core, qt_gui, qt_widgets = _qt_modules()
    tokens = load_design_tokens()["colors"]
    base_widget: Any = qt_widgets.QWidget

    class CallGraphWidget(base_widget):
        def __init__(self, parent_widget: Any = None) -> None:
            super().__init__(parent_widget)
            self._edges: list[CallEdgeVM] = []
            self.setMinimumSize(320, 180)
            self.setAccessibleName("함수 호출 그래프")
            self.setAccessibleDescription(
                "진입점 함수와 핫스팟 함수 간의 호출 관계 및 호출 횟수를 표시합니다."
            )

        def set_edges(self, edges: Sequence[CallEdgeVM]) -> None:
            self._edges = list(edges)
            self.update()

        def paintEvent(self, event: Any) -> None:  # noqa: N802
            painter = qt_gui.QPainter(self)
            painter.setRenderHint(qt_gui.QPainter.RenderHint.Antialiasing)
            rect = self.rect()
            painter.fillRect(rect, qt_gui.QColor(tokens["bg_surface"]))
            painter.setPen(qt_gui.QPen(qt_gui.QColor(tokens["border_default"]), 1))
            painter.drawRoundedRect(rect.adjusted(1, 1, -2, -2), 6, 6)

            if not self._edges:
                painter.setPen(qt_gui.QColor(tokens["text_muted"]))
                painter.drawText(rect, qt_core.Qt.AlignmentFlag.AlignCenter, "호출 그래프 데이터 없음")
                painter.end()
                return

            callers = list(dict.fromkeys(e.caller for e in self._edges))
            callees = list(dict.fromkeys(e.callee for e in self._edges if e.callee not in callers))

            box_w = min(145, max(95, rect.width() // 3 - 20))
            box_h = 34
            left_x = 22
            right_x = max(left_x + box_w + 56, rect.width() - box_w - 22)

            positions: dict[str, tuple[int, int, float]] = {}
            for idx, name in enumerate(callers):
                cy = 32 + idx * (box_h + 18)
                hot = next((e.caller_hot_pct for e in self._edges if e.caller == name), 0.0)
                positions[name] = (left_x, cy, hot)
            for idx, name in enumerate(callees):
                cy = 32 + idx * (box_h + 18)
                hot = next((e.callee_hot_pct for e in self._edges if e.callee == name), 0.0)
                positions[name] = (right_x, cy, hot)

            # Edges with arrowheads
            edge_pen = qt_gui.QPen(qt_gui.QColor(tokens["accent_primary"]), 1.6)
            for edge in self._edges:
                if edge.caller not in positions or edge.callee not in positions:
                    continue
                x1, y1, _ = positions[edge.caller]
                x2, y2, _ = positions[edge.callee]
                sx, sy = x1 + box_w, y1 + box_h // 2
                ex, ey = x2, y2 + box_h // 2
                painter.setPen(edge_pen)
                painter.drawLine(sx, sy, ex, ey)
                angle = math.atan2(ey - sy, ex - sx)
                arrow = 7.0
                p1x = ex - arrow * math.cos(angle - 0.45)
                p1y = ey - arrow * math.sin(angle - 0.45)
                p2x = ex - arrow * math.cos(angle + 0.45)
                p2y = ey - arrow * math.sin(angle + 0.45)
                painter.drawLine(ex, ey, int(p1x), int(p1y))
                painter.drawLine(ex, ey, int(p2x), int(p2y))
                painter.setPen(qt_gui.QColor(tokens["text_muted"]))
                painter.drawText((sx + ex) // 2 - 22, (sy + ey) // 2 - 4, f"{edge.call_count}회")

            # Nodes
            for name, (nx, ny, hot) in positions.items():
                fill = qt_gui.QColor(
                    tokens["heat_high"]
                    if hot >= 50.0
                    else (tokens["heat_mid"] if hot >= 15.0 else tokens["bg_subtle"])
                )
                painter.setBrush(fill)
                painter.setPen(qt_gui.QPen(qt_gui.QColor(tokens["border_strong"]), 1.2))
                painter.drawRoundedRect(nx, ny, box_w, box_h, 5, 5)
                painter.setPen(qt_gui.QColor(tokens["text_primary"]))
                painter.drawText(
                    nx + 4,
                    ny,
                    box_w - 8,
                    box_h,
                    qt_core.Qt.AlignmentFlag.AlignCenter,
                    f"{name[:14]} ({hot:.0f}%)",
                )

            painter.end()

    return CallGraphWidget(parent)
