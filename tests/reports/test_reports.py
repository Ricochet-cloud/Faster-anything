"""Comprehensive tests for offline HTML, Korean PDF, and raw CSV report generation."""

from __future__ import annotations

import csv
import io
import re
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from fasteranything.benchmarks.models import CostBreakdown, WorkloadTelemetry
from fasteranything.contracts.models import (
    BenchmarkSample,
    CheckStatus,
    ComparisonSummary,
    Coverage,
    CoverageResult,
    FileDigest,
    LanguageRecommendationReport,
    OptimizationMode,
    OptimizationResult,
    Outcome,
    ReportModel,
)
from fasteranything.reports import (
    AttemptLineageEntry,
    CandidateReportEntry,
    DynamicEvidenceSummary,
    PublicWorkloadEntry,
    ReportEvidenceSnapshot,
    StaticEvidenceSummary,
    assemble_report,
    available_pdf_backends,
    export_report_bundle,
    insert_break_hints,
    render_html,
    render_pdf_bytes,
    render_samples_csv,
    resolve_korean_font,
    write_bytes_atomic,
)


def _extract_builtin_pdf_pages_text(pdf_bytes: bytes) -> list[str]:
    """Pure-stdlib PDF text extractor for verifying pages, Korean ToUnicode, and FIXTURE badges."""
    gid_to_char: dict[str, str] = {}
    content_streams: list[bytes] = []
    pattern = rb"<<([^>]*)>>\r?\nstream\r?\n(.*?)\r?\nendstream"
    for match in re.finditer(pattern, pdf_bytes, flags=re.DOTALL):
        header = match.group(1)
        if b"/Length1" in header:
            # Skip embedded TrueType FontFile2 binary streams.
            continue
        raw = match.group(2)
        try:
            decoded = zlib.decompress(raw)
        except zlib.error:
            decoded = raw
        if b"beginbfchar" in decoded:
            text = decoded.decode("ascii", errors="ignore")
            for pair in re.finditer(r"<([0-9A-Fa-f]{4})>\s*<([0-9A-Fa-f]{4})>", text):
                gid_to_char[pair.group(1).upper()] = chr(int(pair.group(2), 16))
        elif b" Tj ET" in decoded:
            content_streams.append(decoded)

    pages_text: list[str] = []
    for stream in content_streams:
        content = stream.decode("latin-1", errors="ignore")
        pieces: list[str] = []
        for token in re.finditer(r"<([0-9A-Fa-f]+)>\s*Tj|\(([^)]*)\)\s*Tj", content):
            if token.group(1) is not None:
                hex_str = token.group(1).upper()
                chars = [
                    gid_to_char.get(hex_str[i : i + 4], "?")
                    for i in range(0, len(hex_str), 4)
                ]
                pieces.append("".join(chars))
            elif token.group(2) is not None:
                pieces.append(
                    token.group(2).replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
                )
        pages_text.append("\n".join(pieces))
    return pages_text


def _extract_pdf_pages_text(pdf_bytes: bytes, backend: str) -> list[str]:
    """Use pypdf when installed, otherwise fall back to pure-stdlib extractor for builtin PDFs."""
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        assert backend == "builtin"
        return _extract_builtin_pdf_pages_text(pdf_bytes)
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return [(page.extract_text() or "") for page in reader.pages]


