"""Qt-independent benchmark configuration, telemetry, and analysis models."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import Field, JsonValue, StrictBool, StrictInt, model_validator

from fasteranything.contracts.execution_models import WorkerItem
from fasteranything.contracts.models import (
    SHA256,
    BenchmarkSample,
    ComparisonSummary,
    Contract,
    Count,
    Identifier,
    Positive,
    RelativePath,
)
from fasteranything.contracts.envelopes import ResponseEnvelope
from fasteranything.contracts.tagged_codec import encode

MODULE_ID: Literal["benchmarks"] = "benchmarks"
MODULE_VERSION = "0.1.0"
DEFAULT_THRESHOLD = 1.10
DEFAULT_CONFIDENCE_LEVEL = 0.95
DEFAULT_BOOTSTRAP_RESAMPLES = 2000
DEFAULT_BLOCK_COUNT = 8
DEFAULT_MIN_BLOCKS = 4
DEFAULT_TIE_BREAK_RULE = "threshold_then_speedup_then_ci_lower_then_narrow_ci_then_target_id"

BenchmarkPhase = Literal["public", "final_confirmation"]
ThresholdRelation = Literal[
    "ABOVE_THRESHOLD",
    "BELOW_THRESHOLD",
    "STRADDLES_THRESHOLD",
    "INSUFFICIENT_SAMPLES",
    "EXCESSIVE_VARIANCE",
    "EXCLUDED",
]
VerdictHint = Literal["IMPROVED", "BASELINE_RETAINED", "INCONCLUSIVE"]
FailureStatus = Literal[
    "TIMEOUT",
    "CANCELLED",
    "CRASHED",
    "ERROR",
    "INTERRUPTED",
    "RAISED",
    "NOT_RUN",
]
TimingSource = Literal["perf_counter_ns", "execution_result"]


class FunctionBatchSpec(Contract):
    """Function-level benchmark invocation executed via ExecutionService.run_worker_batch."""

    function: Identifier | None = None
    items: Annotated[list[WorkerItem], Field(min_length=1)]
    module_paths: dict[Identifier, RelativePath] = Field(default_factory=dict)
    cwd: str = "."
    timeout_ms: Positive = 30_000
    env: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def from_python_calls(
        cls,
        calls: Sequence[tuple[Sequence[Any], Mapping[str, Any]] | Sequence[Any]],
        *,
        function: str | None = None,
        module_paths: Mapping[str, str] | None = None,
        cwd: str = ".",
        timeout_ms: int = 30_000,
        env: Mapping[str, str] | None = None,
    ) -> FunctionBatchSpec:
        """Build a FunctionBatchSpec encoding Python values through tagged_codec."""
        encoded_items: list[WorkerItem] = []
        for entry in calls:
            if (
                isinstance(entry, tuple)
                and len(entry) == 2
                and isinstance(entry[1], Mapping)
            ):
                args, kwargs = entry
                encoded_items.append(
                    WorkerItem(
                        args=[encode(arg) for arg in args],
                        kwargs={str(k): encode(v) for k, v in kwargs.items()},
                    )
                )
            else:
                encoded_items.append(WorkerItem(args=[encode(arg) for arg in entry]))
        return cls(
            function=function,
            items=encoded_items,
            module_paths=dict(module_paths or {}),
            cwd=cwd,
            timeout_ms=timeout_ms,
            env=dict(env or {}),
        )


class WorkloadSpec(Contract):
    """One end-to-end workload (and optional function-level batch) to benchmark."""

    workload_id: Identifier
    phase: BenchmarkPhase = "public"
    weight: Annotated[float, Field(gt=0.0)] = 1.0
    argv_by_target: dict[Identifier, Annotated[list[str], Field(min_length=1)]] = Field(
        default_factory=dict
    )
    argv_template: Annotated[list[str], Field(min_length=1)] | None = None
    cwd: str = "."
    timeout_ms: Positive = 30_000
    env: dict[str, str] = Field(default_factory=dict)
    function_batch: FunctionBatchSpec | None = None
    require_native_call: StrictBool = True
    telemetry_by_target: dict[Identifier, dict[str, JsonValue]] = Field(default_factory=dict)


class BenchmarkSpec(Contract):
    """Pre-measurement benchmark policy, workload definitions, and statistical settings."""

    phase: BenchmarkPhase = "public"
    workloads: Annotated[list[WorkloadSpec], Field(min_length=1)]
    num_blocks: Positive = DEFAULT_BLOCK_COUNT
    min_blocks: Positive = DEFAULT_MIN_BLOCKS
    warmup_runs: Count = 1
    threshold: Annotated[float, Field(gt=1.0)] = DEFAULT_THRESHOLD
    confidence_level: Annotated[float, Field(gt=0.0, lt=1.0)] = DEFAULT_CONFIDENCE_LEVEL
    bootstrap_resamples: Positive = DEFAULT_BOOTSTRAP_RESAMPLES
    seed: StrictInt | None = None
    require_native_call: StrictBool = True
    max_relative_iqr: Annotated[float, Field(gt=0.0)] | None = None
    overall_timeout_ms: Positive | None = None
    timing_source: TimingSource = "perf_counter_ns"
    tie_break_rule: Identifier = DEFAULT_TIE_BREAK_RULE
    build_cost_ms_by_target: dict[Identifier, Annotated[float, Field(ge=0.0)]] = Field(
        default_factory=dict
    )
    model_cost_usd_by_target: dict[Identifier, Annotated[float, Field(ge=0.0)]] = Field(
        default_factory=dict
    )

    @model_validator(mode="after")
    def validate_unique_workloads(self) -> BenchmarkSpec:
        ids = [w.workload_id for w in self.workloads]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate workload_id in BenchmarkSpec")
        return self


class BlockSchedule(Contract):
    """Deterministic sequential execution schedule for paired blocks."""

    design: Literal["ab_ba", "williams_balanced"]
    seed: StrictInt
    target_ids: Annotated[list[Identifier], Field(min_length=2)]
    block_ids: Annotated[list[Identifier], Field(min_length=1)]
    block_orders: dict[Identifier, list[Identifier]]


class WorkloadTelemetry(Contract):
    """Native invocation and fallback telemetry for one target on one workload."""

    target_id: Identifier
    workload_id: Identifier
    native_calls: Count | None = None
    fallback_calls: Count | None = None
    all_fallback: StrictBool = False
    invoked: StrictBool = True
    eligible_for_improvement: StrictBool = True
    exclusion_reason: str | None = None


class FailedSampleRecord(Contract):
    """Explicit record for cancelled, timed-out, or crashed measurements (never 0ns/dropped)."""

    target_id: Identifier
    workload_id: Identifier
    block_id: Identifier
    boundary: Literal["end_to_end", "function_batch"]
    status: FailureStatus
    returncode: StrictInt | None = None
    diagnostic: Identifier


class CostBreakdown(Contract):
    """Separate steady-state, cold/import initialization, build, and model costs."""

    target_id: Identifier
    steady_state_median_ns: Annotated[float, Field(gt=0.0)] | None = None
    cold_init_ns: Count | None = None
    import_init_ns: Count | None = None
    build_cost_ms: Annotated[float, Field(ge=0.0)] | None = None
    model_cost_usd: Annotated[float, Field(ge=0.0)] | None = None


class SpeedupMetrics(Contract):
    """Primary wall-clock median objective metrics: B/C, B - C, 100 * (1 - C/B)."""

    baseline_median_ns: Annotated[float, Field(gt=0.0)]
    candidate_median_ns: Annotated[float, Field(gt=0.0)]
    speedup: Annotated[float, Field(gt=0.0)]
    time_saved_ns: float
    percent_reduction: float


class WorkloadComparison(Contract):
    """Per-workload paired block comparison between baseline and one candidate."""

    workload_id: Identifier
    weight: Annotated[float, Field(gt=0.0)]
    paired_block_count: Count
    metrics: SpeedupMetrics
    ci_lower: Annotated[float, Field(gt=0.0)]
    ci_upper: Annotated[float, Field(gt=0.0)]
    baseline_relative_iqr: Annotated[float, Field(ge=0.0)]
    candidate_relative_iqr: Annotated[float, Field(ge=0.0)]
    eligible_for_improvement: StrictBool
    exclusion_reason: str | None = None


class CandidateComparisonReport(Contract):
    """Full comparison evidence wrapping canonical ComparisonSummary for one candidate."""

    summary: ComparisonSummary
    metrics: SpeedupMetrics
    confidence_level: Annotated[float, Field(gt=0.0, lt=1.0)]
    threshold: Annotated[float, Field(gt=1.0)]
    threshold_relation: ThresholdRelation
    meets_threshold: StrictBool
    verdict_hint: VerdictHint
    paired_block_count: Count
    min_blocks_required: Positive
    eligible_for_improvement: StrictBool
    exclusion_reasons: list[str]
    per_workload: list[WorkloadComparison]
    function_summary: ComparisonSummary | None = None
    function_metrics: SpeedupMetrics | None = None
    function_only_improved: StrictBool = False
    rationale: Identifier


class BenchmarkAnalysis(Contract):
    """Structured statistical & provenance report accompanying a benchmark run."""

    job_id: Identifier
    request_id: Identifier
    phase: BenchmarkPhase
    is_final_confirmation: StrictBool
    benchmark_plan_sha256: SHA256
    target_set_sha256: SHA256
    baseline_id: Identifier
    threshold: Annotated[float, Field(gt=1.0)]
    confidence_level: Annotated[float, Field(gt=0.0, lt=1.0)]
    bootstrap_resamples: Positive
    bootstrap_seed: StrictInt
    min_blocks_required: Positive
    tie_break_rule: Identifier
    schedule: BlockSchedule
    comparisons: list[ComparisonSummary]
    candidate_reports: list[CandidateComparisonReport]
    function_samples: list[BenchmarkSample]
    telemetry: list[WorkloadTelemetry]
    failed_samples: list[FailedSampleRecord]
    cost_breakdowns: list[CostBreakdown]


@dataclass(frozen=True)
class BenchmarkOutcome:
    """Unified return object shared by Python API and module CLI."""

    response: ResponseEnvelope
    analysis: BenchmarkAnalysis | None = None
    schedule: BlockSchedule | None = None
    exit_code: Literal[0, 1, 2, 3, 4] = 0
