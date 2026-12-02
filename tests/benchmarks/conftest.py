"""Shared fixtures and deterministic execution helpers for benchmark tests."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fasteranything.contracts.execution_models import (
    ExecutionRequest,
    ExecutionResult,
    WorkerBatchRequest,
    WorkerBatchResult,
    WorkerItemResult,
)
from fasteranything.contracts.models import (
    CandidateArtifact,
    ComparisonTarget,
    FileDigest,
    SemanticContract,
    SourceSnapshot,
)


def write_workspace_file(workspace: Path, rel_path: str, content: str | bytes) -> FileDigest:
    path = workspace / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    path.write_bytes(data)
    return FileDigest(path=rel_path, sha256=hashlib.sha256(data).hexdigest())


def make_semantic_contract(contract_id: str = "compute-kernel") -> SemanticContract:
    return SemanticContract(
        contract_id=contract_id,
        input_domain={"xs": "list[int]", "max_length": 4096},
        observable_behavior=["deterministic_return"],
        integer_range=(-100, 100),
        intermediate_overflow="Python exact integers",
        float_abs_tol=0.0,
        float_rel_tol=0.0,
        nonfinite_policy="reject",
        bool_int_policy="exclude_bool",
        bytes_str_policy="strict",
        exception_policy="match_type",
        mutation_policy="immutable_inputs",
        alias_policy="preserve_caller_objects",
    )


def make_baseline_and_candidates(
    workspace: Path,
    *,
    baseline_code: str,
    candidates: Mapping[str, str],
    baseline_path: str = "baseline/main.py",
) -> tuple[SourceSnapshot, list[ComparisonTarget]]:
    base_digest = write_workspace_file(workspace, baseline_path, baseline_code)
    source = SourceSnapshot(files=[base_digest])
    targets: list[ComparisonTarget] = [
        ComparisonTarget(
            target_id="baseline",
            role="baseline",
            correctness_passed=True,
            snapshot=source,
            artifact=None,
        )
    ]
    for cand_id, wrapper_code in sorted(candidates.items()):
        wrapper = write_workspace_file(workspace, f"{cand_id}/wrapper.py", wrapper_code)
        build = write_workspace_file(workspace, f"{cand_id}/build.json", '{"ok": true}\n')
        binary = write_workspace_file(
            workspace, f"{cand_id}/native.bin", f"binary-{cand_id}\n".encode()
        )
        manifest = SourceSnapshot(files=[wrapper, build, binary])
        artifact = CandidateArtifact(
            candidate_id=cand_id,
            candidate_manifest=manifest,
            wrapper=wrapper,
            build=build,
            binary=binary,
        )
        targets.append(
            ComparisonTarget(
                target_id=cand_id,
                role="candidate",
                correctness_passed=True,
                snapshot=manifest,
                artifact=artifact,
            )
        )
    targets.sort(key=lambda t: t.target_id)
    return source, targets


class FakeExecutionService:
    """Deterministic in-memory ExecutionService recording slot usage, order, and boundaries."""

    def __init__(
        self,
        *,
        process_handler: Callable[[ExecutionRequest, int], ExecutionResult],
        worker_handler: Callable[[WorkerBatchRequest, int], WorkerBatchResult] | None = None,
    ) -> None:
        self._process_handler = process_handler
        self._worker_handler = worker_handler
        self.slot_acquisitions: list[str] = []
        self.slot_active = False
        self.process_calls: list[tuple[ExecutionRequest, bool]] = []
        self.worker_calls: list[tuple[WorkerBatchRequest, bool]] = []
        self._cancelled: set[str] = set()

    def cancel(self, token: str) -> None:
        self._cancelled.add(token)

    def get_capabilities(self) -> dict[str, str | bool]:
        return {"benchmark_slot": "fake-exclusive-slot", "wall_timeout": True}

    @contextmanager
    def acquire_exclusive_benchmark_slot(self, job_id: str) -> Iterator[None]:
        assert not self.slot_active, "exclusive benchmark slot re-entered concurrently"
        self.slot_active = True
        self.slot_acquisitions.append(job_id)
        try:
            yield
        finally:
            self.slot_active = False

    def run_process(self, request: ExecutionRequest) -> ExecutionResult:
        idx = len(self.process_calls)
        self.process_calls.append((request, self.slot_active))
        if request.cancel_token and request.cancel_token in self._cancelled:
            return ExecutionResult(status="CANCELLED", returncode=None, elapsed_ms=0.0)
        return self._process_handler(request, idx)

    def run_worker_batch(self, request: WorkerBatchRequest) -> WorkerBatchResult:
        idx = len(self.worker_calls)
        self.worker_calls.append((request, self.slot_active))
        if request.cancel_token and request.cancel_token in self._cancelled:
            return WorkerBatchResult(
                status="CANCELLED",
                items=[WorkerItemResult(status="NOT_RUN") for _ in request.items],
                process=ExecutionResult(status="CANCELLED", returncode=None, elapsed_ms=0.0),
            )
        if self._worker_handler is None:
            return WorkerBatchResult(
                status="COMPLETED",
                items=[
                    WorkerItemResult(status="RETURNED", value=0, elapsed_ns=100_000)
                    for _ in request.items
                ],
                process=ExecutionResult(status="COMPLETED", returncode=0, elapsed_ms=1.0),
            )
        return self._worker_handler(request, idx)


def json_stdout(payload: Mapping[str, Any]) -> bytes:
    return (json.dumps(payload) + "\n").encode("utf-8")