def _make_rich_snapshot(
    *,
    fixture: bool = True,
    num_blocks: int = 12,
    inject_xss: bool = False,
) -> ReportEvidenceSnapshot:
    plan_sha = "a" * 64
    base_sha = "b" * 64
    cand_sha = "c" * 64
    samples: list[BenchmarkSample] = []
    for blk in range(1, num_blocks + 1):
        block_id = f"block-{blk:02d}"
        samples.append(
            BenchmarkSample(
                target_id="baseline",
                target_sha256=base_sha,
                benchmark_plan_sha256=plan_sha,
                workload_id="public:compute_kernel",
                block_id=block_id,
                unit="ns",
                elapsed=20_000_000 + blk * 10_000,
            )
        )
        samples.append(
            BenchmarkSample(
                target_id="cand-rust-01",
                target_sha256=cand_sha,
                benchmark_plan_sha256=plan_sha,
                workload_id="public:compute_kernel",
                block_id=block_id,
                unit="ns",
                elapsed=10_000_000 + blk * 5_000,
            )
        )

    long_path = (
        "workspaces/very_long_nested_directory_structure_for_line_wrapping_check/"
        "subproject_alpha/native_candidates/cand-rust-01/target/release/"
        "fasteranything_compute_kernel_wrapper_v1_2_0.pyd"
    )
    xss_text = '<script>alert("xss")</script> & "><img src=x onerror=alert(1)>' if inject_xss else "안전한 Rust PyO3 포트"
    job_id = 'job-<script>bad</script>' if inject_xss else "job-report-01"

    return ReportEvidenceSnapshot(
        result=OptimizationResult(
            job_id=job_id,
            outcome=Outcome.IMPROVED,
            selected_candidate_id="cand-rust-01",
            comparisons=[
                ComparisonSummary(
                    baseline_id="baseline",
                    candidate_id="cand-rust-01",
                    speedup=2.0,
                    ci95_lower=1.95,
                    ci95_upper=2.05,
                )
            ],
            reasons=[
                f"전체 업무 95% 신뢰구간 하한(1.9500) >= T(1.10) 충족 ({xss_text})",
                "Bearer super_secret_bearer_token_123456 should be redacted",
            ],
        ),
        evidence=[
            FileDigest(path="baseline/main.py", sha256="1" * 64),
            FileDigest(path=long_path, sha256="2" * 64),
        ],
        fixture=fixture,
        optimization_mode=OptimizationMode.HYBRID_FUNCTION,
        requested_scope="checksum",
        coverage=CoverageResult(
            coverage=Coverage.PARTIAL,
            covered=["checksum"],
            missing=["io_helper"],
        ),
        language_recommendation=LanguageRecommendationReport(
            job_id=job_id,
            recommendations={"checksum": ["rust", "cpp"]},
            rationale={"checksum": f"바이트 반복 연산 최적화 적합 ({xss_text})"},
        ),
        language_overrides={"checksum": "rust"},
        targets=[
            CandidateReportEntry(
                target_id="baseline",
                role="baseline",
                language="python",
                entrypoint_or_wrapper="baseline/main.py",
                execution_path="baseline/main.py",
            ),
            CandidateReportEntry(
                target_id="cand-rust-01",
                role="candidate",
                language="rust",
                entrypoint_or_wrapper=long_path,
                binary_path="cand-rust-01/native.pyd",
                execution_path=long_path,
            ),
        ],
        public_workloads=[
            PublicWorkloadEntry(
                workload_id="public:compute_kernel",
                phase="public",
                description="공개 체크섬 벤치마크 입력",
                input_path="examples/golden/02_compute_kernel/input.json",
                output_summary="체크섬 배열 일치",
            ),
            PublicWorkloadEntry(
                workload_id="final_confirmation:secret_case",
                phase="final_confirmation",
                description="SHOULD_NOT_APPEAR_PRIVATE_WORKLOAD",
                input_path="private/confirmation_secret.json",
                output_summary="hidden",
            ),
        ],
        environment={
            "os": "Windows-11-x64",
            "python": "3.12.16",
            "OPENAI_API_KEY": "sk-secretkey999999999999",
            "notes": xss_text,
        },
        repro_commands=[
            f"python -m fasteranything.benchmarks --request run.json --response out.json # {xss_text}"
        ],
        lineage=[
            AttemptLineageEntry(
                attempt_id="att-01",
                parent_attempt_id=None,
                candidate_id="cand-rust-01",
                language="rust",
                stage="initial_port",
                status="PASS",
                summary=xss_text,
            )
        ],
        static_evidence=[
            StaticEvidenceSummary(
                candidate_id="cand-rust-01",
                status=CheckStatus.PASS,
                artifact_sha256="3" * 64,
                required_checks_complete=True,
                blocking_diagnostic_count=0,
                delegated_obligation_ids=["u32-wraparound"],
                summary="차단 진단 없음",
            )
        ],
        dynamic_evidence=[
            DynamicEvidenceSummary(
                candidate_id="cand-rust-01",
                status=CheckStatus.PASS,
                phase="final_confirmation",
                artifact_sha256="4" * 64,
                obligations_executed=1,
                obligations_passed=1,
                function_cases_passed=128,
                integration_cases_passed=3,
                passed_scenario_ids=["public-small", "confirmation-full"],
                counterexample_count=0,
                summary="모든 동적 검증 통과",
            )
        ],
        end_to_end_samples=samples,
        telemetry=[
            WorkloadTelemetry(
                target_id="cand-rust-01",
                workload_id="public:compute_kernel",
                native_calls=num_blocks,
                fallback_calls=0,
                all_fallback=False,
                invoked=True,
                eligible_for_improvement=True,
            )
        ],
        cost_breakdowns=[
            CostBreakdown(
                target_id="cand-rust-01",
                steady_state_median_ns=10_032_500.0,
                cold_init_ns=12_000_000,
                import_init_ns=900_000,
                build_cost_ms=3100.5,
                model_cost_usd=0.025,
            )
        ],
        baseline_retention_reasons=["해당 없음 (cand-rust-01 채택)"],
        hashes={
            "source_manifest_sha256": "5" * 64,
            "semantic_contract_sha256": "6" * 64,
        },
        private_final_confirmation_inputs=["TOP_SECRET_CONFIRMATION_VECTOR_98765"],
        raw_logs=["VERBOSE_DEBUG_LOG_DO_NOT_LEAK_777"],
        secrets={"codex_token": "ghp_MyHiddenGitHubToken9999999"},
    )


