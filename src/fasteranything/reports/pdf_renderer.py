"""Offline Windows Korean PDF renderer (ReportLab + matplotlib / Typst CLI / Builtin fallback)."""

from __future__ import annotations

import importlib
import importlib.util
import io
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal
from xml.sax.saxutils import escape as xml_escape

from .fonts import ResolvedFont, insert_break_hints, resolve_korean_font
from .models import AssembledReport, ComparisonRow
from .pdf_builtin import render_builtin_pdf
from .snapshot import write_bytes_atomic

PdfBackendName = Literal["auto", "reportlab", "typst", "builtin"]


def available_pdf_backends() -> dict[str, bool]:
    """Return availability flags for each offline PDF backend."""
    return {
        "reportlab": importlib.util.find_spec("reportlab") is not None,
        "matplotlib": importlib.util.find_spec("matplotlib") is not None,
        "typst": shutil.which("typst") is not None,
        "builtin": True,
    }


def _select_backend(requested: PdfBackendName) -> Literal["reportlab", "typst", "builtin"]:
    avail = available_pdf_backends()
    if requested == "auto":
        if avail["reportlab"]:
            return "reportlab"
        if avail["typst"]:
            return "typst"
        return "builtin"
    if requested == "reportlab" and not avail["reportlab"]:
        raise RuntimeError("reportlab is not installed in the current environment")
    if requested == "typst" and not avail["typst"]:
        raise RuntimeError("typst CLI is not available on PATH")
    return requested


def _render_matplotlib_chart_png(
    rows: Sequence[ComparisonRow],
    threshold: float,
    resolved_font: ResolvedFont,
) -> bytes | None:
    if not rows or importlib.util.find_spec("matplotlib") is None:
        return None
    matplotlib = importlib.import_module("matplotlib")
    matplotlib.use("Agg")
    plt = importlib.import_module("matplotlib.pyplot")
    font_manager = importlib.import_module("matplotlib.font_manager")

    font_prop = (
        font_manager.FontProperties(fname=str(resolved_font.regular_path))
        if resolved_font.regular_path is not None
        else None
    )

    fig_h = max(2.9, 1.55 + 0.68 * len(rows))
    fig, ax = plt.subplots(figsize=(6.8, fig_h), dpi=300)
    y_positions = list(range(len(rows)))
    labels = [r.candidate_id for r in rows]
    speedups = [r.speedup for r in rows]
    err_lo = [max(0.0, r.speedup - r.ci95_lower) for r in rows]
    err_hi = [max(0.0, r.ci95_upper - r.speedup) for r in rows]
    colors = [
        "#16a34a" if r.meets_threshold else ("#94a3b8" if not r.eligible_for_improvement else "#2563eb")
        for r in rows
    ]

    bar_h = 0.36
    ax.barh(
        [y - bar_h / 2 for y in y_positions],
        speedups,
        height=bar_h,
        color=colors,
        label="전체 업무 Speedup (B/C)",
        zorder=3,
    )
    ax.errorbar(
        speedups,
        [y - bar_h / 2 for y in y_positions],
        xerr=[err_lo, err_hi],
        fmt="none",
        ecolor="#0f172a",
        elinewidth=1.4,
        capsize=4,
        label="95% 신뢰구간 (Paired Block Bootstrap)",
        zorder=4,
    )

    fn_y = [y + bar_h / 2 for y, r in zip(y_positions, rows, strict=True) if r.function_speedup]
    fn_v = [r.function_speedup for r in rows if r.function_speedup is not None]
    if fn_y:
        ax.barh(
            fn_y,
            fn_v,
            height=bar_h * 0.78,
            color="#0d9488",
            label="함수 단독 Speedup",
            zorder=3,
        )

    ax.axvline(1.0, color="#64748b", linestyle=":", linewidth=1.0, label="원본 기준 (1.00x)")
    ax.axvline(
        threshold,
        color="#dc2626",
        linestyle="--",
        linewidth=1.5,
        label=f"최소 개선폭 T={threshold:.2f}x",
    )

    ax.set_yticks(y_positions)
    ax.set_yticklabels(labels, fontproperties=font_prop, fontsize=8.5)
    ax.invert_yaxis()
    ax.margins(x=0.08, y=0.28)
    ax.set_xlabel("Speedup 배수 (B / C)", fontproperties=font_prop, fontsize=9)
    ax.set_title(
        "후보별 전체 업무 및 함수 단위 Speedup 비교",
        fontproperties=font_prop,
        fontsize=10,
        pad=48,
    )
    ax.grid(axis="x", linestyle="-", color="#e2e8f0", zorder=0)
    ax.legend(
        prop=font_prop,
        fontsize=7.4,
        loc="lower center",
        bbox_to_anchor=(0.5, 1.02),
        ncol=2,
        frameon=True,
    )
    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=300)
    plt.close(fig)
    return buf.getvalue()


