"""Single-pass read-only ReportModel assembly, sanitization, and atomic file replacement."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from fasteranything.benchmarks.models import DEFAULT_CONFIDENCE_LEVEL, DEFAULT_THRESHOLD
from fasteranything.contracts.models import BenchmarkSample, ReportModel

from .models import (
    AssembledReport,
    AttemptLineageEntry,
    CandidateReportEntry,
    ComparisonRow,
    DynamicEvidenceSummary,
    HashEntry,
    PublicWorkloadEntry,
    ReportEvidenceSnapshot,
    SampleRow,
    StaticEvidenceSummary,
)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{12,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"(?i)\b([A-Z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL)[A-Z0-9_]*)\s*([=:])\s*([^\s'\"`]+)"
    ),
)


def write_bytes_atomic(path: Path, data: bytes) -> Path:
    """Write bytes to a same-directory temp file and atomically replace destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".fa-report-", delete=False) as handle:
        temp_path = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
        except BaseException:
            handle.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
    return path


def write_text_atomic(path: Path, text: str) -> Path:
    """Write UTF-8 text atomically."""
    return write_bytes_atomic(path, text.encode("utf-8"))


def sanitize_text(
    text: str,
    *,
    secret_values: tuple[str, ...] = (),
    private_inputs: tuple[str, ...] = (),
) -> tuple[str, int]:
    """Redact credentials/secrets and strip any private final-confirmation input literals."""
    cleaned = text
    redactions = 0
    for secret in secret_values:
        if secret and secret in cleaned:
            cleaned = cleaned.replace(secret, "[REDACTED]")
            redactions += 1
    for private_val in private_inputs:
        if private_val and private_val in cleaned:
            cleaned = cleaned.replace(private_val, "[EXCLUDED_PRIVATE_INPUT]")
            redactions += 1

    for idx, pattern in enumerate(_SECRET_PATTERNS):
        if idx == 3:
            cleaned, count = pattern.subn(r"\1\2[REDACTED]", cleaned)
        else:
            cleaned, count = pattern.subn("[REDACTED]", cleaned)
        redactions += count
    return cleaned, redactions


def make_sample_id(
    boundary: Literal["end_to_end", "function_batch"],
    sample: BenchmarkSample,
) -> str:
    """Create a canonical deterministic sample_id shared across HTML, PDF, and CSV."""
    prefix = "e2e" if boundary == "end_to_end" else "fn"
    fingerprint = hashlib.sha256(
        f"{boundary}|{sample.workload_id}|{sample.block_id}|{sample.target_id}|"
        f"{sample.target_sha256}|{sample.benchmark_plan_sha256}|{sample.elapsed}".encode("utf-8")
    ).hexdigest()[:8]
    return f"{prefix}:{sample.workload_id}:{sample.block_id}:{sample.target_id}:{fingerprint}"


