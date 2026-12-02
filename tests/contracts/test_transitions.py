"""Use the handoff corpus as two pre-approved, independent module conversations."""

from pathlib import Path

import pytest

from fasteranything.contracts.canonical import (
    IntegrityError,
    compute_request_sha256,
    load_strict_json,
)
from fasteranything.contracts.envelopes import validate_request, validate_response


CORPUS = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"


def document(name):
    return load_strict_json((CORPUS / f"{name}.json").read_bytes())


def sign(request):
    request["request_sha256"] = compute_request_sha256(request)
    return request


def test_pass_requires_each_planned_scenario():
    request = document("dynamic.request")
    request["payload"]["test_plan"]["scenarios"].append("another-required-case")
    request["test_plan_sha256"] = compute_request_sha256(request["payload"]["test_plan"])
    req = validate_request("dynamic", sign(request))
    response = document("dynamic.response")
    response.update(test_plan_sha256=req.test_plan_sha256, request_sha256=req.request_sha256)
    with pytest.raises(ValueError, match="scenario"):
        validate_response("dynamic", req, response)


def test_pass_rejects_reporting_one_scenario_twice():
    req = validate_request("dynamic", document("dynamic.request"))
    response = document("dynamic.response")
    passed = response["payload"]["passed_scenario_ids"]
    passed.append(passed[0])
    with pytest.raises(ValueError, match="scenario"):
        validate_response("dynamic", req, response)


@pytest.mark.parametrize("status", ["INCONCLUSIVE", "UNSUPPORTED", "ERROR", "CANCELLED"])
def test_unsuccessful_prepare_cannot_report_measurements(status):
    req = validate_request("benchmarks", document("prepare.request"))
    response = document("prepare.response")
    response.update(status=status, payload={"operation": "prepare"})
    assert validate_response("benchmarks", req, response).status == status
    for field in ("samples", "ranking"):
        response["payload"] = {"operation": "prepare", field: ["unexpected"]}
        with pytest.raises(ValueError):
            validate_response("benchmarks", req, response)


def test_partial_run_binds_each_existing_sample_to_its_plan():
    req = validate_request("benchmarks", document("run.request"))
    response = document("run.response")
    response["status"] = "INCONCLUSIVE"
    samples = response["payload"]["samples"][:1]
    response["payload"]["samples"] = samples
    assert validate_response("benchmarks", req, response).status == "INCONCLUSIVE"
    samples[0]["block_id"] = "unscheduled"
    with pytest.raises(IntegrityError):
        validate_response("benchmarks", req, response)


@pytest.mark.parametrize("operation", ["prepare", "run"])
def test_noncompleted_benchmark_may_explain_missing_data(operation):
    req = validate_request("benchmarks", document(f"{operation}.request"))
    response = document(f"{operation}.response")
    response.update(status="INCONCLUSIVE", payload={"operation": operation, "reason": "no data"})
    assert validate_response("benchmarks", req, response).payload["reason"] == "no data"


def test_run_must_preserve_prepared_plan_even_when_new_hashes_agree():
    from fasteranything.contracts.transitions import validate_prepare_to_run

    prepare = document("prepare.request")
    response = document("prepare.response")
    run = document("run.request")
    with pytest.raises(ValueError, match="fixture"):
        validate_prepare_to_run(prepare, response, run)
    assert validate_prepare_to_run(prepare, response, run, allow_fixture=True).request_id
    plan = run["payload"]["plan"]
    plan["block_ids"].append("extra-block")
    run["benchmark_plan_sha256"] = compute_request_sha256(plan)
    sign(run)
    validate_request("benchmarks", run)
    with pytest.raises(IntegrityError):
        validate_prepare_to_run(prepare, response, run, allow_fixture=True)


@pytest.mark.parametrize("change", ["obligation", "artifact", "job"])
def test_dynamic_is_bound_to_static_evidence(change):
    from fasteranything.contracts.transitions import validate_static_to_dynamic

    static = document("static.request")
    response = document("static.response")
    dynamic = document("dynamic.request")
    with pytest.raises(ValueError, match="fixture"):
        validate_static_to_dynamic(static, response, dynamic)
    assert validate_static_to_dynamic(static, response, dynamic, allow_fixture=True).candidate_id
    if change == "obligation":
        dynamic["payload"]["obligation_ids"] = []
    elif change == "artifact":
        dynamic["payload"]["artifact"]["wrapper"]["sha256"] = "0" * 64
    else:
        dynamic["job_id"] += "-different"
    sign(dynamic)
    validate_request("dynamic", dynamic)
    with pytest.raises(IntegrityError):
        validate_static_to_dynamic(static, response, dynamic, allow_fixture=True)


def test_indeterminate_static_can_delegate_only_completed_unblocked_checks():
    from fasteranything.contracts.transitions import validate_static_to_dynamic

    static = document("static.request")
    response = document("static.response")
    response["status"] = "INDETERMINATE"
    dynamic = document("dynamic.request")
    assert validate_static_to_dynamic(static, response, dynamic, allow_fixture=True).candidate_id
    response["payload"]["required_checks_complete"] = False
    with pytest.raises(ValueError):
        validate_static_to_dynamic(static, response, dynamic, allow_fixture=True)


@pytest.mark.parametrize("changed", ["test_plan", "phase", "obligation_ids"])
def test_generated_dynamic_plan_can_only_run_in_its_original_context(changed):
    from fasteranything.contracts.transitions import validate_dynamic_prepare_to_run

    prepare = document("dynamic.prepare.request")
    prepared = document("dynamic.prepare.response")
    run = document("dynamic.request")
    assert validate_dynamic_prepare_to_run(prepare, prepared, run, allow_fixture=True).candidate_id
    if changed == "test_plan":
        run["payload"]["test_plan"]["scenarios"].append("extra")
        run["test_plan_sha256"] = compute_request_sha256(run["payload"]["test_plan"])
    elif changed == "phase":
        run["payload"]["phase"] = "public_repair"
    else:
        run["payload"]["obligation_ids"] = []
    validate_request("dynamic", sign(run))
    with pytest.raises(IntegrityError):
        validate_dynamic_prepare_to_run(prepare, prepared, run, allow_fixture=True)
