"""설치된 패키지만으로 공통 계약과 로컬 실행 경로를 확인한다."""

import sys
import tempfile
from pathlib import Path

from .contracts import canonical_bytes, compute_request_sha256, load_strict_json
from .contracts.execution_models import ExecutionRequest, WorkerBatchRequest, WorkerItem
from .contracts.models import FileDigest, SourceSnapshot
from .contracts.tagged_codec import decode, encode
from .execution import LocalExecutionService


def run() -> None:
    snapshot = SourceSnapshot(files=[FileDigest(path="half.py", sha256="0" * 64)])
    if SourceSnapshot.model_validate(load_strict_json(snapshot.model_dump_json())) != snapshot:
        raise RuntimeError("source snapshot round trip")
    envelope = {"b": 2, "request_sha256": "ignored", "a": 1}
    if (
        canonical_bytes(envelope) != b'{"a":1,"b":2}'
        or compute_request_sha256(envelope)
        != "43258cff783fe7036d8a43033f830adfc60ec037382473548ac742b888292777"
    ):
        raise RuntimeError("canonical digest")
    try:
        load_strict_json('{"x":true,"x":1}')
    except ValueError:
        pass
    else:
        raise RuntimeError("duplicate key accepted")
    original = {"__fa_type__": (True, 2**80, b"\x00\xff", "한글")}
    if decode(encode(original)) != original:
        raise RuntimeError("tagged codec round trip")

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        service = LocalExecutionService(root)
        result = service.run_process(
            ExecutionRequest(argv=[sys.executable, "-I", "-c", "print(7 // -2)"])
        )
        if result.status != "COMPLETED" or result.returncode != 0 or result.stdout.strip() != b"-4":
            raise RuntimeError("process result")
        (root / "half.py").write_text("def half(x):\n    return x // 2\n", encoding="utf-8")
        batch = service.run_worker_batch(
            WorkerBatchRequest(
                module_path="half.py", function="half", items=[WorkerItem(args=[-3])]
            )
        )
        if batch.status != "COMPLETED" or len(batch.items) != 1:
            raise RuntimeError("worker status")
        item = batch.items[0]
        if item.status != "RETURNED" or item.value != -2 or item.elapsed_ns is None:
            raise RuntimeError("worker result")