def _render_reportlab_vector_chart(
    rows: Sequence[ComparisonRow],
    threshold: float,
    font_name: str,
) -> Any:
    shapes = importlib.import_module("reportlab.graphics.shapes")
    colors_mod = importlib.import_module("reportlab.lib.colors")

    width = 500.0
    height = max(105.0, 46.0 + len(rows) * 28.0)
    drawing = shapes.Drawing(width, height)
    drawing.add(
        shapes.Rect(
            0,
            0,
            width,
            height,
            fillColor=colors_mod.HexColor("#ffffff"),
            strokeColor=colors_mod.HexColor("#cbd5e1"),
            strokeWidth=0.6,
        )
    )

    # Legend
    ly = height - 16.0
    drawing.add(shapes.Rect(10, ly, 10, 7, fillColor=colors_mod.HexColor("#2563eb"), strokeWidth=0))
    drawing.add(shapes.String(24, ly, "전체 Speedup (B/C)", fontName=font_name, fontSize=7.5))
    drawing.add(
        shapes.Line(120, ly + 3.5, 136, ly + 3.5, strokeColor=colors_mod.HexColor("#0f172a"), strokeWidth=1.4)
    )
    drawing.add(shapes.String(140, ly, "95% CI", fontName=font_name, fontSize=7.5))
    drawing.add(shapes.Rect(185, ly, 10, 7, fillColor=colors_mod.HexColor("#0d9488"), strokeWidth=0))
    drawing.add(shapes.String(199, ly, "함수 Speedup", fontName=font_name, fontSize=7.5))
    drawing.add(
        shapes.Line(
            270,
            ly + 3.5,
            288,
            ly + 3.5,
            strokeColor=colors_mod.HexColor("#dc2626"),
            strokeWidth=1.3,
            strokeDashArray=[4, 2],
        )
    )
    drawing.add(
        shapes.String(292, ly, f"최소 기준 T={threshold:.2f}x", fontName=font_name, fontSize=7.5)
    )

    plot_x = 95.0
    plot_w = width - 145.0
    plot_top = height - 26.0
    plot_bot = 18.0
    max_val = max(
        [threshold * 1.25, 1.5]
        + [r.ci95_upper for r in rows]
        + [r.speedup for r in rows]
        + [r.function_speedup for r in rows if r.function_speedup is not None]
    )
    x_max = max(2.0, max_val * 1.15)

    def x_of(v: float) -> float:
        return plot_x + (max(0.0, min(v, x_max)) / x_max) * plot_w

    drawing.add(
        shapes.Line(plot_x, plot_bot, plot_x + plot_w, plot_bot, strokeColor=colors_mod.HexColor("#64748b"))
    )
    tx = x_of(threshold)
    drawing.add(
        shapes.Line(
            tx,
            plot_bot,
            tx,
            plot_top,
            strokeColor=colors_mod.HexColor("#dc2626"),
            strokeWidth=1.3,
            strokeDashArray=[4, 2],
        )
    )

    for idx, row in enumerate(rows):
        cy = plot_top - 16.0 - idx * 24.0
        drawing.add(shapes.String(8, cy - 2, row.candidate_id[:14], fontName=font_name, fontSize=7.8))
        bx = x_of(row.speedup)
        fill = colors_mod.HexColor("#16a34a" if row.meets_threshold else "#2563eb")
        drawing.add(shapes.Rect(plot_x, cy - 4, max(2.0, bx - plot_x), 9, fillColor=fill, strokeWidth=0))
        lo_x = x_of(row.ci95_lower)
        hi_x = x_of(row.ci95_upper)
        dark = colors_mod.HexColor("#0f172a")
        drawing.add(shapes.Line(lo_x, cy + 0.5, hi_x, cy + 0.5, strokeColor=dark, strokeWidth=1.2))
        drawing.add(shapes.Line(lo_x, cy - 3, lo_x, cy + 4, strokeColor=dark, strokeWidth=1.2))
        drawing.add(shapes.Line(hi_x, cy - 3, hi_x, cy + 4, strokeColor=dark, strokeWidth=1.2))
        drawing.add(
            shapes.String(max(bx, hi_x) + 4, cy - 2, f"{row.speedup:.2f}x", fontName=font_name, fontSize=7.2)
        )
        if row.function_speedup is not None:
            fx = x_of(row.function_speedup)
            drawing.add(
                shapes.Rect(
                    plot_x,
                    cy - 10,
                    max(2.0, fx - plot_x),
                    4.5,
                    fillColor=colors_mod.HexColor("#0d9488"),
                    strokeWidth=0,
                )
            )
    return drawing


