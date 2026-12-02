"""Tests for independent statistical reference tables, scheduling, and Qt independence."""

from __future__ import annotations

import math
import random
import statistics
import subprocess
import sys

import pytest

from fasteranything.benchmarks import (
    DEFAULT_THRESHOLD,
    build_williams_square,
    compute_median,
    compute_speedup_metrics,
    derive_schedule_seed,
    evaluate_candidate_comparison,
    generate_block_schedule,
    paired_block_bootstrap,
    paired_multi_workload_bootstrap,
    rank_candidate_comparisons,
)


def _reference_quantile(sorted_vals: list[float], q: float) -> float:
    n = len(sorted_vals)
    pos = q * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _reference_paired_bootstrap(
    b_blocks: list[int], c_blocks: list[int], *, resamples: int, seed: int, ci: float = 0.95
) -> tuple[float, float, float]:
    point = statistics.median(b_blocks) / statistics.median(c_blocks)
    rng = random.Random(seed)
    m = len(b_blocks)
    draws: list[float] = []
    for _ in range(resamples):
        idx = [rng.randrange(m) for _ in range(m)]
        b_med = statistics.median([b_blocks[i] for i in idx])
        c_med = statistics.median([c_blocks[i] for i in idx])
        draws.append(b_med / c_med)
    draws.sort()
    alpha = 1.0 - ci
    return point, _reference_quantile(draws, alpha / 2.0), _reference_quantile(draws, 1.0 - alpha / 2.0)


@pytest.mark.parametrize(
    ("b_blocks", "c_blocks", "expected_speedup", "expected_saved", "expected_pct"),
    [
        # Clear 2x speedup
        ([2000, 2020, 1980, 2010, 1990, 2000], [1000, 1010, 990, 1005, 995, 1000], 2.0, 1000.0, 50.0),
        # Exact tie: B == C
        ([1500, 1500, 1500, 1500], [1500, 1500, 1500, 1500], 1.0, 0.0, 0.0),
        # Regression: candidate 25% slower
        ([1000, 1000, 1000, 1000], [1250, 1250, 1250, 1250], 0.8, -250.0, -25.0),
        # Odd block count with outlier (median robust to outlier)
        ([1000, 1010, 1020, 1030, 999999], [500, 505, 510, 515, 500000], 2.0, 510.0, 50.0),
    ],
)
def test_independent_reference_table_recalculation(
    b_blocks: list[int],
    c_blocks: list[int],
    expected_speedup: float,
    expected_saved: float,
    expected_pct: float,
) -> None:
    b_med = compute_median(b_blocks)
    c_med = compute_median(c_blocks)
    assert b_med == pytest.approx(statistics.median(b_blocks))
    assert c_med == pytest.approx(statistics.median(c_blocks))

    metrics = compute_speedup_metrics(b_med, c_med)
    assert metrics.speedup == pytest.approx(expected_speedup)
    assert metrics.time_saved_ns == pytest.approx(expected_saved)
    assert metrics.percent_reduction == pytest.approx(expected_pct)

    seed = 20261202
    resamples = 1000
    interval = paired_block_bootstrap(
        b_blocks, c_blocks, confidence_level=0.95, resamples=resamples, seed=seed
    )
    ref_point, ref_lo, ref_hi = _reference_paired_bootstrap(
        b_blocks, c_blocks, resamples=resamples, seed=seed, ci=0.95
    )
    assert interval.point_estimate == pytest.approx(ref_point, rel=1e-12)
    assert interval.ci_lower == pytest.approx(ref_lo, rel=1e-12)
    assert interval.ci_upper == pytest.approx(ref_hi, rel=1e-12)
    assert 0.0 < interval.ci_lower <= interval.ci_upper


def test_paired_block_bootstrap_preserves_block_correlation() -> None:
    # Shared block drift (e.g., thermal throttling) cancels out in paired block resampling.
    b_blocks = [1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000]
    c_blocks = [500, 1000, 1500, 2000, 2500, 3000, 3500, 4000]
    interval = paired_block_bootstrap(b_blocks, c_blocks, resamples=500, seed=42)
    assert interval.point_estimate == pytest.approx(2.0)
    assert interval.ci_lower == pytest.approx(2.0)
    assert interval.ci_upper == pytest.approx(2.0)


