"""Wire contracts for supervised process and function calls."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


ExecutionStatus = Literal["COMPLETED", "TIMEOUT", "CANCELLED", "ERROR"]


class _Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, ser_json_bytes="base64", val_json_bytes="base64"
    )


class _Limits(_Model):
    cwd: str = "."
    timeout_ms: int = Field(default=30_000, gt=0)
    output_limit_bytes: int = Field(default=1_048_576, ge=1, le=67_108_864)
    cancel_token: str | None = None
    env: dict[str, str] = Field(default_factory=dict)


class ExecutionRequest(_Limits):
    argv: list[str] = Field(min_length=1)
    delegates_execution: bool = False  # A trusted module CLI may call ExecutionService itself.
    stdin: bytes = b""
    capture_manifest: bool = False


class ExecutionResult(_Model):
    status: ExecutionStatus
    returncode: int | None = None
    stdout: bytes = b""
    stderr: bytes = b""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    elapsed_ms: float = Field(ge=0)
    before_manifest: dict[str, str] | None = None
    after_manifest: dict[str, str] | None = None
    diagnostic: str | None = None


class WorkerItem(_Model):
    args: list[JsonValue] = Field(default_factory=list)
    kwargs: dict[str, JsonValue] = Field(default_factory=dict)


class WorkerBatchRequest(_Limits):
    module_path: str  # relative to cwd, either a Python wrapper or a Python extension module
    function: str = Field(pattern=r"^[A-Za-z_]\w*$")
    items: list[WorkerItem] = Field(min_length=1)


class WorkerItemResult(_Model):
    status: Literal["RETURNED", "RAISED", "INTERRUPTED", "NOT_RUN"]
    value: JsonValue = None
    elapsed_ns: int | None = Field(default=None, ge=0)
    exception_type: str | None = None


class WorkerBatchResult(_Model):
    status: ExecutionStatus
    items: list[WorkerItemResult]
    process: ExecutionResult