def _render_reportlab_pdf(report: AssembledReport, resolved_font: ResolvedFont) -> bytes:
    colors_mod = importlib.import_module("reportlab.lib.colors")
    pagesizes = importlib.import_module("reportlab.lib.pagesizes")
    styles_mod = importlib.import_module("reportlab.lib.styles")
    pdfmetrics = importlib.import_module("reportlab.pdfbase.pdfmetrics")
    ttfonts = importlib.import_module("reportlab.pdfbase.ttfonts")
    canvas_mod = importlib.import_module("reportlab.pdfgen.canvas")
    platypus = importlib.import_module("reportlab.platypus")

    font_reg = "Helvetica"
    font_bold = "Helvetica-Bold"
    if resolved_font.regular_path is not None:
        font_reg = f"FA_{resolved_font.name}"
        if font_reg not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(ttfonts.TTFont(font_reg, str(resolved_font.regular_path)))
        if resolved_font.bold_path is not None:
            font_bold = f"FA_{resolved_font.name}_Bold"
            if font_bold not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(ttfonts.TTFont(font_bold, str(resolved_font.bold_path)))
        else:
            font_bold = font_reg

    base_styles = styles_mod.getSampleStyleSheet()
    title_style = styles_mod.ParagraphStyle(
        "FATitle",
        parent=base_styles["Heading1"],
        fontName=font_bold,
        fontSize=14,
        leading=18,
        textColor=colors_mod.HexColor("#0f172a"),
        spaceAfter=6,
    )
    h2_style = styles_mod.ParagraphStyle(
        "FAHeading2",
        parent=base_styles["Heading2"],
        fontName=font_bold,
        fontSize=11,
        leading=14,
        textColor=colors_mod.HexColor("#1d4ed8"),
        spaceBefore=10,
        spaceAfter=4,
    )
    body_style = styles_mod.ParagraphStyle(
        "FABody",
        parent=base_styles["Normal"],
        fontName=font_reg,
        fontSize=8.5,
        leading=12,
        textColor=colors_mod.HexColor("#0f172a"),
        wordWrap="CJK",
    )
    cell_style = styles_mod.ParagraphStyle(
        "FACell",
        parent=body_style,
        fontName=font_reg,
        fontSize=7.4,
        leading=9.6,
        wordWrap="CJK",
    )
    head_cell_style = styles_mod.ParagraphStyle(
        "FAHeadCell",
        parent=cell_style,
        fontName=font_bold,
        fontSize=7.5,
        leading=9.8,
        textColor=colors_mod.HexColor("#0f172a"),
    )

    def p_cell(value: object, *, is_head: bool = False) -> Any:
        raw = str(value)
        formatted = raw if (is_head and len(raw) <= 18) else insert_break_hints(raw)
        text = xml_escape(formatted)
        return platypus.Paragraph(text, head_cell_style if is_head else cell_style)

    def make_table(
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
        col_ratios: Sequence[float],
    ) -> Any:
        usable_w = pagesizes.A4[0] - 72.0
        total = sum(col_ratios)
        widths = [(r / total) * usable_w for r in col_ratios]
        data = [[p_cell(h, is_head=True) for h in headers]]
        for row in rows:
            data.append([p_cell(v) for v in row])
        table = platypus.Table(data, colWidths=widths, repeatRows=1)
        table.setStyle(
            platypus.TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors_mod.HexColor("#e2e8f0")),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors_mod.HexColor("#cbd5e1")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return table

    result = report.report_model.result
    is_fixture = report.report_model.fixture

    story: list[Any] = [
        platypus.Paragraph(xml_escape(report.title), title_style),
        platypus.Paragraph(
            xml_escape(
                f"코어 판정: {result.outcome.value} | 채택 후보: {result.selected_candidate_id or '없음 (원본 유지)'} | "
                f"모드: {report.optimization_mode.value} | 범위: {report.requested_scope} | "
                f"단계: {report.phase} | 최소 개선폭 T={report.threshold:.2f}x"
            ),
            body_style,
        ),
        platypus.Spacer(1, 6),
    ]

    # 1. Mode / Scope / Missing
    cov = report.coverage
    story.append(platypus.Paragraph("1. 모드 · 포팅 범위 · 누락", h2_style))
    story.append(
        make_table(
            ["항목", "값"],
            [
                ["최적화 모드", report.optimization_mode.value],
                ["요청 범위", report.requested_scope],
                ["포팅 커버리지", cov.coverage.value if cov else "N/A"],
                ["포팅 포함 대상", ", ".join(cov.covered) if cov and cov.covered else "없음"],
                ["누락 항목", ", ".join(cov.missing) if cov and cov.missing else "없음"],
            ],
            [0.25, 0.75],
        )
    )

    # 2. Recommendations & Override
    story.append(platypus.Paragraph("2. 언어 추천 근거 · Override", h2_style))
    rec_rows: list[list[object]] = []
    if report.language_recommendation is not None:
        for fn_name, langs in sorted(report.language_recommendation.recommendations.items()):
            rec_rows.append(
                [
                    fn_name,
                    ", ".join(langs),
                    report.language_recommendation.rationale.get(fn_name, ""),
                    report.language_overrides.get(fn_name, "—"),
                ]
            )
    if not rec_rows:
        rec_rows = [["—", "—", "기록된 추천 근거 없음", "—"]]
    story.append(make_table(["대상 함수", "추천 언어", "추천 근거", "Override"], rec_rows, [0.20, 0.16, 0.46, 0.18]))

    # 3. Provenance, public I/O, environment, repro
    story.append(platypus.Paragraph("3. 원본 · 후보 · 공개 입출력 · 환경 · 재현 명령", h2_style))
    target_rows = [
        [
            t.target_id,
            t.role,
            t.language,
            t.entrypoint_or_wrapper,
            t.binary_path or "—",
            "PASS" if t.correctness_passed else "FAIL",
        ]
        for t in report.targets
    ] or [["—", "—", "—", "—", "—", "—"]]
    story.append(
        make_table(
            ["대상 ID", "역할", "언어", "진입점/래퍼 경로", "바이너리 경로", "정확성"],
            target_rows,
            [0.14, 0.09, 0.10, 0.31, 0.27, 0.09],
        )
    )
    if report.environment:
        story.append(platypus.Spacer(1, 4))
        story.append(
            make_table(
                ["환경 항목", "값"],
                [[k, v] for k, v in sorted(report.environment.items())],
                [0.25, 0.75],
            )
        )
    if report.repro_commands:
        story.append(platypus.Spacer(1, 4))
        story.append(make_table(["재현 명령"], [[cmd] for cmd in report.repro_commands], [1.0]))

    # 4. Execution boundaries & native/fallback telemetry
    story.append(platypus.Paragraph("4. 실제 경로 · native_calls / fallback_calls · 측정 경계", h2_style))
    for boundary in report.measurement_boundaries:
        story.append(platypus.Paragraph(xml_escape(f"• {boundary}"), body_style))
    tel_rows = [
        [
            t.target_id,
            t.workload_id,
            "—" if t.native_calls is None else t.native_calls,
            "—" if t.fallback_calls is None else t.fallback_calls,
            "예" if t.all_fallback else "아니오",
            "포함" if t.eligible_for_improvement else f"제외({t.exclusion_reason or 'excluded'})",
        ]
        for t in report.telemetry
    ] or [["—", "—", "—", "—", "—", "—"]]
    story.append(
        make_table(
            ["대상 ID", "Workload", "native_calls", "fallback_calls", "all_fallback", "개선 근거"],
            tel_rows,
            [0.16, 0.24, 0.12, 0.13, 0.12, 0.23],
        )
    )

    # 5. Lineage & Costs
    story.append(platypus.Paragraph("5. 수정 계보 · 시도 · 분리 비용", h2_style))
    if report.lineage:
        story.append(
            make_table(
                ["시도 ID", "부모", "후보 ID", "언어", "단계", "상태", "요약"],
                [
                    [
                        e.attempt_id,
                        e.parent_attempt_id or "root",
                        e.candidate_id,
                        e.language,
                        e.stage,
                        e.status,
                        e.summary,
                    ]
                    for e in report.lineage
                ],
                [0.12, 0.12, 0.14, 0.09, 0.12, 0.10, 0.31],
            )
        )
    if report.cost_breakdowns:
        story.append(platypus.Spacer(1, 4))
        story.append(
            make_table(
                ["대상 ID", "정상 중앙값(ns)", "Cold Init(ns)", "Import Init(ns)", "빌드(ms)", "모델(USD)"],
                [
                    [
                        c.target_id,
                        f"{c.steady_state_median_ns:,.0f}" if c.steady_state_median_ns else "—",
                        f"{c.cold_init_ns:,}" if c.cold_init_ns is not None else "—",
                        f"{c.import_init_ns:,}" if c.import_init_ns is not None else "—",
                        f"{c.build_cost_ms:.2f}" if c.build_cost_ms is not None else "—",
                        f"{c.model_cost_usd:.4f}" if c.model_cost_usd is not None else "—",
                    ]
                    for c in report.cost_breakdowns
                ],
                [0.18, 0.20, 0.18, 0.18, 0.13, 0.13],
            )
        )

    # 6. Static & Dynamic evidence
    story.append(platypus.Paragraph("6. 정적 · 동적 검증 근거", h2_style))
    if report.static_evidence:
        story.append(
            make_table(
                ["후보 ID", "상태", "필수완료", "차단수", "위임 의무 ID", "요약"],
                [
                    [
                        s.candidate_id,
                        s.status.value,
                        "예" if s.required_checks_complete else "아니오",
                        s.blocking_diagnostic_count,
                        ", ".join(s.delegated_obligation_ids) or "—",
                        s.summary,
                    ]
                    for s in report.static_evidence
                ],
                [0.15, 0.11, 0.10, 0.08, 0.25, 0.31],
            )
        )
    if report.dynamic_evidence:
        story.append(platypus.Spacer(1, 4))
        story.append(
            make_table(
                ["후보 ID", "단계", "상태", "의무(통과/실행)", "함수/통합", "반례수", "요약"],
                [
                    [
                        d.candidate_id,
                        d.phase,
                        d.status.value,
                        f"{d.obligations_passed}/{d.obligations_executed}",
                        f"{d.function_cases_passed}/{d.integration_cases_passed}",
                        d.counterexample_count,
                        d.summary,
                    ]
                    for d in report.dynamic_evidence
                ],
                [0.14, 0.16, 0.11, 0.14, 0.12, 0.08, 0.25],
            )
        )

    # 7. Statistics + High-DPI Chart + Raw Samples + Retention/Limitations
    story.append(platypus.Paragraph("7. 전체/함수 통계 · 95% 신뢰구간 · 원본 유지 사유 · 한계", h2_style))
    if report.comparison_rows:
        png_bytes = _render_matplotlib_chart_png(
            report.comparison_rows, report.threshold, resolved_font
        )
        if png_bytes is not None:
            img = platypus.Image(io.BytesIO(png_bytes))
            usable_w = pagesizes.A4[0] - 72.0
            aspect = img.imageHeight / max(1.0, img.imageWidth)
            img.drawWidth = usable_w
            img.drawHeight = usable_w * aspect
            story.append(img)
        else:
            story.append(
                _render_reportlab_vector_chart(report.comparison_rows, report.threshold, font_reg)
            )
        story.append(platypus.Spacer(1, 6))

    comp_rows = [
        [
            r.candidate_id,
            f"{r.speedup:.4f}x",
            f"[{r.ci95_lower:.4f}, {r.ci95_upper:.4f}]",
            f"{r.percent_reduction:.2f}%" if r.percent_reduction is not None else "—",
            f"{r.function_speedup:.4f}x" if r.function_speedup is not None else "—",
            r.threshold_relation,
        ]
        for r in report.comparison_rows
    ] or [["—", "—", "—", "—", "—", "—"]]
    story.append(
        make_table(
            ["후보 ID", "Speedup(B/C)", "95% CI", "단축률", "함수 Speedup", f"T={report.threshold:.2f} 판정"],
            comp_rows,
            [0.16, 0.14, 0.22, 0.12, 0.14, 0.22],
        )
    )

    if report.sample_rows:
        story.append(platypus.Spacer(1, 6))
        story.append(platypus.Paragraph("원시 표본 표 (HTML · CSV 동일 sample_id)", body_style))
        story.append(
            make_table(
                ["sample_id", "경계", "대상 ID", "Workload", "블록", "elapsed(ns)", "적격성"],
                [
                    [
                        s.sample_id,
                        s.boundary,
                        s.target_id,
                        s.workload_id,
                        s.block_id,
                        f"{s.elapsed:,}",
                        "포함" if s.eligible_for_improvement else f"제외({s.exclusion_reason or ''})",
                    ]
                    for s in report.sample_rows
                ],
                [0.34, 0.11, 0.12, 0.14, 0.08, 0.11, 0.10],
            )
        )

    for reason in result.reasons:
        story.append(platypus.Paragraph(xml_escape(f"• 코어 결정 사유: {reason}"), body_style))
    for reason in report.baseline_retention_reasons:
        story.append(platypus.Paragraph(xml_escape(f"• 원본 유지 사유: {reason}"), body_style))
    for lim in report.limitations:
        story.append(platypus.Paragraph(xml_escape(f"• 한계: {lim}"), body_style))

    # 8. Hash ledger
    story.append(platypus.Paragraph("8. 모든 암호화 해시 (SHA-256)", h2_style))
    hash_rows = [
        [h.label, h.path_or_scope, h.sha256] for h in report.hash_entries
    ] or [["—", "—", "—"]]
    story.append(make_table(["구분", "경로 / 대상", "SHA-256"], hash_rows, [0.22, 0.34, 0.44]))

    base_canvas: Any = canvas_mod.Canvas

    class NumberedFixtureCanvas(base_canvas):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._saved_page_states: list[dict[str, Any]] = []

        def showPage(self) -> None:
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_chrome(total_pages)
                super().showPage()
            super().save()

        def _draw_chrome(self, total_pages: int) -> None:
            page_w, page_h = pagesizes.A4
            self.saveState()
            self.setFont(font_reg, 8.0)
            self.setFillColor(colors_mod.HexColor("#475569"))
            self.drawString(
                36.0,
                page_h - 26.0,
                f"Faster-anything 보고서 | job={result.job_id} | outcome={result.outcome.value}",
            )
            if is_fixture:
                badge_w = 136.0
                bx = page_w - 36.0 - badge_w
                self.setFillColor(colors_mod.HexColor("#dc2626"))
                self.rect(bx, page_h - 31.0, badge_w, 16.0, fill=1, stroke=0)
                self.setFillColor(colors_mod.white)
                self.setFont(font_bold, 8.5)
                self.drawString(bx + 8.0, page_h - 26.0, "FIXTURE · 합성 데이터")
            self.setStrokeColor(colors_mod.HexColor("#cbd5e1"))
            self.setLineWidth(0.6)
            self.line(36.0, page_h - 35.0, page_w - 36.0, page_h - 35.0)
            self.line(36.0, 30.0, page_w - 36.0, 30.0)
            self.setFont(font_reg, 7.5)
            self.setFillColor(colors_mod.HexColor("#64748b"))
            self.drawString(36.0, 18.0, f"오프라인 ReportLab PDF · 폰트: {resolved_font.name}")
            self.drawRightString(
                page_w - 36.0, 18.0, f"Page {self._pageNumber} / {total_pages}"
            )
            self.restoreState()

    buf = io.BytesIO()
    doc = platypus.SimpleDocTemplate(
        buf,
        pagesize=pagesizes.A4,
        leftMargin=36.0,
        rightMargin=36.0,
        topMargin=46.0,
        bottomMargin=38.0,
        title=report.title,
    )
    doc.build(story, canvasmaker=NumberedFixtureCanvas)
    return buf.getvalue()


