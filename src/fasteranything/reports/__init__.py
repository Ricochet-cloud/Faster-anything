"""Qt-independent offline HTML, Korean PDF, and raw CSV report generation package."""

from __future__ import annotations

from pathlib import Path

from .csv_renderer import CSV_COLUMNS, render_samples_csv, write_samples_csv
from .fonts import BUNDLED_FONTS_DIR, ResolvedFont, insert_break_hints, resolve_korean_font
from .html_renderer import render_html, write_html_report
from .models import (
    AssembledReport,
    AttemptLineageEntry,
    CandidateReportEntry,
    ComparisonRow,
    DynamicEvidenceSummary,
    HashEntry,
    PublicWorkloadEntry,
    ReportBundlePaths,
    ReportEvidenceSnapshot,
    SampleRow,
    StaticEvidenceSummary,
)
from .pdf_renderer import (
    PdfBackendName,
    available_pdf_backends,
    render_pdf_bytes,
    write_pdf_report,
)
from .snapshot import (
    assemble_report,
    make_sample_id,
    sanitize_text,
    write_bytes_atomic,
    write_text_atomic,
)


def export_report_bundle(
    snapshot: ReportEvidenceSnapshot | AssembledReport,
    output_dir: Path,
    *,
    stem: str = "report",
    pdf_backend: PdfBackendName = "auto",
    font_path: Path | str | None = None,
) -> tuple[AssembledReport, ReportBundlePaths]:
    """Assemble ReportModel ONCE and atomically export aligned HTML, Korean PDF, and raw CSV."""
    assembled = (
        snapshot if isinstance(snapshot, AssembledReport) else assemble_report(snapshot)
    )
    html_path = write_html_report(assembled, output_dir / f"{stem}.html")
    pdf_path, used_backend, font_name = write_pdf_report(
        assembled,
        output_dir / f"{stem}.pdf",
        backend=pdf_backend,
        font_path=font_path,
    )
    csv_path = write_samples_csv(assembled, output_dir / f"{stem}.csv")
    return assembled, ReportBundlePaths(
        html_path=html_path,
        pdf_path=pdf_path,
        csv_path=csv_path,
        pdf_backend=used_backend,
        pdf_font=font_name,
    )


__all__ = [
    "BUNDLED_FONTS_DIR",
    "CSV_COLUMNS",
    "AssembledReport",
    "AttemptLineageEntry",
    "CandidateReportEntry",
    "ComparisonRow",
    "DynamicEvidenceSummary",
    "HashEntry",
    "PdfBackendName",
    "PublicWorkloadEntry",
    "ReportBundlePaths",
    "ReportEvidenceSnapshot",
    "ResolvedFont",
    "SampleRow",
    "StaticEvidenceSummary",
    "assemble_report",
    "available_pdf_backends",
    "export_report_bundle",
    "insert_break_hints",
    "make_sample_id",
    "render_html",
    "render_pdf_bytes",
    "render_samples_csv",
    "resolve_korean_font",
    "sanitize_text",
    "write_bytes_atomic",
    "write_html_report",
    "write_pdf_report",
    "write_samples_csv",
    "write_text_atomic",
]