def test_multi_workload_weighted_geometric_speedup_matches_reference() -> None:
    # Workload 1: 2.0x speedup (weight 1), Workload 2: 8.0x speedup (weight 1) -> geo mean = 4.0x
    paired = {
        "w1": ([2000, 2000, 2000, 2000], [1000, 1000, 1000, 1000]),
        "w2": ([8000, 8000, 8000, 8000], [1000, 1000, 1000, 1000]),
    }
    metrics, interval = paired_multi_workload_bootstrap(
        paired, {"w1": 1.0, "w2": 1.0}, resamples=300, seed=7
    )
    assert metrics.speedup == pytest.approx(4.0, rel=1e-12)
    assert interval.ci_lower == pytest.approx(4.0, rel=1e-12)
    assert interval.ci_upper == pytest.approx(4.0, rel=1e-12)
    # Weighted 3:1 -> 2^(3/4) * 8^(1/4) = 2^(3/4) * 2^(3/4) = 2^1.5 = sqrt(8)
    metrics_w, _ = paired_multi_workload_bootstrap(
        paired, {"w1": 3.0, "w2": 1.0}, resamples=300, seed=7
    )
    assert metrics_w.speedup == pytest.approx(math.sqrt(8.0), rel=1e-12)


def test_threshold_classification_and_deterministic_tie_breaking() -> None:
    assert DEFAULT_THRESHOLD == pytest.approx(1.10)
    # Two candidates with identical median speedup 1.50x: narrower/higher-CI-lower wins,
    # and identical intervals break deterministically by candidate_id.
    rep_b = evaluate_candidate_comparison(
        "baseline",
        "cand-b",
        {"w": ([1500, 1500, 1500, 1500], [1000, 1000, 1000, 1000])},
        resamples=400,
        seed=1,
    )
    rep_a = evaluate_candidate_comparison(
        "baseline",
        "cand-a",
        {"w": ([1500, 1500, 1500, 1500], [1000, 1000, 1000, 1000])},
        resamples=400,
        seed=1,
    )
    rep_noisy = evaluate_candidate_comparison(
        "baseline",
        "cand-0",
        {"w": ([1200, 1500, 1500, 1800, 1500, 1500], [1000, 1000, 1000, 1000, 1000, 1000])},
        resamples=400,
        seed=1,
    )
    ranked = rank_candidate_comparisons([rep_b, rep_noisy, rep_a])
    assert [r.summary.candidate_id for r in ranked] == ["cand-a", "cand-b", "cand-0"]


def test_ab_ba_schedule_balances_two_targets() -> None:
    seed = derive_schedule_seed("a" * 64, "b" * 64)
    blocks = [f"block-{i:02d}" for i in range(1, 9)]
    schedule = generate_block_schedule(["baseline", "candidate-a"], blocks, seed=seed)
    assert schedule.design == "ab_ba"
    assert schedule.seed == seed
    for i in range(0, len(blocks), 2):
        order_even = schedule.block_orders[blocks[i]]
        order_odd = schedule.block_orders[blocks[i + 1]]
        assert order_odd == list(reversed(order_even))
    # Exact 4 times first and 4 times second for both targets
    firsts = [schedule.block_orders[b][0] for b in blocks]
    assert firsts.count("baseline") == 4
    assert firsts.count("candidate-a") == 4
    # Reproducible with same seed
    assert generate_block_schedule(["baseline", "candidate-a"], blocks, seed=seed) == schedule


@pytest.mark.parametrize("n_targets", [3, 4, 5])
def test_williams_balanced_schedule_for_multiple_targets(n_targets: int) -> None:
    targets = ["baseline", *[f"cand-{i}" for i in range(1, n_targets)]]
    cycle_len = len(build_williams_square(n_targets))
    blocks = [f"block-{i:02d}" for i in range(1, cycle_len + 1)]
    schedule = generate_block_schedule(targets, blocks, seed=12345)
    assert schedule.design == "williams_balanced"
    # Every target appears equally often in every position across a full Williams cycle
    for pos in range(n_targets):
        counts = {t: 0 for t in targets}
        for b in blocks:
            counts[schedule.block_orders[b][pos]] += 1
        assert len(set(counts.values())) == 1
    # Every ordered adjacent transition (u -> v, u != v) occurs equally often
    transitions: dict[tuple[str, str], int] = {
        (u, v): 0 for u in targets for v in targets if u != v
    }
    for b in blocks:
        order = schedule.block_orders[b]
        for u, v in zip(order, order[1:], strict=False):
            transitions[(u, v)] += 1
    assert len(set(transitions.values())) == 1


def test_benchmarks_package_has_no_qt_dependency() -> None:
    # Import benchmarks in a fresh isolated interpreter with PySide6/PyQt6 blocked.
    script = (
        "import sys\n"
        "sys.modules['PySide6'] = None\n"
        "sys.modules['PyQt6'] = None\n"
        "import fasteranything.benchmarks as b\n"
        "assert 'PySide6.QtCore' not in sys.modules\n"
        "assert 'PyQt6.QtCore' not in sys.modules\n"
        "assert b.DEFAULT_THRESHOLD == 1.10\n"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
