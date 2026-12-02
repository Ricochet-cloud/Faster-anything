"""Tests for benchmark scenarios, failure accounting, live execution, CLI parity, and exit codes."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from fasteranything.benchmarks import (
    BenchmarkAnalysis,
    BenchmarkSpec,
    FunctionBatchSpec,
    WorkloadSpec,
    build_prepare_request,
    build_run_request,
    execute_benchmark_request,
    main as benchmarks_cli_main,
    prepare_benchmark_request,
    run_benchmark_request,
    write_json_atomic,
)
from fasteranything.contracts import (
    BenchmarkStatus,
    ResponseEnvelope,
    compute_request_sha256,
    load_strict_json,
    validate_response,
)
from fasteranything.contracts.execution_models import (
    ExecutionRequest,
    ExecutionResult,
    WorkerBatchRequest,
    WorkerBatchResult,
    WorkerItemResult,
)
from fasteranything.core.adapters import CLIAdapter
from fasteranything.execution import LocalExecutionService

from .conftest import (
    FakeExecutionService,
    json_stdout,
    make_baseline_and_candidates,
    make_semantic_contract,
)


def _setup_prepared_run(
    tmp_path: Path,
    spec: BenchmarkSpec,
    *,
    candidates: dict[str, str] | None = None,
    baseline_code: str = "def kernel(x):\n    return x * 2\n",
):
    cands = candidates or {"cand-a": "def kernel(x):\n    return x * 2\n"}
    source, targets = make_baseline_and_candidates(
        tmp_path, baseline_code=baseline_code, candidates=cands
    )
    prep_req = build_prepare_request(
        request_id="prep",
        job_id="job-scen",
        requested_scope="kernel",
        source_manifest=source,
        semantic_contract=make_semantic_contract(),
        comparison_targets=targets,
    )
    prep_out = prepare_benchmark_request(prep_req, tmp_path, spec=spec)
    run_req = build_run_request(
        request_id="run", prepare_request=prep_req, prepare_response=prep_out.response
    )
    return prep_req, prep_out, run_req


def test_function_only_improved_but_end_to_end_regressed(tmp_path: Path) -> None:
    spec = BenchmarkSpec(
        phase="public",
        workloads=[
            WorkloadSpec(
                workload_id="public:e2e",
                phase="public",
                function_batch=FunctionBatchSpec.from_python_calls([(10,)], function="kernel"),
            )
        ],
        num_blocks=6,
        min_blocks=4,
        warmup_runs=1,
        timing_source="execution_result",
        bootstrap_resamples=400,
    )
    _, _, run_req = _setup_prepared_run(tmp_path, spec)

    # End-to-end: candidate is SLOWER (20ms vs 10ms -> 0.5x regression due to FFI overhead)
    def proc_handler(req: ExecutionRequest, idx: int) -> ExecutionResult:
        is_cand = any("cand-a" in tok for tok in req.argv)
        return ExecutionResult(
            status="COMPLETED",
            returncode=0,
            elapsed_ms=20.0 if is_cand else 10.0,
            stdout=json_stdout({"native_calls": 5} if is_cand else {}),
        )

    # Function-level worker: candidate is 4x FASTER (250_000ns vs 1_000_000ns)
    def worker_handler(req: WorkerBatchRequest, idx: int) -> WorkerBatchResult:
        is_cand = "cand-a" in req.module_path
        elapsed_ns = 250_000 if is_cand else 1_000_000
        return WorkerBatchResult(
            status="COMPLETED",
            items=[WorkerItemResult(status="RETURNED", value=20, elapsed_ns=elapsed_ns)],
            process=ExecutionResult(status="COMPLETED", returncode=0, elapsed_ms=2.0),
        )

    fake_exec = FakeExecutionService(process_handler=proc_handler, worker_handler=worker_handler)
    outcome = run_benchmark_request(run_req, tmp_path, execution=fake_exec, spec=spec)

    # Exclusive slot was held for EVERY run_process and run_worker_batch call!
    assert fake_exec.slot_acquisitions == ["job-scen"]
    assert all(held for _, held in fake_exec.process_calls)
    assert all(held for _, held in fake_exec.worker_calls)

    # Clean measurement completed; primary objective rejects regression despite function speedup.
    assert outcome.response.status == BenchmarkStatus.COMPLETED
    assert outcome.analysis is not None
    report = outcome.analysis.candidate_reports[0]
    assert report.summary.speedup == pytest.approx(0.5)
    assert report.metrics.percent_reduction == pytest.approx(-100.0)
    assert report.meets_threshold is False
    assert report.verdict_hint == "BASELINE_RETAINED"
    assert report.function_summary is not None
    assert report.function_summary.speedup == pytest.approx(4.0)
    assert report.function_only_improved is True
    # Cold init and import init tracked separately from steady-state median
    assert all(cb.cold_init_ns is not None for cb in outcome.analysis.cost_breakdowns)
    assert all(cb.import_init_ns is not None for cb in outcome.analysis.cost_breakdowns)


@pytest.mark.parametrize(
    ("telemetry", "expected_reason"),
    [
        ({"native_calls": 0, "fallback_calls": 3}, "all_fallback"),
        ({"all_fallback": True}, "all_fallback"),
        ({"invoked": False}, "not_invoked"),
        ({"native_calls": 0, "fallback_calls": 0}, "not_invoked"),
    ],
)
def test_all_fallback_and_uninvoked_workloads_excluded_from_improvement(
    tmp_path: Path, telemetry: dict[str, object], expected_reason: str
) -> None:
    spec = BenchmarkSpec(
        phase="public",
        workloads=[WorkloadSpec(workload_id="public:w1", phase="public")],
        num_blocks=6,
        min_blocks=4,
        warmup_runs=0,
        timing_source="execution_result",
        bootstrap_resamples=300,
    )
    _, _, run_req = _setup_prepared_run(tmp_path, spec)

    # Even if timings look 3x faster, all_fallback / not_invoked cannot count as improvement!
    def proc_handler(req: ExecutionRequest, idx: int) -> ExecutionResult:
        is_cand = any("cand-a" in tok for tok in req.argv)
        return ExecutionResult(
            status="COMPLETED",
            returncode=0,
            elapsed_ms=3.0 if is_cand else 10.0,
            stdout=json_stdout(telemetry if is_cand else {}),
        )

    outcome = run_benchmark_request(
        run_req,
        tmp_path,
        execution=FakeExecutionService(process_handler=proc_handler),
        spec=spec,
    )
    assert outcome.response.status == BenchmarkStatus.INCONCLUSIVE
    assert outcome.analysis is not None
    report = outcome.analysis.candidate_reports[0]
    assert report.eligible_for_improvement is False
    assert report.meets_threshold is False
    assert report.threshold_relation == "EXCLUDED"
    assert f"public:w1:{expected_reason}" in report.exclusion_reasons


def test_tie_retains_baseline_and_insufficient_blocks_returns_inconclusive(tmp_path: Path) -> None:
    # 1. Exact tie (10ms vs 10ms) with enough blocks -> COMPLETED, BASELINE_RETAINED (1.0 < 1.10)
    tie_spec = BenchmarkSpec(
        phase="public",
        workloads=[WorkloadSpec(workload_id="public:w1", phase="public")],
        num_blocks=6,
        min_blocks=4,
        warmup_runs=0,
        timing_source="execution_result",
        bootstrap_resamples=300,
    )
    _, _, run_req = _setup_prepared_run(tmp_path, tie_spec)

    def tie_handler(req: ExecutionRequest, idx: int) -> ExecutionResult:
        is_cand = any("cand-a" in tok for tok in req.argv)
        return ExecutionResult(
            status="COMPLETED",
            returncode=0,
            elapsed_ms=10.0,
            stdout=json_stdout({"native_calls": 1} if is_cand else {}),
        )

    tie_out = run_benchmark_request(
        run_req, tmp_path, execution=FakeExecutionService(process_handler=tie_handler), spec=tie_spec
    )
    assert tie_out.response.status == BenchmarkStatus.COMPLETED
    assert tie_out.analysis is not None
    rep = tie_out.analysis.candidate_reports[0]
    assert rep.summary.speedup == pytest.approx(1.0)
    assert rep.metrics.time_saved_ns == pytest.approx(0.0)
    assert rep.metrics.percent_reduction == pytest.approx(0.0)
    assert rep.verdict_hint == "BASELINE_RETAINED"
    assert rep.meets_threshold is False

    # 2. Insufficient blocks (num_blocks=2 < min_blocks=4) -> INCONCLUSIVE
    small_spec = BenchmarkSpec(
        phase="public",
        workloads=[WorkloadSpec(workload_id="public:w1", phase="public")],
        num_blocks=2,
        min_blocks=4,
        warmup_runs=0,
        timing_source="execution_result",
        bootstrap_resamples=300,
    )
    _, _, small_run_req = _setup_prepared_run(tmp_path, small_spec)

    def fast_handler(req: ExecutionRequest, idx: int) -> ExecutionResult:
        is_cand = any("cand-a" in tok for tok in req.argv)
        return ExecutionResult(
            status="COMPLETED",
            returncode=0,
            elapsed_ms=5.0 if is_cand else 10.0,
            stdout=json_stdout({"native_calls": 1} if is_cand else {}),
        )

    small_out = run_benchmark_request(
        small_run_req,
        tmp_path,
        execution=FakeExecutionService(process_handler=fast_handler),
        spec=small_spec,
    )
    assert small_out.response.status == BenchmarkStatus.INCONCLUSIVE
    assert small_out.analysis is not None
    assert small_out.analysis.candidate_reports[0].threshold_relation == "INSUFFICIENT_SAMPLES"
    assert small_out.analysis.candidate_reports[0].meets_threshold is False


def test_ci_straddling_threshold_returns_inconclusive_and_multi_candidate_sequential(
    tmp_path: Path,
) -> None:
    # Candidate speeds oscillate around T=1.10 (1.02x .. 1.22x) -> CI straddles 1.10 -> INCONCLUSIVE
    straddle_spec = BenchmarkSpec(
        phase="public",
        workloads=[WorkloadSpec(workload_id="public:w1", phase="public")],
        num_blocks=6,
        min_blocks=4,
        warmup_runs=0,
        timing_source="execution_result",
        bootstrap_resamples=400,
        seed=17,
    )
    _, _, run_req = _setup_prepared_run(
        tmp_path,
        straddle_spec,
        candidates={
            "cand-a": "def kernel(x):\n    return x * 2\n",
            "cand-b": "def kernel(x):\n    return x * 2\n",
        },
    )

    cand_a_ms = iter([9.8, 8.2, 9.7, 8.3, 9.6, 8.4])
    cand_b_ms = iter([9.9, 8.3, 9.8, 8.4, 9.7, 8.5])
    observed_order: list[str] = []

    def handler(req: ExecutionRequest, idx: int) -> ExecutionResult:
        if any("cand-a" in tok for tok in req.argv):
            observed_order.append("cand-a")
            return ExecutionResult(
                status="COMPLETED",
                returncode=0,
                elapsed_ms=next(cand_a_ms),
                stdout=json_stdout({"native_calls": 1}),
            )
        if any("cand-b" in tok for tok in req.argv):
            observed_order.append("cand-b")
            return ExecutionResult(
                status="COMPLETED",
                returncode=0,
                elapsed_ms=next(cand_b_ms),
                stdout=json_stdout({"native_calls": 1}),
            )
        observed_order.append("baseline")
        return ExecutionResult(status="COMPLETED", returncode=0, elapsed_ms=10.0, stdout=b"{}\n")

    fake_exec = FakeExecutionService(process_handler=handler)
    outcome = run_benchmark_request(run_req, tmp_path, execution=fake_exec, spec=straddle_spec)
    assert outcome.response.status == BenchmarkStatus.INCONCLUSIVE
    assert outcome.analysis is not None
    assert outcome.analysis.schedule.design == "williams_balanced"
    # Verify actual sequential execution order matched the recorded Williams block schedule!
    expected_order = [
        target_id
        for block_id in outcome.analysis.schedule.block_ids
        for target_id in outcome.analysis.schedule.block_orders[block_id]
    ]
    assert observed_order == expected_order
    for rep in outcome.analysis.candidate_reports:
        assert rep.threshold_relation == "STRADDLES_THRESHOLD"
        assert rep.meets_threshold is False
        assert rep.summary.ci95_lower < 1.10 <= rep.summary.ci95_upper


@pytest.mark.parametrize(
    ("fault_kind", "expected_bench_status", "expected_fail_status"),
    [
        ("timeout", BenchmarkStatus.INCONCLUSIVE, "TIMEOUT"),
        ("crash", BenchmarkStatus.ERROR, "CRASHED"),
        ("cancel", BenchmarkStatus.CANCELLED, "CANCELLED"),
    ],
)
def test_timeout_crash_cancel_never_stored_as_zero_or_silently_dropped(
    tmp_path: Path,
    fault_kind: str,
    expected_bench_status: BenchmarkStatus,
    expected_fail_status: str,
) -> None:
    spec = BenchmarkSpec(
        phase="public",
        workloads=[WorkloadSpec(workload_id="public:w1", phase="public")],
        num_blocks=4,
        min_blocks=4,
        warmup_runs=0,
        timing_source="execution_result",
        bootstrap_resamples=200,
    )
    _, _, run_req = _setup_prepared_run(tmp_path, spec)

    def faulty_handler(req: ExecutionRequest, idx: int) -> ExecutionResult:
        is_cand = any("cand-a" in tok for tok in req.argv)
        if idx == 3:
            if fault_kind == "timeout":
                return ExecutionResult(status="TIMEOUT", returncode=None, elapsed_ms=0.0)
            if fault_kind == "crash":
                return ExecutionResult(
                    status="COMPLETED", returncode=139, elapsed_ms=0.0, stderr=b"segfault"
                )
            return ExecutionResult(status="CANCELLED", returncode=None, elapsed_ms=0.0)
        return ExecutionResult(
            status="COMPLETED",
            returncode=0,
            elapsed_ms=5.0 if is_cand else 10.0,
            stdout=json_stdout({"native_calls": 1} if is_cand else {}),
        )

    outcome = run_benchmark_request(
        run_req, tmp_path, execution=FakeExecutionService(process_handler=faulty_handler), spec=spec
    )
    assert outcome.response.status == expected_bench_status
    samples = outcome.response.payload["samples"]
    assert isinstance(samples, list)
    # Never record a failed sample as 0ns, and never claim full completion!
    assert all(sample["elapsed"] > 0 for sample in samples)
    assert len(samples) < 8
    assert outcome.analysis is not None
    assert any(f.status == expected_fail_status for f in outcome.analysis.failed_samples)
    assert outcome.response.diagnostics


def test_real_local_execution_cli_adapter_and_python_api_parity(tmp_path: Path) -> None:
    baseline_code = (
        "import json\n"
        "def work(n):\n"
        "    total = 0\n"
        "    for i in range(n):\n"
        "        total += i\n"
        "    return total\n"
        "if __name__ == '__main__':\n"
        "    print(json.dumps({'value': work(2000)}))\n"
    )
    cand_code = (
        "import json\n"
        "def work(n):\n"
        "    return n * (n - 1) // 2\n"
        "if __name__ == '__main__':\n"
        "    print(json.dumps({'value': work(2000), 'native_calls': 1, 'fallback_calls': 0}))\n"
    )
    source, targets = make_baseline_and_candidates(
        tmp_path,
        baseline_code=baseline_code,
        candidates={"cand-fast": cand_code},
    )
    spec = BenchmarkSpec(
        phase="public",
        workloads=[
            WorkloadSpec(
                workload_id="public:sum_work",
                phase="public",
                function_batch=FunctionBatchSpec.from_python_calls([(500,)], function="work"),
            )
        ],
        num_blocks=4,
        min_blocks=4,
        warmup_runs=1,
        bootstrap_resamples=300,
        seed=99,
    )
    write_json_atomic(tmp_path / "benchmark_spec.json", spec.model_dump(mode="json"))

    prep_req = build_prepare_request(
        request_id="prep-live",
        job_id="job-live",
        requested_scope="work",
        source_manifest=source,
        semantic_contract=make_semantic_contract("sum-work"),
        comparison_targets=targets,
    )
    write_json_atomic(tmp_path / "prepare.request.json", prep_req.model_dump(mode="json"))

    # 1. Python API prepare vs CLI prepare produce identical BenchmarkPlan & hash
    api_prep = execute_benchmark_request(prep_req, tmp_path)
    cli_code = benchmarks_cli_main(
        [
            "--workspace",
            str(tmp_path),
            "--request",
            "prepare.request.json",
            "--response",
            "prepare.response.json",
        ]
    )
    assert cli_code == 0
    cli_prep_resp = ResponseEnvelope.model_validate(
        load_strict_json((tmp_path / "prepare.response.json").read_bytes())
    )
    assert cli_prep_resp.payload == api_prep.response.payload
    assert cli_prep_resp.fixture is False
    validate_response("benchmarks", prep_req, cli_prep_resp)

    # 2. Run via real CLIAdapter("benchmarks", ...) using real LocalExecutionService
    run_req = build_run_request(
        request_id="run-live", prepare_request=prep_req, prepare_response=cli_prep_resp
    )
    write_json_atomic(tmp_path / "run.request.json", run_req.model_dump(mode="json"))

    adapter = CLIAdapter("benchmarks", tmp_path, LocalExecutionService(tmp_path))
    assert adapter.capability() == "READY"
    adapter_result = adapter.invoke("run.request.json", "run.response.json", timeout_ms=30_000)
    assert adapter_result.exit_code == 0, adapter_result
    assert adapter_result.capability == "READY"
    assert adapter_result.response is not None
    assert adapter_result.response.fixture is False
    assert adapter_result.response.status in {
        BenchmarkStatus.COMPLETED,
        BenchmarkStatus.INCONCLUSIVE,
    }
    samples = adapter_result.response.payload["samples"]
    assert isinstance(samples, list) and len(samples) == 8
    assert all(s["elapsed"] > 0 for s in samples)

    # 3. Direct CLI invocation also writes verified analysis artifact with ComparisonSummary
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "fasteranything.benchmarks",
            "--request",
            "run.request.json",
            "--response",
            "direct.response.json",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    direct_resp = ResponseEnvelope.model_validate(
        load_strict_json((tmp_path / "direct.response.json").read_bytes())
    )
    assert len(direct_resp.artifacts) == 1
    analysis_path = tmp_path / direct_resp.artifacts[0].path
    analysis = BenchmarkAnalysis.model_validate(load_strict_json(analysis_path.read_bytes()))
    assert len(analysis.comparisons) == 1
    assert analysis.comparisons[0].candidate_id == "cand-fast"
    assert analysis.function_samples and len(analysis.function_samples) == 8


def test_cli_exit_codes_0_1_2_3_4(tmp_path: Path) -> None:
    source, targets = make_baseline_and_candidates(
        tmp_path,
        baseline_code="import time; time.sleep(0.2); print('{}')\n",
        candidates={"cand-a": "import time; time.sleep(0.2); print('{\"native_calls\": 1}')\n"},
    )
    prep_req = build_prepare_request(
        request_id="prep-codes",
        job_id="job-codes",
        requested_scope="kernel",
        source_manifest=source,
        semantic_contract=make_semantic_contract(),
        comparison_targets=targets,
    )
    write_json_atomic(tmp_path / "prep.req.json", prep_req.model_dump(mode="json"))

    # Exit code 0: valid prepare response
    assert (
        benchmarks_cli_main(
            [
                "--workspace",
                str(tmp_path),
                "--request",
                "prep.req.json",
                "--response",
                "prep.res.json",
            ]
        )
        == 0
    )

    # Exit code 1: missing request file (I/O error)
    assert (
        benchmarks_cli_main(
            [
                "--workspace",
                str(tmp_path),
                "--request",
                "does_not_exist.json",
                "--response",
                "out1.json",
            ]
        )
        == 1
    )

    # Exit code 2: CLI argument error
    assert benchmarks_cli_main(["--unknown-flag"]) == 2

    # Exit code 2: duplicate JSON keys rejected by strict loader
    (tmp_path / "dup.json").write_bytes(b'{"protocol_version":"0.1.0","protocol_version":"0.1.0"}\n')
    assert (
        benchmarks_cli_main(
            ["--workspace", str(tmp_path), "--request", "dup.json", "--response", "out2.json"]
        )
        == 2
    )

    # Exit code 2: wrong protocol version
    bad_ver = prep_req.model_dump(mode="json")
    bad_ver["protocol_version"] = "9.9.9"
    bad_ver["request_sha256"] = compute_request_sha256(bad_ver)
    (tmp_path / "badver.json").write_text(json.dumps(bad_ver), encoding="utf-8")
    assert (
        benchmarks_cli_main(
            ["--workspace", str(tmp_path), "--request", "badver.json", "--response", "out2b.json"]
        )
        == 2
    )

    # Exit code 3: path traversal outside workspace
    assert (
        benchmarks_cli_main(
            [
                "--workspace",
                str(tmp_path),
                "--request",
                "../outside.json",
                "--response",
                "out3.json",
            ]
        )
        == 3
    )

    # Exit code 3: tampered request_sha256
    bad_hash = prep_req.model_dump(mode="json")
    bad_hash["request_sha256"] = "0" * 64
    write_json_atomic(tmp_path / "badhash.json", bad_hash)
    assert (
        benchmarks_cli_main(
            ["--workspace", str(tmp_path), "--request", "badhash.json", "--response", "out3b.json"]
        )
        == 3
    )

    # Exit code 4: overall timeout exceeded before response can be completed
    prep_resp = ResponseEnvelope.model_validate(
        load_strict_json((tmp_path / "prep.res.json").read_bytes())
    )
    run_req = build_run_request(
        request_id="run-timeout", prepare_request=prep_req, prepare_response=prep_resp
    )
    write_json_atomic(tmp_path / "run.req.json", run_req.model_dump(mode="json"))
    assert (
        benchmarks_cli_main(
            [
                "--workspace",
                str(tmp_path),
                "--request",
                "run.req.json",
                "--response",
                "run.timeout.res.json",
                "--overall-timeout-ms",
                "10",
            ]
        )
        == 4
    )
    assert not (tmp_path / "run.timeout.res.json").exists()
