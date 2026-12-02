"""CLI entry point for static analysis module."""

import json
import sys
from pathlib import Path

from fasteranything.contracts import (
    load_strict_json, RequestEnvelope, ResponseEnvelope,
    validate_request, validate_response, CheckStatus,
)

from .integration import StaticAnalysisPipeline
import time


def main() -> int:
    """
    Main CLI entry point.

    Usage: python -m fasteranything.static --request request.json --response response.json

    Exit codes:
    - 0: Valid protocol response recorded
    - 1: Internal crash or response write failure
    - 2: CLI args, JSON schema, model error
    - 3: Hash integrity violation
    - 4: Cancellation or timeout
    """
    # Parse arguments
    if len(sys.argv) < 5 or "--request" not in sys.argv or "--response" not in sys.argv:
        sys.stderr.write("Usage: python -m fasteranything.static --request <request.json> --response <response.json>\n")
        return 2

    try:
        request_idx = sys.argv.index("--request")
        response_idx = sys.argv.index("--response")
        request_path = Path(sys.argv[request_idx + 1])
        response_path = Path(sys.argv[response_idx + 1])
    except (ValueError, IndexError):
        sys.stderr.write("Error: Missing or invalid arguments\n")
        return 2

    start_time = time.time()

    try:
        # Load and validate request
        request_text = request_path.read_text(encoding="utf-8")
        request_data = load_strict_json(request_text)

        # Validate request schema
        envelope: RequestEnvelope = validate_request(request_data, allow_fixture=False)

        # Determine workspace (parent of request file)
        workspace = request_path.parent

        # Run static analysis pipeline
        pipeline = StaticAnalysisPipeline(workspace)
        result = pipeline.run(envelope)

        # Determine overall status
        if pipeline.diagnostics:
            status = CheckStatus.FAIL
        elif pipeline.obligations:
            status = CheckStatus.INDETERMINATE
        else:
            status = CheckStatus.PASS

        # Build response payload
        response_data = {
            "request_id": envelope.request.request_id,
            "job_id": envelope.request.job_id,
            "optimization_mode": envelope.request.optimization_mode,
            "requested_scope": envelope.request.requested_scope,
            "candidate_id": envelope.request.candidate_id,
            "comparison_targets": envelope.request.comparison_targets,
            "target_set_sha256": envelope.request.target_set_sha256,
            "source_manifest_sha256": envelope.request.source_manifest_sha256,
            "semantic_contract_sha256": envelope.request.semantic_contract_sha256,
            "test_plan_sha256": envelope.request.test_plan_sha256,
            "benchmark_plan_sha256": envelope.request.benchmark_plan_sha256,
            "payload": {
                "artifact_sha256": result.artifact_sha256,
                "required_checks_complete": result.required_checks_complete,
                "blocking_diagnostics": result.blocking_diagnostics,
                "obligations": [
                    {"obligation_id": o.obligation_id, "description": o.description}
                    for o in result.obligations
                ],
            },
            "request_sha256": envelope.request.request_sha256,
            "module_id": "static",
            "module_version": "0.1.0",
            "fixture": False,
            "status": str(status),
            "diagnostics": [],
            "artifacts": [],
            "elapsed_ms": int((time.time() - start_time) * 1000),
            "cache_info": {
                "reused": False,
                "original_evidence": [],
                "original_run_at": None,
            },
        }

        # Validate response schema
        response: ResponseEnvelope = validate_response(response_data, allow_fixture=False)

        # Write response atomically (write to temp file first, then rename)
        temp_path = response_path.with_suffix(".tmp")
        temp_path.write_text(
            json.dumps(response.to_json(), ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        temp_path.replace(response_path)

        return 0

    except json.JSONDecodeError as e:
        sys.stderr.write(f"JSON decode error: {e}\n")
        return 2
    except ValueError as e:
        sys.stderr.write(f"Validation error: {e}\n")
        return 2
    except Exception as e:
        sys.stderr.write(f"Internal error: {e}\n")
        import traceback
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
