"""Tests for two-stage prepare/run protocol, integrity checks, and 01_floor_div_trap gating."""

from __future__ import annotations

import importlib.util
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from fasteranything.benchmarks import (
    BenchmarkSpec,
    WorkloadSpec,
    build_prepare_request,
    build_run_request,
    execute_benchmark_request,
    prepare_benchmark_request,
    run_benchmark_request,
)
from fasteranything.contracts import (
    BenchmarkStatus,
    IntegrityError,
    OptimizationMode,
    compute_request_sha256,
    validate_response,
)
from fasteranything.contracts.envelopes import PreparedPlan
from fasteranything.contracts.models import CandidateArtifact, ComparisonTarget, SourceSnapshot
from fasteranything.execution import LocalExecutionService

from .conftest import (
    FakeExecutionService,
    json_stdout,
    make_baseline_and_candidates,
    make_semantic_contract,
    write_workspace_file,
)

GOLDEN_FLOOR = Path(__file__).resolve().parents[2] / "examples" / "golden" / "01_floor_div_trap"


def test_prepare_returns_canonical_plan_without_samples_or_rankings(tmp_path: Path) -> None:
    source, targets = make_baseline_and_candidates(
        tmp_path,
        baseline_code="print('{\"value\": 1}')\n",
        candidates={"cand-a": "print('{\"value\": 1, \"native_calls\": 1}')\n"},
    )
    req = build_prepare_request(
        request_id="prep-1",
        job_id="job-1",
        requested_scope="kernel",
        source_manifest=source,
        semantic_contract=make_semantic_contract(),
        comparison_targets=targets,
    )
    assert req.candidate_id is None
    assert req.benchmark_plan_sha256 is None

    spec = BenchmarkSpec(
        phase="public",
        workloads=[WorkloadSpec(workload_id="public:main", phase="public")],
        num_blocks=6,
        min_blocks=4,
    )
    outcome = prepare_benchmark_request(req, tmp_path, spec=spec)
    assert outcome.exit_code == 0
    assert outcome.response.status == BenchmarkStatus.COMPLETED
    assert outcome.response.fixture is False
    assert outcome.response.benchmark_plan_sha256 is None
    assert "samples" not in outcome.response.payload
    assert "ranking" not in outcome.response.payload
    assert "rankings" not in outcome.response.payload

    prepared = PreparedPlan.model_validate(outcome.response.payload)
    assert prepared.benchmark_plan_sha256 == compute_request_sha256(
        prepared.plan.model_dump(mode="json")
    )
    assert prepared.plan.target_set_sha256 == req.target_set_sha256
    assert prepared.plan.workload_ids == ["public:main"]
    assert len(prepared.plan.block_ids) == 6
    validate_response("benchmarks", req, outcome.response)


