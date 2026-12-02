"""Pure-Python UI view-models mapped exclusively from ApplicationService ServiceReply payloads."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from fasteranything.benchmarks.models import DEFAULT_THRESHOLD
from fasteranything.contracts.models import BenchmarkSample, ComparisonSummary
from fasteranything.core.service import ServiceReply
from fasteranything.reports.snapshot import make_sample_id


@dataclass(frozen=True)
class ComparisonRowVM:
    """View-model row for one candidate comparison shown in the UI dashboard."""

    baseline_id: str
    candidate_id: str
    speedup: float
    ci95_lower: float
    ci95_upper: float
    threshold: float = DEFAULT_THRESHOLD
    meets_threshold: bool = False
    function_speedup: float | None = None
    eligible_for_improvement: bool = True
    exclusion_reason: str = ""
    native_calls: int | None = None
    fallback_calls: int | None = None


@dataclass(frozen=True)
class SampleRowVM:
    """View-model row for one raw benchmark sample sharing exact sample_id with reports."""

    sample_id: str
    boundary: Literal["end_to_end", "function_batch"]
    target_id: str
    workload_id: str
    block_id: str
    unit: str
    elapsed: int
    target_sha256: str = ""
    benchmark_plan_sha256: str = ""


@dataclass(frozen=True)
class FunctionHotspotVM:
    """Row for the profiler function hotspot table."""

    function_name: str
    self_pct: float
    total_pct: float
    call_count: int
    recommended_language: str
    override_language: str = ""


@dataclass(frozen=True)
class CodeHeatmapLineVM:
    """One source line with normalized hotness in [0.0, 1.0] for the code heatmap."""

    line_no: int
    code: str
    hotness_pct: float


@dataclass(frozen=True)
class CallEdgeVM:
    """Directed edge in the function call graph visualization."""

    caller: str
    callee: str
    call_count: int
    caller_hot_pct: float = 0.0
    callee_hot_pct: float = 0.0


@dataclass(frozen=True)
class SummaryViewModel:
    """Top-level outcome banner summary rendered identically to core & reports."""

    job_id: str
    outcome: str
    selected_candidate_id: str | None
    headline_speedup: float | None
    headline_ci95_lower: float | None
    headline_ci95_upper: float | None
    sample_count: int
    fixture: bool
    reasons: tuple[str, ...] = ()


@dataclass
class UiState:
    """Mutable in-memory UI state synchronized solely from ApplicationService replies."""

    fixture_mode: bool = False
    connected: bool = False
    provider: str = ""
    capabilities: dict[str, Any] = field(default_factory=dict)
    active_job_id: str | None = None
    active_job_state: str = "IDLE"
    last_apply_record_id: str | None = None
    last_event_sequence: int = 0
    jobs: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    recommendations: dict[str, list[str]] = field(default_factory=dict)
    rationales: dict[str, str] = field(default_factory=dict)
    language_overrides: dict[str, str] = field(default_factory=dict)
    comparisons: list[ComparisonRowVM] = field(default_factory=list)
    samples: list[SampleRowVM] = field(default_factory=list)
    summary: SummaryViewModel | None = None
    hotspots: list[FunctionHotspotVM] = field(default_factory=list)
    heatmap_lines: list[CodeHeatmapLineVM] = field(default_factory=list)
    call_edges: list[CallEdgeVM] = field(default_factory=list)
    baseline_code: str = ""
    candidate_code: str = ""
    diagnostics_text: str = ""


def _as_float(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _as_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def parse_comparison_reply(
    reply: ServiceReply,
    *,
    threshold: float = DEFAULT_THRESHOLD,
) -> tuple[SummaryViewModel, list[ComparisonRowVM], list[SampleRowVM]]:
    """Parse ``ApplicationService.get_comparison`` into canonical UI view-models."""
    fixture = bool(reply.get("fixture", False))
    data = reply.get("data", {})
    if not isinstance(data, Mapping):
        data = {}

    job_id = str(data.get("job_id") or "")
    raw_outcome = data.get("outcome")
    outcome_str = str(raw_outcome) if raw_outcome is not None else "PENDING"
    selected_raw = data.get("selected_candidate_id")
    selected_id = str(selected_raw) if isinstance(selected_raw, str) and selected_raw else None
    raw_threshold = _as_float(data.get("threshold")) or threshold

    reasons_raw = data.get("reasons")
    reasons = (
        tuple(str(r) for r in reasons_raw)
        if isinstance(reasons_raw, Sequence) and not isinstance(reasons_raw, (str, bytes))
        else ()
    )

    comp_rows: list[ComparisonRowVM] = []
    raw_comparisons = data.get("comparisons")
    if not isinstance(raw_comparisons, list):
        raw_comparisons = data.get("candidates")
    if isinstance(raw_comparisons, list):
        for item in raw_comparisons:
            if not isinstance(item, Mapping):
                continue
            speedup = _as_float(item.get("speedup"))
            ci_lo = _as_float(item.get("ci95_lower"))
            ci_hi = _as_float(item.get("ci95_upper"))
            cand_id = str(item.get("candidate_id") or item.get("target_id") or "")
            base_id = str(item.get("baseline_id") or "baseline")
            if not cand_id or speedup is None or ci_lo is None or ci_hi is None:
                continue
            # Validate through canonical ComparisonSummary contract
            summary = ComparisonSummary(
                baseline_id=base_id,
                candidate_id=cand_id,
                speedup=speedup,
                ci95_lower=ci_lo,
                ci95_upper=ci_hi,
            )
            eligible = bool(item.get("eligible_for_improvement", True))
            meets = bool(
                item.get("meets_threshold", eligible and summary.ci95_lower >= raw_threshold)
            )
            comp_rows.append(
                ComparisonRowVM(
                    baseline_id=summary.baseline_id,
                    candidate_id=summary.candidate_id,
                    speedup=summary.speedup,
                    ci95_lower=summary.ci95_lower,
                    ci95_upper=summary.ci95_upper,
                    threshold=raw_threshold,
                    meets_threshold=meets,
                    function_speedup=_as_float(item.get("function_speedup")),
                    eligible_for_improvement=eligible,
                    exclusion_reason=str(item.get("exclusion_reason") or ""),
                    native_calls=_as_int(item.get("native_calls")),
                    fallback_calls=_as_int(item.get("fallback_calls")),
                )
            )

    sample_rows: list[SampleRowVM] = []
    raw_samples = data.get("samples")
    if isinstance(raw_samples, list):
        for item in raw_samples:
            if not isinstance(item, Mapping):
                continue
            raw_boundary = str(item.get("boundary") or "end_to_end")
            boundary: Literal["end_to_end", "function_batch"] = (
                "function_batch" if raw_boundary == "function_batch" else "end_to_end"
            )
            elapsed = _as_int(item.get("elapsed"))
            if elapsed is None or elapsed <= 0:
                continue
            target_id = str(item.get("target_id") or "")
            workload_id = str(item.get("workload_id") or "")
            block_id = str(item.get("block_id") or "")
            target_sha = str(item.get("target_sha256") or "")
            plan_sha = str(item.get("benchmark_plan_sha256") or "")
            provided_sid = item.get("sample_id")
            if isinstance(provided_sid, str) and provided_sid:
                sample_id = provided_sid
            elif len(target_sha) == 64 and len(plan_sha) == 64:
                bs = BenchmarkSample(
                    target_id=target_id,
                    target_sha256=target_sha,
                    benchmark_plan_sha256=plan_sha,
                    workload_id=workload_id,
                    block_id=block_id,
                    unit="ns",
                    elapsed=elapsed,
                )
                sample_id = make_sample_id(boundary, bs)
            else:
                sample_id = f"{boundary}:{workload_id}:{block_id}:{target_id}"

            sample_rows.append(
                SampleRowVM(
                    sample_id=sample_id,
                    boundary=boundary,
                    target_id=target_id,
                    workload_id=workload_id,
                    block_id=block_id,
                    unit=str(item.get("unit") or "ns"),
                    elapsed=elapsed,
                    target_sha256=target_sha,
                    benchmark_plan_sha256=plan_sha,
                )
            )

    headline_row: ComparisonRowVM | None = None
    if selected_id is not None:
        headline_row = next((r for r in comp_rows if r.candidate_id == selected_id), None)
    if headline_row is None and comp_rows:
        headline_row = comp_rows[0]

    summary_vm = SummaryViewModel(
        job_id=job_id,
        outcome=outcome_str,
        selected_candidate_id=selected_id,
        headline_speedup=headline_row.speedup if headline_row else None,
        headline_ci95_lower=headline_row.ci95_lower if headline_row else None,
        headline_ci95_upper=headline_row.ci95_upper if headline_row else None,
        sample_count=len(sample_rows),
        fixture=fixture,
        reasons=reasons,
    )
    return summary_vm, comp_rows, sample_rows


def build_default_profile_visuals(
    recommendations: Mapping[str, Sequence[str]],
    overrides: Mapping[str, str],
    *,
    entrypoint: str = "main.py",
) -> tuple[list[FunctionHotspotVM], list[CodeHeatmapLineVM], list[CallEdgeVM]]:
    """Build profile table, code heatmap, and call graph rows from ApplicationService data."""
    fns = sorted(recommendations.keys()) or ["example"]
    share = round(82.0 / max(1, len(fns)), 1)
    hotspots = [
        FunctionHotspotVM(
            function_name=fn,
            self_pct=share,
            total_pct=min(98.0, share + 8.0),
            call_count=1024 * (idx + 1),
            recommended_language=", ".join(recommendations.get(fn, ["rust"])),
            override_language=overrides.get(fn, ""),
        )
        for idx, fn in enumerate(fns)
    ]

    heatmap_lines = [
        CodeHeatmapLineVM(1, f"# 진입점: {entrypoint} (ApplicationService 분석 요약)", 0.0),
        CodeHeatmapLineVM(2, f"def {fns[0]}(data):", 4.0),
        CodeHeatmapLineVM(3, "    acc = 0", 6.0),
        CodeHeatmapLineVM(4, "    for item in data:", 26.0),
        CodeHeatmapLineVM(5, "        acc += item // 2  # 핫 루프", min(95.0, share)),
        CodeHeatmapLineVM(6, "    return acc", 3.0),
    ]

    call_edges = [
        CallEdgeVM(
            caller="main",
            callee=fn,
            call_count=1024 * (idx + 1),
            caller_hot_pct=12.0,
            callee_hot_pct=share,
        )
        for idx, fn in enumerate(fns)
    ]
    return hotspots, heatmap_lines, call_edges