def assemble_report(snapshot: ReportEvidenceSnapshot) -> AssembledReport:
    """Assemble ReportModel and canonical tables ONCE from a read-only evidence snapshot."""
    secret_literals = tuple(
        v for v in snapshot.secrets.values() if isinstance(v, str) and len(v) >= 4
    )
    private_literals = tuple(
        v for v in snapshot.private_final_confirmation_inputs if isinstance(v, str) and v
    )
    redacted_count = len(snapshot.secrets)

    def clean(value: str) -> str:
        nonlocal redacted_count
        sanitized, hits = sanitize_text(
            value,
            secret_values=secret_literals,
            private_inputs=private_literals,
        )
        redacted_count += hits
        return sanitized

    # Assemble canonical contract ReportModel ONCE (exact core outcome, comparisons, evidence).
    sanitized_result = snapshot.result.model_copy(
        update={"reasons": [clean(reason) for reason in snapshot.result.reasons]}
    )
    report_model = ReportModel(
        result=sanitized_result,
        evidence=list(snapshot.evidence),
        fixture=snapshot.fixture,
    )

    analysis = snapshot.benchmark_analysis
    phase = analysis.phase if analysis is not None else "public"
    is_final_confirmation = analysis.is_final_confirmation if analysis is not None else False
    threshold = analysis.threshold if analysis is not None else DEFAULT_THRESHOLD
    confidence_level = (
        analysis.confidence_level if analysis is not None else DEFAULT_CONFIDENCE_LEVEL
    )
    schedule_design = analysis.schedule.design if analysis is not None else None
    schedule_seed = analysis.schedule.seed if analysis is not None else None

    telemetry_items = list(
        snapshot.telemetry if snapshot.telemetry else (analysis.telemetry if analysis else [])
    )
    telemetry_lookup = {(t.target_id, t.workload_id): t for t in telemetry_items}

    # Build canonical ComparisonRow list anchored to ReportModel.result.comparisons.
    report_by_cand = (
        {r.summary.candidate_id: r for r in analysis.candidate_reports}
        if analysis is not None
        else {}
    )
    comparison_rows: list[ComparisonRow] = []
    for summary in report_model.result.comparisons:
        detail = report_by_cand.get(summary.candidate_id)
        if detail is not None:
            comparison_rows.append(
                ComparisonRow(
                    baseline_id=summary.baseline_id,
                    candidate_id=summary.candidate_id,
                    speedup=summary.speedup,
                    ci95_lower=summary.ci95_lower,
                    ci95_upper=summary.ci95_upper,
                    baseline_median_ns=detail.metrics.baseline_median_ns,
                    candidate_median_ns=detail.metrics.candidate_median_ns,
                    time_saved_ns=detail.metrics.time_saved_ns,
                    percent_reduction=detail.metrics.percent_reduction,
                    threshold=detail.threshold,
                    threshold_relation=detail.threshold_relation,
                    meets_threshold=detail.meets_threshold,
                    eligible_for_improvement=detail.eligible_for_improvement,
                    exclusion_reasons=list(detail.exclusion_reasons),
                    function_speedup=(
                        detail.function_summary.speedup if detail.function_summary else None
                    ),
                    function_ci95_lower=(
                        detail.function_summary.ci95_lower if detail.function_summary else None
                    ),
                    function_ci95_upper=(
                        detail.function_summary.ci95_upper if detail.function_summary else None
                    ),
                    function_only_improved=detail.function_only_improved,
                    rationale=clean(detail.rationale),
                )
            )
        else:
            comparison_rows.append(
                ComparisonRow(
                    baseline_id=summary.baseline_id,
                    candidate_id=summary.candidate_id,
                    speedup=summary.speedup,
                    ci95_lower=summary.ci95_lower,
                    ci95_upper=summary.ci95_upper,
                    threshold=threshold,
                    threshold_relation=(
                        "ABOVE_THRESHOLD"
                        if summary.ci95_lower >= threshold
                        else (
                            "BELOW_THRESHOLD"
                            if summary.ci95_upper < threshold
                            else "STRADDLES_THRESHOLD"
                        )
                    ),
                    meets_threshold=summary.ci95_lower >= threshold,
                )
            )

    # Build canonical SampleRow list with deterministic sample_id shared across HTML/PDF/CSV.
    sample_rows: list[SampleRow] = []
    fn_samples_source = (
        snapshot.function_samples
        if snapshot.function_samples
        else (analysis.function_samples if analysis is not None else [])
    )
    for boundary, raw_list in (
        ("end_to_end", snapshot.end_to_end_samples),
        ("function_batch", fn_samples_source),
    ):
        typed_boundary: Literal["end_to_end", "function_batch"] = (
            "end_to_end" if boundary == "end_to_end" else "function_batch"
        )
        for sample in raw_list:
            tel = telemetry_lookup.get((sample.target_id, sample.workload_id))
            sample_rows.append(
                SampleRow(
                    sample_id=make_sample_id(typed_boundary, sample),
                    boundary=typed_boundary,
                    phase=phase,
                    target_id=sample.target_id,
                    workload_id=sample.workload_id,
                    block_id=sample.block_id,
                    unit=sample.unit,
                    elapsed=sample.elapsed,
                    target_sha256=sample.target_sha256,
                    benchmark_plan_sha256=sample.benchmark_plan_sha256,
                    native_calls=tel.native_calls if tel is not None else None,
                    fallback_calls=tel.fallback_calls if tel is not None else None,
                    eligible_for_improvement=(
                        tel.eligible_for_improvement if tel is not None else True
                    ),
                    exclusion_reason=tel.exclusion_reason if tel is not None else None,
                )
            )

    # Exclude private final_confirmation workloads from public_workloads display.
    public_workloads = [
        PublicWorkloadEntry(
            workload_id=w.workload_id,
            phase=w.phase,
            description=clean(w.description),
            input_path=clean(w.input_path) if w.input_path is not None else None,
            output_summary=clean(w.output_summary),
        )
        for w in snapshot.public_workloads
        if w.phase == "public"
    ]
    excluded_private_count = len(snapshot.private_final_confirmation_inputs) + sum(
        1 for w in snapshot.public_workloads if w.phase == "final_confirmation"
    )

    # Sanitize targets, environment, repro commands, lineage, verification summaries, reasons.
    targets = [
        CandidateReportEntry(
            target_id=t.target_id,
            role=t.role,
            language=t.language,
            entrypoint_or_wrapper=clean(t.entrypoint_or_wrapper),
            binary_path=clean(t.binary_path) if t.binary_path is not None else None,
            build_path=clean(t.build_path) if t.build_path is not None else None,
            execution_path=clean(t.execution_path),
            correctness_passed=t.correctness_passed,
        )
        for t in snapshot.targets
    ]

    environment: dict[str, str] = {}
    for key, val in sorted(snapshot.environment.items()):
        upper_key = key.upper()
        if any(tok in upper_key for tok in ("KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL")):
            redacted_count += 1
            continue
        environment[key] = clean(val)

    repro_commands = [clean(cmd) for cmd in snapshot.repro_commands]
    boundaries = (
        [clean(b) for b in snapshot.measurement_boundaries]
        if snapshot.measurement_boundaries
        else [
            "전체 업무(최종 개선 근거): ExecutionService.run_process + acquire_exclusive_benchmark_slot",
            "함수 단위 측정(별도 기록): ExecutionService.run_worker_batch (perf_counter_ns)",
        ]
    )

    lineage = [
        AttemptLineageEntry(
            attempt_id=entry.attempt_id,
            parent_attempt_id=entry.parent_attempt_id,
            candidate_id=entry.candidate_id,
            language=entry.language,
            stage=entry.stage,
            status=entry.status,
            summary=clean(entry.summary),
        )
        for entry in snapshot.lineage
    ]

    static_evidence = [
        StaticEvidenceSummary(
            candidate_id=item.candidate_id,
            status=item.status,
            artifact_sha256=item.artifact_sha256,
            required_checks_complete=item.required_checks_complete,
            blocking_diagnostic_count=item.blocking_diagnostic_count,
            delegated_obligation_ids=list(item.delegated_obligation_ids),
            summary=clean(item.summary),
        )
        for item in snapshot.static_evidence
    ]

    dynamic_evidence = [
        DynamicEvidenceSummary(
            candidate_id=item.candidate_id,
            status=item.status,
            phase=item.phase,
            artifact_sha256=item.artifact_sha256,
            obligations_executed=item.obligations_executed,
            obligations_passed=item.obligations_passed,
            function_cases_passed=item.function_cases_passed,
            integration_cases_passed=item.integration_cases_passed,
            passed_scenario_ids=list(item.passed_scenario_ids),
            counterexample_count=item.counterexample_count,
            summary=clean(item.summary),
        )
        for item in snapshot.dynamic_evidence
    ]

    # Collect all hashes deterministically (named protocol hashes + analysis hashes + evidence).
    hash_entries: list[HashEntry] = []
    seen_hashes: set[tuple[str, str, str]] = set()

    def add_hash(label: str, scope: str, digest: str) -> None:
        key = (label, scope, digest)
        if key not in seen_hashes:
            seen_hashes.add(key)
            hash_entries.append(HashEntry(label=label, path_or_scope=scope, sha256=digest))

    for name, digest in sorted(snapshot.hashes.items()):
        add_hash(name, name, digest)
    if analysis is not None:
        add_hash("benchmark_plan_sha256", "benchmark_plan", analysis.benchmark_plan_sha256)
        add_hash("target_set_sha256", "comparison_targets", analysis.target_set_sha256)
    for file_digest in report_model.evidence:
        add_hash("evidence_file", file_digest.path, file_digest.sha256)
    for stat in static_evidence:
        add_hash("static_artifact_sha256", stat.candidate_id, stat.artifact_sha256)
    for dyn in dynamic_evidence:
        add_hash(f"dynamic_{dyn.phase}_artifact_sha256", dyn.candidate_id, dyn.artifact_sha256)
    for row in sample_rows:
        add_hash("sample_target_sha256", row.target_id, row.target_sha256)
        add_hash("benchmark_plan_sha256", "benchmark_plan", row.benchmark_plan_sha256)

    failed_samples = list(
        snapshot.failed_samples
        if snapshot.failed_samples
        else (analysis.failed_samples if analysis is not None else [])
    )
    cost_breakdowns = list(
        snapshot.cost_breakdowns
        if snapshot.cost_breakdowns
        else (analysis.cost_breakdowns if analysis is not None else [])
    )

    retention_reasons = [clean(r) for r in snapshot.baseline_retention_reasons]
    if not retention_reasons and report_model.result.outcome.value == "BASELINE_RETAINED":
        retention_reasons = list(report_model.result.reasons)

    limitations = [clean(lim) for lim in snapshot.limitations]
    if not limitations:
        limitations = [
            "상세 실행 로그, 인증 비밀값, 비공개 최종 확인(final_confirmation) 입력은 보고서에서 제외됩니다.",
            "성능 수치는 현재 호스트 환경과 고정된 workload/block 계획 기준이며 하드웨어·부하 변화에 따라 달라질 수 있습니다.",
        ]

    title = f"Faster-anything 최적화 평가 보고서 — {report_model.result.job_id}"
    return AssembledReport(
        report_model=report_model,
        title=title,
        generated_at=snapshot.generated_at or "offline-snapshot",
        optimization_mode=snapshot.optimization_mode,
        requested_scope=snapshot.requested_scope,
        coverage=snapshot.coverage,
        language_recommendation=snapshot.language_recommendation,
        language_overrides=dict(snapshot.language_overrides),
        project_manifest=snapshot.project_manifest,
        targets=targets,
        public_workloads=public_workloads,
        environment=environment,
        repro_commands=repro_commands,
        measurement_boundaries=boundaries,
        lineage=lineage,
        total_attempts=max(snapshot.total_attempts, len(lineage)),
        static_evidence=static_evidence,
        dynamic_evidence=dynamic_evidence,
        phase=phase,
        is_final_confirmation=is_final_confirmation,
        threshold=threshold,
        confidence_level=confidence_level,
        schedule_design=schedule_design,
        schedule_seed=schedule_seed,
        comparison_rows=comparison_rows,
        sample_rows=sample_rows,
        telemetry=telemetry_items,
        failed_samples=failed_samples,
        cost_breakdowns=cost_breakdowns,
        baseline_retention_reasons=retention_reasons,
        limitations=limitations,
        hash_entries=hash_entries,
        redacted_secret_count=redacted_count,
        excluded_private_input_count=excluded_private_count,
        excluded_raw_log_count=len(snapshot.raw_logs),
    )
