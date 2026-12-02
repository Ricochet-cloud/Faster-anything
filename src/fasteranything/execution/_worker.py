"""Private line protocol; stdout is reserved for progress independent of candidate logs."""

import importlib.util
import json
import os
import sys
from pathlib import Path
from time import perf_counter_ns
from types import ModuleType

from fasteranything.contracts.canonical import load_strict_json
from fasteranything.contracts.execution_models import WorkerBatchRequest, WorkerItemResult
from fasteranything.contracts.tagged_codec import decode, encode


def _load_module(path: Path) -> ModuleType:
    # PyInit_* needs the extension's short name, and relative imports need its package.
    names = [] if path.name == "__init__.py" else [path.name.split(".")[0]]
    root = path.parent
    while root.is_relative_to(Path.cwd()) and (root / "__init__.py").is_file():
        names.insert(0, root.name)
        root = root.parent
    name = ".".join(names) or "__init__"
    sys.path.insert(0, str(root))
    if "." in name:
        importlib.import_module(name.rpartition(".")[0])
        existing = sys.modules.get(name)
        if existing is not None and getattr(existing, "__file__", None) == str(path):
            return existing
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError("unsupported worker module path")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    channel = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)
    request = WorkerBatchRequest.model_validate(load_strict_json(sys.stdin.buffer.read()))
    remaining = request.output_limit_bytes

    def record(event: dict[str, object]) -> None:
        nonlocal remaining
        line = json.dumps(event, separators=(",", ":"), allow_nan=False).encode() + b"\n"
        if len(line) > remaining:
            raise ValueError("worker result exceeded the output budget")
        remaining -= len(line)
        channel.write(line)

    module = _load_module(Path(sys.argv[1]).resolve())
    call = getattr(module, request.function)
    for index, item in enumerate(request.items):
        args = [decode(arg) for arg in item.args]
        kwargs = {key: decode(value) for key, value in item.kwargs.items()}
        record({"start": index})
        start = perf_counter_ns()
        try:
            value = call(*args, **kwargs)
        except Exception as exc:
            elapsed = perf_counter_ns() - start
            result = WorkerItemResult(
                status="RAISED", exception_type=type(exc).__qualname__, elapsed_ns=elapsed
            )
        else:
            elapsed = perf_counter_ns() - start
            result = WorkerItemResult(status="RETURNED", value=encode(value), elapsed_ns=elapsed)
        record({"index": index, "result": result.model_dump(mode="json")})
    record({"done": len(request.items)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
