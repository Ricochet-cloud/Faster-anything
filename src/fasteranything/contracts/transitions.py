"""Bind a new module request to the previously validated protocol exchange."""

from typing import cast

from .canonical import IntegrityError
from .envelopes import (
    PreparedPlan, PreparedTestPlan, RequestEnvelope, validate_request, validate_response,
)
from .models import BenchmarkStatus, CheckStatus, StaticAnalysisResult


def _require_same_context(previous: RequestEnvelope, following: RequestEnvelope) -> None:
    for field in (
        "job_id", "optimization_mode", "requested_scope", "source_manifest_sha256",
        "semantic_contract_sha256", "candidate_id", "target_set_sha256",
    ):
        if getattr(previous, field) != getattr(following, field):
            raise IntegrityError(f"changed context between module calls: {field}")


def validate_static_to_dynamic(
    static_request: object, static_response: object, dynamic_request: object,
    *, allow_fixture: bool = False,
) -> RequestEnvelope:
    """Return the bound dynamic request after checking artifact and delegated obligations."""
    previous = validate_request("static", static_request)
    response = validate_response("static", previous, static_response)
    if response.fixture and not allow_fixture:
        raise ValueError("static fixture cannot authorize a live dynamic request")
    if response.status not in {CheckStatus.PASS, CheckStatus.INDETERMINATE}:
        raise ValueError("static checks cannot authorize dynamic execution")
    result = StaticAnalysisResult.model_validate(response.payload)
    if (not result.required_checks_complete or result.blocking_diagnostics
            or (response.status == CheckStatus.INDETERMINATE and not result.obligations)):
        raise ValueError("static checks are blocked, incomplete or lack delegated obligations")

    following = validate_request("dynamic", dynamic_request)
    _require_same_context(previous, following)
    if previous.payload["artifact"] != following.payload["artifact"]:
        raise IntegrityError("changed candidate artifact between static and dynamic")
    delegated = cast(list[str], following.payload["obligation_ids"])
    if set(delegated) != {item.obligation_id for item in result.obligations}:
        raise IntegrityError("changed delegated obligations between static and dynamic")
    return following


def validate_prepare_to_run(
    prepare_request: object, prepare_response: object, run_request: object,
    *, allow_fixture: bool = False,
) -> RequestEnvelope:
    """Return the run request only if it uses the previously prepared plan and targets."""
    previous = validate_request("benchmarks", prepare_request)
    response = validate_response("benchmarks", previous, prepare_response)
    if response.fixture and not allow_fixture:
        raise ValueError("prepared fixture cannot authorize a live benchmark run")
    if previous.payload["operation"] != "prepare" or response.status != BenchmarkStatus.COMPLETED:
        raise ValueError("benchmark run requires a completed prepare")
    prepared = PreparedPlan.model_validate(response.payload)

    following = validate_request("benchmarks", run_request)
    _require_same_context(previous, following)
    if following.payload["operation"] != "run":
        raise ValueError("expected a benchmark run")
    if following.benchmark_plan_sha256 != prepared.benchmark_plan_sha256:
        raise IntegrityError("run must use the previously prepared benchmark plan")
    return following


def validate_dynamic_prepare_to_run(
    prepare_request: object, prepare_response: object, run_request: object,
    *, allow_fixture: bool = False,
) -> RequestEnvelope:
    """Check a module-generated scenario plan before launching its dynamic run."""
    previous = validate_request("dynamic", prepare_request)
    response = validate_response("dynamic", previous, prepare_response)
    if response.fixture and not allow_fixture:
        raise ValueError("prepared fixture cannot authorize a live dynamic run")
    if (previous.payload.get("operation") != "prepare"
            or response.status != CheckStatus.INDETERMINATE):
        raise ValueError("dynamic run requires a prepared test plan")
    prepared = PreparedTestPlan.model_validate(response.payload)
    following = validate_request("dynamic", run_request)
    _require_same_context(previous, following)
    if following.payload.get("operation", "run") != "run":
        raise ValueError("expected a dynamic run")
    if following.test_plan_sha256 != prepared.test_plan_sha256:
        raise IntegrityError("run must use the previously prepared test plan")
    for field in ("phase", "artifact"):
        if following.payload[field] != previous.payload[field]:
            raise IntegrityError(f"changed dynamic preparation context: {field}")
    previous_ids = cast(list[str], previous.payload["obligation_ids"])
    following_ids = cast(list[str], following.payload["obligation_ids"])
    if set(following_ids) != set(previous_ids):
        raise IntegrityError("changed dynamic preparation obligations")
    return following
