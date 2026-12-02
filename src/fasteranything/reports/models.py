"""Qt-independent offline report snapshot and assembled report models."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictBool, StrictInt

from fasteranything.benchmarks.models import (
    DEFAULT_THRESHOLD,
    BenchmarkAnalysis,
    BenchmarkPhase,
    CostBreakdown,
    FailedSampleRecord,
    WorkloadTelemetry,
)
from fasteranything.contracts.models import (
    SHA256,
    BenchmarkSample,
    CheckStatus,
    Contract,
    Count,
    CoverageResult,
    FileDigest,
    Identifier,
    LanguageRecommendationReport,
    OptimizationMode,
    OptimizationResult,
    ProjectManifest,
    ReportModel,
)


class FrozenContract(Contract):
    """Immutable contract model used for read-only evidence snapshots and assembled reports."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class CandidateReportEntry(FrozenContract):
    """Metadata describing one baseline or candidate target included in the report."""

    target_id: Identifier
    role: Literal["baseline", "candidate"]
    language: Identifier
    entrypoint_or_wrapper: Identifier
    binary_path: str | None = None
    build_path: str | None = None
    execution_path: str = ""
    correctness_passed: StrictBool = True


class PublicWorkloadEntry(FrozenContract):
    """Publicly shareable workload input/output description (never private confirmation inputs)."""

    workload_id: Identifier
    phase: BenchmarkPhase = "public"
    description: str = ""
    input_path: str | None = None
    output_summary: str = ""


class AttemptLineageEntry(FrozenContract):
    """One generation/repair attempt node in candidate modification lineage."""

    attempt_id: Identifier
    parent_attempt_id: str | None = None
    candidate_id: Identifier
    language: Identifier
    stage: Identifier
    status: Identifier
    summary: str = ""


class StaticEvidenceSummary(FrozenContract):
    """Concise static analysis summary (excludes verbose raw compiler/analyzer logs)."""

    candidate_id: Identifier
    status: CheckStatus
    artifact_sha256: SHA256
    required_checks_complete: StrictBool
    blocking_diagnostic_count: Count
    delegated_obligation_ids: list[Identifier] = Field(default_factory=list)
    summary: str = ""


class DynamicEvidenceSummary(FrozenContract):
    """Concise dynamic verification summary (excludes private final_confirmation inputs)."""

    candidate_id: Identifier
    status: CheckStatus
    phase: Literal["public_repair", "final_confirmation"]
    artifact_sha256: SHA256
    obligations_executed: Count
    obligations_passed: Count
    function_cases_passed: Count
    integration_cases_passed: Count
    passed_scenario_ids: list[Identifier] = Field(default_factory=list)
    counterexample_count: Count = 0
    summary: str = ""


class ReportEvidenceSnapshot(FrozenContract):
    """Single read-only evidence snapshot from which ReportModel and all exports are built."""

    result: OptimizationResult
    evidence: list[FileDigest] = Field(default_factory=list)
    fixture: StrictBool
    optimization_mode: OptimizationMode
    requested_scope: Identifier
    coverage: CoverageResult | None = None
    language_recommendation: LanguageRecommendationReport | None = None
    language_overrides: dict[Identifier, Identifier] = Field(default_factory=dict)
    project_manifest: ProjectManifest | None = None
    targets: list[CandidateReportEntry] = Field(default_factory=list)
    public_workloads: list[PublicWorkloadEntry] = Field(default_factory=list)
    environment: dict[Identifier, str] = Field(default_factory=dict)
    repro_commands: list[str] = Field(default_factory=list)
    measurement_boundaries: list[str] = Field(default_factory=list)
    lineage: list[AttemptLineageEntry] = Field(default_factory=list)
    total_attempts: Count = 0
    static_evidence: list[StaticEvidenceSummary] = Field(default_factory=list)
    dynamic_evidence: list[DynamicEvidenceSummary] = Field(default_factory=list)
    benchmark_analysis: BenchmarkAnalysis | None = None
    end_to_end_samples: list[BenchmarkSample] = Field(default_factory=list)
    function_samples: list[BenchmarkSample] = Field(default_factory=list)
    telemetry: list[WorkloadTelemetry] = Field(default_factory=list)
    failed_samples: list[FailedSampleRecord] = Field(default_factory=list)
    cost_breakdowns: list[CostBreakdown] = Field(default_factory=list)
    baseline_retention_reasons: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    hashes: dict[Identifier, SHA256] = Field(default_factory=dict)
    generated_at: str = ""
    # Explicitly excluded fields (accepted as optional placeholders so callers can pass
    # a raw context and verify that secrets / raw logs / private confirmation inputs
    # are deterministically stripped during report assembly).
    private_final_confirmation_inputs: list[str] = Field(default_factory=list)
    raw_logs: list[str] = Field(default_factory=list)
    secrets: dict[str, str] = Field(default_factory=dict)


