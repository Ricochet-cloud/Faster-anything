"""Core two-stage benchmarks engine shared by Python API and CLI."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, perf_counter_ns
from typing import Any, Literal

from pydantic import BaseModel, JsonValue

from fasteranything.contracts import (
    BenchmarkPlan,
    BenchmarkResult,
    BenchmarkSample,
    BenchmarkStatus,
    ExecutionRequest,
    IntegrityError,
    OptimizationMode,
    RequestEnvelope,
    ResponseEnvelope,
    SemanticContract,
    SourceSnapshot,
    WorkerBatchRequest,
    compute_request_sha256,
    load_strict_json,
    validate_request,
    validate_response,
    verify_request_files,
)
from fasteranything.contracts.envelopes import CacheInfo, PreparedPlan, RunInput
from fasteranything.contracts.models import ComparisonTarget, FileDigest
from fasteranything.contracts.transitions import validate_prepare_to_run
from fasteranything.execution import ExecutionService, LocalExecutionService, resolve_workspace_path

from .models import (
    DEFAULT_BLOCK_COUNT,
    DEFAULT_BOOTSTRAP_RESAMPLES,
    DEFAULT_CONFIDENCE_LEVEL,
    DEFAULT_MIN_BLOCKS,
    DEFAULT_THRESHOLD,
    MODULE_ID,
    MODULE_VERSION,
    BenchmarkAnalysis,
    BenchmarkOutcome,
    BenchmarkPhase,
    BenchmarkSpec,
    CandidateComparisonReport,
    CostBreakdown,
    FailedSampleRecord,
    WorkloadSpec,
    WorkloadTelemetry,
)
from .scheduler import derive_schedule_seed, generate_block_schedule
from .stats import compute_median, evaluate_candidate_comparison, rank_candidate_comparisons


class BenchmarkCancelledError(RuntimeError):
    """Raised when overall cancellation prevents completing a protocol response (exit code 4)."""


class BenchmarkTimeoutError(TimeoutError):
    """Raised when overall timeout prevents completing a protocol response (exit code 4)."""


def write_json_atomic(path: Path, data: Any) -> bytes:
    """Atomically write UTF-8 JSON without NaN/Infinity via same-filesystem replace."""
    encoded = (
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".fa-bench-", delete=False) as handle:
        temp_path = Path(handle.name)
        try:
            handle.write(encoded)
            handle.flush()
        except BaseException:
            handle.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
    return encoded


def _model_digest(model: BaseModel) -> str:
    return compute_request_sha256(model.model_dump(mode="json"))


def build_prepare_request(
    *,
    request_id: str,
    job_id: str,
    requested_scope: str,
    source_manifest: SourceSnapshot,
    semantic_contract: SemanticContract,
    comparison_targets: Sequence[ComparisonTarget],
    optimization_mode: OptimizationMode = OptimizationMode.HYBRID_FUNCTION,
) -> RequestEnvelope:
    """Build a deterministically signed benchmark prepare RequestEnvelope."""
    ordered_targets = sorted(comparison_targets, key=lambda target: target.target_id)
    target_dicts = [target.model_dump(mode="json") for target in ordered_targets]
    payload: dict[str, JsonValue] = {
        "operation": "prepare",
        "source_manifest": source_manifest.model_dump(mode="json"),
        "semantic_contract": semantic_contract.model_dump(mode="json"),
    }
    raw: dict[str, Any] = {
        "protocol_version": "0.1.0",
        "request_id": request_id,
        "job_id": job_id,
        "optimization_mode": optimization_mode.value,
        "requested_scope": requested_scope,
        "candidate_id": None,
        "comparison_targets": target_dicts,
        "target_set_sha256": compute_request_sha256(target_dicts),
        "source_manifest_sha256": _model_digest(source_manifest),
        "semantic_contract_sha256": _model_digest(semantic_contract),
        "test_plan_sha256": None,
        "benchmark_plan_sha256": None,
        "payload": payload,
    }
    raw["request_sha256"] = compute_request_sha256(raw)
    return validate_request(MODULE_ID, raw)


def build_run_request(
    *,
    request_id: str,
    prepare_request: RequestEnvelope,
    prepare_response: ResponseEnvelope,
) -> RequestEnvelope:
    """Build a deterministically signed benchmark run RequestEnvelope from a prepare exchange."""
    if prepare_request.payload.get("operation") != "prepare":
        raise ValueError("prepare_request must have operation='prepare'")
    if prepare_response.status != BenchmarkStatus.COMPLETED:
        raise ValueError("prepare_response must be COMPLETED before building a run request")
    prepared = PreparedPlan.model_validate(prepare_response.payload)
    payload: dict[str, JsonValue] = {
        "operation": "run",
        "source_manifest": prepare_request.payload["source_manifest"],
        "semantic_contract": prepare_request.payload["semantic_contract"],
        "plan": prepared.plan.model_dump(mode="json"),
    }
    raw = prepare_request.model_dump(mode="json")
    raw.update(
        request_id=request_id,
        benchmark_plan_sha256=prepared.benchmark_plan_sha256,
        payload=payload,
    )
    raw["request_sha256"] = compute_request_sha256(raw)
    return validate_request(MODULE_ID, raw)


def _baseline_entrypoint(source_manifest: SourceSnapshot) -> str:
    for entry in source_manifest.files:
        if entry.path.endswith(".py"):
            return entry.path
    return source_manifest.files[0].path


def _target_script_path(target: ComparisonTarget, source_manifest: SourceSnapshot) -> str:
    if target.role == "baseline":
        return _baseline_entrypoint(source_manifest)
    assert target.artifact is not None
    return target.artifact.wrapper.path


def _load_workspace_spec(workspace: Path, spec_path: str | None) -> BenchmarkSpec | None:
    candidates = [spec_path] if spec_path is not None else [
        "benchmark_spec.json",
        ".fasteranything/benchmark_spec.json",
    ]
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            resolved = resolve_workspace_path(workspace, candidate)
        except (ValueError, RuntimeError) as exc:
            raise IntegrityError("benchmark spec path outside workspace") from exc
        if resolved.is_file():
            raw = load_strict_json(resolved.read_bytes())
            return BenchmarkSpec.model_validate(raw)
        if spec_path is not None:
            raise IntegrityError(f"benchmark spec file not found: {spec_path}")
    return None


def _discover_default_spec(
    req: RequestEnvelope,
    workspace: Path,
    *,
    phase: BenchmarkPhase = "public",
    num_blocks: int = DEFAULT_BLOCK_COUNT,
    min_blocks: int = DEFAULT_MIN_BLOCKS,
    plan_workload_ids: Sequence[str] | None = None,
) -> BenchmarkSpec:
    source_manifest = SourceSnapshot.model_validate(req.payload["source_manifest"])
    entrypoint = _baseline_entrypoint(source_manifest)
    entry_dir = (workspace / entrypoint).parent

    workloads: list[WorkloadSpec] = []
    if plan_workload_ids:
        for wid in plan_workload_ids:
            wid_phase: BenchmarkPhase = (
                "final_confirmation" if wid.startswith("final_confirmation:") else phase
            )
            input_file = "confirmation.json" if wid_phase == "final_confirmation" else "input.json"
            candidate_input = entry_dir / input_file
            argv_template = [sys.executable, "-I", "{script}"]
            if candidate_input.is_file():
                argv_template.append(candidate_input.relative_to(workspace).as_posix())
            workloads.append(
                WorkloadSpec(
                    workload_id=wid,
                    phase=wid_phase,
                    argv_template=argv_template,
                    require_native_call=True,
                )
            )
    else:
        input_name = "confirmation.json" if phase == "final_confirmation" else "input.json"
        candidate_input = entry_dir / input_name
        argv_template = [sys.executable, "-I", "{script}"]
        if candidate_input.is_file():
            argv_template.append(candidate_input.relative_to(workspace).as_posix())
        wid = f"{phase}:{req.requested_scope}"
        workloads.append(
            WorkloadSpec(
                workload_id=wid,
                phase=phase,
                argv_template=argv_template,
                require_native_call=True,
            )
        )

    effective_min = min(min_blocks, num_blocks)
    return BenchmarkSpec(
        phase=phase,
        workloads=workloads,
        num_blocks=num_blocks,
        min_blocks=effective_min,
        threshold=DEFAULT_THRESHOLD,
        confidence_level=DEFAULT_CONFIDENCE_LEVEL,
        bootstrap_resamples=DEFAULT_BOOTSTRAP_RESAMPLES,
    )


def _resolve_argv(
    workload: WorkloadSpec,
    target: ComparisonTarget,
    source_manifest: SourceSnapshot,
) -> list[str]:
    script = _target_script_path(target, source_manifest)
    if target.target_id in workload.argv_by_target:
        raw_argv = workload.argv_by_target[target.target_id]
    elif workload.argv_template is not None:
        raw_argv = workload.argv_template
    else:
        raw_argv = [sys.executable, "-I", "{script}"]

    wrapper = target.artifact.wrapper.path if target.artifact is not None else script
    baseline_entry = _baseline_entrypoint(source_manifest)
    mapping = {
        "{python}": sys.executable,
        "{script}": script,
        "{entrypoint}": baseline_entry,
        "{wrapper}": wrapper,
        "{target_id}": target.target_id,
    }
    resolved: list[str] = []
    for token in raw_argv:
        replaced = token
        for key, value in mapping.items():
            replaced = replaced.replace(key, value)
        resolved.append(replaced)
    return resolved


def _parse_telemetry_from_stdout(stdout: bytes) -> dict[str, Any]:
    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for candidate in (text, lines[-1]):
        if candidate.startswith("{") and candidate.endswith("}"):
            try:
                parsed = load_strict_json(candidate)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return {}


def _evaluate_telemetry(
    target: ComparisonTarget,
    workload: WorkloadSpec,
    observations: Sequence[Mapping[str, Any]],
    *,
    require_native_call: bool,
) -> WorkloadTelemetry:
    if target.role == "baseline":
        return WorkloadTelemetry(
            target_id=target.target_id,
            workload_id=workload.workload_id,
            invoked=True,
            all_fallback=False,
            eligible_for_improvement=True,
            exclusion_reason=None,
        )

    static_telemetry = workload.telemetry_by_target.get(target.target_id, {})
    merged_obs: list[Mapping[str, Any]] = [
        {**static_telemetry, **obs} for obs in observations
    ] if observations else ([static_telemetry] if static_telemetry else [])

    native_total: int | None = None
    fallback_total: int | None = None
    saw_all_fallback = False
    saw_not_invoked = False

    for obs in merged_obs:
        if obs.get("all_fallback") is True:
            saw_all_fallback = True
        if obs.get("invoked") is False or obs.get("target_invoked") is False:
            saw_not_invoked = True
        fn_calls = obs.get("function_calls")
        if isinstance(fn_calls, int) and not isinstance(fn_calls, bool) and fn_calls == 0:
            saw_not_invoked = True

        n_calls = obs.get("native_calls")
        if isinstance(n_calls, int) and not isinstance(n_calls, bool):
            native_total = (native_total or 0) + n_calls
        f_calls = obs.get("fallback_calls")
        if isinstance(f_calls, int) and not isinstance(f_calls, bool):
            fallback_total = (fallback_total or 0) + f_calls

    if native_total == 0 and fallback_total == 0:
        saw_not_invoked = True
    elif native_total == 0 and (
        (fallback_total is not None and fallback_total > 0) or require_native_call
    ):
        saw_all_fallback = True

    if saw_not_invoked:
        return WorkloadTelemetry(
            target_id=target.target_id,
            workload_id=workload.workload_id,
            native_calls=native_total,
            fallback_calls=fallback_total,
            all_fallback=False,
            invoked=False,
            eligible_for_improvement=False,
            exclusion_reason="not_invoked",
        )
    if saw_all_fallback:
        return WorkloadTelemetry(
            target_id=target.target_id,
            workload_id=workload.workload_id,
            native_calls=native_total,
            fallback_calls=fallback_total,
            all_fallback=True,
            invoked=True,
            eligible_for_improvement=False,
            exclusion_reason="all_fallback",
        )
    return WorkloadTelemetry(
        target_id=target.target_id,
        workload_id=workload.workload_id,
        native_calls=native_total,
        fallback_calls=fallback_total,
        all_fallback=False,
        invoked=True,
        eligible_for_improvement=True,
        exclusion_reason=None,
    )


def _envelope_base(
    req: RequestEnvelope,
    *,
    status: BenchmarkStatus,
    payload: dict[str, JsonValue],
    diagnostics: list[str],
    artifacts: list[FileDigest],
    elapsed_ms: float,
) -> ResponseEnvelope:
    base = {field: getattr(req, field) for field in (
        "protocol_version",
        "request_id",
        "job_id",
        "optimization_mode",
        "requested_scope",
        "candidate_id",
        "comparison_targets",
        "target_set_sha256",
        "source_manifest_sha256",
        "semantic_contract_sha256",
        "test_plan_sha256",
        "benchmark_plan_sha256",
        "request_sha256",
    )}
    reply = ResponseEnvelope(
        **base,
        module_id=MODULE_ID,
        module_version=MODULE_VERSION,
        status=status,
        diagnostics=diagnostics,
        artifacts=artifacts,
        elapsed_ms=max(0.0, float(elapsed_ms)),
        fixture=False,
        cache_info=CacheInfo(reused=False, original_evidence=[], original_run_at=None),
        payload=payload,
    )
    return validate_response(MODULE_ID, req, reply)


def _write_artifact_digest(workspace: Path, artifact_path: Path, data: Any) -> FileDigest:
    resolved_root = workspace.resolve(strict=True)
    rel = artifact_path.resolve().relative_to(resolved_root).as_posix()
    resolved = resolve_workspace_path(resolved_root, rel)
    encoded = write_json_atomic(resolved, data)
    digest = hashlib.sha256(encoded).hexdigest()
    return FileDigest(path=rel, sha256=digest)


def prepare_benchmark_request(
    request: RequestEnvelope | Mapping[str, Any],
    workspace: Path,
    *,
    spec: BenchmarkSpec | None = None,
    spec_path: str | None = None,
    phase: BenchmarkPhase | None = None,
    artifact_path: Path | None = None,
) -> BenchmarkOutcome:
    """Execute benchmark ``operation='prepare'`` and return a fixed plan with canonical hash."""
    started = monotonic()
    req = validate_request(MODULE_ID, request)
    if req.payload.get("operation") != "prepare":
        raise ValueError("prepare_benchmark_request requires operation='prepare'")

    verify_request_files(workspace, req)

    if req.optimization_mode == OptimizationMode.WHOLE_PROJECT:
        reply = _envelope_base(
            req,
            status=BenchmarkStatus.UNSUPPORTED,
            payload={"operation": "prepare"},
            diagnostics=["WHOLE_PROJECT optimization mode is UNSUPPORTED in v0.1.0"],
            artifacts=[],
            elapsed_ms=(monotonic() - started) * 1000.0,
        )
        return BenchmarkOutcome(response=reply, exit_code=0)

    resolved_spec = spec or _load_workspace_spec(workspace, spec_path)
    effective_phase: BenchmarkPhase = phase or (resolved_spec.phase if resolved_spec else "public")
    if resolved_spec is None:
        resolved_spec = _discover_default_spec(req, workspace, phase=effective_phase)

    phase_workloads = [w for w in resolved_spec.workloads if w.phase == effective_phase]
    if not phase_workloads:
        reply = _envelope_base(
            req,
            status=BenchmarkStatus.ERROR,
            payload={"operation": "prepare"},
            diagnostics=[f"no workloads configured for benchmark phase '{effective_phase}'"],
            artifacts=[],
            elapsed_ms=(monotonic() - started) * 1000.0,
        )
        return BenchmarkOutcome(response=reply, exit_code=0)

    assert req.target_set_sha256 is not None
    assert req.comparison_targets is not None
    plan = BenchmarkPlan(
        plan_id=f"plan-{req.job_id}-{effective_phase}-{req.target_set_sha256[:12]}",
        target_set_sha256=req.target_set_sha256,
        workload_ids=[w.workload_id for w in phase_workloads],
        block_ids=[f"block-{idx:02d}" for idx in range(1, resolved_spec.num_blocks + 1)],
        unit="ns",
    )
    plan_sha256 = _model_digest(plan)
    schedule_seed = (
        resolved_spec.seed
        if resolved_spec.seed is not None
        else derive_schedule_seed(plan_sha256, req.target_set_sha256)
    )
    schedule = generate_block_schedule(
        [t.target_id for t in req.comparison_targets],
        plan.block_ids,
        seed=schedule_seed,
    )

    artifacts: list[FileDigest] = []
    if artifact_path is not None:
        metadata = {
            "operation": "prepare",
            "phase": effective_phase,
            "benchmark_plan_sha256": plan_sha256,
            "target_set_sha256": req.target_set_sha256,
            "threshold": resolved_spec.threshold,
            "confidence_level": resolved_spec.confidence_level,
            "min_blocks": resolved_spec.min_blocks,
            "warmup_runs": resolved_spec.warmup_runs,
            "tie_break_rule": resolved_spec.tie_break_rule,
            "workload_weights": {w.workload_id: w.weight for w in phase_workloads},
            "schedule": schedule.model_dump(mode="json"),
        }
        artifacts.append(_write_artifact_digest(workspace, artifact_path, metadata))

    prepared = PreparedPlan(
        operation="prepare",
        plan=plan,
        benchmark_plan_sha256=plan_sha256,
    )
    reply = _envelope_base(
        req,
        status=BenchmarkStatus.COMPLETED,
        payload=prepared.model_dump(mode="json"),
        diagnostics=[],
        artifacts=artifacts,
        elapsed_ms=(monotonic() - started) * 1000.0,
    )
    return BenchmarkOutcome(response=reply, schedule=schedule, exit_code=0)


def _check_overall_budget(
    deadline: float | None,
    cancel_check: Callable[[], bool] | None,
) -> None:
    if cancel_check is not None and cancel_check():
        raise BenchmarkCancelledError("benchmark cancelled before response completion")
    if deadline is not None and monotonic() >= deadline:
        raise BenchmarkTimeoutError("benchmark overall timeout exceeded")


def run_benchmark_request(
    request: RequestEnvelope | Mapping[str, Any],
    workspace: Path,
    execution: ExecutionService | None = None,
    *,
    spec: BenchmarkSpec | None = None,
    spec_path: str | None = None,
    prepared_request: RequestEnvelope | Mapping[str, Any] | None = None,
    prepared_response: ResponseEnvelope | Mapping[str, Any] | None = None,
    required_block_ids: Sequence[str] | None = None,
    artifact_path: Path | None = None,
    cancel_token: str | None = None,
    cancel_check: Callable[[], bool] | None = None,
    overall_timeout_ms: int | None = None,
    clock_ns: Callable[[], int] = perf_counter_ns,
) -> BenchmarkOutcome:
    """Execute benchmark ``operation='run'`` with exclusive slot and balanced block pairing."""
    started = monotonic()
    req = validate_request(MODULE_ID, request)
    if req.payload.get("operation") != "run":
        raise ValueError("run_benchmark_request requires operation='run'")

    if prepared_request is not None or prepared_response is not None:
        if prepared_request is None or prepared_response is None:
            raise ValueError("both prepared_request and prepared_response must be provided together")
        req = validate_prepare_to_run(prepared_request, prepared_response, req)

    run_input = RunInput.model_validate(req.payload)
    plan = run_input.plan
    if required_block_ids is not None:
        missing_blocks = [b for b in required_block_ids if b not in set(plan.block_ids)]
        if missing_blocks:
            raise IntegrityError(f"missing required benchmark blocks: {', '.join(missing_blocks)}")

    verify_request_files(workspace, req)

    if req.optimization_mode == OptimizationMode.WHOLE_PROJECT:
        reply = _envelope_base(
            req,
            status=BenchmarkStatus.UNSUPPORTED,
            payload={"operation": "run"},
            diagnostics=["WHOLE_PROJECT optimization mode is UNSUPPORTED in v0.1.0"],
            artifacts=[],
            elapsed_ms=(monotonic() - started) * 1000.0,
        )
        return BenchmarkOutcome(response=reply, exit_code=0)

    resolved_spec = spec or _load_workspace_spec(workspace, spec_path)
    if resolved_spec is None:
        inferred_phase: BenchmarkPhase = (
            "final_confirmation"
            if "final_confirmation" in plan.plan_id
            or any(wid.startswith("final_confirmation:") for wid in plan.workload_ids)
            else "public"
        )
        resolved_spec = _discover_default_spec(
            req,
            workspace,
            phase=inferred_phase,
            num_blocks=len(plan.block_ids),
            min_blocks=DEFAULT_MIN_BLOCKS,
            plan_workload_ids=plan.workload_ids,
        )

    workload_map = {w.workload_id: w for w in resolved_spec.workloads}
    scheduled_workloads: list[WorkloadSpec] = []
    for wid in plan.workload_ids:
        if wid not in workload_map:
            raise IntegrityError(f"scheduled workload '{wid}' not found in benchmark specification")
        scheduled_workloads.append(workload_map[wid])

    phases_in_plan = {w.phase for w in scheduled_workloads}
    if len(phases_in_plan) != 1:
        raise IntegrityError("benchmark plan cannot mix public and final_confirmation workloads")
    plan_phase: BenchmarkPhase = next(iter(phases_in_plan))

    assert req.comparison_targets is not None
    assert req.target_set_sha256 is not None
    assert req.benchmark_plan_sha256 is not None

    targets = list(req.comparison_targets)
    targets_by_id = {t.target_id: t for t in targets}
    target_digests = {t.target_id: _model_digest(t) for t in targets}
    baseline = next(t for t in targets if t.role == "baseline")
    candidates = [t for t in targets if t.role == "candidate"]

    schedule_seed = (
        resolved_spec.seed
        if resolved_spec.seed is not None
        else derive_schedule_seed(req.benchmark_plan_sha256, req.target_set_sha256)
    )
    bootstrap_seed = (
        resolved_spec.seed + 1
        if resolved_spec.seed is not None
        else derive_schedule_seed(
            req.benchmark_plan_sha256,
            req.target_set_sha256,
            salt="fasteranything-bootstrap-v1",
        )
    )
    schedule = generate_block_schedule(
        [t.target_id for t in targets],
        plan.block_ids,
        seed=schedule_seed,
    )

    budget_ms = overall_timeout_ms or resolved_spec.overall_timeout_ms
    deadline = (started + budget_ms / 1000.0) if budget_ms is not None else None
    exec_service: ExecutionService = execution or LocalExecutionService(workspace)

    samples: list[BenchmarkSample] = []
    function_samples: list[BenchmarkSample] = []
    failed_samples: list[FailedSampleRecord] = []
    diagnostics: list[str] = []
    telemetry_observations: dict[tuple[str, str], list[dict[str, Any]]] = {
        (t.target_id, w.workload_id): [] for t in targets for w in scheduled_workloads
    }
    cold_init_ns: dict[str, int] = {}
    import_init_ns: dict[str, int] = {}

    e2e_by_target_workload_block: dict[tuple[str, str, str], int] = {}
    fn_by_target_workload_block: dict[tuple[str, str, str], int] = {}

    cancelled_mid_run = False

    def measure_e2e(
        target: ComparisonTarget,
        workload: WorkloadSpec,
        block_id: str,
        *,
        is_warmup: bool,
    ) -> int | None:
        _check_overall_budget(deadline, cancel_check)
        argv = _resolve_argv(workload, target, run_input.source_manifest)
        exec_req = ExecutionRequest(
            argv=argv,
            cwd=workload.cwd,
            timeout_ms=workload.timeout_ms,
            cancel_token=cancel_token,
            env=workload.env,
        )
        t0 = clock_ns()
        res = exec_service.run_process(exec_req)
        measured_ns = clock_ns() - t0
        _check_overall_budget(deadline, cancel_check)
        if resolved_spec.timing_source == "execution_result":
            elapsed_ns = max(1, int(round(res.elapsed_ms * 1_000_000.0)))
        else:
            elapsed_ns = max(1, int(measured_ns))

        if res.status == "CANCELLED":
            failed_samples.append(
                FailedSampleRecord(
                    target_id=target.target_id,
                    workload_id=workload.workload_id,
                    block_id=block_id,
                    boundary="end_to_end",
                    status="CANCELLED",
                    returncode=res.returncode,
                    diagnostic=res.diagnostic or "end-to-end process cancelled",
                )
            )
            diagnostics.append(
                f"cancelled:{target.target_id}:{workload.workload_id}:{block_id}"
            )
            return None
        if res.status == "TIMEOUT":
            failed_samples.append(
                FailedSampleRecord(
                    target_id=target.target_id,
                    workload_id=workload.workload_id,
                    block_id=block_id,
                    boundary="end_to_end",
                    status="TIMEOUT",
                    returncode=res.returncode,
                    diagnostic=res.diagnostic or "end-to-end process timed out",
                )
            )
            diagnostics.append(f"timeout:{target.target_id}:{workload.workload_id}:{block_id}")
            return None
        if res.status != "COMPLETED" or res.returncode != 0:
            fail_status: Literal["CRASHED", "ERROR"] = (
                "CRASHED" if res.status == "COMPLETED" and res.returncode not in (None, 0) else "ERROR"
            )
            stderr_preview = res.stderr.decode("utf-8", errors="replace").strip()[:200]
            diag = res.diagnostic or stderr_preview or f"returncode={res.returncode}"
            failed_samples.append(
                FailedSampleRecord(
                    target_id=target.target_id,
                    workload_id=workload.workload_id,
                    block_id=block_id,
                    boundary="end_to_end",
                    status=fail_status,
                    returncode=res.returncode,
                    diagnostic=diag,
                )
            )
            diagnostics.append(
                f"{fail_status.lower()}:{target.target_id}:{workload.workload_id}:{block_id}:{diag}"
            )
            return None

        if is_warmup:
            cold_init_ns.setdefault(target.target_id, elapsed_ns)
        else:
            parsed = _parse_telemetry_from_stdout(res.stdout)
            if parsed:
                telemetry_observations[(target.target_id, workload.workload_id)].append(parsed)
        return elapsed_ns

    def measure_function_batch(
        target: ComparisonTarget,
        workload: WorkloadSpec,
        block_id: str,
        *,
        is_warmup: bool,
    ) -> int | None:
        batch_spec = workload.function_batch
        if batch_spec is None:
            return None
        _check_overall_budget(deadline, cancel_check)
        module_path = batch_spec.module_paths.get(
            target.target_id,
            _target_script_path(target, run_input.source_manifest),
        )
        fn_name = batch_spec.function or req.requested_scope
        batch_req = WorkerBatchRequest(
            module_path=module_path,
            function=fn_name,
            items=batch_spec.items,
            cwd=batch_spec.cwd,
            timeout_ms=batch_spec.timeout_ms,
            cancel_token=cancel_token,
            env=batch_spec.env,
        )
        batch_res = exec_service.run_worker_batch(batch_req)
        _check_overall_budget(deadline, cancel_check)
        if batch_res.status == "CANCELLED":
            failed_samples.append(
                FailedSampleRecord(
                    target_id=target.target_id,
                    workload_id=workload.workload_id,
                    block_id=block_id,
                    boundary="function_batch",
                    status="CANCELLED",
                    returncode=batch_res.process.returncode,
                    diagnostic=batch_res.process.diagnostic or "worker batch cancelled",
                )
            )
            diagnostics.append(
                f"function_cancelled:{target.target_id}:{workload.workload_id}:{block_id}"
            )
            return None
        if batch_res.status == "TIMEOUT":
            failed_samples.append(
                FailedSampleRecord(
                    target_id=target.target_id,
                    workload_id=workload.workload_id,
                    block_id=block_id,
                    boundary="function_batch",
                    status="TIMEOUT",
                    returncode=batch_res.process.returncode,
                    diagnostic=batch_res.process.diagnostic or "worker batch timed out",
                )
            )
            diagnostics.append(
                f"function_timeout:{target.target_id}:{workload.workload_id}:{block_id}"
            )
            return None
        if batch_res.status != "COMPLETED":
            failed_samples.append(
                FailedSampleRecord(
                    target_id=target.target_id,
                    workload_id=workload.workload_id,
                    block_id=block_id,
                    boundary="function_batch",
                    status="ERROR",
                    returncode=batch_res.process.returncode,
                    diagnostic=batch_res.process.diagnostic or "worker batch error",
                )
            )
            diagnostics.append(
                f"function_error:{target.target_id}:{workload.workload_id}:{block_id}"
            )
            return None

        total_ns = 0
        for idx, item in enumerate(batch_res.items):
            if item.status != "RETURNED" or item.elapsed_ns is None:
                failed_samples.append(
                    FailedSampleRecord(
                        target_id=target.target_id,
                        workload_id=workload.workload_id,
                        block_id=block_id,
                        boundary="function_batch",
                        status=item.status if item.status != "RETURNED" else "ERROR",
                        returncode=batch_res.process.returncode,
                        diagnostic=(
                            f"item[{idx}] status={item.status}"
                            + (f" exc={item.exception_type}" if item.exception_type else "")
                        ),
                    )
                )
                diagnostics.append(
                    f"function_item_failed:{target.target_id}:{workload.workload_id}:{block_id}:{idx}"
                )
                return None
            total_ns += item.elapsed_ns

        proc_ns = int(round(batch_res.process.elapsed_ms * 1_000_000.0))
        if is_warmup:
            import_init_ns.setdefault(target.target_id, max(0, proc_ns - total_ns))
        elif target.target_id not in import_init_ns:
            import_init_ns[target.target_id] = max(0, proc_ns - total_ns)
        return max(1, total_ns)

    with exec_service.acquire_exclusive_benchmark_slot(req.job_id):
        for workload in scheduled_workloads:
            if cancelled_mid_run:
                break
            # Warmup runs are strictly separated from timed steady-state blocks.
            for warmup_idx in range(resolved_spec.warmup_runs):
                if cancelled_mid_run:
                    break
                warmup_id = f"warmup-{warmup_idx + 1}"
                for target in targets:
                    e2e_ns = measure_e2e(target, workload, warmup_id, is_warmup=True)
                    if e2e_ns is None and failed_samples and failed_samples[-1].status == "CANCELLED":
                        cancelled_mid_run = True
                        break
                    if workload.function_batch is not None:
                        fn_ns = measure_function_batch(target, workload, warmup_id, is_warmup=True)
                        if (
                            fn_ns is None
                            and failed_samples
                            and failed_samples[-1].status == "CANCELLED"
                        ):
                            cancelled_mid_run = True
                            break

            for block_id in plan.block_ids:
                if cancelled_mid_run:
                    break
                for target_id in schedule.block_orders[block_id]:
                    target = targets_by_id[target_id]
                    e2e_ns = measure_e2e(target, workload, block_id, is_warmup=False)
                    if e2e_ns is None:
                        if failed_samples and failed_samples[-1].status == "CANCELLED":
                            cancelled_mid_run = True
                            break
                    else:
                        e2e_by_target_workload_block[(target_id, workload.workload_id, block_id)] = (
                            e2e_ns
                        )
                        samples.append(
                            BenchmarkSample(
                                target_id=target_id,
                                target_sha256=target_digests[target_id],
                                benchmark_plan_sha256=req.benchmark_plan_sha256,
                                workload_id=workload.workload_id,
                                block_id=block_id,
                                unit="ns",
                                elapsed=e2e_ns,
                            )
                        )

                    if workload.function_batch is not None:
                        fn_ns = measure_function_batch(target, workload, block_id, is_warmup=False)
                        if fn_ns is None:
                            if failed_samples and failed_samples[-1].status == "CANCELLED":
                                cancelled_mid_run = True
                                break
                        else:
                            fn_by_target_workload_block[
                                (target_id, workload.workload_id, block_id)
                            ] = fn_ns
                            function_samples.append(
                                BenchmarkSample(
                                    target_id=target_id,
                                    target_sha256=target_digests[target_id],
                                    benchmark_plan_sha256=req.benchmark_plan_sha256,
                                    workload_id=workload.workload_id,
                                    block_id=block_id,
                                    unit="ns",
                                    elapsed=fn_ns,
                                )
                            )

    # Re-verify workspace files after measurement to detect mid-run binary/source tampering.
    verify_request_files(workspace, req)

    telemetry_list: list[WorkloadTelemetry] = []
    eligibility_lookup: dict[tuple[str, str], tuple[bool, str | None]] = {}
    for target in targets:
        for workload in scheduled_workloads:
            tel = _evaluate_telemetry(
                target,
                workload,
                telemetry_observations[(target.target_id, workload.workload_id)],
                require_native_call=resolved_spec.require_native_call
                and workload.require_native_call,
            )
            telemetry_list.append(tel)
            eligibility_lookup[(target.target_id, workload.workload_id)] = (
                tel.eligible_for_improvement,
                tel.exclusion_reason,
            )
            if not tel.eligible_for_improvement:
                diagnostics.append(
                    f"excluded:{target.target_id}:{workload.workload_id}:{tel.exclusion_reason}"
                )

    weights_by_workload = {w.workload_id: w.weight for w in scheduled_workloads}
    candidate_reports: list[CandidateComparisonReport] = []
    for cand_idx, candidate in enumerate(candidates):
        paired_e2e: dict[str, tuple[list[int], list[int]]] = {}
        paired_fn: dict[str, tuple[list[int], list[int]]] = {}
        cand_elig: dict[str, tuple[bool, str | None]] = {}
        for workload in scheduled_workloads:
            b_blocks: list[int] = []
            c_blocks: list[int] = []
            for block_id in plan.block_ids:
                b_val = e2e_by_target_workload_block.get(
                    (baseline.target_id, workload.workload_id, block_id)
                )
                c_val = e2e_by_target_workload_block.get(
                    (candidate.target_id, workload.workload_id, block_id)
                )
                if b_val is not None and c_val is not None:
                    b_blocks.append(b_val)
                    c_blocks.append(c_val)
            if b_blocks and c_blocks:
                paired_e2e[workload.workload_id] = (b_blocks, c_blocks)
                cand_elig[workload.workload_id] = eligibility_lookup[
                    (candidate.target_id, workload.workload_id)
                ]

            if workload.function_batch is not None:
                fb_blocks: list[int] = []
                fc_blocks: list[int] = []
                for block_id in plan.block_ids:
                    fb_val = fn_by_target_workload_block.get(
                        (baseline.target_id, workload.workload_id, block_id)
                    )
                    fc_val = fn_by_target_workload_block.get(
                        (candidate.target_id, workload.workload_id, block_id)
                    )
                    if fb_val is not None and fc_val is not None:
                        fb_blocks.append(fb_val)
                        fc_blocks.append(fc_val)
                if fb_blocks and fc_blocks:
                    paired_fn[workload.workload_id] = (fb_blocks, fc_blocks)

        if paired_e2e:
            report = evaluate_candidate_comparison(
                baseline.target_id,
                candidate.target_id,
                paired_e2e,
                weights=weights_by_workload,
                eligibility_by_workload=cand_elig,
                function_paired_workloads=paired_fn or None,
                threshold=resolved_spec.threshold,
                confidence_level=resolved_spec.confidence_level,
                resamples=resolved_spec.bootstrap_resamples,
                min_blocks=resolved_spec.min_blocks,
                max_relative_iqr=resolved_spec.max_relative_iqr,
                seed=bootstrap_seed + cand_idx * 1_000,
            )
            candidate_reports.append(report)

    ranked_reports = rank_candidate_comparisons(candidate_reports)
    comparisons = [report.summary for report in ranked_reports]

    cost_breakdowns: list[CostBreakdown] = []
    for target in targets:
        target_e2e = [s.elapsed for s in samples if s.target_id == target.target_id]
        cost_breakdowns.append(
            CostBreakdown(
                target_id=target.target_id,
                steady_state_median_ns=compute_median(target_e2e) if target_e2e else None,
                cold_init_ns=cold_init_ns.get(target.target_id),
                import_init_ns=import_init_ns.get(target.target_id),
                build_cost_ms=resolved_spec.build_cost_ms_by_target.get(target.target_id),
                model_cost_usd=resolved_spec.model_cost_usd_by_target.get(target.target_id),
            )
        )

    analysis = BenchmarkAnalysis(
        job_id=req.job_id,
        request_id=req.request_id,
        phase=plan_phase,
        is_final_confirmation=plan_phase == "final_confirmation",
        benchmark_plan_sha256=req.benchmark_plan_sha256,
        target_set_sha256=req.target_set_sha256,
        baseline_id=baseline.target_id,
        threshold=resolved_spec.threshold,
        confidence_level=resolved_spec.confidence_level,
        bootstrap_resamples=resolved_spec.bootstrap_resamples,
        bootstrap_seed=bootstrap_seed,
        min_blocks_required=resolved_spec.min_blocks,
        tie_break_rule=resolved_spec.tie_break_rule,
        schedule=schedule,
        comparisons=comparisons,
        candidate_reports=ranked_reports,
        function_samples=function_samples,
        telemetry=telemetry_list,
        failed_samples=failed_samples,
        cost_breakdowns=cost_breakdowns,
    )

    expected_e2e_count = len(targets) * len(scheduled_workloads) * len(plan.block_ids)
    has_cancel = any(f.status == "CANCELLED" for f in failed_samples)
    has_error = any(
        f.status in {"CRASHED", "ERROR", "RAISED", "INTERRUPTED", "NOT_RUN"}
        for f in failed_samples
    )
    has_timeout = any(f.status == "TIMEOUT" for f in failed_samples)

    if has_cancel:
        status = BenchmarkStatus.CANCELLED
    elif has_error:
        status = BenchmarkStatus.ERROR
    elif has_timeout or len(samples) != expected_e2e_count:
        status = BenchmarkStatus.INCONCLUSIVE
        if len(samples) != expected_e2e_count:
            diagnostics.append(
                f"incomplete_samples:{len(samples)}/{expected_e2e_count}"
            )
    elif len(plan.block_ids) < resolved_spec.min_blocks:
        status = BenchmarkStatus.INCONCLUSIVE
        diagnostics.append(
            f"insufficient_blocks:{len(plan.block_ids)}<{resolved_spec.min_blocks}"
        )
    elif not ranked_reports or all(
        report.verdict_hint == "INCONCLUSIVE" for report in ranked_reports
    ):
        status = BenchmarkStatus.INCONCLUSIVE
        if ranked_reports:
            diagnostics.extend(
                f"inconclusive:{r.summary.candidate_id}:{r.threshold_relation}"
                for r in ranked_reports
            )
    else:
        status = BenchmarkStatus.COMPLETED

    artifacts: list[FileDigest] = []
    if artifact_path is not None:
        artifacts.append(
            _write_artifact_digest(workspace, artifact_path, analysis.model_dump(mode="json"))
        )

    result_payload = BenchmarkResult(operation="run", samples=samples).model_dump(mode="json")
    reply = _envelope_base(
        req,
        status=status,
        payload=result_payload,
        diagnostics=diagnostics,
        artifacts=artifacts,
        elapsed_ms=(monotonic() - started) * 1000.0,
    )
    return BenchmarkOutcome(response=reply, analysis=analysis, schedule=schedule, exit_code=0)


def execute_benchmark_request(
    request_data: RequestEnvelope | Mapping[str, Any],
    workspace: Path,
    *,
    execution: ExecutionService | None = None,
    spec: BenchmarkSpec | None = None,
    spec_path: str | None = None,
    phase: BenchmarkPhase | None = None,
    prepared_request: RequestEnvelope | Mapping[str, Any] | None = None,
    prepared_response: ResponseEnvelope | Mapping[str, Any] | None = None,
    required_block_ids: Sequence[str] | None = None,
    artifact_path: Path | None = None,
    cancel_token: str | None = None,
    cancel_check: Callable[[], bool] | None = None,
    overall_timeout_ms: int | None = None,
    clock_ns: Callable[[], int] = perf_counter_ns,
) -> BenchmarkOutcome:
    """Single canonical entry point called by both Python API and module CLI."""
    req = validate_request(MODULE_ID, request_data)
    operation = req.payload.get("operation")
    if operation == "prepare":
        return prepare_benchmark_request(
            req,
            workspace,
            spec=spec,
            spec_path=spec_path,
            phase=phase,
            artifact_path=artifact_path,
        )
    if operation == "run":
        return run_benchmark_request(
            req,
            workspace,
            execution=execution,
            spec=spec,
            spec_path=spec_path,
            prepared_request=prepared_request,
            prepared_response=prepared_response,
            required_block_ids=required_block_ids,
            artifact_path=artifact_path,
            cancel_token=cancel_token,
            cancel_check=cancel_check,
            overall_timeout_ms=overall_timeout_ms,
            clock_ns=clock_ns,
        )
    raise ValueError(f"unsupported benchmark operation: {operation!r}")
