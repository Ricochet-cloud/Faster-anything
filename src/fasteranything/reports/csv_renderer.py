"""Offline raw CSV exporter referencing the exact assembled ReportModel and sample_id ledger."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from .models import AssembledReport
from .snapshot import write_text_atomic

CSV_COLUMNS: tuple[str, ...] = (
    "sample_id",
    "job_id",
    "outcome",
    "selected_candidate_id",
    "fixture",
    "optimization_mode",
    "phase",
    "boundary",
    "target_id",
    "workload_id",
    "block_id",
    "unit",
    "elapsed",
    "speedup",
    "ci95_lower",
    "ci95_upper",
    "threshold",
    "meets_threshold",
    "native_calls",
    "fallback_calls",
    "eligible_for_improvement",
    "exclusion_reason",
    "target_sha256",
    "benchmark_plan_sha256",
)


def render_samples_csv(report: AssembledReport) -> str:
    """Render raw measurement rows and aligned core comparison figures as RFC-4180 UTF-8 CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)

    result = report.report_model.result
    comp_by_cand = {row.candidate_id: row for row in report.comparison_rows}
    fixture_str = "true" if report.report_model.fixture else "false"
    selected_str = result.selected_candidate_id or ""

    for sample in report.sample_rows:
        comp = comp_by_cand.get(sample.target_id)
        if comp is not None and sample.boundary == "function_batch" and comp.function_speedup:
            speedup = f"{comp.function_speedup:.6f}"
            ci_lo = f"{comp.function_ci95_lower:.6f}" if comp.function_ci95_lower else ""
            ci_hi = f"{comp.function_ci95_upper:.6f}" if comp.function_ci95_upper else ""
        elif comp is not None:
            speedup = f"{comp.speedup:.6f}"
            ci_lo = f"{comp.ci95_lower:.6f}"
            ci_hi = f"{comp.ci95_upper:.6f}"
        else:
            speedup = "1.000000" if sample.target_id == "baseline" else ""
            ci_lo = ""
            ci_hi = ""

        writer.writerow(
            [
                sample.sample_id,
                result.job_id,
                result.outcome.value,
                selected_str,
                fixture_str,
                report.optimization_mode.value,
                sample.phase,
                sample.boundary,
                sample.target_id,
                sample.workload_id,
                sample.block_id,
                sample.unit,
                str(sample.elapsed),
                speedup,
                ci_lo,
                ci_hi,
                f"{report.threshold:.2f}",
                "true" if (comp is not None and comp.meets_threshold) else "false",
                "" if sample.native_calls is None else str(sample.native_calls),
                "" if sample.fallback_calls is None else str(sample.fallback_calls),
                "true" if sample.eligible_for_improvement else "false",
                sample.exclusion_reason or "",
                sample.target_sha256,
                sample.benchmark_plan_sha256,
            ]
        )

    return buf.getvalue()


def write_samples_csv(report: AssembledReport, path: Path) -> Path:
    """Atomically write the UTF-8 raw samples CSV file."""
    return write_text_atomic(path, render_samples_csv(report))