def test_reports_package_has_no_qt_dependency() -> None:
    script = (
        "import sys\n"
        "sys.modules['PySide6'] = None\n"
        "sys.modules['PyQt6'] = None\n"
        "import fasteranything.reports as r\n"
        "assert 'PySide6.QtCore' not in sys.modules\n"
        "assert 'PyQt6.QtCore' not in sys.modules\n"
        "assert callable(r.export_report_bundle)\n"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_html_strict_escaping_offline_guarantee_and_chart_adjacent_to_table() -> None:
    snapshot = _make_rich_snapshot(fixture=True, num_blocks=4, inject_xss=True)
    assembled = assemble_report(snapshot)
    html_text = render_html(assembled)

    # Strict escaping: NO raw <script> or unescaped <img> tag anywhere!
    assert "<script" not in html_text.lower()
    assert "<img " not in html_text.lower()
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html_text
    assert "&lt;img src=x onerror=alert(1)&gt;" in html_text

    # 100% offline: no remote http/https stylesheet, script, or image fetch
    assert not re.search(r'(?:src|href)\s*=\s*["\']https?://', html_text, flags=re.IGNORECASE)
    assert "@import" not in html_text.lower()

    # Inline SVG chart adjacent to raw numeric comparison table inside .chart-and-table
    assert 'class="chart-and-table"' in html_text
    assert '<svg class="speedup-chart"' in html_text
    assert "비교 수치 표 (차트 인접 원시 수치)" in html_text
    assert "최소 기준 T=1.10x" in html_text


def test_secrets_raw_logs_and_private_confirmation_inputs_excluded_everywhere(
    tmp_path: Path,
) -> None:
    snapshot = _make_rich_snapshot(fixture=False, num_blocks=4)
    assembled, paths = export_report_bundle(snapshot, tmp_path, pdf_backend="builtin")

    html_text = paths.html_path.read_text(encoding="utf-8")
    csv_text = paths.csv_path.read_text(encoding="utf-8")
    pdf_pages = _extract_pdf_pages_text(paths.pdf_path.read_bytes(), "builtin")
    pdf_all = "\n".join(pdf_pages)

    forbidden = [
        "sk-secretkey999999999999",
        "ghp_MyHiddenGitHubToken9999999",
        "super_secret_bearer_token_123456",
        "TOP_SECRET_CONFIRMATION_VECTOR_98765",
        "VERBOSE_DEBUG_LOG_DO_NOT_LEAK_777",
        "SHOULD_NOT_APPEAR_PRIVATE_WORKLOAD",
        "private/confirmation_secret.json",
    ]
    for secret in forbidden:
        assert secret not in html_text
        assert secret not in csv_text
        assert secret not in pdf_all
    assert assembled.redacted_secret_count >= 2
    assert assembled.excluded_private_input_count >= 2
    assert assembled.excluded_raw_log_count == 1


@pytest.mark.parametrize("backend", ["builtin", "reportlab"])
def test_cross_format_consistency_and_korean_pdf_multipage_rendering(
    tmp_path: Path, backend: str
) -> None:
    if backend == "reportlab" and not available_pdf_backends()["reportlab"]:
        pytest.skip("reportlab optional backend not installed in this environment")

    snapshot = _make_rich_snapshot(fixture=True, num_blocks=16)
    assembled, paths = export_report_bundle(
        snapshot, tmp_path / backend, stem="consistent", pdf_backend=backend  # type: ignore[arg-type]
    )

    # Canonical ReportModel assembled once
    assert isinstance(assembled.report_model, ReportModel)
    assert assembled.report_model.fixture is True
    assert assembled.report_model.result.outcome == Outcome.IMPROVED
    assert assembled.report_model.result.selected_candidate_id == "cand-rust-01"

    html_text = paths.html_path.read_text(encoding="utf-8")
    csv_text = paths.csv_path.read_text(encoding="utf-8")
    pdf_bytes = paths.pdf_path.read_bytes()

    # Valid PDF framing and zero leftover atomic temp files
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes[-64:]
    assert not list((tmp_path / backend).glob(".fa-report-*"))

    # Parse CSV rows and verify exact alignment with assembled sample_rows & ReportModel
    csv_rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(csv_rows) == len(assembled.sample_rows) == 32
    expected_sample_ids = [s.sample_id for s in assembled.sample_rows]
    assert [r["sample_id"] for r in csv_rows] == expected_sample_ids
    assert all(r["outcome"] == "IMPROVED" for r in csv_rows)
    assert all(r["selected_candidate_id"] == "cand-rust-01" for r in csv_rows)
    assert all(r["fixture"] == "true" for r in csv_rows)

    # HTML contains every sample_id, core decision, exact speedup/CI, and FIXTURE badges
    assert 'class="fixture-banner"' in html_text
    assert html_text.count('class="fixture-badge"') >= 9  # header + 8 sections
    assert "IMPROVED" in html_text
    assert "2.0000x" in html_text
    assert "[1.9500, 2.0500]" in html_text
    for sid in expected_sample_ids:
        assert sid in html_text

    # PDF multi-page verification: FIXTURE badge on EVERY page, repeating sample_id header,
    # Korean text, legend, wrapped long paths, and shared sample_ids & numbers!
    pages_text = _extract_pdf_pages_text(pdf_bytes, backend)
    assert len(pages_text) >= 2, "expected multi-page PDF to test page breaks"
    for page_idx, page_txt in enumerate(pages_text, start=1):
        assert "FIXTURE" in page_txt, f"page {page_idx} missing FIXTURE badge"

    pdf_full_compact = re.sub(r"[\s\u200b]+", "", "\n".join(pages_text))
    assert "IMPROVED" in pdf_full_compact
    assert "2.0000x" in pdf_full_compact
    assert "[1.9500,2.0500]" in pdf_full_compact
    for sid in expected_sample_ids:
        assert sid in pdf_full_compact, f"sample_id {sid} missing from PDF"

    # Repeating table header check: sample_id header appears on at least 2 pages
    pages_with_sample_header = [p for p in pages_text if "sample_id" in p]
    assert len(pages_with_sample_header) >= 2

    # Korean font check on systems with Korean fonts (e.g. Windows malgun.ttf)
    resolved_font = resolve_korean_font()
    if resolved_font.supports_korean:
        assert any("\uac00" <= ch <= "\ud7a3" for ch in "\n".join(pages_text))
        assert "최소기준T=1.10x" in pdf_full_compact or "T=1.10x" in pdf_full_compact


def test_fixture_false_omits_fixture_badge_across_html_pdf_and_csv(tmp_path: Path) -> None:
    snapshot = _make_rich_snapshot(fixture=False, num_blocks=4)
    _, paths = export_report_bundle(snapshot, tmp_path, pdf_backend="builtin")

    html_text = paths.html_path.read_text(encoding="utf-8")
    csv_text = paths.csv_path.read_text(encoding="utf-8")
    pages_text = _extract_pdf_pages_text(paths.pdf_path.read_bytes(), "builtin")

    assert 'class="fixture-banner"' not in html_text
    assert 'class="fixture-badge"' not in html_text
    assert all("FIXTURE" not in page for page in pages_text)
    csv_rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert csv_rows and all(r["fixture"] == "false" for r in csv_rows)


def test_long_path_break_hints_and_atomic_write_safety(tmp_path: Path) -> None:
    long_path = r"C:\Users\team\projects\fasteranything\very_long_segment_1234567890abcdef\wrapper.pyd"
    hinted = insert_break_hints(long_path, max_token_len=16)
    assert "\u200b" in hinted
    assert hinted.replace("\u200b", "") == long_path

    # Atomic replace preserves prior content if destination cannot be replaced or write succeeds cleanly
    dest = tmp_path / "report.pdf"
    write_bytes_atomic(dest, b"%PDF-1.4 initial\n%%EOF\n")
    assert dest.read_bytes().startswith(b"%PDF-1.4 initial")
    write_bytes_atomic(dest, b"%PDF-1.4 updated\n%%EOF\n")
    assert dest.read_bytes().startswith(b"%PDF-1.4 updated")
    assert not list(tmp_path.glob(".fa-report-*"))

    # Verify render_pdf_bytes and render_samples_csv are deterministic on the same AssembledReport
    assembled = assemble_report(_make_rich_snapshot(fixture=False, num_blocks=2))
    csv_a = render_samples_csv(assembled)
    csv_b = render_samples_csv(assembled)
    assert csv_a == csv_b
    pdf_a, backend_a, _ = render_pdf_bytes(assembled, backend="builtin")
    pdf_b, backend_b, _ = render_pdf_bytes(assembled, backend="builtin")
    assert backend_a == backend_b == "builtin"
    assert pdf_a == pdf_b