def test_run_rejects_missing_baseline_binary_swap_modified_plan_and_missing_blocks(
    tmp_path: Path,
) -> None:
    source, targets = make_baseline_and_candidates(
        tmp_path,
        baseline_code="print('{\"value\": 1}')\n",
        candidates={"cand-a": "print('{\"value\": 1, \"native_calls\": 1}')\n"},
    )
    spec = BenchmarkSpec(
        phase="public",
        workloads=[WorkloadSpec(workload_id="public:w1", phase="public")],
        num_blocks=4,
        min_blocks=4,
        warmup_runs=0,
        timing_source="execution_result",
    )
    prep_req = build_prepare_request(
        request_id="prep-1",
        job_id="job-integrity",
        requested_scope="kernel",
        source_manifest=source,
        semantic_contract=make_semantic_contract(),
        comparison_targets=targets,
    )
    prep_out = prepare_benchmark_request(prep_req, tmp_path, spec=spec)
    run_req = build_run_request(
        request_id="run-1",
        prepare_request=prep_req,
        prepare_response=prep_out.response,
    )

    # 1. Tampered plan (changed block_ids without re-hashing) -> IntegrityError
    bad_plan = deepcopy(run_req.model_dump(mode="json"))
    bad_plan["payload"]["plan"]["block_ids"].append("block-99")
    bad_plan["request_sha256"] = compute_request_sha256(bad_plan)
    with pytest.raises(IntegrityError, match="plan"):
        run_benchmark_request(bad_plan, tmp_path, spec=spec)

    # 2. Substituted plan even with recomputed hashes -> rejected against prepared exchange
    rehashed_plan = deepcopy(run_req.model_dump(mode="json"))
    rehashed_plan["payload"]["plan"]["block_ids"].append("block-99")
    rehashed_plan["benchmark_plan_sha256"] = compute_request_sha256(
        rehashed_plan["payload"]["plan"]
    )
    rehashed_plan["request_sha256"] = compute_request_sha256(rehashed_plan)
    with pytest.raises(IntegrityError, match="prepared benchmark plan"):
        run_benchmark_request(
            rehashed_plan,
            tmp_path,
            spec=spec,
            prepared_request=prep_req,
            prepared_response=prep_out.response,
        )

    # 3. Missing required block -> IntegrityError
    with pytest.raises(IntegrityError, match="missing required benchmark blocks"):
        run_benchmark_request(
            run_req,
            tmp_path,
            spec=spec,
            required_block_ids=["block-01", "block-02", "block-03", "block-04", "block-05"],
        )

    # 4. Swapped candidate binary BEFORE run -> IntegrityError
    binary_path = tmp_path / "cand-a" / "native.bin"
    original_binary = binary_path.read_bytes()
    binary_path.write_bytes(b"TAMPERED-BINARY\n")
    with pytest.raises(IntegrityError, match="digest mismatch"):
        run_benchmark_request(run_req, tmp_path, spec=spec)
    binary_path.write_bytes(original_binary)

    # 5. Swapped candidate binary MID-RUN -> caught by post-run verification!
    from fasteranything.contracts.execution_models import ExecutionResult

    def mid_run_handler(req_exec, idx):
        if idx == 1:
            binary_path.write_bytes(b"SWAPPED-DURING-RUN\n")
        return ExecutionResult(
            status="COMPLETED",
            returncode=0,
            elapsed_ms=10.0,
            stdout=json_stdout({"native_calls": 1}),
        )

    with pytest.raises(IntegrityError, match="digest mismatch"):
        run_benchmark_request(
            run_req,
            tmp_path,
            execution=FakeExecutionService(process_handler=mid_run_handler),
            spec=spec,
        )
    binary_path.write_bytes(original_binary)

    # 6. Missing baseline source file -> IntegrityError
    baseline_path = tmp_path / "baseline" / "main.py"
    baseline_path.unlink()
    with pytest.raises(IntegrityError, match="unavailable"):
        run_benchmark_request(run_req, tmp_path, spec=spec)