def _typst_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _render_typst_pdf(report: AssembledReport, resolved_font: ResolvedFont) -> bytes:
    typst_bin = shutil.which("typst")
    if typst_bin is None:
        raise RuntimeError("typst CLI not found")

    result = report.report_model.result
    fixture_header = (
        '#box(fill: rgb("#dc2626"), inset: (x: 6pt, y: 2pt), '
        'text(fill: white, weight: "bold", size: 8pt)[FIXTURE · 합성 데이터])'
        if report.report_model.fixture
        else ""
    )
    font_clause = f'"{_typst_escape(resolved_font.name)}"'
    sample_rows = "\n".join(
        f'  ["{_typst_escape(s.sample_id)}"], ["{_typst_escape(s.target_id)}"], '
        f'["{_typst_escape(s.workload_id)}"], ["{s.elapsed:,}"],'
        for s in report.sample_rows
    )
    source = (
        f'#set page(paper: "a4", margin: (top: 22mm, bottom: 16mm, x: 14mm), '
        f'header: [Faster-anything · "{_typst_escape(result.job_id)}" #h(1fr) {fixture_header}], '
        f'footer: [Page #counter(page).display("1 / 1", both: true)])\n'
        f"#set text(font: {font_clause}, size: 9pt)\n"
        f'= "{_typst_escape(report.title)}"\n\n'
        f'코어 판정: *"{_typst_escape(result.outcome.value)}"* · '
        f'채택 후보: *"{_typst_escape(result.selected_candidate_id or "없음")}"*\n\n'
        '#table(columns: (2fr, 1fr, 1fr, 1fr), table.header([*sample_id*], [*대상*], [*Workload*], [*elapsed(ns)*]),\n'
        f"{sample_rows}\n)\n"
    )
    with tempfile.TemporaryDirectory(prefix="fa-typst-") as tmp:
        src_path = Path(tmp) / "report.typ"
        out_path = Path(tmp) / "report.pdf"
        src_path.write_text(source, encoding="utf-8")
        proc = subprocess.run(
            [typst_bin, "compile", str(src_path), str(out_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"typst compile failed: {proc.stderr.strip()}")
        return out_path.read_bytes()


def render_pdf_bytes(
    report: AssembledReport,
    *,
    backend: PdfBackendName = "auto",
    font_path: Path | str | None = None,
) -> tuple[bytes, str, str]:
    """Render offline Korean PDF bytes and return ``(pdf_bytes, backend_used, font_name)``."""
    chosen = _select_backend(backend)
    resolved_font = resolve_korean_font(font_path)
    if chosen == "reportlab":
        return _render_reportlab_pdf(report, resolved_font), "reportlab", resolved_font.name
    if chosen == "typst":
        return _render_typst_pdf(report, resolved_font), "typst", resolved_font.name
    return render_builtin_pdf(report, resolved_font), "builtin", resolved_font.name


def write_pdf_report(
    report: AssembledReport,
    path: Path,
    *,
    backend: PdfBackendName = "auto",
    font_path: Path | str | None = None,
) -> tuple[Path, str, str]:
    """Atomically write the offline Korean PDF and return ``(path, backend_used, font_name)``."""
    data, used_backend, font_name = render_pdf_bytes(report, backend=backend, font_path=font_path)
    write_bytes_atomic(path, data)
    return path, used_backend, font_name
