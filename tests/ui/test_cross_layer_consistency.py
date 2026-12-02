"""End-to-end cross-layer consistency test: benchmarks == reports (HTML/PDF/CSV) == PySide6 UI."""

from __future__ import annotations

import csv
import importlib.util
import io
import os
import re
import zlib
from pathlib import Path

from fasteranything.benchmarks import (
    BenchmarkSpec,
    WorkloadSpec,
    build_prepare_request,
    build_run_request,
    prepare_benchmark_request,
    run_benchmark_request,
)
from fasteranything.contracts.execution_models import ExecutionRequest, ExecutionResult
from fasteranything.contracts.models import (
    BenchmarkSample,
    BenchmarkStatus,
    FileDigest,
    OptimizationMode,
    OptimizationResult,
    Outcome,
)
from fasteranything.core.service import FixtureApplicationService, ServiceReply
from fasteranything.reports import (
    CandidateReportEntry,
    ReportEvidenceSnapshot,
    export_report_bundle,
)
from fasteranything.ui import create_application, create_main_window, parse_comparison_reply

from tests.benchmarks.conftest import (
    FakeExecutionService,
    json_stdout,
    make_baseline_and_candidates,
    make_semantic_contract,
)


def _extract_pdf_compact(pdf_bytes: bytes) -> str:
    gid_to_char: dict[str, str] = {}
    streams: list[bytes] = []
    for match in re.finditer(rb"<<([^>]*)>>\r?\nstream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
        if b"/Length1" in match.group(1):
            continue
        raw = match.group(2)
        try:
            decoded = zlib.decompress(raw)
        except zlib.error:
            decoded = raw
        if b"beginbfchar" in decoded:
            for pair in re.finditer(
                r"<([0-9A-Fa-f]{4})>\s*<([0-9A-Fa-f]{4})>",
                decoded.decode("ascii", errors="ignore"),
            ):
                gid_to_char[pair.group(1).upper()] = chr(int(pair.group(2), 16))
        elif b" Tj ET" in decoded:
            streams.append(decoded)
    pieces: list[str] = []
    for stream in streams:
        text = stream.decode("latin-1", errors="ignore")
        for token in re.finditer(r"<([0-9A-Fa-f]+)>\s*Tj|\(([^)]*)\)\s*Tj", text):
            if token.group(1) is not None:
                hx = token.group(1).upper()
                pieces.append("".join(gid_to_char.get(hx[i : i + 4], "?") for i in range(0, len(hx), 4)))
            elif token.group(2) is not None:
                pieces.append(token.group(2))
    return re.sub(r"[\s\u200b]+", "", "".join(pieces))


def test_benchmarks_reports_and_ui_share_exact_sample_id_numbers_ci_and_outcome(
    tmp_path: Path,
) -> None:
    # 1. Execute real benchmarks prepare -> run on deterministic paired blocks
    source, targets = make_baseline_and_candidates(
        tmp_path,
        baseline_code="def kernel(x):\n    return x // 2\n",
        candidates={"cand-rust-01": "def kernel(x):\n    return x // 2\n"},
    )
    spec = BenchmarkSpec(
        phase="public",
        workloads=[WorkloadSpec(workload_id="public:kernel_e2e", phase="public")],
        num_blocks=6,
        min_blocks=4,
        warmup_runs=0,
        timing_source="execution_result",
        bootstrap_resamples=500,
        seed=2026,
    )
    prep_req = build_prepare_request(
        request_id="prep-cross",
        job_id="job-cross-verify",
        requested_scope="kernel",
        source_manifest=source,
        semantic_contract=make_semantic_contract("cross-verify"),
        comparison_targets=targets,
    )
    prep_out = prepare_benchmark_request(prep_req, tmp_path, spec=spec)
    run_req = build_run_request(
        request_id="run-cross", prepare_request=prep_req, prepare_response=prep_out.response
    )

    def proc_handler(req: ExecutionRequest, idx: int) -> ExecutionResult:
        is_cand = any("cand-rust-01" in tok for tok in req.argv)
        return ExecutionResult(
            status="COMPLETED",
            returncode=0,
            elapsed_ms=5.0 if is_cand else 10.0,
            stdout=json_stdout({"native_calls": 1, "fallback_calls": 0} if is_cand else {}),
        )

    bench_out = run_benchmark_request(
        run_req,
        tmp_path,
        execution=FakeExecutionService(process_handler=proc_handler),
        spec=spec,
    )
    assert bench_out.response.status == BenchmarkStatus.COMPLETED
    assert bench_out.analysis is not None
    bench_summary = bench_out.analysis.comparisons[0]
    raw_samples = [
        BenchmarkSample.model_validate(s) for s in bench_out.response.payload["samples"]
    ]
    assert len(raw_samples) == 12

    # 2. Core OptimizationResult -> Single ReportEvidenceSnapshot -> HTML + PDF + CSV
    core_result = OptimizationResult(
        job_id="job-cross-verify",
        outcome=Outcome.IMPROVED,
        selected_candidate_id="cand-rust-01",
        comparisons=bench_out.analysis.comparisons,
        reasons=["cand-rust-01 전체 업무 95% CI 하한 >= T(1.10)"],
    )
    snapshot = ReportEvidenceSnapshot(
        result=core_result,
        evidence=[FileDigest(path="baseline/main.py", sha256=source.files[0].sha256)],
        fixture=True,
        optimization_mode=OptimizationMode.HYBRID_FUNCTION,
        requested_scope="kernel",
        targets=[
            CandidateReportEntry(
                target_id="baseline",
                role="baseline",
                language="python",
                entrypoint_or_wrapper="baseline/main.py",
            ),
            CandidateReportEntry(
                target_id="cand-rust-01",
                role="candidate",
                language="rust",
                entrypoint_or_wrapper="cand-rust-01/wrapper.py",
                binary_path="cand-rust-01/native.bin",
            ),
        ],
        benchmark_analysis=bench_out.analysis,
        end_to_end_samples=raw_samples,
    )
    assembled, report_paths = export_report_bundle(
        snapshot, tmp_path / "exported", stem="cross", pdf_backend="builtin"
    )
    expected_sample_ids = [row.sample_id for row in assembled.sample_rows]
    expected_speedup_str = f"{bench_summary.speedup:.4f}x"
    expected_ci_str = f"[{bench_summary.ci95_lower:.4f}, {bench_summary.ci95_upper:.4f}]"

    # Verify HTML, PDF, and CSV match benchmarks exact values & sample_ids
    html_text = report_paths.html_path.read_text(encoding="utf-8")
    csv_rows = list(csv.DictReader(io.StringIO(report_paths.csv_path.read_text(encoding="utf-8"))))
    pdf_compact = _extract_pdf_compact(report_paths.pdf_path.read_bytes())

    assert [r["sample_id"] for r in csv_rows] == expected_sample_ids
    assert all(r["outcome"] == "IMPROVED" for r in csv_rows)
    assert all(r["selected_candidate_id"] == "cand-rust-01" for r in csv_rows)
    cand_csv = [r for r in csv_rows if r["target_id"] == "cand-rust-01"]
    assert all(float(r["speedup"]) == bench_summary.speedup for r in cand_csv)
    assert all(float(r["ci95_lower"]) == bench_summary.ci95_lower for r in cand_csv)
    assert all(float(r["ci95_upper"]) == bench_summary.ci95_upper for r in cand_csv)

    assert expected_speedup_str in html_text
    assert expected_ci_str in html_text
    assert expected_speedup_str in pdf_compact
    assert expected_ci_str.replace(" ", "") in pdf_compact
    for sid in expected_sample_ids:
        assert sid in html_text
        assert sid in pdf_compact

    # 3. Serve exact comparison & sample data through ApplicationService -> UI ViewModel & PySide6 MainWindow
    comparison_reply: ServiceReply = {
        "fixture": True,
        "data": {
            "job_id": core_result.job_id,
            "outcome": core_result.outcome.value,
            "selected_candidate_id": core_result.selected_candidate_id,
            "reasons": list(core_result.reasons),
            "comparisons": [
                {
                    "baseline_id": bench_summary.baseline_id,
                    "candidate_id": bench_summary.candidate_id,
                    "speedup": bench_summary.speedup,
                    "ci95_lower": bench_summary.ci95_lower,
                    "ci95_upper": bench_summary.ci95_upper,
                    "meets_threshold": True,
                    "eligible_for_improvement": True,
                    "native_calls": 6,
                    "fallback_calls": 0,
                }
            ],
            "samples": [s.model_dump(mode="json") for s in raw_samples],
        },
    }

    # Pure-Python UI view-model cross-check (always runs even without PySide6)
    summary_vm, comp_vms, sample_vms = parse_comparison_reply(comparison_reply)
    assert summary_vm.outcome == "IMPROVED"
    assert summary_vm.selected_candidate_id == "cand-rust-01"
    assert summary_vm.headline_speedup == bench_summary.speedup
    assert summary_vm.headline_ci95_lower == bench_summary.ci95_lower
    assert summary_vm.headline_ci95_upper == bench_summary.ci95_upper
    assert [s.sample_id for s in sample_vms] == expected_sample_ids
    assert [c.speedup for c in comp_vms] == [bench_summary.speedup]

    # Live PySide6 MainWindow cross-check (runs when PySide6 is installed via --extra ui)
    if importlib.util.find_spec("PySide6") is not None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

        class CrossVerifyService(FixtureApplicationService):
            def get_comparison(self, job_id: str) -> ServiceReply:
                return comparison_reply

        create_application(["cross-verify"])
        win = create_main_window(CrossVerifyService(), auto_load=False)
        try:
            win.show()
            win.action_refresh_comparison("job-cross-verify")
            win.wait_for_pending_tasks()

            assert "IMPROVED" in win.summary_outcome_label.text()
            assert "cand-rust-01" in win.summary_candidate_label.text()
            assert expected_speedup_str in win.summary_speedup_label.text()
            assert expected_ci_str in win.summary_speedup_label.text()
            assert win.fixture_banner.isVisible() is True

            assert win.comparison_table.rowCount() == 1
            assert win.comparison_table.item(0, 0).text() == "cand-rust-01"
            assert win.comparison_table.item(0, 1).text() == expected_speedup_str
            assert win.comparison_table.item(0, 2).text() == expected_ci_str

            assert win.samples_table.rowCount() == len(expected_sample_ids)
            ui_sample_ids = [
                win.samples_table.item(i, 0).text() for i in range(win.samples_table.rowCount())
            ]
            assert ui_sample_ids == expected_sample_ids
        finally:
            win.close()
