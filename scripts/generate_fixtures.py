"""Rebuild the synthetic contract corpus. All sample timings and artifacts are fixtures."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

from fasteranything.contracts import compute_request_sha256 as digest

ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "contracts"


def save(name, value):
    dest = ROOT / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def evidence(name, contents):
    path = ROOT / "workspace" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    data = contents.encode("utf-8")
    path.write_bytes(data)
    return {"path": name, "sha256": hashlib.sha256(data).hexdigest()}


def candidate(label):
    wrapper = evidence(f"{label}/wrapper.txt", f"Synthetic {label} wrapper\n")
    build = evidence(f"{label}/build.txt", f"Synthetic {label} build record\n")
    binary = evidence(f"{label}/binary.txt", f"Synthetic {label} binary identity\n")
    return {"candidate_id": label, "candidate_manifest": {"files": [wrapper, build, binary]},
            "wrapper": wrapper, "build": build, "binary": binary}


def request(label, source, semantic, payload, artifact=None, targets=None, test=None, plan=None):
    value = {
        "protocol_version": "0.1.0", "request_id": label, "job_id": "fixture-floor",
        "optimization_mode": "HYBRID_FUNCTION", "requested_scope": "sum_half_floor",
        "candidate_id": artifact["candidate_id"] if artifact else None,
        "comparison_targets": targets, "target_set_sha256": digest(targets) if targets else None,
        "source_manifest_sha256": digest(source), "semantic_contract_sha256": digest(semantic),
        "test_plan_sha256": digest(test) if test else None,
        "benchmark_plan_sha256": digest(plan) if plan else None,
        "payload": {"source_manifest": source, "semantic_contract": semantic, **payload},
    }
    value["request_sha256"] = digest(value)
    save(f"{label}.request.json", value)
    return value


def response(req, module, status, payload, label=None):
    value = {**req, "module_id": module, "module_version": "0.1.0", "fixture": True,
             "status": status, "diagnostics": [], "artifacts": [], "elapsed_ms": 1,
             "cache_info": {"reused": False, "original_evidence": [], "original_run_at": None},
             "payload": payload}
    save(f"{label or req['request_id']}.response.json", value)
    return value


def main():
    source = {"files": [evidence("baseline/main.py",
                                "def sum_half_floor(xs):\n    return sum(x // 2 for x in xs)\n")]}
    semantic = {
        "contract_id": "floor-half", "input_domain": {"xs": "list[int]", "max_length": 4096},
        "observable_behavior": ["return_sum_of_floors"], "integer_range": [-100, 100],
        "intermediate_overflow": "Use Python integer arithmetic without truncation.",
        "float_abs_tol": 0.0, "float_rel_tol": 0.0,
        "nonfinite_policy": "Nonfinite numbers are outside the integer input domain.",
        "bool_int_policy": "Exclude booleans from the integer input domain.",
        "bytes_str_policy": "Both bytes and strings are outside the input domain.",
        "exception_policy": "Compare exception types when the baseline raises.",
        "mutation_policy": "Leave the input list unchanged.",
        "alias_policy": "Preserve the caller's list and return an integer.",
    }
    a, b = candidate("candidate-a"), candidate("candidate-b")
    static = request("static", source, semantic, {"artifact": a}, artifact=a)
    obligation = {"obligation_id": "negative-floor", "description": "Check signed floor division"}
    response(static, "static", "PASS", {"artifact_sha256": digest(a),
             "required_checks_complete": True, "blocking_diagnostics": [], "obligations": [obligation]})
    test = {"plan_id": "regression", "scenarios": ["signed-pair", "full-cli"]}
    phase = "final_confirmation"
    dynamic_context = {"artifact": a, "obligation_ids": ["negative-floor"], "phase": phase}
    dynamic_prepare = request(
        "dynamic.prepare", source, semantic, {**dynamic_context, "operation": "prepare"}, artifact=a
    )
    response(dynamic_prepare, "dynamic", "INDETERMINATE", {
        "operation": "prepare", "test_plan": test, "test_plan_sha256": digest(test),
    })
    dynamic = request("dynamic", source, semantic, {
        **dynamic_context, "operation": "run", "test_plan": test,
    }, artifact=a, test=test)
    result = {"artifact_sha256": digest(a), "phase": phase,
              "obligations": [{"obligation_id": "negative-floor", "executed": True, "passed": True}],
              "passed_scenario_ids": test["scenarios"], "function_cases_passed": 1,
              "integration_cases_passed": 1, "counterexamples": []}
    response(dynamic, "dynamic", "PASS", result)
    failure = deepcopy(result)
    failure.update(function_cases_passed=0, integration_cases_passed=0, passed_scenario_ids=[],
                   counterexamples=[{"xs": [-3, 2], "expected": -1, "actual": 0}])
    failure["obligations"][0]["passed"] = False
    response(dynamic, "dynamic", "FAIL", failure, "dynamic.fail")

    targets = [{"target_id": "baseline", "role": "baseline", "correctness_passed": True,
                "snapshot": source, "artifact": None}]
    targets.extend({"target_id": c["candidate_id"], "role": "candidate", "correctness_passed": True,
                    "snapshot": c["candidate_manifest"], "artifact": c} for c in (a, b))
    prepare = request("prepare", source, semantic, {"operation": "prepare"}, targets=targets)
    plan = {"plan_id": "paired-floor", "target_set_sha256": digest(targets),
            "workload_ids": ["floor-cli"], "block_ids": ["block-1", "block-2"], "unit": "ns"}
    response(prepare, "benchmarks", "COMPLETED",
             {"operation": "prepare", "plan": plan, "benchmark_plan_sha256": digest(plan)})
    run = request("run", source, semantic, {"operation": "run", "plan": plan},
                  targets=targets, plan=plan)
    samples = [{"target_id": t["target_id"], "target_sha256": digest(t),
                "benchmark_plan_sha256": digest(plan), "workload_id": "floor-cli",
                "block_id": block, "unit": "ns", "elapsed": 1000 + i}
               for i, t in enumerate(targets) for block in plan["block_ids"]]
    run_reply = response(run, "benchmarks", "COMPLETED", {"operation": "run", "samples": samples})
    swapped = deepcopy(run_reply)
    swapped["payload"]["samples"][2]["target_sha256"] = digest(targets[2])
    save("negative/swapped.response.json", swapped)
    mismatch = {**static, "request_sha256": "0" * 64}
    save("negative/hash.request.json", mismatch)
    escape = deepcopy(static)
    escape["payload"]["artifact"]["wrapper"]["path"] = "../outside"
    escape["request_sha256"] = digest(escape)
    save("negative/path.request.json", escape)
    (ROOT / "negative" / "duplicate.json").write_bytes(b'{"payload":{"a":true,"a":1}}\n')
    save("tagged_vectors.json", {
        "bigint": {"__fa_type__": "bigint", "value": "18446744073709551617"},
        "boolean": True, "integer": 1, "bytes": {"__fa_type__": "bytes", "encoding": "base64", "value": "AP8="},
        "special_floats": [{"__fa_type__": "float", "value": label}
                           for label in ("NaN", "Infinity", "-Infinity", "-0.0")],
        "tuple": {"__fa_type__": "tuple", "items": [1, False]}, "list": [1, False],
        "unicode_key": {"한글": 7},
        "collision": {"__fa_type__": "dict", "entries": [["__fa_type__", "original"]]},
        "array": {"__fa_type__": "array", "dtype": "int32", "shape": [2], "data_b64": "AQAAAP7///8="},
    })


if __name__ == "__main__":
    main()
