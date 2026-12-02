"""Pure statistical engine for wall-clock median speedup and paired block bootstrap CI."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from fasteranything.contracts.models import ComparisonSummary

from .models import (
    DEFAULT_BOOTSTRAP_RESAMPLES,
    DEFAULT_CONFIDENCE_LEVEL,
    DEFAULT_MIN_BLOCKS,
    DEFAULT_THRESHOLD,
    CandidateComparisonReport,
    SpeedupMetrics,
    ThresholdRelation,
    VerdictHint,
    WorkloadComparison,
)


@dataclass(frozen=True)
class BootstrapInterval:
    """Point estimate and paired block bootstrap confidence interval for speedup ratio."""

    point_estimate: float
    ci_lower: float
    ci_upper: float
    confidence_level: float
    resamples: int
    seed: int


def compute_quantile(sorted_values: Sequence[float], q: float) -> float:
    """Compute Type-7 linear interpolated quantile on a non-empty sorted sequence."""
    if not sorted_values:
        raise ValueError("cannot compute quantile of empty sequence")
    if not 0.0 <= q <= 1.0:
        raise ValueError("quantile q must lie in [0, 1]")
    n = len(sorted_values)
    if n == 1:
        return float(sorted_values[0])
    pos = q * (n - 1)
    lower_idx = math.floor(pos)
    upper_idx = math.ceil(pos)
    if lower_idx == upper_idx:
        return float(sorted_values[lower_idx])
    weight = pos - lower_idx
    return float(sorted_values[lower_idx] * (1.0 - weight) + sorted_values[upper_idx] * weight)


def compute_median(values: Sequence[int | float]) -> float:
    """Compute the exact median of a non-empty finite numeric sequence."""
    if not values:
        raise ValueError("cannot compute median of empty sequence")
    ordered = sorted(float(v) for v in values)
    for v in ordered:
        if not math.isfinite(v):
            raise ValueError("non-finite value in median calculation")
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def compute_relative_iqr(values: Sequence[int | float]) -> float:
    """Compute IQR / median as a robust dimensionless measure of dispersion."""
    if not values:
        raise ValueError("cannot compute relative IQR of empty sequence")
    ordered = sorted(float(v) for v in values)
    med = compute_median(ordered)
    if med <= 0.0:
        raise ValueError("median must be strictly positive")
    q1 = compute_quantile(ordered, 0.25)
    q3 = compute_quantile(ordered, 0.75)
    return max(0.0, (q3 - q1) / med)


def compute_speedup_metrics(
    baseline_median_ns: float,
    candidate_median_ns: float,
) -> SpeedupMetrics:
    """Compute primary median objective metrics: B/C, B - C, and 100 * (1 - C/B)."""
    if (
        not math.isfinite(baseline_median_ns)
        or not math.isfinite(candidate_median_ns)
        or baseline_median_ns <= 0.0
        or candidate_median_ns <= 0.0
    ):
        raise ValueError("medians must be finite and strictly positive")
    speedup = baseline_median_ns / candidate_median_ns
    time_saved_ns = baseline_median_ns - candidate_median_ns
    percent_reduction = 100.0 * (1.0 - (candidate_median_ns / baseline_median_ns))
    return SpeedupMetrics(
        baseline_median_ns=baseline_median_ns,
        candidate_median_ns=candidate_median_ns,
        speedup=speedup,
        time_saved_ns=time_saved_ns,
        percent_reduction=percent_reduction,
    )


def _validate_positive_pair(
    baseline_blocks: Sequence[int | float],
    candidate_blocks: Sequence[int | float],
) -> tuple[list[float], list[float]]:
    if len(baseline_blocks) != len(candidate_blocks):
        raise ValueError("paired bootstrap requires equal block counts for baseline and candidate")
    if not baseline_blocks:
        raise ValueError("paired bootstrap requires at least one block")
    b_vals = [float(v) for v in baseline_blocks]
    c_vals = [float(v) for v in candidate_blocks]
    if any(not math.isfinite(v) or v <= 0.0 for v in (*b_vals, *c_vals)):
        raise ValueError("all block timings must be finite and strictly positive")
    return b_vals, c_vals


def paired_block_bootstrap(
    baseline_blocks: Sequence[int | float],
    candidate_blocks: Sequence[int | float],
    *,
    confidence_level: float = DEFAULT_CONFIDENCE_LEVEL,
    resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = 0,
) -> BootstrapInterval:
    """Compute a paired bootstrap CI for median speedup B/C resampling independent blocks."""
    if not 0.0 < confidence_level < 1.0:
        raise ValueError("confidence_level must lie in (0, 1)")
    if resamples < 1:
        raise ValueError("resamples must be >= 1")
    b_vals, c_vals = _validate_positive_pair(baseline_blocks, candidate_blocks)

    point = compute_median(b_vals) / compute_median(c_vals)
    m = len(b_vals)
    rng = random.Random(seed)
    boot_ratios: list[float] = []
    for _ in range(resamples):
        indices = [rng.randrange(m) for _ in range(m)]
        b_star = compute_median([b_vals[i] for i in indices])
        c_star = compute_median([c_vals[i] for i in indices])
        boot_ratios.append(b_star / c_star)

    boot_ratios.sort()
    alpha = 1.0 - confidence_level
    ci_lower = compute_quantile(boot_ratios, alpha / 2.0)
    ci_upper = compute_quantile(boot_ratios, 1.0 - alpha / 2.0)
    return BootstrapInterval(
        point_estimate=point,
        ci_lower=ci_lower,
        ci_upper=ci_upper,
        confidence_level=confidence_level,
        resamples=resamples,
        seed=seed,
    )


def paired_multi_workload_bootstrap(
    paired_workloads: Mapping[str, tuple[Sequence[int | float], Sequence[int | float]]],
    weights: Mapping[str, float],
    *,
    confidence_level: float = DEFAULT_CONFIDENCE_LEVEL,
    resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = 0,
) -> tuple[SpeedupMetrics, BootstrapInterval]:
    """Compute weighted multi-workload speedup and paired block bootstrap CI.

    - For a single workload, this reduces identically to ``B / C``, ``B - C``,
      ``100 * (1 - C / B)``, and single-workload paired block bootstrap.
    - For multiple workloads with fixed pre-measurement weights ``w_i > 0``,
      point speedup is the weighted geometric mean ``exp(sum(alpha_i * ln(B_i / C_i)))``,
      and each bootstrap resample draws a shared vector of independent block indices
      across workloads (or per-workload block indices when block counts differ).
    """
    if not paired_workloads:
        raise ValueError("at least one workload is required")
    if not 0.0 < confidence_level < 1.0:
        raise ValueError("confidence_level must lie in (0, 1)")
    if resamples < 1:
        raise ValueError("resamples must be >= 1")

    workload_ids = sorted(paired_workloads)
    raw_weights = [float(weights.get(wid, 1.0)) for wid in workload_ids]
    if any(not math.isfinite(w) or w <= 0.0 for w in raw_weights):
        raise ValueError("all workload weights must be finite and strictly positive")
    total_weight = sum(raw_weights)
    norm_weights = [w / total_weight for w in raw_weights]

    validated: list[tuple[list[float], list[float]]] = [
        _validate_positive_pair(*paired_workloads[wid]) for wid in workload_ids
    ]

    if len(validated) == 1:
        b_vals, c_vals = validated[0]
        metrics = compute_speedup_metrics(compute_median(b_vals), compute_median(c_vals))
        interval = paired_block_bootstrap(
            b_vals,
            c_vals,
            confidence_level=confidence_level,
            resamples=resamples,
            seed=seed,
        )
        return metrics, interval

    b_medians = [compute_median(b_vals) for b_vals, _ in validated]
    c_medians = [compute_median(c_vals) for _, c_vals in validated]
    weighted_b = sum(alpha * b_med for alpha, b_med in zip(norm_weights, b_medians, strict=True))
    weighted_c = sum(alpha * c_med for alpha, c_med in zip(norm_weights, c_medians, strict=True))
    geo_speedup = math.exp(
        sum(
            alpha * math.log(b_med / c_med)
            for alpha, b_med, c_med in zip(norm_weights, b_medians, c_medians, strict=True)
        )
    )
    metrics = SpeedupMetrics(
        baseline_median_ns=weighted_b,
        candidate_median_ns=weighted_c,
        speedup=geo_speedup,
        time_saved_ns=weighted_b - weighted_c,
        percent_reduction=100.0 * (1.0 - (1.0 / geo_speedup)),
    )

    block_counts = [len(b_vals) for b_vals, _ in validated]
    shared_blocks = len(set(block_counts)) == 1
    rng = random.Random(seed)
    boot_ratios: list[float] = []
    for _ in range(resamples):
        if shared_blocks:
            m = block_counts[0]
            shared_idx = [rng.randrange(m) for _ in range(m)]
            log_sum = 0.0
            for alpha, (b_vals, c_vals) in zip(norm_weights, validated, strict=True):
                b_star = compute_median([b_vals[i] for i in shared_idx])
                c_star = compute_median([c_vals[i] for i in shared_idx])
                log_sum += alpha * math.log(b_star / c_star)
        else:
            log_sum = 0.0
            for alpha, (b_vals, c_vals) in zip(norm_weights, validated, strict=True):
                m = len(b_vals)
                idx = [rng.randrange(m) for _ in range(m)]
                b_star = compute_median([b_vals[i] for i in idx])
                c_star = compute_median([c_vals[i] for i in idx])
                log_sum += alpha * math.log(b_star / c_star)
        boot_ratios.append(math.exp(log_sum))

    boot_ratios.sort()
    alpha_tail = 1.0 - confidence_level
    interval = BootstrapInterval(
        point_estimate=geo_speedup,
        ci_lower=compute_quantile(boot_ratios, alpha_tail / 2.0),
        ci_upper=compute_quantile(boot_ratios, 1.0 - alpha_tail / 2.0),
        confidence_level=confidence_level,
        resamples=resamples,
        seed=seed,
    )
    return metrics, interval


def classify_threshold(
    ci_lower: float,
    ci_upper: float,
    *,
    threshold: float = DEFAULT_THRESHOLD,
    paired_block_count: int,
    min_blocks: int = DEFAULT_MIN_BLOCKS,
    eligible: bool = True,
    excessive_variance: bool = False,
) -> tuple[ThresholdRelation, bool, VerdictHint, str]:
    """Compare CI bounds against minimum improvement threshold T with guardrails."""
    if not eligible:
        return (
            "EXCLUDED",
            False,
            "INCONCLUSIVE",
            "Excluded from improvement evidence (all_fallback or target not invoked).",
        )
    if paired_block_count < min_blocks:
        return (
            "INSUFFICIENT_SAMPLES",
            False,
            "INCONCLUSIVE",
            f"Paired blocks ({paired_block_count}) below required minimum ({min_blocks}).",
        )
    if excessive_variance:
        return (
            "EXCESSIVE_VARIANCE",
            False,
            "INCONCLUSIVE",
            "Relative IQR exceeded maximum variance threshold.",
        )
    if ci_lower >= threshold:
        return (
            "ABOVE_THRESHOLD",
            True,
            "IMPROVED",
            f"CI lower bound ({ci_lower:.4f}) >= threshold T ({threshold:.2f}).",
        )
    if ci_upper < threshold:
        return (
            "BELOW_THRESHOLD",
            False,
            "BASELINE_RETAINED",
            f"CI upper bound ({ci_upper:.4f}) < threshold T ({threshold:.2f}).",
        )
    return (
        "STRADDLES_THRESHOLD",
        False,
        "INCONCLUSIVE",
        f"CI [{ci_lower:.4f}, {ci_upper:.4f}] straddles threshold T ({threshold:.2f}).",
    )


def evaluate_candidate_comparison(
    baseline_id: str,
    candidate_id: str,
    paired_workloads: Mapping[str, tuple[Sequence[int | float], Sequence[int | float]]],
    *,
    weights: Mapping[str, float] | None = None,
    eligibility_by_workload: Mapping[str, tuple[bool, str | None]] | None = None,
    function_paired_workloads: Mapping[
        str, tuple[Sequence[int | float], Sequence[int | float]]
    ]
    | None = None,
    threshold: float = DEFAULT_THRESHOLD,
    confidence_level: float = DEFAULT_CONFIDENCE_LEVEL,
    resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    min_blocks: int = DEFAULT_MIN_BLOCKS,
    max_relative_iqr: float | None = None,
    seed: int = 0,
) -> CandidateComparisonReport:
    """Compute full ComparisonSummary and evidence report for one candidate vs baseline."""
    weight_map = dict(weights or {})
    elig_map = dict(eligibility_by_workload or {})

    per_workload: list[WorkloadComparison] = []
    eligible_workloads: dict[str, tuple[Sequence[int | float], Sequence[int | float]]] = {}
    exclusion_reasons: list[str] = []
    excessive_variance = False

    for idx, wid in enumerate(sorted(paired_workloads)):
        b_vals, c_vals = paired_workloads[wid]
        is_elig, reason = elig_map.get(wid, (True, None))
        w_metrics = compute_speedup_metrics(compute_median(b_vals), compute_median(c_vals))
        w_interval = paired_block_bootstrap(
            b_vals,
            c_vals,
            confidence_level=confidence_level,
            resamples=resamples,
            seed=seed + idx + 1,
        )
        b_riqr = compute_relative_iqr(b_vals)
        c_riqr = compute_relative_iqr(c_vals)
        if max_relative_iqr is not None and (b_riqr > max_relative_iqr or c_riqr > max_relative_iqr):
            excessive_variance = True
        per_workload.append(
            WorkloadComparison(
                workload_id=wid,
                weight=float(weight_map.get(wid, 1.0)),
                paired_block_count=len(b_vals),
                metrics=w_metrics,
                ci_lower=w_interval.ci_lower,
                ci_upper=w_interval.ci_upper,
                baseline_relative_iqr=b_riqr,
                candidate_relative_iqr=c_riqr,
                eligible_for_improvement=is_elig,
                exclusion_reason=reason,
            )
        )
        if is_elig:
            eligible_workloads[wid] = (b_vals, c_vals)
        else:
            exclusion_reasons.append(f"{wid}:{reason or 'excluded'}")

    overall_eligible = bool(eligible_workloads)
    target_workloads = eligible_workloads if eligible_workloads else paired_workloads
    agg_metrics, agg_interval = paired_multi_workload_bootstrap(
        target_workloads,
        weight_map,
        confidence_level=confidence_level,
        resamples=resamples,
        seed=seed,
    )
    paired_block_count = min(len(b_vals) for b_vals, _ in target_workloads.values())

    relation, meets, verdict_hint, rationale = classify_threshold(
        agg_interval.ci_lower,
        agg_interval.ci_upper,
        threshold=threshold,
        paired_block_count=paired_block_count,
        min_blocks=min_blocks,
        eligible=overall_eligible,
        excessive_variance=excessive_variance,
    )

    summary = ComparisonSummary(
        baseline_id=baseline_id,
        candidate_id=candidate_id,
        speedup=agg_metrics.speedup,
        ci95_lower=agg_interval.ci_lower,
        ci95_upper=agg_interval.ci_upper,
    )

    fn_summary: ComparisonSummary | None = None
    fn_metrics: SpeedupMetrics | None = None
    function_only_improved = False
    if function_paired_workloads:
        fn_metrics, fn_interval = paired_multi_workload_bootstrap(
            function_paired_workloads,
            weight_map,
            confidence_level=confidence_level,
            resamples=resamples,
            seed=seed + 10_000,
        )
        fn_summary = ComparisonSummary(
            baseline_id=baseline_id,
            candidate_id=candidate_id,
            speedup=fn_metrics.speedup,
            ci95_lower=fn_interval.ci_lower,
            ci95_upper=fn_interval.ci_upper,
        )
        fn_block_count = min(len(b_vals) for b_vals, _ in function_paired_workloads.values())
        fn_meets = overall_eligible and fn_block_count >= min_blocks and fn_interval.ci_lower >= threshold
        function_only_improved = fn_meets and not meets

    return CandidateComparisonReport(
        summary=summary,
        metrics=agg_metrics,
        confidence_level=confidence_level,
        threshold=threshold,
        threshold_relation=relation,
        meets_threshold=meets,
        verdict_hint=verdict_hint,
        paired_block_count=paired_block_count,
        min_blocks_required=min_blocks,
        eligible_for_improvement=overall_eligible,
        exclusion_reasons=exclusion_reasons,
        per_workload=per_workload,
        function_summary=fn_summary,
        function_metrics=fn_metrics,
        function_only_improved=function_only_improved,
        rationale=rationale,
    )


def rank_candidate_comparisons(
    reports: Sequence[CandidateComparisonReport],
    *,
    speedup_tie_tol: float = 1e-9,
) -> list[CandidateComparisonReport]:
    """Deterministically rank candidate reports using a pre-fixed total order.

    Order:
    1. ``meets_threshold`` (True before False)
    2. ``eligible_for_improvement`` (True before False)
    3. Higher point speedup (quantized by ``speedup_tie_tol`` for floating-point ties)
    4. Higher conservative lower CI bound (``ci95_lower``)
    5. Narrower CI width (``ci95_upper - ci95_lower``)
    6. Lexicographically smallest ``candidate_id``
    """

    def key(report: CandidateComparisonReport) -> tuple[int, int, int, float, float, str]:
        quantized_speedup = round(report.summary.speedup / speedup_tie_tol)
        ci_width = report.summary.ci95_upper - report.summary.ci95_lower
        return (
            0 if report.meets_threshold else 1,
            0 if report.eligible_for_improvement else 1,
            -quantized_speedup,
            -report.summary.ci95_lower,
            ci_width,
            report.summary.candidate_id,
        )

    return sorted(reports, key=key)