def test_floor_div_trap_failed_candidate_is_blocked_and_all_fallback_excluded(
    tmp_path: Path,
) -> None:
    """Verify golden 01_floor_div_trap:
    1) A truncated-division candidate that fails sum_half_floor([-3, 2]) cannot enter benchmarks.
    2) An all-fallback candidate (--all-fallback) is executed truthfully but excluded from improvement.
    """
    golden_src = (GOLDEN_FLOOR / "main.py").read_text(encoding="utf-8")
    input_bytes = (GOLDEN_FLOOR / "input.json").read_bytes()
    write_workspace_file(tmp_path, "baseline/input.json", input_bytes)
    base_digest = write_workspace_file(tmp_path, "baseline/main.py", golden_src)
    source = SourceSnapshot(files=[base_digest])

    # Load golden reference to verify the floor-div trap semantics directly.
    spec_mod = importlib.util.spec_from_file_location("floor_ref", tmp_path / "baseline/main.py")
    assert spec_mod and spec_mod.loader
    mod = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(mod)
    assert mod.sum_half_floor([-3, 2]) == -1

    # Candidate 1: buggy C-style truncation int(x / 2) returns 0 != -1 -> correctness_passed=False
    buggy_code = "def sum_half_floor(xs):\n    return sum(int(x / 2) for x in xs)\n"
    buggy_wrapper = write_workspace_file(tmp_path, "cand-trunc/wrapper.py", buggy_code)
    buggy_build = write_workspace_file(tmp_path, "cand-trunc/build.json", "{}\n")
    buggy_bin = write_workspace_file(tmp_path, "cand-trunc/native.bin", b"trunc\n")
    buggy_manifest = SourceSnapshot(files=[buggy_wrapper, buggy_build, buggy_bin])
    buggy_artifact = CandidateArtifact(
        candidate_id="cand-trunc",
        candidate_manifest=buggy_manifest,
        wrapper=buggy_wrapper,
        build=buggy_build,
        binary=buggy_bin,
    )
    with pytest.raises(ValidationError, match="correctness-checked"):
        ComparisonTarget(
            target_id="cand-trunc",
            role="candidate",
            correctness_passed=False,
            snapshot=buggy_manifest,
            artifact=buggy_artifact,
        )

    # Candidate 2: passes correctness via --all-fallback (native_calls=0, fallback_calls=1)
    fallback_wrapper_code = (
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "res = subprocess.run([sys.executable, '-I', 'baseline/main.py', 'baseline/input.json', '--all-fallback'], "
        "check=True, capture_output=True)\n"
        "sys.stdout.buffer.write(res.stdout)\n"
    )
    _, targets = make_baseline_and_candidates(
        tmp_path,
        baseline_code=golden_src,
        candidates={"cand-fallback": fallback_wrapper_code},
    )
    spec = BenchmarkSpec(
        phase="public",
        workloads=[
            WorkloadSpec(
                workload_id="public:floor_div",
                phase="public",
                argv_by_target={
                    "baseline": [
                        "{python}",
                        "-I",
                        "baseline/main.py",
                        "baseline/input.json",
                    ],
                    "cand-fallback": [
                        "{python}",
                        "-I",
                        "baseline/main.py",
                        "baseline/input.json",
                        "--all-fallback",
                    ],
                },
            )
        ],
        num_blocks=4,
        min_blocks=4,
        warmup_runs=0,
        bootstrap_resamples=200,
    )
    prep_req = build_prepare_request(
        request_id="prep-floor",
        job_id="job-floor",
        requested_scope="sum_half_floor",
        source_manifest=source,
        semantic_contract=make_semantic_contract("floor-half"),
        comparison_targets=targets,
    )
    prep_out = execute_benchmark_request(prep_req, tmp_path, spec=spec)
    run_req = build_run_request(
        request_id="run-floor",
        prepare_request=prep_req,
        prepare_response=prep_out.response,
    )
    run_out = execute_benchmark_request(
        run_req, tmp_path, execution=LocalExecutionService(tmp_path), spec=spec
    )
    assert run_out.response.status == BenchmarkStatus.INCONCLUSIVE
    assert run_out.analysis is not None
    report = run_out.analysis.candidate_reports[0]
    assert report.eligible_for_improvement is False
    assert report.meets_threshold is False
    assert report.threshold_relation == "EXCLUDED"
    assert "public:floor_div:all_fallback" in report.exclusion_reasons


def test_whole_project_returns_unsupported_for_prepare_and_run(tmp_path: Path) -> None:
    source, targets = make_baseline_and_candidates(
        tmp_path,
        baseline_code="print(1)\n",
        candidates={"cand-a": "print(1)\n"},
    )
    prep_req = build_prepare_request(
        request_id="prep-wp",
        job_id="job-wp",
        requested_scope="whole_app",
        source_manifest=source,
        semantic_contract=make_semantic_contract(),
        comparison_targets=targets,
        optimization_mode=OptimizationMode.WHOLE_PROJECT,
    )
    prep_out = execute_benchmark_request(prep_req, tmp_path)
    assert prep_out.exit_code == 0
    assert prep_out.response.status == BenchmarkStatus.UNSUPPORTED
    assert prep_out.response.payload == {"operation": "prepare"}

    # Construct a WHOLE_PROJECT run request directly to confirm run also returns UNSUPPORTED.
    plan = {
        "plan_id": "wp-plan",
        "target_set_sha256": prep_req.target_set_sha256,
        "workload_ids": ["public:whole_app"],
        "block_ids": ["block-01", "block-02"],
        "unit": "ns",
    }
    raw_run = prep_req.model_dump(mode="json")
    raw_run["request_id"] = "run-wp"
    raw_run["benchmark_plan_sha256"] = compute_request_sha256(plan)
    raw_run["payload"] = {
        "operation": "run",
        "source_manifest": raw_run["payload"]["source_manifest"],
        "semantic_contract": raw_run["payload"]["semantic_contract"],
        "plan": plan,
    }
    raw_run["request_sha256"] = compute_request_sha256(raw_run)
    run_out = execute_benchmark_request(raw_run, tmp_path)
    assert run_out.exit_code == 0
    assert run_out.response.status == BenchmarkStatus.UNSUPPORTED


