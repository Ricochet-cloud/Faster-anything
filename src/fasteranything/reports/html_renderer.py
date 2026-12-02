"""Offline self-contained static HTML report renderer with strict escaping and inline SVG chart."""

from __future__ import annotations

import html
from pathlib import Path

from .models import AssembledReport, ComparisonRow
from .snapshot import write_text_atomic


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _fmt_float(value: float | None, decimals: int = 4, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{value:.{decimals}f}{suffix}"


def _fmt_ns_ms(value: float | int | None) -> str:
    if value is None:
        return "—"
    ms = float(value) / 1_000_000.0
    return f"{float(value):,.0f} ns ({ms:.3f} ms)"


def _render_svg_chart(rows: list[ComparisonRow], threshold: float) -> str:
    if not rows:
        return (
            '<div class="chart-empty" role="img" aria-label="비교 데이터 없음">'
            "비교 대상 성능 데이터가 없습니다.</div>"
        )

    width = 620
    row_height = 54
    top_pad = 44
    bottom_pad = 54
    left_pad = 135
    right_pad = 45
    height = top_pad + len(rows) * row_height + bottom_pad
    plot_w = width - left_pad - right_pad

    max_val = max(
        [threshold * 1.25, 1.5]
        + [r.ci95_upper for r in rows]
        + [r.speedup for r in rows]
        + [r.function_ci95_upper for r in rows if r.function_ci95_upper is not None]
        + [r.function_speedup for r in rows if r.function_speedup is not None]
    )
    x_max = max(2.0, round(max_val * 1.15, 2))

    def x_of(val: float) -> float:
        clamped = max(0.0, min(val, x_max))
        return left_pad + (clamped / x_max) * plot_w

    parts: list[str] = [
        f'<svg class="speedup-chart" viewBox="0 0 {width} {height}" '
        f'width="100%" role="img" aria-label="전체 업무 및 함수 단위 Speedup 95% 신뢰구간 차트" '
        'xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff" rx="6" />',
        # Legend at top
        '<g class="legend" font-size="11" fill="#1e293b">',
        '<rect x="14" y="10" width="12" height="10" fill="#2563eb" rx="2" />',
        '<text x="31" y="19">전체 업무 Speedup (B/C)</text>',
        '<line x1="175" y1="15" x2="195" y2="15" stroke="#0f172a" stroke-width="2" />',
        '<line x1="175" y1="11" x2="175" y2="19" stroke="#0f172a" stroke-width="2" />',
        '<line x1="195" y1="11" x2="195" y2="19" stroke="#0f172a" stroke-width="2" />',
        '<text x="201" y="19">95% CI</text>',
        '<rect x="258" y="10" width="12" height="10" fill="#0d9488" rx="2" />',
        '<text x="275" y="19">함수 단독 Speedup</text>',
        '<line x1="395" y1="15" x2="418" y2="15" stroke="#dc2626" stroke-width="2" stroke-dasharray="4 3" />',
        f'<text x="424" y="19">최소 기준 T={_e(f"{threshold:.2f}x")}</text>',
        "</g>",
    ]

    # Grid lines & X ticks
    ticks = 5
    plot_bottom = top_pad + len(rows) * row_height
    for i in range(ticks + 1):
        v = (x_max / ticks) * i
        gx = x_of(v)
        parts.append(
            f'<line x1="{gx:.1f}" y1="{top_pad}" x2="{gx:.1f}" y2="{plot_bottom}" '
            'stroke="#e2e8f0" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{gx:.1f}" y="{plot_bottom + 18}" text-anchor="middle" '
            f'font-size="10" fill="#475569">{v:.2f}x</text>'
        )

    # Baseline 1.0x reference line
    x1 = x_of(1.0)
    parts.append(
        f'<line x1="{x1:.1f}" y1="{top_pad}" x2="{x1:.1f}" y2="{plot_bottom}" '
        'stroke="#64748b" stroke-width="1.2" stroke-dasharray="2 2" />'
    )

    # Threshold T line
    xt = x_of(threshold)
    parts.append(
        f'<line x1="{xt:.1f}" y1="{top_pad - 4}" x2="{xt:.1f}" y2="{plot_bottom + 4}" '
        'stroke="#dc2626" stroke-width="1.8" stroke-dasharray="5 3" />'
    )

    # Bars and CI whiskers
    for idx, row in enumerate(rows):
        y_center = top_pad + idx * row_height + 20
        bar_color = (
            "#16a34a"
            if row.meets_threshold
            else ("#94a3b8" if not row.eligible_for_improvement else "#2563eb")
        )
        label = _e(row.candidate_id[:20])
        parts.append(
            f'<text x="{left_pad - 8}" y="{y_center + 4}" text-anchor="end" '
            f'font-size="11" font-weight="600" fill="#0f172a">{label}</text>'
        )
        bx = x_of(row.speedup)
        parts.append(
            f'<rect x="{left_pad:.1f}" y="{y_center - 8}" width="{max(2.0, bx - left_pad):.1f}" '
            f'height="16" fill="{bar_color}" rx="2" />'
        )
        ci_lo_x = x_of(row.ci95_lower)
        ci_hi_x = x_of(row.ci95_upper)
        parts.append(
            f'<line x1="{ci_lo_x:.1f}" y1="{y_center}" x2="{ci_hi_x:.1f}" y2="{y_center}" '
            'stroke="#0f172a" stroke-width="2" />'
        )
        parts.append(
            f'<line x1="{ci_lo_x:.1f}" y1="{y_center - 5}" x2="{ci_lo_x:.1f}" y2="{y_center + 5}" '
            'stroke="#0f172a" stroke-width="2" />'
        )
        parts.append(
            f'<line x1="{ci_hi_x:.1f}" y1="{y_center - 5}" x2="{ci_hi_x:.1f}" y2="{y_center + 5}" '
            'stroke="#0f172a" stroke-width="2" />'
        )
        parts.append(
            f'<text x="{min(width - 6, max(bx, ci_hi_x) + 6):.1f}" y="{y_center + 4}" '
            f'font-size="10" fill="#0f172a">{row.speedup:.2f}x</text>'
        )

        if row.function_speedup is not None:
            fy = y_center + 16
            fx = x_of(row.function_speedup)
            parts.append(
                f'<rect x="{left_pad:.1f}" y="{fy - 4}" width="{max(2.0, fx - left_pad):.1f}" '
                'height="8" fill="#0d9488" rx="1.5" />'
            )
            parts.append(
                f'<text x="{min(width - 6, fx + 6):.1f}" y="{fy + 3}" '
                f'font-size="9" fill="#0f766e">fn {row.function_speedup:.2f}x</text>'
            )

    parts.append(
        f'<text x="{left_pad + plot_w / 2:.1f}" y="{height - 10}" text-anchor="middle" '
        'font-size="11" fill="#334155">Speedup 배수 (B / C, 높을수록 빠름)</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def _fixture_badge(is_fixture: bool) -> str:
    if not is_fixture:
        return ""
    return '<span class="fixture-badge">FIXTURE · 합성 데이터</span>'


def _section_header(number: int, title: str, is_fixture: bool) -> str:
    badge = _fixture_badge(is_fixture)
    return f'<div class="section-head"><h2>{number}. {_e(title)}</h2>{badge}</div>'


def render_html(report: AssembledReport) -> str:
    """Render an offline, strictly escaped static HTML5 report from an AssembledReport."""
    result = report.report_model.result
    is_fixture = report.report_model.fixture

    fixture_top_banner = (
        '<div class="fixture-banner" role="alert">'
        "<strong>FIXTURE</strong> — 이 보고서는 합성 테스트(fixture) 데이터로 생성되었습니다. "
        "실제 정확성·성능 채택 근거로 사용할 수 없습니다."
        "</div>"
        if is_fixture
        else ""
    )

    # Section 1: Mode, scope, coverage
    cov = report.coverage
    covered_str = ", ".join(cov.covered) if cov and cov.covered else "없음"
    missing_str = ", ".join(cov.missing) if cov and cov.missing else "없음"
    cov_status = cov.coverage.value if cov is not None else "N/A"

    # Section 2: Recommendations & overrides
    rec_rows_html: list[str] = []
    if report.language_recommendation is not None:
        for fn_name, langs in sorted(report.language_recommendation.recommendations.items()):
            rationale = report.language_recommendation.rationale.get(fn_name, "")
            override = report.language_overrides.get(fn_name, "—")
            rec_rows_html.append(
                "<tr>"
                f"<td><code>{_e(fn_name)}</code></td>"
                f"<td>{_e(', '.join(langs))}</td>"
                f"<td>{_e(rationale)}</td>"
                f"<td><code>{_e(override)}</code></td>"
                "</tr>"
            )
    for fn_name, override in sorted(report.language_overrides.items()):
        if (
            report.language_recommendation is None
            or fn_name not in report.language_recommendation.recommendations
        ):
            rec_rows_html.append(
                "<tr>"
                f"<td><code>{_e(fn_name)}</code></td>"
                "<td>—</td><td>사용자 지정 override</td>"
                f"<td><code>{_e(override)}</code></td>"
                "</tr>"
            )
    if not rec_rows_html:
        rec_rows_html.append('<tr><td colspan="4">기록된 언어 추천·override 없음</td></tr>')

    # Section 3: Provenance (baseline, candidates, public I/O, environment, repro commands)
    target_rows_html = [
        "<tr>"
        f"<td><code>{_e(t.target_id)}</code></td>"
        f"<td>{_e(t.role)}</td>"
        f"<td>{_e(t.language)}</td>"
        f"<td class=\"wrap-path\"><code>{_e(t.entrypoint_or_wrapper)}</code></td>"
        f"<td class=\"wrap-path\"><code>{_e(t.binary_path or '—')}</code></td>"
        f"<td class=\"wrap-path\"><code>{_e(t.execution_path or t.entrypoint_or_wrapper)}</code></td>"
        f"<td>{'PASS' if t.correctness_passed else 'FAIL'}</td>"
        "</tr>"
        for t in report.targets
    ] or ['<tr><td colspan="7">등록된 비교 대상 없음</td></tr>']

    io_rows_html = [
        "<tr>"
        f"<td><code>{_e(w.workload_id)}</code></td>"
        f"<td>{_e(w.phase)}</td>"
        f"<td>{_e(w.description or '—')}</td>"
        f"<td class=\"wrap-path\"><code>{_e(w.input_path or '—')}</code></td>"
        f"<td>{_e(w.output_summary or '—')}</td>"
        "</tr>"
        for w in report.public_workloads
    ] or ['<tr><td colspan="5">공개 입출력 workload 요약 없음 (비공개 최종 확인 입력은 제외됨)</td></tr>']

    env_rows_html = [
        f"<tr><td><code>{_e(k)}</code></td><td class=\"wrap-path\">{_e(v)}</td></tr>"
        for k, v in sorted(report.environment.items())
    ] or ['<tr><td colspan="2">기록된 환경 정보 없음</td></tr>']

    repro_list_html = (
        "".join(f'<li><code class="wrap-path">{_e(cmd)}</code></li>' for cmd in report.repro_commands)
        if report.repro_commands
        else "<li>기록된 재현 명령 없음</li>"
    )

    # Section 4: Actual paths, native_calls/fallback_calls, measurement boundaries
    boundary_list_html = "".join(f"<li>{_e(b)}</li>" for b in report.measurement_boundaries)
    tel_rows_html = [
        "<tr>"
        f"<td><code>{_e(t.target_id)}</code></td>"
        f"<td><code>{_e(t.workload_id)}</code></td>"
        f"<td>{_e('—' if t.native_calls is None else t.native_calls)}</td>"
        f"<td>{_e('—' if t.fallback_calls is None else t.fallback_calls)}</td>"
        f"<td>{'예' if t.all_fallback else '아니오'}</td>"
        f"<td>{'예' if t.invoked else '아니오'}</td>"
        f"<td>{'포함' if t.eligible_for_improvement else '제외 (' + _e(t.exclusion_reason or 'excluded') + ')'}</td>"
        "</tr>"
        for t in report.telemetry
    ] or ['<tr><td colspan="7">기록된 native/fallback 호출 텔레메트리 없음</td></tr>']

    # Section 5: Modification lineage, attempts, costs
    lineage_rows_html = [
        "<tr>"
        f"<td><code>{_e(item.attempt_id)}</code></td>"
        f"<td><code>{_e(item.parent_attempt_id or 'root')}</code></td>"
        f"<td><code>{_e(item.candidate_id)}</code></td>"
        f"<td>{_e(item.language)}</td>"
        f"<td>{_e(item.stage)}</td>"
        f"<td>{_e(item.status)}</td>"
        f"<td>{_e(item.summary)}</td>"
        "</tr>"
        for item in report.lineage
    ] or ['<tr><td colspan="7">기록된 수정 계보 없음</td></tr>']

    cost_rows_html = [
        "<tr>"
        f"<td><code>{_e(c.target_id)}</code></td>"
        f"<td>{_e(_fmt_ns_ms(c.steady_state_median_ns))}</td>"
        f"<td>{_e(_fmt_ns_ms(c.cold_init_ns))}</td>"
        f"<td>{_e(_fmt_ns_ms(c.import_init_ns))}</td>"
        f"<td>{_e(_fmt_float(c.build_cost_ms, 2, ' ms'))}</td>"
        f"<td>{_e(_fmt_float(c.model_cost_usd, 4, ' USD'))}</td>"
        "</tr>"
        for c in report.cost_breakdowns
    ] or ['<tr><td colspan="6">기록된 비용 분리 내역 없음</td></tr>']

    # Section 6: Static & Dynamic evidence
    static_rows_html = [
        "<tr>"
        f"<td><code>{_e(s.candidate_id)}</code></td>"
        f"<td><strong>{_e(s.status.value)}</strong></td>"
        f"<td>{'완료' if s.required_checks_complete else '미완료'}</td>"
        f"<td>{_e(s.blocking_diagnostic_count)}</td>"
        f"<td><code>{_e(', '.join(s.delegated_obligation_ids) or '—')}</code></td>"
        f"<td class=\"wrap-path\"><code>{_e(s.artifact_sha256)}</code></td>"
        f"<td>{_e(s.summary)}</td>"
        "</tr>"
        for s in report.static_evidence
    ] or ['<tr><td colspan="7">기록된 정적 분석 근거 없음</td></tr>']

    dynamic_rows_html = [
        "<tr>"
        f"<td><code>{_e(d.candidate_id)}</code></td>"
        f"<td>{_e(d.phase)}</td>"
        f"<td><strong>{_e(d.status.value)}</strong></td>"
        f"<td>{_e(d.obligations_passed)} / {_e(d.obligations_executed)}</td>"
        f"<td>{_e(d.function_cases_passed)} / {_e(d.integration_cases_passed)}</td>"
        f"<td><code>{_e(', '.join(d.passed_scenario_ids) or '—')}</code></td>"
        f"<td>{_e(d.counterexample_count)}</td>"
        f"<td>{_e(d.summary)}</td>"
        "</tr>"
        for d in report.dynamic_evidence
    ] or ['<tr><td colspan="8">기록된 동적 검증 근거 없음</td></tr>']

    # Section 7: Statistics (Chart + Adjacent Raw Numeric Table) + Raw Samples Table + Retention/Limitations
    chart_svg = _render_svg_chart(report.comparison_rows, report.threshold)
    comp_rows_html = [
        "<tr>"
        f"<td><code>{_e(r.candidate_id)}</code></td>"
        f"<td><strong>{r.speedup:.4f}x</strong></td>"
        f"<td>[{r.ci95_lower:.4f}, {r.ci95_upper:.4f}]</td>"
        f"<td>{_e(_fmt_ns_ms(r.baseline_median_ns))}</td>"
        f"<td>{_e(_fmt_ns_ms(r.candidate_median_ns))}</td>"
        f"<td>{_e(_fmt_float(r.percent_reduction, 2, '%'))}</td>"
        f"<td>{_e(_fmt_float(r.function_speedup, 4, 'x'))}{' (함수만 개선)' if r.function_only_improved else ''}</td>"
        f"<td>{_e(r.threshold_relation)}</td>"
        "</tr>"
        for r in report.comparison_rows
    ] or ['<tr><td colspan="8">비교 통계 없음</td></tr>']

    sample_rows_html = [
        "<tr>"
        f"<td class=\"wrap-path\"><code>{_e(s.sample_id)}</code></td>"
        f"<td>{_e(s.boundary)}</td>"
        f"<td><code>{_e(s.target_id)}</code></td>"
        f"<td><code>{_e(s.workload_id)}</code></td>"
        f"<td><code>{_e(s.block_id)}</code></td>"
        f"<td class=\"num\">{s.elapsed:,} {s.unit}</td>"
        f"<td>{'포함' if s.eligible_for_improvement else '제외 (' + _e(s.exclusion_reason or '') + ')'}</td>"
        "</tr>"
        for s in report.sample_rows
    ] or ['<tr><td colspan="7">원시 표본 없음</td></tr>']

    failed_rows_html = [
        "<tr>"
        f"<td><code>{_e(f.target_id)}</code></td>"
        f"<td><code>{_e(f.workload_id)}</code></td>"
        f"<td><code>{_e(f.block_id)}</code></td>"
        f"<td>{_e(f.boundary)}</td>"
        f"<td><strong>{_e(f.status)}</strong></td>"
        f"<td>{_e(f.diagnostic)}</td>"
        "</tr>"
        for f in report.failed_samples
    ]

    retention_html = (
        "".join(f"<li>{_e(r)}</li>" for r in report.baseline_retention_reasons)
        if report.baseline_retention_reasons
        else "<li>해당 없음 (또는 코어 결정 사유 참조)</li>"
    )
    reasons_html = (
        "".join(f"<li>{_e(r)}</li>" for r in result.reasons)
        if result.reasons
        else "<li>기록된 코어 결정 사유 없음</li>"
    )
    limitations_html = "".join(f"<li>{_e(lim)}</li>" for lim in report.limitations)

    # Section 8: Hash ledger
    hash_rows_html = [
        "<tr>"
        f"<td><code>{_e(h.label)}</code></td>"
        f"<td class=\"wrap-path\"><code>{_e(h.path_or_scope)}</code></td>"
        f"<td class=\"wrap-path\"><code>{_e(h.sha256)}</code></td>"
        "</tr>"
        for h in report.hash_entries
    ] or ['<tr><td colspan="3">기록된 해시 없음</td></tr>']

    failed_block_html = (
        "<h3>실패·중단·시간초과 표본 기록 (0ns 미저장 · 무음 삭제 금지)</h3>"
        "<table><thead><tr>"
        "<th>대상</th><th>Workload</th><th>블록</th><th>경계</th><th>상태</th><th>진단</th>"
        "</tr></thead><tbody>"
        + "".join(failed_rows_html)
        + "</tbody></table>"
        if failed_rows_html
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{_e(report.title)}</title>
<style>
  :root {{
    --bg: #f8fafc;
    --surface: #ffffff;
    --text: #0f172a;
    --muted: #475569;
    --border: #cbd5e1;
    --accent: #1d4ed8;
    --danger-bg: #fef2f2;
    --danger-border: #dc2626;
    --danger-text: #991b1b;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    background: var(--bg);
    color: var(--text);
    font-family: "Malgun Gothic", "NanumGothic", "Noto Sans KR", system-ui, -apple-system, sans-serif;
    line-height: 1.5;
    font-size: 14px;
  }}
  .fixture-banner {{
    position: sticky;
    top: 0;
    z-index: 100;
    background: var(--danger-bg);
    color: var(--danger-text);
    border-bottom: 2px solid var(--danger-border);
    padding: 10px 20px;
    font-weight: 600;
    text-align: center;
  }}
  .fixture-badge {{
    display: inline-block;
    background: #dc2626;
    color: #ffffff;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 999px;
    letter-spacing: 0.04em;
    white-space: nowrap;
  }}
  .container {{
    max-width: 1280px;
    margin: 0 auto;
    padding: 24px 20px 48px;
  }}
  header.report-header {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 20px 24px;
    margin-bottom: 20px;
  }}
  header.report-header h1 {{
    margin: 0 0 10px;
    font-size: 22px;
  }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 12px;
    margin-top: 12px;
  }}
  .kpi-card {{
    background: #f1f5f9;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 14px;
  }}
  .kpi-label {{ font-size: 11px; color: var(--muted); }}
  .kpi-value {{ font-size: 16px; font-weight: 700; margin-top: 2px; word-break: break-word; }}
  section.card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 18px 22px;
    margin-bottom: 18px;
  }}
  .section-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    border-bottom: 1px solid #e2e8f0;
    padding-bottom: 8px;
    margin-bottom: 14px;
  }}
  .section-head h2 {{
    margin: 0;
    font-size: 17px;
  }}
  h3 {{
    font-size: 14px;
    margin: 14px 0 8px;
    color: #1e293b;
  }}
  .chart-and-table {{
    display: grid;
    grid-template-columns: minmax(320px, 1fr) minmax(380px, 1.25fr);
    gap: 18px;
    align-items: start;
  }}
  @media (max-width: 960px) {{
    .chart-and-table {{ grid-template-columns: 1fr; }}
  }}
  .chart-box {{
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 8px;
    background: #ffffff;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 12.5px;
    margin-bottom: 10px;
  }}
  th, td {{
    border: 1px solid #e2e8f0;
    padding: 6px 8px;
    text-align: left;
    vertical-align: top;
  }}
  th {{
    background: #f1f5f9;
    font-weight: 600;
    color: #1e293b;
  }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
  code {{
    font-family: Consolas, "Courier New", monospace;
    font-size: 12px;
    background: #f1f5f9;
    padding: 1px 4px;
    border-radius: 3px;
  }}
  .wrap-path {{
    overflow-wrap: anywhere;
    word-break: break-all;
  }}
  ul {{ margin: 6px 0 10px 20px; padding: 0; }}
  .meta-note {{ font-size: 12px; color: var(--muted); }}
  @media print {{
    body {{ background: #ffffff; }}
    .fixture-banner {{ position: static; }}
    section.card {{ break-inside: avoid; }}
  }}
</style>
</head>
<body>
{fixture_top_banner}
<div class="container">
  <header class="report-header">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
      <h1>{_e(report.title)}</h1>
      {_fixture_badge(is_fixture)}
    </div>
    <p class="meta-note">
      오프라인 정적 보고서 · 생성 기준: <code>{_e(report.generated_at)}</code> ·
      단계: <code>{_e(report.phase)}</code> ({'독립 최종 확인' if report.is_final_confirmation else '개발 비교'}) ·
      최소 개선폭 기준: <strong>T = {report.threshold:.2f}x</strong> ({int(round(report.confidence_level * 100))}% 신뢰구간)
    </p>
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Job ID</div>
        <div class="kpi-value"><code>{_e(result.job_id)}</code></div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">코어 최종 판정 (Outcome)</div>
        <div class="kpi-value">{_e(result.outcome.value)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">채택 후보</div>
        <div class="kpi-value"><code>{_e(result.selected_candidate_id or '없음 (원본 유지)')}</code></div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">최적화 모드 / 범위</div>
        <div class="kpi-value">{_e(report.optimization_mode.value)} / <code>{_e(report.requested_scope)}</code></div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">표본 수 / 시도 횟수</div>
        <div class="kpi-value">{len(report.sample_rows)} 표본 / {report.total_attempts} 시도</div>
      </div>
    </div>
  </header>

  <section class="card" id="sec-mode-scope">
    {_section_header(1, "모드 · 포팅 범위 · 누락", is_fixture)}
    <table>
      <thead><tr><th>항목</th><th>값</th></tr></thead>
      <tbody>
        <tr><td>최적화 모드</td><td><code>{_e(report.optimization_mode.value)}</code></td></tr>
        <tr><td>요청 범위 (requested_scope)</td><td><code>{_e(report.requested_scope)}</code></td></tr>
        <tr><td>포팅 커버리지 (Coverage)</td><td><strong>{_e(cov_status)}</strong></td></tr>
        <tr><td>포팅 포함 대상</td><td>{_e(covered_str)}</td></tr>
        <tr><td>누락 항목</td><td>{_e(missing_str)}</td></tr>
      </tbody>
    </table>
  </section>

  <section class="card" id="sec-recommendations">
    {_section_header(2, "언어 추천 근거 · Override", is_fixture)}
    <table>
      <thead><tr><th>대상 함수</th><th>추천 언어</th><th>추천 근거</th><th>사용자 Override</th></tr></thead>
      <tbody>{''.join(rec_rows_html)}</tbody>
    </table>
  </section>

  <section class="card" id="sec-provenance">
    {_section_header(3, "원본 · 후보 · 공개 입출력 · 환경 · 재현 명령", is_fixture)}
    <h3>원본 및 후보 목록</h3>
    <table>
      <thead><tr><th>대상 ID</th><th>역할</th><th>언어</th><th>진입점/래퍼</th><th>바이너리</th><th>실제 실행 경로</th><th>정확성</th></tr></thead>
      <tbody>{''.join(target_rows_html)}</tbody>
    </table>
    <h3>공개 입출력 요약 (비공개 최종 확인 입력 제외)</h3>
    <table>
      <thead><tr><th>Workload ID</th><th>단계</th><th>설명</th><th>공개 입력 경로</th><th>출력 요약</th></tr></thead>
      <tbody>{''.join(io_rows_html)}</tbody>
    </table>
    <h3>실행 환경</h3>
    <table>
      <thead><tr><th>항목</th><th>값</th></tr></thead>
      <tbody>{''.join(env_rows_html)}</tbody>
    </table>
    <h3>재현 명령</h3>
    <ul>{repro_list_html}</ul>
  </section>

  <section class="card" id="sec-execution">
    {_section_header(4, "실제 경로 · native_calls / fallback_calls · 측정 경계", is_fixture)}
    <h3>측정 경계 및 스케줄</h3>
    <ul>
      {boundary_list_html}
      <li>스케줄 설계: <code>{_e(report.schedule_design or '—')}</code> · seed: <code>{_e('—' if report.schedule_seed is None else report.schedule_seed)}</code></li>
    </ul>
    <h3>호출 텔레메트리 및 개선 근거 적격성</h3>
    <table>
      <thead><tr><th>대상 ID</th><th>Workload</th><th>native_calls</th><th>fallback_calls</th><th>all_fallback</th><th>호출 여부</th><th>개선 근거 적격성</th></tr></thead>
      <tbody>{''.join(tel_rows_html)}</tbody>
    </table>
  </section>

  <section class="card" id="sec-lineage">
    {_section_header(5, "수정 계보 · 시도 · 분리 비용", is_fixture)}
    <p class="meta-note">총 시도 횟수: <strong>{report.total_attempts}</strong> · 정상 반복 실행시간에 초기화·빌드·모델 비용을 합산하지 않습니다.</p>
    <h3>수정 계보</h3>
    <table>
      <thead><tr><th>시도 ID</th><th>부모 시도</th><th>후보 ID</th><th>언어</th><th>단계</th><th>상태</th><th>요약</th></tr></thead>
      <tbody>{''.join(lineage_rows_html)}</tbody>
    </table>
    <h3>비용 분리 기록</h3>
    <table>
      <thead><tr><th>대상 ID</th><th>정상 반복 중앙값</th><th>최초 Cold Init</th><th>Import Init</th><th>빌드 비용</th><th>모델 비용</th></tr></thead>
      <tbody>{''.join(cost_rows_html)}</tbody>
    </table>
  </section>

  <section class="card" id="sec-verification">
    {_section_header(6, "정적 · 동적 검증 근거", is_fixture)}
    <h3>정적 분석 근거 (상세 로그 제외)</h3>
    <table>
      <thead><tr><th>후보 ID</th><th>상태</th><th>필수 검사</th><th>차단 진단 수</th><th>위임 의무 ID</th><th>산출물 SHA-256</th><th>요약</th></tr></thead>
      <tbody>{''.join(static_rows_html)}</tbody>
    </table>
    <h3>동적 검증 근거 (비공개 입력 제외)</h3>
    <table>
      <thead><tr><th>후보 ID</th><th>단계</th><th>상태</th><th>의무 통과/실행</th><th>함수/통합 통과 건수</th><th>통과 시나리오</th><th>반례 수</th><th>요약</th></tr></thead>
      <tbody>{''.join(dynamic_rows_html)}</tbody>
    </table>
  </section>

  <section class="card" id="sec-stats">
    {_section_header(7, "전체/함수 통계 · 95% 신뢰구간 · 원본 유지 사유 · 한계", is_fixture)}
    <div class="chart-and-table">
      <div class="chart-box">
        {chart_svg}
      </div>
      <div>
        <h3>비교 수치 표 (차트 인접 원시 수치)</h3>
        <table>
          <thead>
            <tr>
              <th>후보 ID</th>
              <th>Speedup (B/C)</th>
              <th>95% CI</th>
              <th>원본 중앙값 (B)</th>
              <th>후보 중앙값 (C)</th>
              <th>단축률</th>
              <th>함수 Speedup</th>
              <th>T={report.threshold:.2f} 판정</th>
            </tr>
          </thead>
          <tbody>{''.join(comp_rows_html)}</tbody>
        </table>
      </div>
    </div>
    {failed_block_html}
    <h3>원시 표본 표 (CSV 동일 sample_id 참조)</h3>
    <table>
      <thead>
        <tr>
          <th>sample_id</th>
          <th>경계</th>
          <th>대상 ID</th>
          <th>Workload</th>
          <th>블록</th>
          <th>측정 시간</th>
          <th>개선 근거</th>
        </tr>
      </thead>
      <tbody>{''.join(sample_rows_html)}</tbody>
    </table>
    <h3>코어 결정 사유</h3>
    <ul>{reasons_html}</ul>
    <h3>원본 유지 사유</h3>
    <ul>{retention_html}</ul>
    <h3>한계 및 제외 정책</h3>
    <ul>{limitations_html}</ul>
  </section>

  <section class="card" id="sec-hashes">
    {_section_header(8, "모든 암호화 해시 (SHA-256)", is_fixture)}
    <table>
      <thead><tr><th>구분</th><th>경로 / 대상</th><th>SHA-256</th></tr></thead>
      <tbody>{''.join(hash_rows_html)}</tbody>
    </table>
  </section>
</div>
</body>
</html>
"""


def write_html_report(report: AssembledReport, path: Path) -> Path:
    """Atomically write the offline static HTML report."""
    return write_text_atomic(path, render_html(report))
