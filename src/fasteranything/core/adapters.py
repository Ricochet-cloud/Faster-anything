"""File-based module CLI boundary. Only a validated response is published."""

from dataclasses import dataclass
from importlib.util import find_spec
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Literal, Protocol

from fasteranything.contracts import (
    IntegrityError,
    ResponseEnvelope,
    load_strict_json,
    validate_request,
    validate_response,
    verify_files,
    verify_request_files,
)
from fasteranything.contracts.execution_models import ExecutionRequest
from fasteranything.execution import ExecutionService, resolve_workspace_path

type ModuleID = Literal["static", "dynamic", "benchmarks"]
type Readiness = Literal["READY", "FIXTURE_ONLY", "NOT_CONFIGURED", "BLOCKED"]
type ExitCode = Literal[0, 1, 2, 3, 4]


@dataclass(frozen=True)
class AdapterResult:
    capability: Readiness
    exit_code: ExitCode
    response: ResponseEnvelope | None = None
    diagnostic: str = ""


class ModuleAdapter(Protocol):
    module_id: ModuleID

    def capability(self) -> Readiness: ...

    def invoke(self, request_path: str, response_path: str, *, timeout_ms: int = 30_000,
               cancel_token: str | None = None) -> AdapterResult: ...


def _workspace_path(workspace: Path, name: str) -> Path:
    try:
        return resolve_workspace_path(workspace, name)
    except (ValueError, RuntimeError) as exc:
        raise IntegrityError("path is outside the allowed workspace") from exc


def _publish(path: Path, data: bytes) -> None:
    # The temporary file lives on the destination filesystem, including mounted volumes.
    with NamedTemporaryFile(dir=path.parent, prefix=".fa-response-", delete=False) as out:
        temp_path = Path(out.name)
        try:
            out.write(data)
        except BaseException:
            out.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


class CLIAdapter:
    def __init__(self, module_id: ModuleID, workspace: Path, execution: ExecutionService):
        if module_id not in ("static", "dynamic", "benchmarks"):
            raise ValueError("unknown fasteranything module")
        self.module_id = module_id
        self.workspace = workspace.resolve(strict=True)
        self.execution = execution

    def capability(self) -> Readiness:
        try:
            spec = find_spec(f"fasteranything.{self.module_id}.__main__")
        except ModuleNotFoundError:
            return "NOT_CONFIGURED"
        except (ImportError, ValueError):
            return "BLOCKED"
        return "READY" if spec and spec.loader else "NOT_CONFIGURED"

    def invoke(self, request_path: str, response_path: str, *, timeout_ms: int = 30_000,
               cancel_token: str | None = None) -> AdapterResult:
        readiness = self.capability()
        if readiness != "READY":
            return AdapterResult(readiness, 1, diagnostic="module CLI unavailable")
        try:
            source = _workspace_path(self.workspace, request_path)
            output = _workspace_path(self.workspace, response_path)
            if source == output or (output.exists() and source.samefile(output)):
                raise IntegrityError("request and response must be distinct files")
            raw_request = source.read_bytes()
            request = validate_request(self.module_id, load_strict_json(raw_request))
            verify_request_files(self.workspace, request)
            # Isolate each invocation, including retries with an existing public response.
            with TemporaryDirectory(prefix=".fa-call-", dir=self.workspace) as directory:
                stage = Path(directory)
                private_request = stage / "request.json"
                private_request.write_bytes(raw_request)
                response_name = (stage / "response.json").relative_to(self.workspace).as_posix()
                execution = self.execution.run_process(ExecutionRequest(
                    argv=[sys.executable, "-I", "-m", f"fasteranything.{self.module_id}",
                          "--request", private_request.relative_to(self.workspace).as_posix(),
                          "--response", response_name],
                    delegates_execution=True,
                    timeout_ms=timeout_ms,
                    cancel_token=cancel_token,
                ))
                if execution.status in ("CANCELLED", "TIMEOUT") or execution.returncode == 4:
                    return AdapterResult(readiness, 4, diagnostic="module cancelled or timed out")
                if execution.status != "COMPLETED":
                    return AdapterResult(readiness, 1, diagnostic="module execution failed")
                if execution.returncode in (2, 3):
                    return AdapterResult(readiness, 2 if execution.returncode == 2 else 3,
                                         diagnostic="module rejected the request")
                if execution.returncode != 0:
                    return AdapterResult(readiness, 1, diagnostic="module process failed")
                raw_response = _workspace_path(self.workspace, response_name).read_bytes()
                response = validate_response(self.module_id, request, load_strict_json(raw_response))
                verify_request_files(self.workspace, request)
                verify_files(self.workspace, response.artifacts)
                if response.cache_info.reused:
                    verify_files(self.workspace, response.cache_info.original_evidence)
                _publish(_workspace_path(self.workspace, response_path), raw_response)
            return AdapterResult("FIXTURE_ONLY" if response.fixture else readiness, 0, response)
        except IntegrityError:
            return AdapterResult(readiness, 3, diagnostic="workspace or integrity check failed")
        except ValueError:
            return AdapterResult(readiness, 2, diagnostic="invalid protocol document or argument")
        except OSError:
            return AdapterResult(readiness, 1, diagnostic="module input/output unavailable")