def test_public_and_final_confirmation_phases_are_strictly_separated(tmp_path: Path) -> None:
    source, targets = make_baseline_and_candidates(
        tmp_path,
        baseline_code="print('{\"value\": 1}')\n",
        candidates={"cand-a": "print('{\"value\": 1, \"native_calls\": 1}')\n"},
    )
    spec = BenchmarkSpec(
        phase="public",
        workloads=[
            WorkloadSpec(workload_id="public:dev", phase="public"),
            WorkloadSpec(workload_id="final_confirmation:heldout", phase="final_confirmation"),
        ],
        num_blocks=4,
        min_blocks=4,
        warmup_runs=0,
        timing_source="execution_result",
        bootstrap_resamples=200,
    )
    prep_base = build_prepare_request(
        request_id="prep-pub",
        job_id="job-phase",
        requested_scope="kernel",
        source_manifest=source,
        semantic_contract=make_semantic_contract(),
        comparison_targets=targets,
    )
    pub_prep = prepare_benchmark_request(prep_base, tmp_path, spec=spec, phase="public")
    conf_prep = prepare_benchmark_request(
        prep_base, tmp_path, spec=spec, phase="final_confirmation"
    )
    pub_plan = PreparedPlan.model_validate(pub_prep.response.payload)
    conf_plan = PreparedPlan.model_validate(conf_prep.response.payload)
    assert pub_plan.plan.workload_ids == ["public:dev"]
    assert conf_plan.plan.workload_ids == ["final_confirmation:heldout"]
    assert pub_plan.benchmark_plan_sha256 != conf_plan.benchmark_plan_sha256

    from fasteranything.contracts.execution_models import ExecutionResult

    def fast_cand(req_exec, idx):
        is_cand = any("cand-a" in token for token in req_exec.argv)
        return ExecutionResult(
            status="COMPLETED",
            returncode=0,
            elapsed_ms=5.0 if is_cand else 10.0,
            stdout=json_stdout({"native_calls": 1} if is_cand else {}),
        )

    pub_run_req = build_run_request(
        request_id="run-pub", prepare_request=prep_base, prepare_response=pub_prep.response
    )
    conf_run_req = build_run_request(
        request_id="run-conf", prepare_request=prep_base, prepare_response=conf_prep.response
    )
    pub_run = run_benchmark_request(
        pub_run_req, tmp_path, execution=FakeExecutionService(process_handler=fast_cand), spec=spec
    )
    conf_run = run_benchmark_request(
        conf_run_req,
        tmp_path,
        execution=FakeExecutionService(process_handler=fast_cand),
        spec=spec,
    )
    assert pub_run.analysis is not None and conf_run.analysis is not None
    assert pub_run.analysis.phase == "public" and pub_run.analysis.is_final_confirmation is False
    assert (
        conf_run.analysis.phase == "final_confirmation"
        and conf_run.analysis.is_final_confirmation is True
    )
    assert pub_run.analysis.schedule.seed != conf_run.analysis.schedule.seed

    # A plan attempting to mix public and final_confirmation workloads is rejected.
    mixed = deepcopy(pub_run_req.model_dump(mode="json"))
    mixed["payload"]["plan"]["workload_ids"] = ["public:dev", "final_confirmation:heldout"]
    mixed["benchmark_plan_sha256"] = compute_request_sha256(mixed["payload"]["plan"])
    mixed["request_sha256"] = compute_request_sha256(mixed)
    with pytest.raises(IntegrityError, match="mix public and final_confirmation"):
        run_benchmark_request(
            mixed,
            tmp_path,
            execution=FakeExecutionService(process_handler=fast_cand),
            spec=spec,
        )