class ComparisonRow(FrozenContract):
    """Canonical unified comparison row shared identically by HTML, PDF, and CSV."""

    baseline_id: Identifier
    candidate_id: Identifier
    speedup: Annotated[float, Field(gt=0.0)]
    ci95_lower: Annotated[float, Field(gt=0.0)]
    ci95_upper: Annotated[float, Field(gt=0.0)]
    baseline_median_ns: Annotated[float, Field(gt=0.0)] | None = None
    candidate_median_ns: Annotated[float, Field(gt=0.0)] | None = None
    time_saved_ns: float | None = None
    percent_reduction: float | None = None
    threshold: Annotated[float, Field(gt=1.0)] = DEFAULT_THRESHOLD
    threshold_relation: str = "N/A"
    meets_threshold: StrictBool = False
    eligible_for_improvement: StrictBool = True
    exclusion_reasons: list[str] = Field(default_factory=list)
    function_speedup: Annotated[float, Field(gt=0.0)] | None = None
    function_ci95_lower: Annotated[float, Field(gt=0.0)] | None = None
    function_ci95_upper: Annotated[float, Field(gt=0.0)] | None = None
    function_only_improved: StrictBool = False
    rationale: str = ""


class SampleRow(FrozenContract):
    """Canonical raw measurement row with stable sample_id shared across HTML, PDF, and CSV."""

    sample_id: Identifier
    boundary: Literal["end_to_end", "function_batch"]
    phase: BenchmarkPhase
    target_id: Identifier
    workload_id: Identifier
    block_id: Identifier
    unit: Literal["ns"] = "ns"
    elapsed: Annotated[StrictInt, Field(gt=0)]
    target_sha256: SHA256
    benchmark_plan_sha256: SHA256
    native_calls: Count | None = None
    fallback_calls: Count | None = None
    eligible_for_improvement: StrictBool = True
    exclusion_reason: str | None = None


class HashEntry(FrozenContract):
    """Named SHA-256 digest entry in the report integrity ledger."""

    label: Identifier
    path_or_scope: Identifier
    sha256: SHA256


class AssembledReport(FrozenContract):
    """Single immutable assembled report backing HTML, PDF, and CSV identically."""

    report_model: ReportModel
    title: Identifier
    generated_at: str
    optimization_mode: OptimizationMode
    requested_scope: Identifier
    coverage: CoverageResult | None
    language_recommendation: LanguageRecommendationReport | None
    language_overrides: dict[Identifier, Identifier]
    project_manifest: ProjectManifest | None
    targets: list[CandidateReportEntry]
    public_workloads: list[PublicWorkloadEntry]
    environment: dict[Identifier, str]
    repro_commands: list[str]
    measurement_boundaries: list[str]
    lineage: list[AttemptLineageEntry]
    total_attempts: Count
    static_evidence: list[StaticEvidenceSummary]
    dynamic_evidence: list[DynamicEvidenceSummary]
    phase: BenchmarkPhase
    is_final_confirmation: StrictBool
    threshold: Annotated[float, Field(gt=1.0)]
    confidence_level: Annotated[float, Field(gt=0.0, lt=1.0)]
    schedule_design: str | None
    schedule_seed: StrictInt | None
    comparison_rows: list[ComparisonRow]
    sample_rows: list[SampleRow]
    telemetry: list[WorkloadTelemetry]
    failed_samples: list[FailedSampleRecord]
    cost_breakdowns: list[CostBreakdown]
    baseline_retention_reasons: list[str]
    limitations: list[str]
    hash_entries: list[HashEntry]
    redacted_secret_count: Count = 0
    excluded_private_input_count: Count = 0
    excluded_raw_log_count: Count = 0


@dataclass(frozen=True)
class ReportBundlePaths:
    """Output paths written by export_report_bundle."""

    html_path: Path
    pdf_path: Path
    csv_path: Path
    pdf_backend: str
    pdf_font: str
